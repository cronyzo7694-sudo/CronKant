import feedparser
import requests
from bs4 import BeautifulSoup
import time
import re
import random
import logging
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse

# Import Database & App
from app import app
from database import db, Deal
from engine import sync_deal_to_typesense

# --- 1. CONFIGURATION ---
AFFILIATE_TAG = "cronyzo-21"  # Tera Amazon Tag

# Multiple Feeds (Agar ek block ho to dusri chale)
RSS_FEEDS = [
    "https://www.desidime.com/deals/top.xml",   # Top Deals (Best)
    "https://www.desidime.com/new_deals.xml"    # New Deals
]

# Fake Browser Headers (Crucial for 0 items fix)
def get_headers():
    return {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
        'Referer': 'https://www.google.com/'
    }

logging.basicConfig(level=logging.INFO, format='%(asctime)s - RSS HUNTER - %(message)s')
logger = logging.getLogger("RSS_Bot")

# --- 2. LINK CLEANER ---
def convert_to_affiliate_link(url):
    try:
        if "amazon" not in url and "amzn" not in url:
            return None 

        parsed = urlparse(url)
        query_params = parse_qs(parsed.query)
        
        # Tag Replacement
        query_params['tag'] = [AFFILIATE_TAG]
        
        # Cleanup
        keys_to_remove = ['ascsubtag', 'linkCode', 'ref', 'ref_', 'pf_rd_r', 'pf_rd_p']
        for key in keys_to_remove:
            if key in query_params:
                del query_params[key]

        new_query = urlencode(query_params, doseq=True)
        new_url = urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, new_query, parsed.fragment))
        
        return new_url
    except Exception as e:
        logger.error(f"Link Error: {e}")
        return None

# --- 3. DEAL EXTRACTOR ---
def extract_final_link(deal_url):
    try:
        # 1. Request with Headers
        r = requests.get(deal_url, headers=get_headers(), timeout=10)
        
        # Agar DesiDime block kare
        if r.status_code != 200:
            logger.warning(f"⚠️ Page Load Failed: {r.status_code}")
            return None
            
        soup = BeautifulSoup(r.content, 'html.parser')
        
        # 2. Button Dhoondo (Multiple Selectors for safety)
        selectors = ['a.deal-action-btn', 'a.get-deal-btn', '.deal-detail-box a[target="_blank"]']
        
        for sel in selectors:
            button = soup.select_one(sel)
            if button and 'href' in button.attrs:
                raw_link = button['href']
                
                # Agar redirect link hai
                if "desidime.com" in raw_link:
                    try:
                        resp = requests.head(raw_link, allow_redirects=True, headers=get_headers(), timeout=10)
                        return resp.url
                    except:
                        return raw_link
                return raw_link
            
        return None
    except Exception as e:
        logger.error(f"Extraction Failed: {e}")
        return None

# --- 4. MAIN LOGIC ---
def start_rss_hunter():
    logger.info("📡 Starting RSS Hunter... (Fixed Headers Mode)")
    
    while True:
        total_found = 0
        
        for feed_url in RSS_FEEDS:
            try:
                # FIX: Pehle requests se content lao, fir parse karo
                logger.info(f"📥 Fetching Feed: {feed_url}...")
                response = requests.get(feed_url, headers=get_headers(), timeout=15)
                
                if response.status_code != 200:
                    logger.error(f"❌ Feed Blocked! Status: {response.status_code}")
                    continue

                feed = feedparser.parse(response.content)
                logger.info(f"✅ Feed Status: {feed.status if 'status' in feed else 'OK'} | Items: {len(feed.entries)}")
                
                for entry in feed.entries:
                    try:
                        title = entry.title
                        
                        # Price Parsing
                        price_match = re.search(r'(?:Rs\.?|₹)\s?([\d,]+)', title + " " + entry.description)
                        price = float(price_match.group(1).replace(",", "")) if price_match else 0
                        
                        # Discount Parsing
                        disc_match = re.search(r'(\d+)%\s?off', title, re.IGNORECASE)
                        discount = int(disc_match.group(1)) if disc_match else 0
                        
                        # Image Parsing
                        img_match = re.search(r'src="(.*?)"', entry.description)
                        image = img_match.group(1) if img_match else "https://via.placeholder.com/300"
                        
                        # Basic Filter
                        if discount < 30 and price > 0: continue

                        # Link Extraction
                        logger.info(f"🕵️ Analyzing: {title[:20]}...")
                        final_amazon_link = extract_final_link(entry.link)
                        
                        if not final_amazon_link: continue
                            
                        my_link = convert_to_affiliate_link(final_amazon_link)
                        if not my_link: continue

                        # DB Save
                        prod_id = f"dd_{int(time.time())}_{random.randint(1000,9999)}"
                        
                        with app.app_context():
                            exists = db.session.query(Deal).filter(Deal.title == title).first()
                            
                            if not exists:
                                new_deal = Deal(
                                    id=prod_id, title=title, price=price,
                                    mrp=price * (100 / (100 - discount)) if discount > 0 else price,
                                    discount=discount, image=image, link=my_link, platform='amazon'
                                )
                                db.session.add(new_deal)
                                db.session.commit()
                                sync_deal_to_typesense(new_deal.to_dict())
                                logger.info(f"🔥 SAVED: {title[:30]} ({discount}% OFF)")
                                total_found += 1
                                
                        time.sleep(2) # Polite Delay

                    except Exception as e:
                        continue
            
            except Exception as e:
                logger.error(f"Feed Error: {e}")
        
        logger.info(f"💤 Cycle Done. Added {total_found} deals. Sleeping 5 mins...")
        time.sleep(300)

if __name__ == "__main__":
    start_rss_hunter()