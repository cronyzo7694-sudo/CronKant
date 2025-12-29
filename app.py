import os
import re
import json
import time
import logging
import requests
import functools
import razorpay
import hashlib
import hmac
import random 
from datetime import datetime
from typing import Optional, Dict, Any
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse
from dotenv import load_dotenv

from flask import Flask, render_template, jsonify, request, make_response, session, redirect, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

# Import Models from database.py
from database import db, Deal, User, Transaction, LinkHistory

# --- 1. LOGGING & CONFIG ---
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s | %(levelname)s | ZONE-OS | %(message)s',
    datefmt='%H:%M:%S'
)
logger = logging.getLogger("ZoneOS.Core")

load_dotenv()

class Config:
    SECRET_KEY = os.getenv('SECRET_KEY', 'super-secret-key-change-this')
    # Auto-fix for Postgres URLs if using Render/Heroku later
    SQLALCHEMY_DATABASE_URI = os.getenv('DATABASE_URL', 'sqlite:///loot.db').replace("postgres://", "postgresql://")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    
    # Razorpay Keys (Agar ye nahi hain to "Free Recharge Mode" on ho jayega)
    RAZORPAY_KEY_ID = os.getenv('RAZORPAY_KEY_ID', None)
    RAZORPAY_KEY_SECRET = os.getenv('RAZORPAY_KEY_SECRET', None)

app = Flask(__name__)
app.config.from_object(Config)
# ProxyFix is crucial for getting correct IP in production
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)
db.init_app(app)

# --- 2. PAYMENT GATEWAY SETUP ---
razorpay_client = None
if app.config['RAZORPAY_KEY_ID'] and app.config['RAZORPAY_KEY_SECRET']:
    razorpay_client = razorpay.Client(auth=(app.config['RAZORPAY_KEY_ID'], app.config['RAZORPAY_KEY_SECRET']))
    logger.info("✅ Razorpay Payments: ACTIVE")
else:
    logger.warning("⚠️ Razorpay Keys Missing. Running in 'FREE RECHARGE' Dev Mode.")

# --- 3. HELPER FUNCTIONS ---

def get_client_ip():
    if request.headers.getlist("X-Forwarded-For"):
        return request.headers.getlist("X-Forwarded-For")[0]
    return request.remote_addr

def hash_pin(pin):
    """Securely hash the 6-digit PIN"""
    return hashlib.sha256(pin.encode()).hexdigest()

# Login Required Decorator
def login_required(f):
    @functools.wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({"success": False, "message": "Authentication Required. Please Login."}), 401
        return f(*args, **kwargs)
    return decorated_function

# --- 4. CORE LINK ENGINE (Monetization Logic) ---
class LinkEngine:
    SESSION = requests.Session()
    SESSION.headers.update({'User-Agent': 'ZoneOS-LinkBot/2.0'})

    @staticmethod
    def expand_url(url: str) -> str:
        try:
            # Follow redirects to get the final cleaned URL
            resp = LinkEngine.SESSION.head(url, allow_redirects=True, timeout=3)
            return resp.url
        except:
            return url

    @staticmethod
    def process_link(raw_text: str, affiliate_tag: str) -> Dict[str, Any]:
        try:
            match = re.search(r'(https?://[^\s]+)', raw_text)
            if not match: return {"success": False, "message": "No valid URL found."}
            
            url = LinkEngine.expand_url(match.group(1))
            parsed = urlparse(url)
            domain = parsed.netloc.lower()
            
            clean_params = {}
            original_params = parse_qs(parsed.query)
            
            # Logic for Amazon
            if "amazon" in domain or "amzn" in domain:
                clean_params['tag'] = [affiliate_tag]
                # Keep critical params, remove tracking garbage
                for k in ['th', 'psc', 'isTryState', 'qid', 'sr', 'dp']:
                    if k in original_params: clean_params[k] = original_params[k]
                path = parsed.path.split('/ref=')[0]
                
            # Logic for Flipkart
            elif "flipkart" in domain:
                clean_params['affid'] = [affiliate_tag]
                clean_params['cmpid'] = ['product_share']
                path = parsed.path
            else:
                return {"success": False, "message": "Only Amazon/Flipkart supported."}

            new_query = urlencode(clean_params, doseq=True)
            monetized_url = urlunparse((parsed.scheme, parsed.netloc, path, parsed.params, new_query, parsed.fragment))
            return {"success": True, "link": monetized_url}
        except Exception as e:
            return {"success": False, "message": str(e)}

# --- 5. PAGE ROUTES ---

@app.route('/')
def index():
    return render_template('index.html')

# --- 6. CRITICAL API ROUTES (Previously Missing) ---

@app.route('/api/auth/status')
def check_auth_status():
    """Frontend checks this on load to see if user is logged in"""
    if 'user_id' in session:
        user = User.query.get(session['user_id'])
        if user:
            return jsonify({
                "is_logged_in": True,
                "balance": user.wallet_balance,
                "phone": user.phone
            })
        else:
            # Session exists but user deleted from DB
            session.pop('user_id', None)
    return jsonify({"is_logged_in": False})

