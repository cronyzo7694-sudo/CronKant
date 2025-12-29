import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from bs4 import BeautifulSoup
import random
import time
import logging
import os
from app import app
from database import db, Deal
from engine import sync_deal_to_typesense

# --- 1. PRO LOGGING SETUP ---
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - HUNTER - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler("hunter.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger("HunterBot")

# --- 2. CONFIGURATION ---
AFFILIATE_TAG = "cronyzo-21"  
MIN_DISCOUNT_REQUIRED = 20    # 🔥 TESTING: Reduced to 20% to get more products quickly

# User Agents Rotation 
USER_AGENTS = [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36',
    'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/118.0.0.0 Safari/537.36'
]

# Loot Categories (Diverse List)
TARGET_URLS = [
    "https://www.amazon.in/s?k=gaming+laptop&rh=p_n_pct-off-with-tax%3A30-&s=price-desc-rank",
    "https://www.amazon.in/s?k=running+shoes&rh=p_n_pct-off-with-tax%3A40-&s=relevanceblender",
    "https://www.amazon.in/s?k=smartwatch&rh=p_n_pct-off-with-tax%3A50-&s=price-desc-rank",
    "https://www.amazon.in/s?k=headphones&rh=p_n_pct-off-with-tax%3A50-&s=review-rank",
    "https://www.amazon.in/s?k=tshirt+men&rh=p_n_pct-off-with-tax%3A60-&s=newest",
    "https://www.amazon.in/s?k=bags&rh=p_n_pct-off-with-tax%3A50-",
    "https://www.amazon.in/s?k=kitchen&rh=p_n_pct-off-with-tax%3A40-"
]

# --- 3. ROBUST SESSION MANAGER ---
def get_session():
    session = requests.Session()
    retry = Retry(connect=3, backoff_factor=1, status_forcelist=[500, 502, 503, 504])
    adapter = HTTPAdapter(max_retries=retry)
    session.mount('http://', adapter)
    session.mount('https://', adapter)
    return session

def get_headers():
    return {
        'User-Agent': random.choice(USER_AGENTS),
        'Accept-Language': 'en-US,en;q=0.9',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
        'Referer': 'https://www.google.com/',
        'DNT': '1', 
        'Connection': 'keep-alive'
    }

# --- 4. CORE SCRAPING LOGIC ---
def scrape_amazon_category(url, session):
    search_term = url.split('k=')[1].split('&')[0] if 'k=' in url else "Unknown"
    logger.info(f"🕷️ Hunting in: {search_term}...")
    
    try:
        r = session.get(url, headers=get_headers(), timeout=15)
        
        if r.status_code != 200:
            logger.warning(f"⚠️ Blocked or Error: Status {r.status_code}")
            return 0
            
        soup = BeautifulSoup(r.content, 'html.parser')
        deals_found_in_cat = 0
        
        # Amazon Selectors (Multiple patterns for robustness)
        items = soup.select('div.s-result-item[data-component-type="s-search-result"]')
        
        if not items:
            logger.warning(f"⚠️ No items found for {search_term} (Possible Layout Change)")
            return 0

        for item in items:
            try:
                # 1. Product ID (ASIN)
                asin = item.attrs.get('data-asin')
                if not asin: continue
                prod_id = "amzn_" + asin

                # 2. Title
                title_el = item.select_one('h2 a span')
                if not title_el: continue
                title = title_el.text.strip()

                # 3. Price Parsing
                price_el = item.select_one('.a-price-whole')
                if not price_el: continue
                
                try:
                    price = float(price_el.text.replace(',', '').replace('₹', '').strip())
                except ValueError:
                    continue

                # 4. MRP Parsing
                mrp_el = item.select_one('.a-text-price span.a-offscreen')
                if mrp_el:
                    try:
                        mrp = float(mrp_el.text.replace(',', '').replace('₹', '').strip())
                    except:
                        mrp = price 
                else:
                    mrp = price 

                # 5. Calculate Real Discount
                if mrp > price:
                    discount = int(((mrp - price) / mrp) * 100)
                else:
                    discount = 0

                # 🔥 Strict Filter
                if discount < MIN_DISCOUNT_REQUIRED: 
                    continue

                # 6. Link Building
                link_el = item.select_one('h2 a')
                raw_link = link_el['href']
                if not raw_link.startswith('http'):
                    raw_link = "https://amazon.in" + raw_link
                
                if '?' in raw_link:
                    final_link = f"{raw_link}&tag={AFFILIATE_TAG}"
                else:
                    final_link = f"{raw_link}?tag={AFFILIATE_TAG}"

                # 7. Image
                img_el = item.select_one('img.s-image')
                image = img_el['src'] if img_el else "https://via.placeholder.com/300"

                # --- 8. DATABASE OPERATION ---
                with app.app_context():
                    existing_deal = db.session.get(Deal, prod_id)
                    is_new_or_updated = False

                    if not existing_deal:
                        new_deal = Deal(
                            id=prod_id, title=title, price=price, mrp=mrp,
                            discount=discount, image=image, link=final_link, platform='amazon'
                        )
                        db.session.add(new_deal)
                        is_new_or_updated = True
                        logger.info(f"✅ NEW LOOT: {title[:20]}... ({discount}% OFF)")
                    else:
                        # Update logic if price changed
                        if abs(existing_deal.price - price) > 1: # 1 rupee diff check
                            logger.info(f"🔄 UPDATE: {title[:20]}... Old: {existing_deal.price}, New: {price}")
                            existing_deal.price = price
                            existing_deal.mrp = mrp
                            existing_deal.discount = discount
                            is_new_or_updated = True
                        # Ensure Active
                        existing_deal.active = True
                    
                    db.session.commit()

                    if is_new_or_updated:
                        deal_dict = {
                            'id': prod_id, 'title': title, 'price': price,
                            'discount': discount, 'image': image, 
                            'link': final_link, 'platform': 'amazon'
                        }
                        sync_deal_to_typesense(deal_dict)
                        deals_found_in_cat += 1

            except Exception as e:
                # logger.error(f"❌ Item Parse Error: {str(e)}")
                continue
        
        return deals_found_in_cat

    except Exception as e:
        logger.error(f"❌ Category Error {url}: {str(e)}")
        return 0

# --- 5. MAIN EXECUTION LOOP ---
def start_hunting():
    session = get_session()
    logger.info("🔥 Hunter Bot Initialized. Stalking Amazon for Deals...")
    
    while True:
        total_loot = 0
        
        for url in TARGET_URLS:
            loot_count = scrape_amazon_category(url, session)
            total_loot += loot_count
            
            delay = random.uniform(2, 5)
            time.sleep(delay)
        
        logger.info(f"🏁 Cycle Complete. Total New/Updated Deals: {total_loot}")
        
        # Bada break nahi lenge testing me (sirf 1 minute)
        logger.info(f"💤 Sleeping for 60 seconds...")
        time.sleep(60)

if __name__ == "__main__":
    try:
        start_hunting()
    except KeyboardInterrupt:
        logger.info("🛑 Bot Stopped by User")
    except Exception as e:
        logger.critical(f"🔥 CRITICAL BOT CRASH: {e}")