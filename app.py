import os
from datetime import datetime
from flask import Flask, render_template, redirect, url_for, request, flash, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import (
    LoginManager, UserMixin, login_user, logout_user,
    login_required, current_user
)
from werkzeug.security import generate_password_hash, check_password_hash

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------
app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-secret-change-me")

db_url = os.environ.get("DATABASE_URL", "sqlite:///ledgerline.db")
# Render/Heroku-style URLs sometimes start with postgres:// — SQLAlchemy needs postgresql://
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)
app.config["SQLALCHEMY_DATABASE_URI"] = db_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)

login_manager = LoginManager(app)
login_manager.login_view = "login"

ADMIN_EMAILS = set(
    e.strip().lower()
    for e in os.environ.get("ADMIN_EMAILS", "admin@stakedx.in").split(",")
    if e.strip()
)

# The one published rate — same for every seller, every order.
# Change this from the admin panel; never varies by "fund type" or order source.
DEFAULT_RATE = 89.0

NETWORKS = {
    "trc20": {"label": "TRC20", "fee": 1.0},
    "bep20": {"label": "BEP20", "fee": 0.01},
}


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
class Setting(db.Model):
    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.String(256), nullable=False)

    @staticmethod
    def get(key, default=None):
        row = Setting.query.get(key)
        return row.value if row else default

    @staticmethod
    def set(key, value):
        row = Setting.query.get(key)
        if row:
            row.value = str(value)
        else:
            row = Setting(key=key, value=str(value))
            db.session.add(row)
        db.session.commit()


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(180), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    orders = db.relationship("Order", backref="user", lazy=True)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self):
        return self.email.lower() in ADMIN_EMAILS


class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_ref = db.Column(db.String(20), unique=True, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)

    amount_usdt = db.Column(db.Float, nullable=False)
    network = db.Column(db.String(10), nullable=False)
    fee_usdt = db.Column(db.Float, nullable=False)
    net_usdt = db.Column(db.Float, nullable=False)
    rate = db.Column(db.Float, nullable=False)
    payout_inr = db.Column(db.Integer, nullable=False)

    upi_id = db.Column(db.String(120))
    tx_reference = db.Column(db.String(160))
    proof_filename = db.Column(db.String(255))

    status = db.Column(db.String(20), default="Pending")  # Pending / Completed / Rejected
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def current_rate():
    return float(Setting.get("live_rate", DEFAULT_RATE))


def next_order_ref():
    n = int(Setting.get("order_seq", "88000")) + 1
    Setting.set("order_seq", n)
    return f"LGL-{n}"


# ---------------------------------------------------------------------------
# Public / marketing routes
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    return render_template("index.html", rate=current_rate())