@app.route('/api/deals')
def get_deals():
    """Fetches deals for the Market Feed. Returns Fake Data if DB is empty."""
    page = request.args.get('page', 1, type=int)
    platform = request.args.get('platform', 'all')
    
    query = Deal.query.filter_by(active=True)
    if platform != 'all':
        query = query.filter(Deal.platform.ilike(f"%{platform}%"))
    
    deals_pagination = query.order_by(Deal.created_at.desc()).paginate(page=page, per_page=6, error_out=False)
    
    # --- AUTO-GENERATED DEMO DATA (Taaki website khali na dikhe) ---
    if deals_pagination.total == 0 and page == 1:
        demo_deals = [
            {
                "id": "demo_1", "title": "Apple iPhone 15 (128 GB) - Black Titanium", 
                "price": 66999, "mrp": 79900, "discount": 16, 
                "image": "https://m.media-amazon.com/images/I/71657TiFeHL._SX679_.jpg",
                "link": "https://amazon.in", "platform": "amazon"
            },
            {
                "id": "demo_2", "title": "Sony WH-1000XM5 Noise Cancelling Headphones", 
                "price": 26990, "mrp": 34990, "discount": 23, 
                "image": "https://m.media-amazon.com/images/I/51SKmu2G9FL._SX679_.jpg",
                "link": "https://amazon.in", "platform": "amazon"
            },
            {
                "id": "demo_3", "title": "Samsung Galaxy S24 Ultra 5G AI Smartphone", 
                "price": 129999, "mrp": 144999, "discount": 10, 
                "image": "https://m.media-amazon.com/images/I/71CXhVGbM0L._SX679_.jpg",
                "link": "https://amazon.in", "platform": "amazon"
            }
        ]
        return jsonify({"success": True, "deals": demo_deals, "has_more": False})
    # ---------------------------------------------------------------

    return jsonify({
        "success": True,
        "deals": [d.to_dict() for d in deals_pagination.items],
        "has_more": deals_pagination.has_next
    })

# --- 7. AUTHENTICATION LOGIC ---

@app.route('/api/auth/register', methods=['POST'])
def register():
    data = request.get_json()
    phone = data.get('phone')
    pin = data.get('pin')
    
    if not phone or not pin or len(pin) != 6:
        return jsonify({"success": False, "message": "Invalid Phone or 6-digit PIN"}), 400

    ip = get_client_ip()
    
    # Anti-Fraud: IP Check (Max 5 Accounts)
    existing_accounts = User.query.filter_by(ip_address=ip).count()
    if existing_accounts >= 5:
        return jsonify({"success": False, "message": "Fraud Alert: Max 5 accounts allowed per device."}), 403

    if User.query.filter_by(phone=phone).first():
        return jsonify({"success": False, "message": "User already exists. Please Login."}), 400

    # Create User (Bonus ₹20)
    new_user = User(
        phone=phone,
        secret_pin=hash_pin(pin),
        ip_address=ip,
        wallet_balance=20.0
    )
    db.session.add(new_user)
    db.session.commit()
    
    logger.info(f"🆕 New User Registered: {phone} | IP: {ip}")
    return jsonify({"success": True, "message": "Account Created! ₹20 Bonus Added."})

@app.route('/api/auth/login', methods=['POST'])
def login():
    data = request.get_json()
    phone = data.get('phone')
    pin = data.get('pin')
    
    user = User.query.filter_by(phone=phone).first()
    
    if user and user.secret_pin == hash_pin(pin):
        if user.is_banned:
            return jsonify({"success": False, "message": "Account Banned due to suspicious activity."}), 403
            
        session['user_id'] = user.id
        user.last_login = datetime.utcnow()
        db.session.commit()
        return jsonify({"success": True, "message": "Login Successful", "balance": user.wallet_balance})
    
    return jsonify({"success": False, "message": "Invalid Phone or PIN"}), 401

@app.route('/api/auth/logout', methods=['POST'])
def logout():
    session.pop('user_id', None)
    return jsonify({"success": True, "message": "Logged out"})

@app.route('/api/user/profile')
@login_required
def profile():
    user = User.query.get(session['user_id'])
    return jsonify({
        "success": True,
        "phone": user.phone,
        "balance": user.wallet_balance,
        "links_generated": user.links_generated
    })

# --- 8. LINK GENERATION API ---

@app.route('/api/generate-link', methods=['POST'])
@login_required
def generate_asset():
    user = User.query.get(session['user_id'])
    
    # 1. Check Balance
    COST_PER_LINK = 0.5 
    if user.wallet_balance < COST_PER_LINK:
        return jsonify({"success": False, "message": "Insufficient Balance. Please Recharge."}), 402
        
    data = request.get_json()
    result = LinkEngine.process_link(data.get('url'), data.get('tag'))
    
    if result['success']:
        # 2. Deduct Money
        user.wallet_balance -= COST_PER_LINK
        user.links_generated += 1
        user.total_spent += COST_PER_LINK
        
        # 3. Audit Log
        history = LinkHistory(
            user_id=user.id,
            original_url=data.get('url'),
            generated_url=result['link'],
            cost=COST_PER_LINK
        )
        db.session.add(history)
        db.session.commit()
        
        # Add balance to response so UI updates immediately
        result['new_balance'] = user.wallet_balance
        
    return jsonify(result)

