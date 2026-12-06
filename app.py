"""TrackWise – Flask app: halaman web + katalog produk + login/logout + panel admin.

Jalankan:  python app.py   (lalu buka http://127.0.0.1:5000)
Buat admin: flask --app app create-admin
"""
import os
import re
import secrets
import sqlite3
import time
from datetime import datetime, timedelta
from functools import wraps

import click
from flask import (Flask, Response, abort, flash, g, redirect, render_template,
                   render_template_string, request, session, url_for)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Folder file statis ada di public/static (cara yang dipakai Vercel). URL tetap /static/...
app = Flask(__name__, instance_relative_config=True,
            static_folder="public/static", static_url_path="/static")
try:
    os.makedirs(app.instance_path, exist_ok=True)
except OSError:   # hosting seperti Vercel: sistem file hanya-baca, folder ini tidak dipakai di versi online
    pass

# DATABASE_URL diisi = pakai Postgres (versi online, misalnya Neon). Kosong = pakai SQLite (di laptop).
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
USE_PG = DATABASE_URL.startswith(("postgres://", "postgresql://"))
if USE_PG and DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql://" + DATABASE_URL[len("postgres://"):]

if os.environ.get("TRUST_PROXY") == "1":   # di balik proxy hosting (Render): ambil IP & HTTPS asli pengunjung
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)


def _secret_key():
    """Kunci rahasia untuk session. Dari env SECRET_KEY, atau dibuat otomatis sekali."""
    env = os.environ.get("SECRET_KEY")
    if env:
        return env
    if USE_PG:
        raise RuntimeError("Set environment variable SECRET_KEY (teks acak panjang) untuk versi online.")
    path = os.path.join(app.instance_path, "secret.key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()


app.config.update(
    SECRET_KEY=_secret_key(),
    DATABASE=os.path.join(app.instance_path, "trackwise.db"),
    UPLOAD_DIR=os.path.join(BASE_DIR, "public", "static", "uploads"),
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,          # maksimal upload 2 MB
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",  # set 1 kalau sudah pakai HTTPS
    WHATSAPP="6281225664725",                    # nomor WA (format 62...)
)
ALLOWED_IMG = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}
DETAIL_PAGES = {"application-development", "mobile-development",
                "gps-tracking-system", "delivery-tracking"}

