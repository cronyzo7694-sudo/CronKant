import requests
from bs4 import BeautifulSoup
import re
import time
import random
import logging
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse

# Import Database & App
from app import app
from database import db, Deal
from engine import sync_deal_to_typesense

# --- 1. CONFIGURATION ---
AFFILIATE_TAG = "cronyzo-21"  

# ✅ NOTE: Links me '/s/' hona zaruri hai taaki web preview khule
TARGET_CHANNELS = [
    "https://t.me/s/indiafreestuffin",
    "https://t.me/s/lootoffersindia",      
    "https://t.me/s/indianlootdeals",      
    "https://t.me/s/deals_of_today_india",
    "https://t.me/s/lootdeals"
]

logging.basicConfig(level=logging.INFO, format='%(asctime)s - TG HUNTER - %(message)s')
logger = logging.getLogger("TelegramBot")

# --- 2. LINK CLEANER ---
def resolve_and_tag_link(short_url):
    """
    Short links (amzn.to/xyz) ko open karke check karta hai ki wo Amazon hai ya nahi,
    fir apna tag lagata hai.
    """
    try:
        # Headers zaruri hain taaki Amazon/Bitly bot ko block na kare
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        }
        
        # Timeout badha diya taaki slow redirects fail na ho
        resp = requests.head(short_url, allow_redirects=True, headers=headers, timeout=10)
        final_url = resp.url
        
        # Sirf Amazon links chahiye
        if "amazon" not in final_url and "amzn" not in final_url:
            return None

        parsed = urlparse(final_url)
        query_params = parse_qs(parsed.query)
        
        # Replace Tag
        query_params['tag'] = [AFFILIATE_TAG]
        
        # Remove Junk Params (Clean Link)
        clean_params = {k: v for k, v in query_params.items() if k in ['tag', 'id', 'dp', 'keywords']}
        
        new_query = urlencode(clean_params, doseq=True)
        new_url = urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, new_query, parsed.fragment))
        
        return new_url
    except Exception as e:
        return None

# --- 3. SCRAPING LOGIC ---
def scrape_telegram_channel(channel_url):
    logger.info(f"🕵️ Scanning Channel: {channel_url}")
    
    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        }
        
        r = requests.get(channel_url, headers=headers, timeout=15)
        soup = BeautifulSoup(r.content, 'html.parser')
        
        # Telegram Web Messages Selectors
        messages = soup.select('.tgme_widget_message_wrap')
        
        if not messages:
            logger.warning("⚠️ No messages found. Check if URL has '/s/' or if IP is blocked.")
            return

        count = 0
        for msg in messages:
            try:
                # Text Content
                text_div = msg.select_one('.tgme_widget_message_text')
                if not text_div: continue
                
                raw_text = text_div.get_text(" ", strip=True)
                
                # --- A. Links Extraction ---
                links = text_div.select('a')
                valid_amazon_link = None
                
                for l in links:
                    href = l.get('href')
                    if not href: continue
                    
                    # Common Shorteners & Amazon
                    if any(x in href for x in ["amzn.to", "amazon", "bit.ly"]):
                        valid_amazon_link = resolve_and_tag_link(href)
                        if valid_amazon_link:
                            break 
                
                if not valid_amazon_link: continue

                # --- B. Image Extraction ---
                image = "https://via.placeholder.com/300"
                photo_div = msg.select_one('.tgme_widget_message_photo_wrap')
                if photo_div:
                    style = photo_div.get('style')
                    img_match = re.search(r"url\('?(.*?)'?\)", style)
                    if img_match:
                        image = img_match.group(1)

                # --- C. Price & Title Parsing ---
                # Price dhoondo
                price_match = re.search(r'(?:Rs\.?|₹|MRP)\s?[\.:]?\s?([\d,]+)', raw_text, re.IGNORECASE)
                price = float(price_match.group(1).replace(",", "")) if price_match else 0
                
                # Title: First 100 chars
                title = raw_text.split('\n')[0][:100].strip()
                if len(title) < 5: title = "Loot Deal (Check Details)"

                # Discount
                disc_match = re.search(r'(\d+)%\s?off', raw_text, re.IGNORECASE)
                discount = int(disc_match.group(1)) if disc_match else 0
                
                # Filter: Agar price 0 hai aur discount bhi nahi pata, to skip
                if price == 0 and discount == 0:
                    continue

                # --- D. SAVE TO DB ---
                prod_id = f"tg_{int(time.time())}_{random.randint(1000,9999)}"
                
                with app.app_context():
                    # Duplicate Check (Link se)
                    exists = db.session.query(Deal).filter(Deal.link == valid_amazon_link).first()
                    
                    if not exists:
                        new_deal = Deal(
                            id=prod_id, title=title, price=price,
                            mrp=price * (100 / (100 - discount)) if discount > 0 else price * 1.5,
                            discount=discount, image=image, link=valid_amazon_link, platform='amazon'
                        )
                        db.session.add(new_deal)
                        db.session.commit()
                        sync_deal_to_typesense(new_deal.to_dict())
                        logger.info(f"🔥 LOOT: {title[:20]}... ({discount}% OFF)")
                        count += 1
                    else:
                        # logger.info("Duplicate Deal Skip")
                        pass

            except Exception as e:
                continue
                
        logger.info(f"✅ Channel Scanned. Found {count} new deals.")
        
    except Exception as e:
        logger.error(f"Channel Error: {e}")

# --- 4. RUNNER ---
if __name__ == "__main__":
    logger.info("🚀 Starting Telegram Hunter (Fixed /s/ Mode)...")
    while True:
        for channel in TARGET_CHANNELS:
            scrape_telegram_channel(channel)
            # Thoda wait har channel ke baad
            time.sleep(5) 
            
        logger.info("💤 Cycle Complete. Sleeping for 5 minutes...")
        time.sleep(300)