@app.route("/faq")
def faq():
    return render_template("faq.html")


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
@app.route("/signup", methods=["GET", "POST"])
def signup():
    if current_user.is_authenticated:
        return redirect(url_for("sell"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not name or not email or len(password) < 6:
            flash("Please fill every field — password needs at least 6 characters.", "error")
            return render_template("signup.html")

        if User.query.filter_by(email=email).first():
            flash("An account with that email already exists.", "error")
            return render_template("signup.html")

        user = User(name=name, email=email)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        login_user(user)
        return redirect(url_for("sell"))

    return render_template("signup.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("sell"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = User.query.filter_by(email=email).first()
        if user and user.check_password(password):
            login_user(user)
            next_url = request.args.get("next")
            return redirect(next_url or url_for("sell"))
        flash("Incorrect email or password.", "error")
    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("index"))


# ---------------------------------------------------------------------------
# Sell flow
# ---------------------------------------------------------------------------
@app.route("/sell", methods=["GET", "POST"])
@login_required
def sell():
    rate = current_rate()

    if request.method == "POST":
        try:
            amount = float(request.form.get("amount", 0))
        except ValueError:
            amount = 0
        network_id = request.form.get("network", "trc20")
        upi_id = request.form.get("upi_id", "").strip()
        tx_reference = request.form.get("tx_reference", "").strip()
        proof_filename = request.form.get("proof_filename", "").strip()

        net = NETWORKS.get(network_id, NETWORKS["trc20"])
        fee = net["fee"]
        net_usdt = max(amount - fee, 0)
        payout = int(net_usdt * rate)

        if amount <= fee or not upi_id or len(tx_reference) < 6:
            flash("Please complete every step before submitting.", "error")
            return render_template("sell.html", rate=rate, networks=NETWORKS)

        order = Order(
            order_ref=next_order_ref(),
            user_id=current_user.id,
            amount_usdt=amount,
            network=net["label"],
            fee_usdt=fee,
            net_usdt=net_usdt,
            rate=rate,
            payout_inr=payout,
            upi_id=upi_id,
            tx_reference=tx_reference,
            proof_filename=proof_filename,
            status="Pending",
        )
        db.session.add(order)
        db.session.commit()
        return redirect(url_for("order_detail", order_ref=order.order_ref))

    return render_template("sell.html", rate=rate, networks=NETWORKS)


@app.route("/orders/<order_ref>")
@login_required
def order_detail(order_ref):
    order = Order.query.filter_by(order_ref=order_ref, user_id=current_user.id).first_or_404()
    return render_template("order_detail.html", order=order)


@app.route("/transactions")
@login_required
def transactions():
    status_filter = request.args.get("status", "All")
    q = Order.query.filter_by(user_id=current_user.id)
    if status_filter != "All":
        q = q.filter_by(status=status_filter)
    orders = q.order_by(Order.created_at.desc()).all()
    all_orders = Order.query.filter_by(user_id=current_user.id).all()
    stats = {
        "total": len(all_orders),
        "completed": len([o for o in all_orders if o.status == "Completed"]),
        "pending": len([o for o in all_orders if o.status == "Pending"]),
    }
    return render_template("transactions.html", orders=orders, stats=stats, status_filter=status_filter)


@app.route("/profile")
@login_required
def profile():
    return render_template("profile.html")


# ---------------------------------------------------------------------------
# Admin panel
# ---------------------------------------------------------------------------
def admin_required(fn):
    from functools import wraps

    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for("login", next=request.path))
        if not current_user.is_admin:
            flash("Admin access required.", "error")
            return redirect(url_for("index"))
        return fn(*args, **kwargs)

    return wrapper


@app.route("/admin")
@login_required
@admin_required
def admin_dashboard():
    status_filter = request.args.get("status", "All")
    q = Order.query
    if status_filter != "All":
        q = q.filter_by(status=status_filter)
    orders = q.order_by(Order.created_at.desc()).all()

    all_orders = Order.query.all()
    stats = {
        "total": len(all_orders),
        "pending": len([o for o in all_orders if o.status == "Pending"]),
        "completed": len([o for o in all_orders if o.status == "Completed"]),
        "rejected": len([o for o in all_orders if o.status == "Rejected"]),
        "volume_inr": sum(o.payout_inr for o in all_orders if o.status == "Completed"),
        "users": User.query.count(),
    }
    return render_template(
        "admin_dashboard.html",
        orders=orders,
        stats=stats,
        status_filter=status_filter,
        rate=current_rate(),
    )


@app.route("/admin/orders/<int:order_id>/status", methods=["POST"])
@login_required
@admin_required
def admin_update_order(order_id):
    order = Order.query.get_or_404(order_id)
    new_status = request.form.get("status")
    if new_status in ("Pending", "Completed", "Rejected"):
        order.status = new_status
        db.session.commit()
        flash(f"Order {order.order_ref} marked {new_status}.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/rate", methods=["POST"])
@login_required
@admin_required
def admin_update_rate():
    try:
        new_rate = float(request.form.get("rate"))
        if new_rate > 0:
            Setting.set("live_rate", new_rate)
            flash(f"Live rate updated to ₹{new_rate:.2f} — applies to every order from now on.", "success")
    except (TypeError, ValueError):
        flash("Enter a valid rate.", "error")
    return redirect(url_for("admin_dashboard"))


# ---------------------------------------------------------------------------
# JSON API (for the SPA-style JS sell widget, optional)
# ---------------------------------------------------------------------------
@app.route("/api/rate")
def api_rate():
    return jsonify({"rate": current_rate(), "networks": NETWORKS})


# ---------------------------------------------------------------------------
# CLI: init DB
# ---------------------------------------------------------------------------
@app.cli.command("init-db")
def init_db():
    """Create all tables. Run once: `flask --app app init-db`"""
    db.create_all()
    if not Setting.query.get("live_rate"):
        Setting.set("live_rate", DEFAULT_RATE)
    if not Setting.query.get("order_seq"):
        Setting.set("order_seq", 88000)
    print("Database initialized.")


with app.app_context():
    db.create_all()
    if not Setting.query.get("live_rate"):
        Setting.set("live_rate", DEFAULT_RATE)
    if not Setting.query.get("order_seq"):
        Setting.set("order_seq", 88000)


if __name__ == "__main__":
    app.run(debug=True, port=int(os.environ.get("PORT", 5000)))