# ----------------------------------------------------------------- database
# Satu lapisan tipis supaya kode yang sama jalan di SQLite (laptop) dan Postgres (online).
SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users(
      id {PK},
      name TEXT NOT NULL,
      email TEXT NOT NULL UNIQUE,
      password_hash TEXT NOT NULL,
      is_admin INTEGER NOT NULL DEFAULT 0,
      created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS products(
      id {PK},
      name TEXT NOT NULL,
      category TEXT NOT NULL CHECK(category IN ('device','sensor')),
      price INTEGER NOT NULL,
      price_bulk INTEGER,
      description TEXT NOT NULL DEFAULT '',
      badge TEXT NOT NULL DEFAULT '',
      image TEXT NOT NULL DEFAULT '',
      active INTEGER NOT NULL DEFAULT 1,
      created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS images(
      name TEXT PRIMARY KEY,
      mime TEXT NOT NULL,
      data {BLOB} NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS messages(
      id {PK},
      name TEXT NOT NULL,
      email TEXT NOT NULL,
      phone TEXT NOT NULL DEFAULT '',
      subject TEXT NOT NULL,
      message TEXT NOT NULL,
      emailed INTEGER NOT NULL DEFAULT 0,
      created_at TEXT NOT NULL)""",
]

# (nama, kategori, harga, harga >5 unit, deskripsi, label)
SEED = [
    ("Teltonika FMB 910", "device", 1400000, 1200000,
     "Suitable for operational tracking needs where a more economical device option is preferred.", "Promo"),
    ("Teltonika FMB 130", "device", 1700000, 1400000,
     "Recommended when more capability is needed while still maintaining a clear price structure.", "Promo"),
    ("Door Sensor", "sensor", 350000, None, "Magnetic sensor that detects when truck doors open.", ""),
    ("Fuel Tapping", "sensor", 250000, None, "Detects abnormal fuel level changes in the tank.", ""),
    ("Emergency", "sensor", 250000, None, "Panic button so a driver can call for help with one press.", ""),
    ("Temperature", "sensor", 300000, None, "Measures temperature in the vehicle and reports it.", ""),
    ("Starter Kill", "sensor", 250000, None, "Stop the starter remotely, then restore it when safe.", ""),
    ("Fan Sensor", "sensor", 350000, None, "Monitors fan activity on the vehicle.", ""),
    ("Sadap", "sensor", 350000, None, "Lets an authorized user listen in on the cabin through a voice call.", ""),
    ("Safety Driver Sensor", "sensor", 350000, None,
     "Flags harsh braking, acceleration and deceleration.",
     "Per device · Harsh braking, acceleration, and deceleration monitoring"),
]


class DB:
    """Pembungkus koneksi: execute() menerima SQL gaya SQLite (?, :nama) dan menerjemahkannya untuk Postgres."""

    def __init__(self):
        if USE_PG:
            import psycopg
            from psycopg.rows import dict_row
            self.con = psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=15)
            self.integrity_error = psycopg.errors.IntegrityError
        else:
            self.con = sqlite3.connect(app.config["DATABASE"])
            self.con.row_factory = sqlite3.Row
            self.integrity_error = sqlite3.IntegrityError

    def execute(self, sql, params=()):
        if USE_PG:
            sql = re.sub(r":([A-Za-z_]\w*)", r"%(\1)s", sql) if isinstance(params, dict) else sql.replace("?", "%s")
            return self.con.execute(sql, params)
        return self.con.execute(sql, params)

    def scalar(self, sql, params=()):
        row = self.execute(sql, params).fetchone()
        return list(row.values())[0] if USE_PG else row[0]

    def commit(self):
        self.con.commit()

    def rollback(self):
        self.con.rollback()

    def close(self):
        self.con.close()


def get_db():
    if "db" not in g:
        g.db = DB()
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = DB()
    pk = "SERIAL PRIMARY KEY" if USE_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
    blob = "BYTEA" if USE_PG else "BLOB"
    for stmt in SCHEMA:
        db.execute(stmt.replace("{PK}", pk).replace("{BLOB}", blob))
    if db.scalar("SELECT COUNT(*) FROM products") == 0:
        now = datetime.now().isoformat(timespec="seconds")
        for row in SEED:
            db.execute("INSERT INTO products(name,category,price,price_bulk,description,badge,created_at) VALUES(?,?,?,?,?,?,?)",
                       row + (now,))
    db.commit()
    db.close()


with app.app_context():
    init_db()

# ----------------------------------------------------------------- helpers
@app.template_filter("rp")
def rp(n):
    return "Rp " + f"{int(n):,}".replace(",", ".")


@app.context_processor
def inject():
    return {"wa": app.config["WHATSAPP"], "csrf": csrf_token}


def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_hex(16)
    return session["_csrf"]


@app.before_request
def load_user_and_check_csrf():
    g.user = None
    uid = session.get("uid")
    if uid:
        g.user = get_db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if g.user is None:
            session.clear()
    if request.method == "POST":
        sent = request.form.get("_csrf", "")
        if not secrets.compare_digest(sent, session.get("_csrf", "")):
            abort(400, "Sesi tidak valid. Muat ulang halaman lalu coba lagi.")


def login_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if g.user is None:
            flash("Silakan login dulu.", "error")
            return redirect(url_for("login", next=request.path))
        return view(*a, **kw)
    return wrapped


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped(*a, **kw):
        if not g.user["is_admin"]:
            abort(403)
        return view(*a, **kw)
    return wrapped


def safe_next(target):
    """Hanya izinkan redirect ke path di situs ini."""
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return url_for("home")


FAILS = {}   # percobaan login gagal per IP (sederhana, di memori)


def too_many_fails(ip):
    now = time.time()
    FAILS[ip] = [t for t in FAILS.get(ip, []) if now - t < 600]
    return len(FAILS[ip]) >= 8


def parse_price(text, required=True):
    text = re.sub(r"[^\d]", "", text or "")
    if not text:
        if required:
            raise ValueError("Harga wajib diisi.")
        return None
    return int(text)


def _looks_like_image(data, ext):
    if ext == "png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in ("jpg", "jpeg"):
        return data.startswith(b"\xff\xd8\xff")
    if ext == "webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return False


def save_image(file):
    """Simpan gambar produk ke database (aman dari hilangnya file di hosting gratis)."""
    if not file or not file.filename:
        return None
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ALLOWED_IMG:
        raise ValueError("Format gambar harus PNG, JPG, atau WEBP.")
    data = file.read()
    if not _looks_like_image(data, ext):
        raise ValueError("File itu bukan gambar yang valid.")
    name = secrets.token_hex(8) + "." + ext
    db = get_db()
    db.execute("INSERT INTO images(name,mime,data) VALUES(?,?,?)", (name, ALLOWED_IMG[ext], data))
    db.commit()
    return name


def delete_image(name):
    if name:
        db = get_db()
        db.execute("DELETE FROM images WHERE name=?", (name,))
        db.commit()


@app.route("/img/<name>")
def image(name):
    row = get_db().execute("SELECT mime,data FROM images WHERE name=?", (name,)).fetchone()
    if row is None:
        abort(404)
    resp = Response(bytes(row["data"]), mimetype=row["mime"])
    resp.headers["Cache-Control"] = "public, max-age=86400"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


# ----------------------------------------------------------------- halaman statis
@app.route("/")
def home():
    return render_template("index.html")


@app.route("/services")
def services():
    return render_template("services.html")


@app.route("/services/<slug>")
def service_detail(slug):
    if slug not in DETAIL_PAGES:
        abort(404)
    return render_template(f"{slug}.html")


@app.route("/fleet-platform")
def fleet_platform():
    return render_template("fleet-platform.html")


@app.route("/about")
def about():
    return render_template("about.html")


CONTACT_SUBJECTS = ("Request a demo", "Pricing inquiry", "Technical support", "Partnership", "Other")


def send_contact_mail(name, email, phone, subject, message):
    """Kirim notifikasi email lewat SMTP. Aktif kalau SMTP_USER dan SMTP_PASS diisi di environment."""
    user = os.environ.get("SMTP_USER", "").strip()
    pw = os.environ.get("SMTP_PASS", "").strip()
    to = os.environ.get("MAIL_TO", user).strip()
    if not (user and pw and to):
        return False
    try:
        import smtplib
        import ssl
        from email.message import EmailMessage
        msg = EmailMessage()
        msg["Subject"] = "[TrackWise] " + subject
        msg["From"] = user
        msg["To"] = to
        msg["Reply-To"] = email
        msg.set_content("Name: %s\nEmail: %s\nPhone: %s\nSubject: %s\n\n%s" % (name, email, phone or "-", subject, message))
        with smtplib.SMTP(os.environ.get("SMTP_HOST", "smtp.gmail.com"), int(os.environ.get("SMTP_PORT", "587")), timeout=8) as srv:
            srv.starttls(context=ssl.create_default_context())
            srv.login(user, pw)
            srv.send_message(msg)
        return True
    except Exception:
        return False


@app.route("/contact", methods=["GET", "POST"])
def contact():
    if request.method == "POST":
        f = request.form
        if f.get("website"):   # kolom jebakan untuk bot: manusia tidak mengisinya
            flash("Terima kasih! Pesan Anda sudah kami terima.", "ok")
            return redirect(url_for("contact"))
        name = f.get("name", "").strip()[:80]
        email = f.get("email", "").strip().lower()[:120]
        phone = f.get("phone", "").strip()[:30]
        subject = f.get("subject", "")
        message = f.get("message", "").strip()[:2000]
        if subject not in CONTACT_SUBJECTS:
            subject = "Other"
        if not name or not message or not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
            flash("Nama, email yang valid, dan pesan wajib diisi.", "error")
            return render_template("contact.html")
        db = get_db()
        since = (datetime.now() - timedelta(hours=1)).isoformat(timespec="seconds")
        if db.scalar("SELECT COUNT(*) FROM messages WHERE email=? AND created_at>?", (email, since)) >= 5:
            flash("Terlalu banyak pesan dari email ini. Coba lagi nanti.", "error")
            return render_template("contact.html")
        sent = send_contact_mail(name, email, phone, subject, message)
        db.execute("INSERT INTO messages(name,email,phone,subject,message,emailed,created_at) VALUES(?,?,?,?,?,?,?)",
                   (name, email, phone, subject, message, 1 if sent else 0, datetime.now().isoformat(timespec="seconds")))
        db.commit()
        flash("Terima kasih! Pesan Anda sudah kami terima. Tim kami akan menghubungi dalam 1x24 jam.", "ok")
        return redirect(url_for("contact"))
    return render_template("contact.html")


@app.route("/price")
def price():
    """Halaman harga: datanya diambil dari database (ubah lewat panel Admin)."""
    rows = get_db().execute("SELECT * FROM products WHERE active=1 ORDER BY id").fetchall()
    gps, sensors = [], []
    for p in rows:
        if p["category"] == "device":
            tiers = [["1 Unit", p["price"], p["badge"] or "Promo"]]
            if p["price_bulk"]:
                tiers.append(["> 5 Units", p["price_bulk"], p["badge"] or "Promo"])
            gps.append({"name": p["name"], "rows": tiers, "note": p["description"]})
        else:
            sensors.append([p["name"], p["price"], p["badge"]])
    return render_template("price.html", gps=gps, sensors=sensors)

# ----------------------------------------------------------------- katalog
@app.route("/shop")
def shop():
    q = request.args.get("q", "").strip()
    cat = request.args.get("cat", "")
    sort = request.args.get("sort", "new")
    order = {"new": "id DESC", "low": "price ASC", "high": "price DESC", "name": "LOWER(name) ASC"}.get(sort, "id DESC")
    sql, args = "SELECT * FROM products WHERE active=1", []
    if cat in ("device", "sensor"):
        sql += " AND category=?"
        args.append(cat)
    if q:
        like = "ILIKE" if USE_PG else "LIKE"
        sql += f" AND (name {like} ? OR description {like} ?)"
        args += [f"%{q}%", f"%{q}%"]
    products = get_db().execute(sql + " ORDER BY " + order, args).fetchall()
    return render_template("shop.html", products=products, q=q, cat=cat, sort=sort)


@app.route("/product/<int:pid>")
def product(pid):
    p = get_db().execute("SELECT * FROM products WHERE id=? AND active=1", (pid,)).fetchone()
    if p is None:
        abort(404)
    return render_template("product.html", p=p)

# ----------------------------------------------------------------- akun
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        if not name or not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
            flash("Nama dan email yang valid wajib diisi.", "error")
        elif len(pw) < 8:
            flash("Password minimal 8 karakter.", "error")
        elif pw != request.form.get("password2", ""):
            flash("Konfirmasi password tidak sama.", "error")
        else:
            try:
                db = get_db()
                try:
                    db.execute("INSERT INTO users(name,email,password_hash,created_at) VALUES(?,?,?,?)",
                               (name, email, generate_password_hash(pw), datetime.now().isoformat(timespec="seconds")))
                    db.commit()
                except db.integrity_error:
                    db.rollback()
                    flash("Email itu sudah terdaftar.", "error")
                else:
                    flash("Akun berhasil dibuat. Silakan login.", "ok")
                    return redirect(url_for("login"))
            except ValueError:
                pass
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        ip = request.remote_addr or "?"
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        if too_many_fails(ip):
            flash("Terlalu banyak percobaan. Coba lagi dalam 10 menit.", "error")
        else:
            u = get_db().execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
            if u and check_password_hash(u["password_hash"], pw):
                session.clear()
                session["uid"] = u["id"]
                flash(f"Selamat datang, {u['name']}!", "ok")
                return redirect(safe_next(request.args.get("next")))
            FAILS.setdefault(ip, []).append(time.time())
            flash("Email atau password salah.", "error")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("Anda sudah logout.", "ok")
    return redirect(url_for("home"))

# ----------------------------------------------------------------- admin
@app.route("/admin")
@admin_required
def admin_dashboard():
    db = get_db()
    stats = {
        "products": db.scalar("SELECT COUNT(*) FROM products"),
        "active": db.scalar("SELECT COUNT(*) FROM products WHERE active=1"),
        "users": db.scalar("SELECT COUNT(*) FROM users"),
        "devices": db.scalar("SELECT COUNT(*) FROM products WHERE category='device'"),
    }
    products = db.execute("SELECT * FROM products ORDER BY id DESC").fetchall()
    users = db.execute("SELECT id,name,email,is_admin,created_at FROM users ORDER BY id DESC LIMIT 10").fetchall()
    return render_template("admin/dashboard.html", stats=stats, products=products, users=users)


def _read_product_form():
    f = request.form
    name = f.get("name", "").strip()
    if not name:
        raise ValueError("Nama produk wajib diisi.")
    category = f.get("category")
    if category not in ("device", "sensor"):
        raise ValueError("Kategori tidak valid.")
    return {
        "name": name, "category": category,
        "price": parse_price(f.get("price")),
        "price_bulk": parse_price(f.get("price_bulk"), required=False),
        "description": f.get("description", "").strip(),
        "badge": f.get("badge", "").strip(),
        "active": 1 if f.get("active") else 0,
    }


MESSAGES_TPL = """{% extends "base.html" %}{% set active = 'admin' %}
{% block title %}Pesan masuk - TrackWise{% endblock %}
{% block content %}
<section class="shero"><div class="wrap"><small class="ey d">Panel admin</small><h1>Pesan masuk</h1><p>{{ rows|length }} pesan terbaru dari form Contact.</p></div></section>
<section class="sec"><div class="wrap">
{% for r in rows %}<div class="stat" style="text-align:left;margin-bottom:14px"><b style="font-size:18px">{{ r['subject'] }}</b><span>{{ r['name'] }} &middot; <a href="mailto:{{ r['email'] }}">{{ r['email'] }}</a>{% if r['phone'] %} &middot; {{ r['phone'] }}{% endif %} &middot; {{ r['created_at'] }}</span><p style="margin-top:10px;white-space:pre-wrap">{{ r['message'] }}</p></div>
{% else %}<p>Belum ada pesan.</p>{% endfor %}
<p><a class="btn" href="{{ url_for('admin_dashboard') }}">&larr; Kembali ke dashboard</a></p></div></section>
{% endblock %}"""


@app.route("/admin/messages")
@admin_required
def admin_messages():
    rows = get_db().execute("SELECT * FROM messages ORDER BY id DESC LIMIT 100").fetchall()
    return render_template_string(MESSAGES_TPL, rows=rows)


@app.route("/admin/products/new", methods=["GET", "POST"])
@admin_required
def admin_product_new():
    if request.method == "POST":
        try:
            d = _read_product_form()
            d["image"] = save_image(request.files.get("image")) or ""
            db = get_db()
            db.execute("""INSERT INTO products(name,category,price,price_bulk,description,badge,image,active,created_at)
                          VALUES(:name,:category,:price,:price_bulk,:description,:badge,:image,:active,:now)""",
                       {**d, "now": datetime.now().isoformat(timespec="seconds")})
            db.commit()
            flash("Produk ditambahkan.", "ok")
            return redirect(url_for("admin_dashboard"))
        except ValueError as e:
            flash(str(e), "error")
    return render_template("admin/product_form.html", p=None)


@app.route("/admin/products/<int:pid>/edit", methods=["GET", "POST"])
@admin_required
def admin_product_edit(pid):
    db = get_db()
    p = db.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
    if p is None:
        abort(404)
    if request.method == "POST":
        try:
            d = _read_product_form()
            new_img = save_image(request.files.get("image"))
            d["image"] = new_img or p["image"]
            if new_img:
                delete_image(p["image"])
            db.execute("""UPDATE products SET name=:name,category=:category,price=:price,price_bulk=:price_bulk,
                          description=:description,badge=:badge,image=:image,active=:active WHERE id=:id""",
                       {**d, "id": pid})
            db.commit()
            flash("Produk diperbarui.", "ok")
            return redirect(url_for("admin_dashboard"))
        except ValueError as e:
            flash(str(e), "error")
    return render_template("admin/product_form.html", p=p)


@app.route("/admin/products/<int:pid>/toggle", methods=["POST"])
@admin_required
def admin_product_toggle(pid):
    db = get_db()
    db.execute("UPDATE products SET active = 1 - active WHERE id=?", (pid,))
    db.commit()
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/products/<int:pid>/delete", methods=["POST"])
@admin_required
def admin_product_delete(pid):
    db = get_db()
    row = db.execute("SELECT image FROM products WHERE id=?", (pid,)).fetchone()
    db.execute("DELETE FROM products WHERE id=?", (pid,))
    db.commit()
    if row:
        delete_image(row["image"])
    flash("Produk dihapus.", "ok")
    return redirect(url_for("admin_dashboard"))

# ----------------------------------------------------------------- error pages
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(400)
def error_page(e):
    return render_template("error.html", e=e), e.code

# ----------------------------------------------------------------- CLI
@app.cli.command("create-admin")
@click.option("--name", prompt="Nama")
@click.option("--email", prompt="Email")
@click.password_option("--password", prompt="Password (min 8 karakter)")
def create_admin(name, email, password):
    """Buat (atau jadikan admin) sebuah akun. Memakai database yang aktif (SQLite atau DATABASE_URL)."""
    email = email.strip().lower()
    if len(password) < 8:
        raise click.ClickException("Password minimal 8 karakter.")
    init_db()
    db = DB()
    row = db.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
    pw = generate_password_hash(password)
    if row:
        db.execute("UPDATE users SET is_admin=1, password_hash=? WHERE id=?", (pw, row["id"] if USE_PG else row[0]))
    else:
        db.execute("INSERT INTO users(name,email,password_hash,is_admin,created_at) VALUES(?,?,?,1,?)",
                   (name, email, pw, datetime.now().isoformat(timespec="seconds")))
    db.commit()
    db.close()
    click.echo(f"Admin siap: {email} ({'Postgres online' if USE_PG else 'SQLite lokal'})")


if __name__ == "__main__":
    # debug=True hanya untuk di komputer sendiri. Jangan dipakai saat online.
    app.run(debug=os.environ.get("FLASK_DEBUG", "1") == "1")
