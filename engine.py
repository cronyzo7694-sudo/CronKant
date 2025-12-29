import typesense
import redis
import os
import logging
from dotenv import load_dotenv

# --- 1. LOGGING SETUP ---
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("LootEngine")

load_dotenv()

# --- 2. FAIL-SAFE CLIENT SETUP ---
# Typesense aur Redis optional hain. Agar connect na ho to script rukegi nahi.

ts_client = None
redis_client = None

# Try Connecting Typesense
try:
    ts_client = typesense.Client({
        'nodes': [{
            'host': os.getenv('TYPESENSE_HOST', 'localhost'),
            'port': os.getenv('TYPESENSE_PORT', '8108'),
            'protocol': os.getenv('TYPESENSE_PROTOCOL', 'http')
        }],
        'api_key': os.getenv('TYPESENSE_API_KEY', 'xyz'),
        'connection_timeout_seconds': 1  # Jaldi fail ho jaye agar server nahi hai
    })
    # Test Connection
    ts_client.collections.retrieve()
    logger.info("✅ Typesense Search Engine Connected.")
except Exception as e:
    logger.warning(f"⚠️ Typesense Offline (Search won't work, but scraping will continue). Error: {e}")
    ts_client = None

# Try Connecting Redis
try:
    pool = redis.ConnectionPool.from_url(
        os.getenv('REDIS_URL', 'redis://localhost:6379'),
        max_connections=10,
        socket_timeout=1
    )
    redis_client = redis.Redis(connection_pool=pool)
    redis_client.ping()
    logger.info("✅ Redis Cache Connected.")
except Exception as e:
    logger.warning("⚠️ Redis Offline (Caching disabled).")
    redis_client = None

# --- 3. HELPER FUNCTIONS ---

def ensure_schema():
    """Schema tabhi banayega agar client connected hai"""
    if not ts_client: return

    schema = {
        'name': 'loot_deals',
        'fields': [
            {'name': 'title', 'type': 'string'},
            {'name': 'discount', 'type': 'int32', 'sort': True},
            {'name': 'price', 'type': 'float'},
            {'name': 'platform', 'type': 'string', 'facet': True},
            {'name': 'active', 'type': 'bool'}
        ],
        'default_sorting_field': 'discount'
    }

    try:
        ts_client.collections['loot_deals'].retrieve()
    except:
        try:
            ts_client.collections.create(schema)
        except Exception as e:
            logger.error(f"❌ Schema Error: {e}")

def sync_deal_to_typesense(deal_data):
    """
    CRASH PROOF SYNC:
    Agar Typesense down hai, to ye function bas return kar dega.
    Script crash nahi hogi.
    """
    if not ts_client:
        # logger.info("⏩ Skipping Typesense Sync (Offline)")
        return
    
    try:
        document = {
            'id': str(deal_data['id']), 
            'title': str(deal_data['title']),
            'price': float(deal_data['price']),
            'discount': int(deal_data['discount']),
            'platform': str(deal_data['platform']),
            'image': str(deal_data['image']),
            'link': str(deal_data['link']),
            'active': True
        }
        
        ensure_schema()
        ts_client.collections['loot_deals'].documents.upsert(document)
        # logger.info(f"🚀 Synced to Search: {document['title'][:20]}...")
        
    except Exception as e:
        logger.error(f"❌ Sync Failed (Ignored): {e}")