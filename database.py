from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
import uuid

db = SQLAlchemy()

# --- 1. USER MODEL (Main Customer Data) ---
class User(db.Model):
    __tablename__ = 'users'
    
    # Unique User ID (UUID best rehta hai security ke liye)
    id = db.Column(db.String(50), primary_key=True, default=lambda: str(uuid.uuid4()))
    
    # Login Details
    phone = db.Column(db.String(15), unique=True, nullable=False, index=True)
    secret_pin = db.Column(db.String(200), nullable=False) # Hashed PIN store karenge
    
    # Wallet & Credits
    wallet_balance = db.Column(db.Float, default=20.0) # Signup Bonus: ₹20
    total_spent = db.Column(db.Float, default=0.0)
    
    # Security & Anti-Fraud
    ip_address = db.Column(db.String(50), nullable=False, index=True) # Fraud pakdne ke liye
    device_id = db.Column(db.String(100), nullable=True) # Device fingerprint
    is_banned = db.Column(db.Boolean, default=False) # Agar fraud kiya to TRUE kar denge
    
    # Activity Tracking
    links_generated = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_login = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            'id': self.id,
            'phone': self.phone,
            'balance': self.wallet_balance,
            'is_banned': self.is_banned,
            'joined': self.created_at.strftime("%Y-%m-%d")
        }

# --- 2. TRANSACTION MODEL (Payment History) ---
class Transaction(db.Model):
    __tablename__ = 'transactions'
    
    id = db.Column(db.String(50), primary_key=True) # Razorpay Order ID
    user_id = db.Column(db.String(50), db.ForeignKey('users.id'), nullable=False)
    
    amount = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(20), default='PENDING') # PENDING, SUCCESS, FAILED
    payment_id = db.Column(db.String(100), nullable=True) # Razorpay Payment ID
    
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', backref=db.backref('transactions', lazy=True))

# --- 3. LINK HISTORY (Audit Log) ---
# Kaunsa link kab generate kiya, ye track karne ke liye
class LinkHistory(db.Model):
    __tablename__ = 'link_history'
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.String(50), db.ForeignKey('users.id'), nullable=False)
    
    original_url = db.Column(db.Text, nullable=False)
    generated_url = db.Column(db.Text, nullable=False)
    cost = db.Column(db.Float, default=1.0) # Har link ka cost
    
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)

# --- 4. DEAL MODEL (Existing Hunter Logic) ---
class Deal(db.Model):
    __tablename__ = 'deals'
    
    id = db.Column(db.String(100), primary_key=True) 
    title = db.Column(db.String(500), nullable=False)
    price = db.Column(db.Float, nullable=False)
    mrp = db.Column(db.Float, nullable=False)
    discount = db.Column(db.Integer, index=True) 
    
    image = db.Column(db.Text, nullable=False)
    link = db.Column(db.Text, nullable=False)
    platform = db.Column(db.String(20), index=True)
    
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def to_dict(self):
        return {
            'id': self.id,
            'title': self.title,
            'price': self.price,
            'mrp': self.mrp,
            'discount': self.discount,
            'image': self.image,
            'link': self.link,
            'platform': self.platform
        }