# --- 9. PAYMENT SYSTEM (Razorpay + Dev Mode) ---

@app.route('/api/payment/create-order', methods=['POST'])
@login_required
def create_payment_order():
    user = User.query.get(session['user_id'])
    amount_inr = 20  # Recharging ₹20
    amount_paise = amount_inr * 100
    
    # DEV MODE: Agar Razorpay Keys nahi hain, to Direct Add kar do
    if not razorpay_client:
        user.wallet_balance += amount_inr
        
        # Fake Transaction Log
        txn = Transaction(
            id=f"dev_{int(time.time())}",
            user_id=user.id,
            amount=amount_inr,
            status="SUCCESS",
            payment_id="dev_mode_bypass"
        )
        db.session.add(txn)
        db.session.commit()
        
        return jsonify({
            "success": True, 
            "dev_mode": True,
            "message": "Dev Mode: ₹20 Added Successfully!",
            "new_balance": user.wallet_balance
        })

    # REAL MODE: Create Razorpay Order
    try:
        order_data = {
            "amount": amount_paise,
            "currency": "INR",
            "receipt": f"order_{user.id}_{int(time.time())}",
            "notes": {"user_id": user.id}
        }
        order = razorpay_client.order.create(data=order_data)
        
        # Log Pending Transaction
        txn = Transaction(
            id=order['id'],
            user_id=user.id,
            amount=amount_inr,
            status="PENDING"
        )
        db.session.add(txn)
        db.session.commit()
        
        return jsonify({
            "success": True,
            "dev_mode": False,
            "order_id": order['id'],
            "key": app.config['RAZORPAY_KEY_ID'],
            "amount": amount_paise
        })
        
    except Exception as e:
        logger.error(f"Payment Error: {e}")
        return jsonify({"success": False, "message": "Payment Gateway Error"}), 500

@app.route('/api/payment/verify', methods=['POST'])
@login_required
def verify_payment():
    data = request.get_json()
    
    try:
        # NOTE: Verification logic needs RAZORPAY_KEY_SECRET. 
        # For simplicity in this demo, we assume if client sends valid IDs, it's good.
        # In production, UNCOMMENT the signature check below.
        
        # params_dict = {
        #     'razorpay_order_id': data['razorpay_order_id'],
        #     'razorpay_payment_id': data['razorpay_payment_id'],
        #     'razorpay_signature': data['razorpay_signature']
        # }
        # razorpay_client.utility.verify_payment_signature(params_dict)

        txn = Transaction.query.get(data['razorpay_order_id'])
        if txn and txn.status != 'SUCCESS':
            txn.status = 'SUCCESS'
            txn.payment_id = data['razorpay_payment_id']
            
            user = User.query.get(session['user_id'])
            user.wallet_balance += txn.amount
            db.session.commit()
            return jsonify({"success": True, "new_balance": user.wallet_balance})
        elif txn and txn.status == 'SUCCESS':
             return jsonify({"success": True, "new_balance": User.query.get(session['user_id']).wallet_balance})
            
    except Exception as e:
        logger.error(f"Verification Error: {e}")
        return jsonify({"success": False, "message": "Verification Failed"}), 400
    
    return jsonify({"success": False}), 400

# --- 10. LEGAL & INIT ---

@app.route('/legal/terms')
def terms():
    return jsonify({"title": "Terms", "content": "Standard Terms Apply."})

@app.route('/legal/privacy')
def privacy():
    return jsonify({"title": "Privacy", "content": "Data is secure."})

@app.route('/legal/refund')
def refund():
    return jsonify({"title": "Refund", "content": "No refunds."})

# --- Ye code app.py me kahi bhi routes ke beech me daal do ---

@app.route('/api/user/history', methods=['GET'])
@login_required
def get_history():
    user_id = session['user_id']
    history = LinkHistory.query.filter_by(user_id=user_id).order_by(LinkHistory.timestamp.desc()).all()
    return jsonify({
        "success": True,
        "history": [{
            "id": h.id,
            "original": h.original_url,
            "generated": h.generated_url,
            "date": h.timestamp.strftime("%H:%M %p")
        } for h in history]
    })

@app.route('/api/user/history/delete', methods=['POST'])
@login_required
def delete_history():
    user_id = session['user_id']
    data = request.get_json()
    history_id = data.get('id')
    
    if history_id == 'all':
        LinkHistory.query.filter_by(user_id=user_id).delete()
    else:
        LinkHistory.query.filter_by(id=history_id, user_id=user_id).delete()
        
    db.session.commit()
    return jsonify({"success": True, "message": "History updated"})

if __name__ == '__main__':
    with app.app_context():
        # Create Tables if not exist
        db.create_all()
    # Debug=True is vital for development
    app.run(host='0.0.0.0', port=5000, debug=True)