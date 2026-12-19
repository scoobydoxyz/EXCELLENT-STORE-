"""Excellent Store Web — Flask + SQLite, tersambung database bot.

Keputusan pembayaran (aman, tidak mengganggu jalur hidup):
- Web membuat order+invoice di DB bot dengan nominal unik (unique_amount).
- Deteksi pembayaran tetap lewat jalur yang sudah hidup: GoPay gateway /
  notifier -> bot (funnel -> 8080). Web TIDAK mengambil alih /notify bot.
- Web memantau status invoice/order di DB bot (polling halaman bayar &
  saat profil dibuka). Bila invoice PAID / order PAID-COMPLETED, web
  mengirim stok ke Profil > Produk Saya secara idempoten.
- Endpoint /notify web ada tapi NONAKTIF default (NOTIFY_ENABLED=False);
  hanya diaktifkan bila Rahmad memutuskan duplikasi notifikasi ke web.
"""
from __future__ import annotations
import hashlib, io, json, logging, os, re, secrets, threading, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from functools import wraps

from flask import (Flask, Response, abort, flash, g, jsonify, redirect,
                   render_template, request, session, url_for)
from sqlalchemy import create_engine, func, or_, select
from sqlalchemy.pool import NullPool
from sqlalchemy.orm import sessionmaker
from werkzeug.security import check_password_hash, generate_password_hash

from models import (Base, Category, Invoice, Order, OrderItem, Payment,
                    Product, ProductLogo, StockItem, SupplierOrder,
                    Supplier, SupplierProduct, User, WebBase, WebEvent, WebQris,
                    WebSetting, WebUser, PasswordReset, WaPending, Voucher)
from prodseller import ProdSeller, ProdSellerError

try:
    import config as C
except ImportError:
    C = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__)
app.secret_key = os.environ.get("EXCWEB_SECRET") or getattr(C, "SECRET_KEY", "dev-only-ganti")
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  PERMANENT_SESSION_LIFETIME=timedelta(days=30),
                  MAX_CONTENT_LENGTH=3 * 1024 * 1024,
                  SEND_FILE_MAX_AGE_DEFAULT=86400)

DB_PATH = os.environ.get("EXCWEB_DB_PATH") or getattr(C, "DB_PATH", "") or ""
DEMO_DB = os.path.join(BASE_DIR, "demo.db")
ACTIVE_DB = DB_PATH if (DB_PATH and os.path.exists(DB_PATH)) else DEMO_DB
DEMO_MODE = ACTIVE_DB == DEMO_DB or os.path.basename(ACTIVE_DB) == "demo.db"
WEB_DB = os.environ.get("EXCWEB_WEB_DB") or getattr(C, "WEB_DB_PATH", "") or os.path.join(BASE_DIR, "web.db")

engine = create_engine(f"sqlite:///{ACTIVE_DB}", poolclass=NullPool, connect_args={"check_same_thread": False, "timeout": 30})
Session = sessionmaker(bind=engine)
web_engine = create_engine(f"sqlite:///{WEB_DB}", poolclass=NullPool, connect_args={"check_same_thread": False, "timeout": 30})
WebSession = sessionmaker(bind=web_engine)
WebBase.metadata.create_all(web_engine)
try:
    with web_engine.begin() as _c:
        _c.exec_driver_sql("PRAGMA journal_mode=WAL")
        _cols = {r[1] for r in _c.exec_driver_sql(
            "PRAGMA table_info(supplier_products)")}
        for _col, _ddl in (
                ("description_custom", "TEXT DEFAULT '' NOT NULL"),
                ("guide_template", "VARCHAR(32) DEFAULT 'auto' NOT NULL"),
                ("guide_custom", "TEXT DEFAULT '' NOT NULL"),
                ("product_code", "VARCHAR(10) DEFAULT '' NOT NULL"),
                ("sell_price", "INTEGER DEFAULT 0 NOT NULL"),
                ("coret_mode", "VARCHAR(8) DEFAULT 'harga' NOT NULL"),
                ("coret_value", "FLOAT DEFAULT 0 NOT NULL")):
            if _cols and _col not in _cols:
                _c.exec_driver_sql(
                    f"ALTER TABLE supplier_products ADD COLUMN {_col} {_ddl}")
        _ocols = {r[1] for r in _c.exec_driver_sql(
            "PRAGMA table_info(supplier_orders)")}
        if _ocols and "activation_instructions" not in _ocols:
            _c.exec_driver_sql(
                "ALTER TABLE supplier_orders ADD COLUMN "
                "activation_instructions TEXT DEFAULT '' NOT NULL")
        for _col, _ddl in (
                ("description_custom", "TEXT DEFAULT '' NOT NULL"),
                ("guide_template", "VARCHAR(32) DEFAULT 'auto' NOT NULL"),
                ("guide_custom", "TEXT DEFAULT '' NOT NULL")):
            if _cols and _col not in _cols:
                _c.exec_driver_sql(
                    f"ALTER TABLE supplier_products ADD COLUMN {_col} {_ddl}")
        _ocols = {r[1] for r in _c.exec_driver_sql(
            "PRAGMA table_info(supplier_orders)")}
        if _ocols and "activation_instructions" not in _ocols:
            _c.exec_driver_sql(
                "ALTER TABLE supplier_orders ADD COLUMN "
                "activation_instructions TEXT DEFAULT '' NOT NULL")
        if _cols and "supplier_slug" not in _cols:
            _c.exec_driver_sql(
                "ALTER TABLE supplier_products ADD COLUMN supplier_slug "
                "VARCHAR(32) DEFAULT 'prodseller' NOT NULL")
except Exception:
    pass

def _seed_suppliers():
    ws = WebSession()
    try:
        if not ws.get(Supplier, "prodseller"):
            ws.add(Supplier(slug="prodseller", name="ProdSeller",
                            base_url="https://prodseller.com/v1",
                            api_key_config="PRODSELLER_API_KEY"))
            ws.commit()
    except Exception:
        ws.rollback()
    finally:
        ws.close()
_seed_suppliers()
def _migrasi_web_db():
    # web.db di STB sudah ada sebelum kolom WhatsApp: tambahkan bila belum ada.
    from sqlalchemy import text as _t
    with web_engine.begin() as c:
        cols = {r[1] for r in c.execute(_t("PRAGMA table_info(web_users)"))}
        if "wa_number" not in cols:
            c.execute(_t("ALTER TABLE web_users ADD COLUMN wa_number VARCHAR(32) DEFAULT '' NOT NULL"))
        if "wa_opt_in" not in cols:
            c.execute(_t("ALTER TABLE web_users ADD COLUMN wa_opt_in BOOLEAN DEFAULT 0 NOT NULL"))
        for _col,_ddl in (("username","VARCHAR(32)"),("lang","VARCHAR(8) DEFAULT 'id' NOT NULL"),("avatar","VARCHAR(128) DEFAULT '' NOT NULL")):
            if _col not in cols:
                c.execute(_t(f"ALTER TABLE web_users ADD COLUMN {_col} {_ddl}"))
        # Backfill akun lama username kosong: generate dari nama, unik.
        _rows = c.execute(_t("SELECT id, nama, email, username FROM web_users")).fetchall()
        _dipakai = {str(r[3]).lower() for r in _rows if r[3] and str(r[3]).strip()}
        for _id, _nama, _email, _uname in _rows:
            if _uname and str(_uname).strip():
                continue
            _dasar = re.sub(r"[^A-Za-z0-9]", "", ((_nama or "").split()[0] if (_nama or "").split() else ""))[:20]
            if len(_dasar) < 3:
                _dasar = re.sub(r"[^A-Za-z0-9]", "", ((_email or "").split("@")[0]))[:20] or "User"
            _dasar = _dasar[:1].upper() + _dasar[1:].lower()
            _n = 1
            while f"{_dasar}-exc{_n}".lower() in _dipakai:
                _n += 1
            _kandidat = f"{_dasar}-exc{_n}"
            _dipakai.add(_kandidat.lower())
            c.execute(_t("UPDATE web_users SET username=:u WHERE id=:i"), {"u": _kandidat, "i": _id})
        c.execute(_t("CREATE UNIQUE INDEX IF NOT EXISTS ix_web_users_username ON web_users(username)"))
_migrasi_web_db()

def _accounts_cfg():
    raw = os.environ.get("EXCWEB_ACCOUNTS_JSON") or ""
    if raw:
        try: return json.loads(raw)
        except Exception: return []
    return getattr(C, "ACCOUNTS", []) or []

def _token_dari_file(path, key):
    """Baca token dari file secrets JSON lokal STB (tanpa menyalin nilai
    token ke config web). Kosong/gagal = string kosong."""
    if not path:
        return ""
    try:
        with open(path) as f:
            return str(json.load(f).get(key) or "")
    except Exception:
        return ""

CFG = {
    "static_qris": os.environ.get("EXCWEB_STATIC_QRIS") or getattr(C, "STATIC_QRIS", "") or "",
    "accounts": _accounts_cfg(),
    "merchant_name": os.environ.get("EXCWEB_MERCHANT_NAME") or getattr(C, "MERCHANT_NAME", "") or "Excellent Store",
    "notify_enabled": bool(getattr(C, "NOTIFY_ENABLED", False)),
    "notify_secret": getattr(C, "NOTIFY_SECRET", "") or "",
    "expiry_min": int(getattr(C, "ORDER_EXPIRY_MINUTES", 15) or 15),
    "tolerance": int(getattr(C, "TOLERANCE_RUPIAH", 0) or 0),
    "admin_password": os.environ.get("EXCWEB_ADMIN_PASSWORD") or getattr(C, "ADMIN_PASSWORD", "") or "",
    "admin_username": getattr(C, "ADMIN_USERNAME", "excrilz") or "excrilz",
    # API key ProdSeller HANYA dari config STB (excmenu Configuration).
    "prodseller_key": os.environ.get("PRODSELLER_API_KEY") or getattr(C, "PRODSELLER_API_KEY", "") or "",
    "cs_telegram": getattr(C, "CS_TELEGRAM", "excrilz") or "excrilz",
    # Notifikasi order web ke channel EXC Activity. Token HANYA dari
    # config lokal STB / env, jangan hardcode. Kosong = nonaktif.
    "activity_token": os.environ.get("EXC_ACTIVITY_BOT_TOKEN") or getattr(C, "EXC_ACTIVITY_BOT_TOKEN", "")
        or _token_dari_file(getattr(C, "EXC_ACTIVITY_TOKEN_FILE", ""), "bot_token") or "",
    # GoPay gateway: order QRIS web dibuat di gateway agar poller GoBiz
    # mendeteksi pembayaran + callback melunasi order di bot. Token dari
    # config/env atau file secrets bot (key gateway_gopay_token).
    "gateway_url": (os.environ.get("EXC_GATEWAY_URL") or getattr(C, "GATEWAY_URL", "") or "").rstrip("/"),
    "gateway_token": os.environ.get("EXC_GATEWAY_TOKEN") or getattr(C, "GATEWAY_TOKEN", "")
        or _token_dari_file(getattr(C, "GATEWAY_TOKEN_FILE", ""), "gateway_gopay_token") or "",
    "activity_chat": os.environ.get("EXC_ACTIVITY_CHAT_ID") or getattr(C, "EXC_ACTIVITY_CHAT_ID", "") or "-1004475402660",
    "web_public_url": (os.environ.get("WEB_PUBLIC_URL") or getattr(C, "WEB_PUBLIC_URL", "") or "").rstrip("/"),
    # WhatsApp pembeli. Tanpa gateway resmi web TIDAK bisa mengirim otomatis
    # dari nomor toko: pembeli memakai tombol wa.me. Bila admin mengisi
    # WA_GATEWAY_URL (+ token) di config STB, info produk terkirim otomatis
    # POST JSON {to, message, invoice, products}. Default nonaktif.
    "wa_gateway_url": os.environ.get("WA_GATEWAY_URL") or getattr(C, "WA_GATEWAY_URL", "") or "",
    "wa_gateway_token": os.environ.get("WA_GATEWAY_TOKEN") or getattr(C, "WA_GATEWAY_TOKEN", "") or "",
    "wa_include_payload": bool(getattr(C, "WA_INCLUDE_PAYLOAD", False)),
    "smtp_host": os.environ.get("SMTP_HOST") or getattr(C, "SMTP_HOST", "") or "smtp.gmail.com",
    "smtp_port": int(os.environ.get("SMTP_PORT") or getattr(C, "SMTP_PORT", 587) or 587),
    "smtp_user": os.environ.get("SMTP_USER") or getattr(C, "SMTP_USER", "") or "",
    "smtp_password": os.environ.get("SMTP_PASSWORD") or getattr(C, "SMTP_PASSWORD", "") or "",
    "smtp_from": os.environ.get("SMTP_FROM") or getattr(C, "SMTP_FROM", "")
        or os.environ.get("SMTP_USER") or getattr(C, "SMTP_USER", "") or "",
    "cs_whatsapp": getattr(C, "CS_WHATSAPP", "6285121310787") or "6285121310787",
    "channel_telegram": getattr(C, "CHANNEL_TELEGRAM", "") or "https://t.me/excellentstoregroup",
    "channel_whatsapp": getattr(C, "CHANNEL_WHATSAPP", "") or "https://whatsapp.com/channel/0029VbEMhr5C6ZviNljfXw0D",
    "bot_telegram": getattr(C, "BOT_TELEGRAM", "") or "excrilz",
    "promo_banner": getattr(C, "PROMO_BANNER", "") or "",
    "running_text": getattr(C, "RUNNING_TEXT", "") or "",
}
log = logging.getLogger("excellent-web")

# Mode demo: contoh QRIS statis sintetis (BUKAN merchant asli, tidak bisa
# dibayar) + akun contoh, agar frame QRIS & daftar EWALLET/BANK bisa diuji.
if DEMO_MODE and not CFG["static_qris"]:
    from qris import build_tlv, crc16_ccitt
    _demo_fields = {"00": "01", "01": "11", "26": "0014ID.CO.QRIS.WWW011893600000000000000",
                    "52": "5411", "53": "360", "58": "ID",
                    "59": "EXCELLENT STORE DEMO", "60": "JAKARTA", "61": "10110"}
    _body = build_tlv(_demo_fields) + "6304"
    CFG["static_qris"] = _body + crc16_ccitt(_body)
if DEMO_MODE and not CFG["accounts"]:
    CFG["accounts"] = [
        {"nama": "DANA / GoPay / ShopeePay", "nomor": "081200000000",
         "pemilik": "Excellent Store (Demo)", "jenis": "ewallet"},
        {"nama": "SeaBank", "nomor": "901200000000",
         "pemilik": "Excellent Store (Demo)", "jenis": "bank"},
    ]

def rupiah(v):
    try: return "Rp" + f"{int(Decimal(str(v))):,}".replace(",", ".")
    except Exception: return f"Rp{v}"
app.jinja_env.filters["rupiah"] = rupiah

BRANDS = [("gemini", "G", "#4f7cff"), ("capcut", "C", "#111"), ("chatgpt", "◉", "#10a37f"),
          ("canva", "C", "#7d2ae8"), ("netflix", "N", "#e50914"), ("spotify", "S", "#1db954"),
          ("youtube", "▶", "#ff0033"), ("microsoft", "▦", "#00adef"), ("365", "▦", "#d83b01"),
          ("adobe", "A", "#fa0f00"), ("disney", "D", "#113ccf"), ("viu", "V", "#f5c518"),
          ("vidio", "V", "#e62117"), ("google", "G", "#4285f4"), ("apple", "", "#555"),
          ("telegram", "✈", "#229ed9"), ("whatsapp", "✆", "#25d366"), ("zoom", "Z", "#2d8cff"),
          ("notion", "N", "#111"), ("figma", "F", "#1e1e1e"), ("steam", "S", "#171a21"),
          ("hbo", "H", "#5822b4"), ("prime", "P", "#00a8e1"), ("apple tv", "", "#000")]
def brand(name):
    n = (name or "").lower()
    for k, letter, color in BRANDS:
        if k in n: return {"letter": letter, "color": color, "key": k}
    return {"letter": (name or "E")[:1].upper(), "color": "#b8860b", "key": ""}

def brand_logo(name):
    """Logo aplikasi SVG digambar sendiri, dipetakan dari nama produk."""
    from markupsafe import Markup
    b, k = brand(name), brand(name)["key"]
    uid = re.sub(r"[^a-z0-9]", "", k or "x")
    svg = {
      "gemini": f'<svg viewBox="0 0 100 100"><defs><linearGradient id="g{uid}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#4285f4"/><stop offset=".5" stop-color="#9b72cb"/><stop offset="1" stop-color="#d96570"/></linearGradient></defs><path fill="url(#g{uid})" d="M50 2c3 26 10 36 24 43 7 3 15 5 24 5-9 0-17 2-24 5C60 62 53 72 50 98c-3-26-10-36-24-43-7-3-15-5-24-5 9 0 17-2 24-5C40 38 47 28 50 2z"/></svg>',
      "capcut": '<svg viewBox="0 0 100 100"><rect width="100" height="100" rx="22" fill="#000"/><path d="M22 30l34 18L22 66v-13l18-5-18-6zM78 34L44 52l34 18V57l-18-5 18-6z" fill="#fff"/></svg>',
      "chatgpt": '<svg viewBox="0 0 100 100"><rect width="100" height="100" rx="22" fill="#10a37f"/><g fill="none" stroke="#fff" stroke-width="7"><circle cx="50" cy="50" r="17"/><path d="M50 18v16M78 34L64 42M78 66L64 58M50 82V66M22 66l14-8M22 34l14 8"/></g></svg>',
      "canva": f'<svg viewBox="0 0 100 100"><defs><linearGradient id="g{uid}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#00c4cc"/><stop offset="1" stop-color="#7d2ae8"/></linearGradient></defs><circle cx="50" cy="50" r="48" fill="url(#g{uid})"/><text x="50" y="72" font-size="62" font-family="Georgia,serif" font-style="italic" fill="#fff" text-anchor="middle">C</text></svg>',
      "netflix": '<svg viewBox="0 0 100 100"><rect width="100" height="100" rx="18" fill="#000"/><path d="M28 12h15l14 56V12h15v76H57L43 32v56H28z" fill="#e50914"/></svg>',
      "spotify": '<svg viewBox="0 0 100 100"><circle cx="50" cy="50" r="48" fill="#1db954"/><g fill="none" stroke="#000" stroke-width="8" stroke-linecap="round"><path d="M24 38c17-6 36-4 52 6M27 53c14-5 30-3 43 5M30 67c11-4 24-2 34 4"/></g></svg>',
      "youtube": '<svg viewBox="0 0 100 100"><rect x="4" y="18" width="92" height="64" rx="18" fill="#ff0033"/><path d="M42 34l26 16-26 16z" fill="#fff"/></svg>',
      "microsoft": '<svg viewBox="0 0 100 100"><rect x="8" y="8" width="40" height="40" fill="#f25022"/><rect x="52" y="8" width="40" height="40" fill="#7fba00"/><rect x="8" y="52" width="40" height="40" fill="#00a4ef"/><rect x="52" y="52" width="40" height="40" fill="#ffb900"/></svg>',
      "365": '<svg viewBox="0 0 100 100"><rect x="8" y="8" width="40" height="40" fill="#f25022"/><rect x="52" y="8" width="40" height="40" fill="#7fba00"/><rect x="8" y="52" width="40" height="40" fill="#00a4ef"/><rect x="52" y="52" width="40" height="40" fill="#ffb900"/></svg>',
      "adobe": '<svg viewBox="0 0 100 100"><rect width="100" height="100" rx="18" fill="#fa0f00"/><path d="M50 14L86 86H66L58 68H42L34 86H14zm0 32l5 12H45z" fill="#fff"/></svg>',
      "disney": '<svg viewBox="0 0 100 100"><rect width="100" height="100" rx="20" fill="#113ccf"/><path d="M14 66c24-34 52-44 74-40-20 2-46 16-66 44z" fill="#7dd3fc"/><text x="50" y="82" font-size="34" font-family="Georgia,serif" font-style="italic" fill="#fff" text-anchor="middle">D+</text></svg>',
      "google": '<svg viewBox="0 0 100 100"><circle cx="50" cy="50" r="46" fill="#fff"/><text x="50" y="74" font-size="66" font-weight="700" font-family="Arial" fill="#4285f4" text-anchor="middle">G</text></svg>',
      "telegram": '<svg viewBox="0 0 100 100"><circle cx="50" cy="50" r="48" fill="#229ed9"/><path d="M82 22L18 47l20 8 8 24 12-16 18 13z" fill="#fff"/></svg>',
      "whatsapp": '<svg viewBox="0 0 100 100"><circle cx="50" cy="50" r="48" fill="#25d366"/><path d="M50 18a32 32 0 0 0-27 49L18 84l18-5A32 32 0 1 0 50 18z" fill="#fff"/><circle cx="50" cy="50" r="13" fill="#25d366"/></svg>',
    }
    if k in svg:
        return Markup(f'<span class="blogo">{svg[k]}</span>')
    return Markup(f'<span class="tile">{b["letter"]}</span>')
app.jinja_env.globals["brand"] = brand
app.jinja_env.globals["brand_logo"] = brand_logo

LOGO_DIR = os.path.join(BASE_DIR, "static", "uploads", "logos")
os.makedirs(LOGO_DIR, exist_ok=True)

def logo_map():
    if not hasattr(g, "_logo_map"):
        ws = WebSession()
        try:
            g._logo_map = {r.product_id: r.filename for r in
                           ws.execute(select(ProductLogo)).scalars()}
        except Exception:
            g._logo_map = {}
        finally: ws.close()
    return g._logo_map

def supplier_image_map():
    if not hasattr(g, "_supplier_image_map"):
        ws = WebSession()
        try:
            g._supplier_image_map = {
                r.local_product_id: r.image_url
                for r in ws.execute(select(SupplierProduct).where(
                    SupplierProduct.local_product_id.isnot(None))).scalars()
                if r.image_url}
        except Exception:
            g._supplier_image_map = {}
        finally:
            ws.close()
    return g._supplier_image_map

def logo_produk(p):
    """Logo tampil: unggahan admin > gambar ProdSeller > tile huruf."""
    from markupsafe import Markup
    fn = logo_map().get(p.id)
    if fn and os.path.exists(os.path.join(LOGO_DIR, fn)):
        return Markup(f'<span class="blogo up"><img src="/static/uploads/logos/{fn}" alt="Logo {p.name}"></span>')
    img = supplier_image_map().get(p.id)
    if img:
        return Markup(f'<span class="blogo up"><img src="{img}" alt="Logo {p.name}" loading="lazy"></span>')
    return brand_logo(p.name)
app.jinja_env.globals["logo_produk"] = logo_produk

# ---------- WhatsApp pembeli ----------
def norm_wa(nomor):
    """Normalisasi nomor WA Indonesia ke format 62xxxxxxxxxx (wa.me)."""
    d = re.sub(r"\D", "", nomor or "")
    if d.startswith("0"): d = "62" + d[1:]
    elif d.startswith("8"): d = "62" + d
    return d if 10 <= len(d) <= 15 else ""

def wa_teks(wu, produk_nama, invoice, payload=""):
    tautan = (CFG["web_public_url"] + "/profil?tab=produk") if CFG["web_public_url"] else "menu Profil > Produk Saya di web Excellent Store"
    baris = [f"Halo {wu.nama}, produk kamu sudah terkirim dari Excellent Store.",
             f"Produk: {produk_nama}", f"Invoice: {invoice}",
             f"Lihat detail akunmu di: {tautan}"]
    # Password produk TIDAK ikut teks WA kecuali admin mengizinkan di config.
    if payload and CFG["wa_include_payload"]:
        baris += ["", "Detail produk:", payload]
    return "\n".join(baris)

def wa_link(wu, produk_nama, invoice, payload=""):
    """Tombol wa.me ke nomor pembeli sendiri (tanpa gateway)."""
    nomor = norm_wa(getattr(wu, "wa_number", "") or getattr(wu, "kontak", ""))
    if not nomor: return ""
    return f"https://wa.me/{nomor}?text=" + urllib.parse.quote(
        wa_teks(wu, produk_nama, invoice, payload))
app.jinja_env.globals["wa_link"] = wa_link

def _kirim_wa_gateway(nomor, teks, invoice, produk):
    req = urllib.request.Request(
        CFG["wa_gateway_url"],
        data=json.dumps({"to": nomor, "message": teks, "invoice": invoice,
                         "products": produk}).encode(),
        headers={"Content-Type": "application/json",
                 **({"Authorization": f"Bearer {CFG['wa_gateway_token']}"}
                    if CFG["wa_gateway_token"] else {})})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.status < 300
    except Exception as e:  # gagal WA tidak boleh mengganggu pengiriman
        log.warning("kirim WA gateway gagal: %s", type(e).__name__)
        return False

def maybe_wa_kirim(order, delivered):
    """Kirim info produk ke WA pembeli via gateway bila diaktifkan admin
    DAN pembeli mencentang izin. Sekali per invoice (web_events)."""
    return  # metode kirim WhatsApp dibatalkan dulu (Rahmad, 18 Des 2026)
    if not CFG["wa_gateway_url"] or not delivered:
        return
    ws = WebSession()
    try:
        wu = ws.execute(select(WebUser).where(
            WebUser.bot_user_id == order.user_id)).scalar_one_or_none()
        if not wu or not wu.wa_opt_in:
            return
        nomor = norm_wa(wu.wa_number or wu.kontak)
        if not nomor:
            return
        sudah = ws.execute(select(WebEvent).where(
            WebEvent.web_user_id == wu.id, WebEvent.invoice_no == order.invoice_no,
            WebEvent.kind == "wa_kirim")).scalar_one_or_none()
        if sudah:
            return
        record_event(ws, wu, order.invoice_no, "wa_kirim", "Info produk dikirim ke WhatsApp")
        nama = ", ".join(d["nama"] for d in delivered)
        payload = "\n".join(d["payload"] for d in delivered)
        teks = wa_teks(wu, nama, order.invoice_no, payload)
        threading.Thread(target=_kirim_wa_gateway,
                         args=(nomor, teks, order.invoice_no, nama),
                         daemon=True).start()
    except Exception:
        log.exception("gagal menyiapkan kirim WA")
    finally:
        ws.close()

# ---------- GoPay gateway (deteksi pembayaran QRIS web) ----------
def gateway_buat_order(invoice, amount):
    """Buat order QRIS dinamis di GoPay gateway (order_id = invoice web).
    Return qris_string atau "". Gagal tidak menggagalkan checkout:
    halaman bayar jatuh ke QRIS statis + nominal unik (jalur notifier)."""
    if not CFG["gateway_url"] or not CFG["gateway_token"]:
        return ""
    req = urllib.request.Request(
        CFG["gateway_url"] + "/api/v1/order/create",
        data=json.dumps({"amount": int(amount), "add_unique": False,
                         "order_id": invoice}).encode(),
        headers={"Content-Type": "application/json",
                 "X-User-Token": CFG["gateway_token"]})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            payload = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        if e.code == 409:  # order sudah ada: ambil yang lama
            return gateway_ambil_qris(invoice)
        log.warning("gateway create order gagal HTTP %s", e.code); return ""
    except Exception as e:
        log.warning("gateway create order gagal: %s", type(e).__name__); return ""
    data = payload.get("data") or payload
    return str(data.get("qris_string") or data.get("gopay_qr_string") or "")

def gateway_ambil_qris(invoice):
    req = urllib.request.Request(
        CFG["gateway_url"] + "/api/v1/order/" + urllib.parse.quote(invoice),
        headers={"X-User-Token": CFG["gateway_token"]})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            payload = json.loads(r.read().decode())
    except Exception:
        return ""
    data = payload.get("data") or {}
    if (data.get("status") or "").upper() != "UNPAID":
        return ""
    return str(data.get("gopay_qr_string") or data.get("qris_string") or "")

def simpan_qris_gateway(ws, invoice, amount):
    qris_str = gateway_buat_order(invoice, amount)
    if qris_str:
        ws.merge(WebQris(invoice_no=invoice, qris_string=qris_str,
                         final_amount=int(amount)))
        ws.commit()
    return qris_str

def qris_gateway_tersimpan(invoice):
    ws = WebSession()
    try:
        row = ws.get(WebQris, invoice)
        return row.qris_string if row else ""
    finally:
        ws.close()

# ---------- notifikasi EXC Activity (Telegram) ----------
BULAN = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]
def _wib_str(dt=None):
    dt = dt or datetime.now(timezone.utc)
    if not dt.tzinfo: dt = dt.replace(tzinfo=timezone.utc)
    w = dt.astimezone(timezone(timedelta(hours=7)))
    return f"{w.day} {BULAN[w.month-1]} {w.year} · {w:%H:%M} WIB"

def _send_telegram(text, invoice=""):
    """Kirim ke EXC Activity. Nonaktif bila token kosong; gagal = log saja.
    Dipisah agar uji lokal bisa men-stub fungsi ini (tanpa Telegram asli)."""
    token, chat = CFG["activity_token"], CFG["activity_chat"]
    if not token or not chat:
        return False
    payload = {"chat_id": chat, "text": text, "disable_web_page_preview": True}
    if CFG["web_public_url"] and invoice:
        payload["reply_markup"] = {"inline_keyboard": [[
            {"text": "Buka Order", "url": f"{CFG['web_public_url']}/bayar/{invoice}"}]]}
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.status == 200
    except Exception as e:  # jangan pernah menggagalkan checkout
        log.warning("notifikasi EXC Activity gagal: %s", type(e).__name__)
        return False

def notify_activity(order, judul, tag, pembeli=""):
    """Format sama log bot: judul, garis, invoice, produk, total, pembeli,
    waktu, garis, hashtag. Tanpa password/payload stok. Kirim di thread
    agar checkout tidak menunggu Telegram."""
    try:
        produk = ", ".join(f"{it.product.name} ×{it.qty}" for it in order.items)
        unik = int(order.invoice.unique_amount) if order.invoice else int(order.total)
        metode = {"qris": "QRIS", "ewallet_bank": "EWALLET/BANK"}.get(order.pay_method or "", order.pay_method or "-")
        baris = [judul, "─" * 24, "🧾 Invoice:", order.invoice_no,
                 f"📦 Produk: {produk}", f"💵 Total: {rupiah(order.total)}",
                 f"💰 Nominal unik: {rupiah(unik)}", f"💳 Metode: {metode}"]
        if pembeli: baris.append(f"👤 Pembeli: {pembeli} (Web)")
        baris += [f"🕐 {_wib_str(order.created_at)}", "─" * 24, tag]
        teks, inv = "\n".join(baris), order.invoice_no
    except Exception:
        log.exception("gagal menyusun notifikasi EXC Activity"); return
    threading.Thread(target=_send_telegram, args=(teks, inv), daemon=True).start()

def notify_order_baru(order, wu):
    notify_activity(order, "🛒 ORDER · ORDER BARU ⏳", "#order #baru #web",
                    f"{wu.nama} / {wu.email}" if wu else "")
def notify_order_lunas(order):
    notify_activity(order, "🛒 ORDER · LUNAS ✅", "#order #lunas #web")
def notify_order_batal(order, wu=None, oleh=""):
    judul = "🛒 ORDER · ORDER DIBATALKAN ❌"
    pembeli = f"{wu.nama} / {wu.email}" if wu else ""
    if oleh:
        pembeli = (pembeli + f" · dibatalkan oleh: {oleh}").strip(" ·")
    notify_activity(order, judul, "#order #batal #web", pembeli)


# ---------- keamanan dasar: CSRF + header ----------
def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]
app.jinja_env.globals["csrf_token"] = csrf_token

_PAY_LOGO = {"qris": "qris", "dana": "dana", "gopay": "gopay",
             "shopeepay": "shopeepay", "bsi": "bsi", "sea bank": "seabank",
             "seabank": "seabank", "bank jago": "bank-jago", "jago": "bank-jago",
             "bca": "bca", "bni": "bni", "mandiri": "mandiri", "bri": "bri",
             "permata": "permata", "permatabank": "permata", "maybank": "maybank",
             "muamalat": "muamalat", "ovo": "ovo"}
def pay_logo(nama):
    """Path badge logo pembayaran (render sendiri) atau kosong."""
    slug = _PAY_LOGO.get(str(nama or "").strip().lower())
    _PNG={"dana","shopeepay","seabank","bank-jago"}
    return f"/static/pay/{slug}.{'png' if slug in _PNG else 'svg'}?v=20261219b9" if slug else ""
app.jinja_env.globals["pay_logo"] = pay_logo

# ---------- bahasa ID (default) / EN ----------
TEKS = {
 "beranda": ("Beranda","Home"), "belanja": ("Belanja","Shop"),
 "pesanan": ("Pesanan","Orders"), "profil": ("Profil","Profile"),
 "masuk": ("Masuk","Log in"), "daftar": ("Daftar","Sign up"),
 "keranjang": ("Keranjang","Cart"), "cari": ("Cari Gemini, CapCut, ChatGPT…","Search Gemini, CapCut, ChatGPT…"),
 "keluar": ("Keluar","Log out"), "dashboard": ("Dashboard","Dashboard"),
 "pesanan_saya": ("Pesanan Saya","My Orders"), "produk_saya": ("Produk Saya","My Products"),
 "riwayat": ("Riwayat","History"), "pengaturan": ("Pengaturan","Settings"),
 "kembali": ("← Kembali","← Back"),
 "hero_judul": ("Produk Digital Premium, Terkirim Hitungan Detik","Premium Digital Products, Delivered in Seconds"),
 "hero_sub": ("Daftar dulu, bayar QRIS atau EWALLET/BANK, produk langsung masuk ke Profil kamu. Garansi penuh selama masa aktif.","Sign up, pay with QRIS or EWALLET/BANK, and your product lands in your Profile instantly. Full warranty while active."),
 "lihat_produk": ("Lihat Produk","View Products"),
 "terlaris": ("Produk Terlaris","Best Sellers"), "terbaru": ("Produk Terbaru","Newest Products"),
 "semua_produk": ("Semua Produk","All Products"), "beli": ("Beli Sekarang","Buy Now"),
 "stok_habis": ("Stok Habis","Out of Stock"), "garansi": ("🛡 Garansi Penuh","🛡 Full Warranty"),
 "saluran": ("Saluran Resmi","Official Channels"), "info_toko": ("Info Toko","Store Info"),
 "daftar_akun": ("Daftar Akun","Create Account"), "nama": ("Nama","Name"),
 "sandi": ("Kata Sandi","Password"), "lupa": ("Lupa kata sandi?","Forgot password?"),
 "username_email": ("Username atau Gmail","Username or Gmail"),
 "semua": ("Semua","All"), "bantuan": ("Bantuan","Help"),
 "metode_bayar": ("Metode pembayaran","Payment methods"),
 "chat_penjual": ("Chat Penjual","Chat Seller"),
 "kategori": ("Kategori Produk Digital","Digital Product Categories"),
 "stok": ("Stok","Stock"), "keranjang_btn": ("🛒 Keranjang","🛒 Cart"),
 "full_garansi": ("🛡 Full Garansi","🛡 Full Warranty"),
 "garansi_sub": ("Bermasalah? Diganti baru selama masa aktif.","Problem? Replaced free while active."),
 "produk_saya_sub": ("Barang lunas tersimpan rapi di profil, siap disalin kapan saja.","Paid products are stored in your profile, ready to copy anytime."),
 "terkirim_otomatis": ("⚡ Terkirim otomatis","⚡ Auto delivery"),
 "garansi_penuh_aktif": ("🛡 Garansi penuh masa aktif","🛡 Full warranty while active"),
 "dibantu_otong": ("🐱 Dibantu asisten Otong","🐱 Assisted by Otong"),
 "terlaris_sub": ("Paling banyak dibeli pembeli Excellent Store","Most bought by Excellent Store customers"),
 "terbaru_sub": ("Baru ditambah ke katalog Excellent Store","Newly added to the Excellent Store catalog"),
 "semua_sub": ("Katalog lengkap, stok siap kirim otomatis — ketuk produk untuk detail & beli","Full catalog, stock ready for auto delivery — tap a product for details & buy"),
 "tidak_ditemukan": ("Produk tidak ditemukan","Product not found"),
 "coba_lain": ("Coba kata kunci atau kategori lain.","Try another keyword or category."),
 "lihat_semua": ("Lihat Semua Produk","View All Products"),
 "saluran_sub": ("Hanya tautan resmi Excellent Store. Hati-hati akun yang mengatasnamakan toko di luar saluran ini.","Only official Excellent Store links. Beware of impersonators outside these channels."),
 "gabung": ("Gabung Saluran & Bot","Join Channels & Bot"),
 "promo_default": ("🔥 Promo Excellent Store — pengiriman otomatis, garansi penuh, bayar QRIS / EWALLET/BANK. Gabung saluran resmi biar tidak ketinggalan stok & promo!","🔥 Excellent Store promo — auto delivery, full warranty, pay QRIS / EWALLET/BANK. Join our official channels for stock & promos!"),
 "info_sub": ("Excellent Store — toko produk digital premium. Pengiriman otomatis, garansi penuh selama masa aktif, pembayaran QRIS dan EWALLET/BANK. Produk lunas langsung masuk Profil > Produk Saya.","Excellent Store — premium digital products. Auto delivery, full warranty while active, QRIS and EWALLET/BANK payment. Paid products go straight to Profile > My Products."),
 "daftar_sub": ("Satu akun untuk checkout, pesanan, dan produk kamu.","One account for checkout, orders, and your products."),
 "masuk_sub": ("Selamat datang kembali.","Welcome back."),
 "sudah_akun": ("Sudah punya akun?","Already have an account?"),
 "belum_akun": ("Belum punya akun?","No account yet?"),
 "daftar_lanjut": ("Daftar & Lanjut","Sign Up & Continue"),
 "captcha_label": ("Kode Captcha","Captcha Code"),
 "captcha_ph": ("Ketik kode di gambar","Type the code in the image"),
 "captcha_refresh": ("↻ Kode baru","↻ New code"),
 "kembali_katalog": ("← Kembali ke katalog","← Back to catalog"),
 "nama_ph": ("Nama kamu","Your name"), "sandi_ph": ("Minimal 6 karakter","At least 6 characters"),
 "belanja_judul": ("🛍 Belanja","🛍 Shop"),
 "belanja_sub": ("Pilih produk, ketuk untuk detail & beli. Keranjang ada di ikon atas.","Pick a product, tap for details & buy. Cart is in the top icon."),
 "foot_desc": ("Toko produk digital premium dengan pengiriman otomatis hitungan detik dan garansi penuh selama masa aktif. Bayar QRIS atau EWALLET/BANK, produk langsung masuk ke Profil kamu.","Premium digital product store with delivery in seconds and full warranty while active. Pay QRIS or EWALLET/BANK, products land in your Profile instantly."),
 "foot_copy": ("© Excellent Store — pengiriman otomatis, garansi penuh selama masa aktif.","© Excellent Store — auto delivery, full warranty while active."),
 "komunitas": ("Komunitas & Penjual","Community & Seller"),
 "regulasi": ("Regulasi","Regulations"), "sosmed": ("Media Sosial","Social Media"),
 "cara_transaksi": ("Cara Transaksi","How to Order"), "cara_bayar": ("Cara Pembayaran","How to Pay"),
 "garansi_menu": ("Garansi","Warranty"), "syarat": ("Syarat & Ketentuan","Terms & Conditions"),
 "privasi": ("Kebijakan Privasi","Privacy Policy"), "refund": ("Kebijakan Refund","Refund Policy"),
 "ketentuan_garansi": ("Ketentuan Garansi","Warranty Terms"),
 "pusat_bantuan": ("Pusat Bantuan","Help Center"),
 "asisten": ("Asisten Otong","Otong Assistant"),
 "menunggu_bayar": ("Menunggu Bayar","Awaiting Payment"),
 "produk_dimiliki": ("Produk Dimiliki","Owned Products"),
 "pesanan_selesai": ("Pesanan Selesai","Completed Orders"),
 "total_belanja": ("Total Belanja","Total Spent"),
 "bergabung": ("Bergabung","Joined"),
 "lanjut_bayar": ("Lanjut Bayar","Continue Payment"),
 "pesanan_terbaru": ("Pesanan Terbaru","Recent Orders"),
 "belum_pesanan": ("Belum ada pesanan.","No orders yet."),
 "mulai_belanja": ("Mulai Belanja","Start Shopping"),
 "salin": ("Salin","Copy"), "salin_semua": ("Salin Semua","Copy All"),
 "klaim_garansi": ("Klaim Garansi","Claim Warranty"), "beli_lagi": ("Beli Lagi","Buy Again"),
 "data_akun": ("Data Akun","Account Data"), "simpan_profil": ("Simpan Profil","Save Profile"),
 "ganti_sandi": ("Ganti Kata Sandi","Change Password"),
 "checkout": ("Checkout","Checkout"), "data_pembeli": ("👤 Data Pembeli","👤 Buyer Details"),
 "metode_pembayaran": ("💳 Metode Pembayaran","💳 Payment Method"),
 "ringkasan": ("🧾 Ringkasan Pesanan","🧾 Order Summary"),
 "buat_pesanan": ("Buat Pesanan & Bayar","Place Order & Pay"),
 "pembayaran": ("Pembayaran","Payment"), "unduh_qris": ("⬇ Unduh QRIS","⬇ Download QRIS"),
 "salin_nominal": ("Salin nominal","Copy amount"), "salin_nomor": ("Salin nomor","Copy number"),
 "lihat_besar": ("⛶ Lihat Besar","⛶ View Large"),
}

def bahasa():
    return "en" if session.get("lang") == "en" else "id"
def t(kunci):
    pasangan = TEKS.get(kunci, (kunci, kunci))
    return pasangan[1] if bahasa() == "en" else pasangan[0]
app.jinja_env.globals["t"] = t
app.jinja_env.globals["bahasa"] = bahasa

@app.route("/bahasa/<kode>")
def ganti_bahasa(kode):
    session["lang"] = "en" if kode == "en" else "id"
    if session.get("web_uid"):
        ws = WebSession()
        try:
            wu = current_web_user(ws)
            if wu: wu.lang = session["lang"]; ws.commit()
        finally: ws.close()
    nxt = request.args.get("next") or "/"
    return redirect(nxt if nxt.startswith("/") else "/")

def buat_username(ws, nama, email):
    # Format final Khairil-exc1: nama pengguna + strip + exc + nomor unik.
    dasar = re.sub(r"[^A-Za-z0-9]", "", (nama.split()[0] if nama.split() else ""))[:20]
    if len(dasar) < 3:
        dasar = re.sub(r"[^A-Za-z0-9]", "", email.split("@")[0])[:20] or "User"
    dasar = dasar[:1].upper() + dasar[1:].lower()
    n = 1
    while True:
        kandidat = f"{dasar}-exc{n}"
        if not ws.execute(select(WebUser).where(
                func.lower(WebUser.username) == kandidat.lower())).scalar_one_or_none():
            return kandidat
        n += 1

def captcha_baru():
    abjad = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    kode = "".join(secrets.choice(abjad) for _ in range(5))
    session["captcha"] = kode
    return kode

@app.route("/captcha.png")
def captcha_png():
    kode = captcha_baru()
    from PIL import Image, ImageDraw, ImageFont
    import io as _io
    img = Image.new("RGB", (180, 56), (20, 16, 10))
    d = ImageDraw.Draw(img)
    for _ in range(6):
        x1, y1 = secrets.randbelow(180), secrets.randbelow(56)
        x2, y2 = secrets.randbelow(180), secrets.randbelow(56)
        d.line([(x1, y1), (x2, y2)], fill=(120, 95, 40), width=1)
    try:
        font = ImageFont.truetype(str(_Path(__file__).with_name("static") / "OpenSans-Regular.ttf"), 32)
    except Exception:
        font = ImageFont.load_default()
    x = 14
    for ch in kode:
        y = 8 + secrets.randbelow(10)
        d.text((x, y), ch, font=font, fill=(245, 197, 24))
        x += 32
    for _ in range(90):
        d.point((secrets.randbelow(180), secrets.randbelow(56)), fill=(200, 170, 90))
    buf = _io.BytesIO(); img.save(buf, "PNG")
    return Response(buf.getvalue(), mimetype="image/png",
                    headers={"Cache-Control": "no-store"})

def kirim_email_otp(email, otp):
    """Kirim OTP via SMTP config STB. False bila belum dikonfigurasi."""
    if not (CFG["smtp_host"] and CFG["smtp_from"]
            and CFG["smtp_user"] and CFG["smtp_password"]):
        return False
    import smtplib
    from email.message import EmailMessage
    msg = EmailMessage()
    msg["Subject"] = "Kode reset kata sandi Excellent Store"
    msg["From"] = CFG["smtp_from"]; msg["To"] = email
    msg.set_content(f"Kode OTP reset kata sandi kamu: {otp}\nBerlaku 10 menit. Abaikan bila bukan kamu.")
    try:
        with smtplib.SMTP(CFG["smtp_host"], CFG["smtp_port"], timeout=10) as srv:
            srv.starttls()
            if CFG["smtp_user"]: srv.login(CFG["smtp_user"], CFG["smtp_password"])
            srv.send_message(msg)
        return True
    except Exception as e:
        log.warning("kirim OTP email gagal: %s", type(e).__name__)
        return False

from pathlib import Path as _Path
MAINTENANCE_FLAG = _Path(__file__).with_name("maintenance.flag")

@app.before_request
def _maintenance_check():
    host = (request.host or "").split(":")[0].lower()
    publik = host in ("excellentstore.biz.id", "www.excellentstore.biz.id")
    bebas = (request.path.startswith("/excrilz")
             or request.path.startswith("/static/")
             or request.path in ("/health", "/robots.txt", "/sitemap.xml",
                                 "/favicon.svg"))
    if publik and not bebas and not session.get("admin_ok") and MAINTENANCE_FLAG.exists():
        return render_template("maintenance.html"), 503

@app.before_request
def _csrf_check():
    if request.method == "POST" and request.path != "/notify" \
            and not request.path.startswith("/api/internal/"):
        sent = request.headers.get("X-CSRF-Token") or request.form.get("_csrf", "")
        if not session.get("_csrf") or not secrets.compare_digest(sent, session["_csrf"]):
            abort(400, "Token keamanan tidak valid, muat ulang halaman ya.")

@app.after_request
def _security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp

@app.route("/favicon.svg")
def favicon():
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
           '<rect width="100" height="100" rx="24" fill="#f5c518"/>'
           '<text x="50" y="72" font-size="62" font-weight="800" '
           'font-family="Arial" text-anchor="middle" fill="#1a1400">E</text></svg>')
    return Response(svg, mimetype="image/svg+xml",
                    headers={"Cache-Control": "public, max-age=604800"})

# ---------- akun web ----------
def current_web_user(ws):
    uid = session.get("web_uid")
    return ws.get(WebUser, uid) if uid else None

@app.context_processor
def inject():
    ws = WebSession()
    try:
        u = current_web_user(ws)
        try:
            _ewallet_nama = {"dana", "gopay", "shopeepay", "ovo"}
            footer_ewallet, footer_bank = [], []
            for a in accounts_toko():
                nama = a["nama"]
                if nama in footer_ewallet or nama in footer_bank:
                    continue
                jenis = str(a.get("jenis") or "").lower()
                if "wallet" in jenis or nama.strip().lower() in _ewallet_nama:
                    footer_ewallet.append(nama)
                else:
                    footer_bank.append(nama)
            footer_accounts = footer_ewallet + footer_bank
        except Exception:
            footer_accounts = footer_ewallet = footer_bank = []
        if u and getattr(u, "lang", "id") in ("id", "en") and "lang" not in session:
            session["lang"] = u.lang
        return {"web_user": u, "cart_n": sum(session.get("cart", {}).values()),
                "demo": DEMO_MODE, "cs_telegram": CFG["cs_telegram"],
                "cs_whatsapp": CFG["cs_whatsapp"], "channel_telegram": CFG["channel_telegram"],
                "channel_whatsapp": CFG["channel_whatsapp"], "bot_telegram": CFG["bot_telegram"],
                "promo_banner": CFG["promo_banner"], "running_text": CFG["running_text"],
                "tampilan": tampilan_toko(),
                "lang": bahasa(), "footer_accounts": footer_accounts,
                "footer_ewallet": footer_ewallet, "footer_bank": footer_bank}
    finally:
        ws.close()

def login_required(f):
    @wraps(f)
    def w(*a, **kw):
        if not session.get("web_uid"):
            flash("Daftar atau masuk dulu ya, biar produknya langsung masuk ke profil kamu.")
            return redirect(url_for("daftar", next=request.path))
        return f(*a, **kw)
    return w

def bot_user_for(s, wu: WebUser) -> User:
    """Baris users bot per akun web: tg_id negatif unik turunan id web."""
    if wu.bot_user_id:
        u = s.get(User, wu.bot_user_id)
        if u: return u
    tg_id = -1000000 - wu.id
    u = s.execute(select(User).where(User.tg_id == tg_id)).scalar_one_or_none()
    if not u:
        u = User(tg_id=tg_id, username="web_" + re.sub(r"[^a-z0-9_]", "_", wu.email.split("@")[0].lower())[:40],
                 full_name=wu.nama, lang="id")
        s.add(u); s.flush()
    return u

@app.route("/daftar", methods=["GET", "POST"])
def daftar():
    nxt = request.args.get("next") or request.form.get("next") or ""
    if request.method == "POST":
        nama = (request.form.get("nama") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        kontak = (request.form.get("kontak") or "").strip()
        wa_number = norm_wa(request.form.get("wa_number") or kontak)
        wa_opt_in = bool(request.form.get("wa_opt_in")) and bool(wa_number)
        pw = request.form.get("password") or ""
        if not nama or "@" not in email or len(pw) < 6:
            flash("Isi nama, Gmail valid, dan kata sandi minimal 6 karakter.")
            return render_template("auth.html", mode="daftar", next=nxt, captcha=captcha_baru())
        if str(session.get("captcha") or "").upper() != (request.form.get("captcha") or "").strip().upper():
            flash("Jawaban captcha salah, coba lagi.")
            return render_template("auth.html", mode="daftar", next=nxt, captcha=captcha_baru())
        ws = WebSession()
        try:
            if ws.execute(select(WebUser).where(WebUser.email == email)).scalar_one_or_none():
                flash("Email sudah terdaftar, silakan masuk.")
                return redirect(url_for("masuk", next=nxt))
            wu = WebUser(email=email, nama=nama, kontak=kontak, wa_number=wa_number, wa_opt_in=wa_opt_in,
                         username=buat_username(ws, nama, email), lang=bahasa(),
                         password_hash=generate_password_hash(pw))
            ws.add(wu); ws.commit()
            session["web_uid"] = wu.id
            flash(f"Halo {nama}, akun kamu jadi. Username kamu: {wu.username} (bisa diganti di Pengaturan).")
            return redirect(nxt if nxt.startswith("/") else url_for("profil"))
        finally: ws.close()
    return render_template("auth.html", mode="daftar", next=nxt, captcha=captcha_baru())

@app.route("/masuk", methods=["GET", "POST"])
def masuk():
    nxt = request.args.get("next") or request.form.get("next") or ""
    if request.method == "POST":
        ident = (request.form.get("email") or "").strip().lower()
        pw = request.form.get("password") or ""
        ws = WebSession()
        try:
            wu = ws.execute(select(WebUser).where(
                or_(WebUser.email == ident,
                    func.lower(WebUser.username) == ident))).scalar_one_or_none()
            if not wu or not check_password_hash(wu.password_hash, pw):
                flash("Username/Gmail atau kata sandi salah.")
                return render_template("auth.html", mode="masuk", next=nxt)
            session["web_uid"] = wu.id
            session["lang"] = wu.lang if getattr(wu, "lang", "id") in ("id", "en") else "id"
            return redirect(nxt if nxt.startswith("/") else url_for("profil"))
        finally: ws.close()
    return render_template("auth.html", mode="masuk", next=nxt)

@app.route("/keluar")
def keluar():
    session.pop("web_uid", None)
    flash("Sampai jumpa!")
    return redirect(url_for("index"))

@app.route("/lupa-sandi", methods=["GET", "POST"])
def lupa_sandi():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        ws = WebSession()
        try:
            wu = ws.execute(select(WebUser).where(WebUser.email == email)).scalar_one_or_none()
            if wu:
                otp = f"{secrets.randbelow(900000) + 100000}"
                ws.add(PasswordReset(web_user_id=wu.id,
                    otp_hash=hashlib.sha256((otp + str(wu.id)).encode()).hexdigest(),
                    expires_at=datetime.now(timezone.utc) + timedelta(minutes=10)))
                ws.commit()
                terkirim = kirim_email_otp(email, otp)
                record_event(ws, wu, "", "akun",
                    "OTP reset sandi dikirim ke Gmail" if terkirim else
                    "OTP reset sandi dibuat (SMTP belum dikonfigurasi)")
            flash("Bila Gmail terdaftar, kode OTP dikirim ke Gmail kamu. Berlaku 10 menit.")
            return redirect(url_for("reset_sandi", email=email))
        finally: ws.close()
    return render_template("lupa.html")

@app.route("/reset-sandi", methods=["GET", "POST"])
def reset_sandi():
    email = (request.args.get("email") or request.form.get("email") or "").strip().lower()
    if request.method == "POST":
        otp = (request.form.get("otp") or "").strip()
        baru = request.form.get("password") or ""
        ws = WebSession()
        try:
            wu = ws.execute(select(WebUser).where(WebUser.email == email)).scalar_one_or_none()
            pr = ws.execute(select(PasswordReset).where(
                PasswordReset.web_user_id == (wu.id if wu else -1),
                PasswordReset.used == False).order_by(  # noqa
                PasswordReset.id.desc())).scalar_one_or_none() if wu else None
            exp = pr.expires_at if pr else None
            if exp and not exp.tzinfo: exp = exp.replace(tzinfo=timezone.utc)
            if not pr or pr.attempts >= 5 or datetime.now(timezone.utc) > exp:
                flash("Kode OTP tidak valid atau kedaluwarsa. Minta kode baru.")
            elif hashlib.sha256((otp + str(wu.id)).encode()).hexdigest() != pr.otp_hash:
                pr.attempts += 1; ws.commit(); flash("Kode OTP salah.")
            elif len(baru) < 6:
                flash("Kata sandi baru minimal 6 karakter.")
            else:
                pr.used = True; wu.password_hash = generate_password_hash(baru); ws.commit()
                record_event(ws, wu, "", "akun", "Kata sandi direset via OTP Gmail")
                flash("Kata sandi berhasil direset, silakan masuk.")
                return redirect(url_for("masuk"))
        finally: ws.close()
    return render_template("reset.html", email=email)


# ---------- dashboard pembeli: label, format, riwayat ----------
STATE_LABEL = {"WAITING_PAYMENT": "Menunggu Bayar", "PENDING": "Menunggu Bayar",
               "PAID": "Lunas", "COMPLETED": "Selesai",
               "CANCELLED": "Dibatalkan", "EXPIRED": "Kedaluwarsa"}
app.jinja_env.globals["state_label"] = lambda s: STATE_LABEL.get(s, s)

def fmt_wib(dt, jam=True):
    if not dt: return "-"
    if not dt.tzinfo: dt = dt.replace(tzinfo=timezone.utc)
    w = dt.astimezone(timezone(timedelta(hours=7)))
    return f"{w.day} {BULAN[w.month-1]} {w.year}" + (f" · {w:%H:%M} WIB" if jam else "")
app.jinja_env.filters["wib"] = fmt_wib
app.jinja_env.filters["wibtgl"] = lambda dt: fmt_wib(dt, jam=False)
BULAN_EN = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]
def fmt_bergabung(dt):
    if not dt: return "-"
    if not dt.tzinfo: dt = dt.replace(tzinfo=timezone.utc)
    w = dt.astimezone(timezone(timedelta(hours=7)))
    if bahasa() == "en": return f"{BULAN_EN[w.month-1]} {w.day}, {w.year}"
    return f"{w.day} {BULAN[w.month-1]} {w.year}"
app.jinja_env.filters["bergabungtgl"] = fmt_bergabung

def payload_lines(payload):
    """Pecah detail akun jadi baris label:nilai agar bisa disalin per baris.
    Format umum: email | password, email:password, atau baris 'Email: x'."""
    teks = (payload or "").strip()
    baris = []
    for raw in re.split(r"[\n;]+", teks):
        raw = raw.strip(" \t-•")
        if not raw: continue
        m = re.match(r"^([A-Za-z][A-Za-z /]{1,29})[:=]\s*(.+)$", raw)
        if m and not raw.lower().startswith(("http://", "https://")):
            baris.append({"label": m.group(1).strip().title(), "nilai": m.group(2).strip()})
        elif "|" in raw:
            bagian = [b.strip() for b in raw.split("|") if b.strip()]
            label = ["Email / Akun", "Kata Sandi", "Catatan", "Catatan"]
            for i, b in enumerate(bagian):
                baris.append({"label": label[min(i, 3)], "nilai": b})
        elif re.match(r"^\S+@\S+[:/ ]\S+$", raw):
            em, pw = re.split(r"[:/ ]", raw, maxsplit=1)
            baris += [{"label": "Email / Akun", "nilai": em},
                      {"label": "Kata Sandi", "nilai": pw}]
        else:
            baris.append({"label": "Detail", "nilai": raw})
    return baris or [{"label": "Detail", "nilai": teks}]

def record_event(ws, wu, invoice, kind, text=""):
    try:
        ws.add(WebEvent(web_user_id=wu.id, invoice_no=invoice or "", kind=kind, text=text))
        ws.commit()
    except Exception:
        ws.rollback(); log.exception("gagal catat web_event")

def order_ringkas(o):
    return {"invoice": o.invoice_no, "state": o.state, "label": STATE_LABEL.get(o.state, o.state),
            "total": o.total, "unik": int(o.invoice.unique_amount) if o.invoice else int(o.total),
            "metode": {"qris": "QRIS", "ewallet_bank": "EWALLET/BANK"}.get(o.pay_method or "", o.pay_method or "-"),
            "tanggal": o.created_at, "expires": o.expires_at,
            "produk": ", ".join(f"{it.product.name} ×{it.qty}" for it in o.items),
            "rincian": list(o.items), "order": o}

def muat_dashboard(s, ws, wu):
    """Sinkronkan order pembeli lalu siapkan ringkasan/produk/riwayat."""
    orders = []
    if wu.bot_user_id:
        orders = s.execute(select(Order).where(Order.user_id == wu.bot_user_id)
                           .order_by(Order.id.desc()).limit(100)).scalars().all()
        for o in orders:
            try_expire(s, o); sync_paid(s, o)
    produk = []
    for o in orders:
        if o.state in ("PAID", "COMPLETED"):
            for st in s.execute(select(StockItem).where(
                    StockItem.locked_order_id == o.id,
                    StockItem.status == "SOLD")).scalars():
                p = s.get(Product, st.product_id)
                nama_p = p.name if p else "Produk"
                produk.append({"product": p, "pid": st.product_id,
                               "nama": nama_p,
                               "payload": st.payload, "lines": payload_lines(st.payload),
                               "invoice": o.invoice_no, "tanggal": o.created_at,
                               "wa_url": ""})
    ringkas = {
        "menunggu": sum(1 for o in orders if o.state == "WAITING_PAYMENT"),
        "produk": len(produk),
        "selesai": sum(1 for o in orders if o.state in ("PAID", "COMPLETED")),
        "belanja": sum(int(o.total) for o in orders if o.state in ("PAID", "COMPLETED")),
    }
    # Riwayat: gabungan orders + payments + web_events, kronologis menurun.
    events, seen = [], set()
    def tambah(waktu, ikon, judul, invoice, ket=""):
        kunci = (judul, invoice)
        if kunci in seen: return
        seen.add(kunci)
        events.append({"waktu": waktu, "ikon": ikon, "judul": judul,
                       "invoice": invoice, "ket": ket})
    for ev in ws.execute(select(WebEvent).where(WebEvent.web_user_id == wu.id)
                         .order_by(WebEvent.id.desc()).limit(100)).scalars():
        ikon = {"order_baru": "🛒", "order_batal": "❌", "akun": "👤"}.get(ev.kind, "•")
        tambah(ev.created_at, ikon, ev.text or ev.kind, ev.invoice_no)
    for o in orders:
        nama = ", ".join(it.product.name for it in o.items)
        tambah(o.created_at, "🛒", "Pesanan dibuat", o.invoice_no,
               f"{nama} · {rupiah(o.total)}")
        for pay in s.execute(select(Payment).where(Payment.order_id == o.id,
                             Payment.state == "PAID")).scalars():
            tambah(pay.created_at, "✅", "Pembayaran lunas", o.invoice_no,
                   f"{rupiah(pay.amount)} via " + {"qris":"QRIS","ewallet_bank":"EWALLET/BANK","manual":"konfirmasi admin","demo":"simulasi demo"}.get(pay.adapter, pay.adapter))
            tambah(pay.created_at, "📦", "Produk terkirim ke Produk Saya", o.invoice_no, nama)
        if o.state == "CANCELLED":
            tambah(o.created_at, "❌", "Pesanan dibatalkan", o.invoice_no, nama)
        elif o.state == "EXPIRED":
            tambah(o.expires_at or o.created_at, "⏰", "Pesanan kedaluwarsa", o.invoice_no, nama)
    def _kunci(e):
        dt = e["waktu"] or datetime.min.replace(tzinfo=timezone.utc)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    events.sort(key=_kunci, reverse=True)
    return orders, produk, ringkas, events[:60]

# ---------- katalog ----------
def stock_count(s, pid):
    n = s.execute(select(func.count()).select_from(StockItem).where(
        StockItem.product_id == pid, StockItem.status == "AVAILABLE")).scalar() or 0
    if n:
        return n
    # Produk supplier: stok tampil dari pengaturan admin (batas atas
    # atau selisih dari stok supplier), bukan stok fisik.
    ws = WebSession()
    try:
        kandidat = ws.execute(select(SupplierProduct).where(
            SupplierProduct.local_product_id == pid,
            SupplierProduct.enabled == True)).scalars().all()  # noqa
        # Pengaman saldo: stok yang bisa dibeli = min(stok tampil,
        # floor(balance supplier / modal)). Panel admin tetap
        # menampilkan stok asli + status saldo kurang.
        bisa = 0
        for sp in kandidat:
            sup = ws.get(Supplier, sp.supplier_slug)
            bal = sup.balance_usdt if sup else None
            if bal is None or sp.price_usd <= 0:
                continue
            bisa = max(bisa, min(supplier_stock_display(sp),
                                 int(bal // sp.price_usd)))
        return bisa
    except Exception:
        pass
    finally:
        ws.close()
    return 0

@app.route("/")
def index(halaman_belanja=False):
    s = Session()
    try:
        q = request.args.get("q", "").strip(); cat = request.args.get("cat", "").strip()
        cats = [c for c in s.execute(select(Category).where(Category.active == True).order_by(Category.name)).scalars().all() if "supplier" not in (c.name or "").lower()]
        stmt = select(Product).where(Product.active == True, Product.archived == False)  # noqa
        if cat.isdigit(): stmt = stmt.where(Product.category_id == int(cat))
        if q: stmt = stmt.where(or_(Product.name.ilike(f"%{q}%"), Product.description.ilike(f"%{q}%")))
        products = s.execute(stmt.order_by(Product.name)).scalars().all()
        stok = {p.id: stock_count(s, p.id) for p in products}
        if q or cat:
            terlaris, terbaru, semua = [], [], products
        else:
            # Terlaris dari data penjualan bot (sold_seq), terbaru dari
            # produk terakhir ditambah. Semua Produk tetap katalog utuh.
            terlaris = [p for p in sorted(products, key=lambda p: -(p.sold_seq or 0))
                        if (p.sold_seq or 0) > 0][:4]
            terbaru = sorted(products, key=lambda p: -p.id)[:4]
            semua = products
        return render_template("index.html", products=products, terlaris=terlaris,
                               terbaru=terbaru, semua=semua, cats=cats,
                               stok=stok, q=q, cat=cat,
                               halaman_belanja=halaman_belanja)
    finally: s.close()

@app.route("/belanja")
def belanja():
    return index(halaman_belanja=True)

@app.route("/produk/<int:pid>")
def produk(pid):
    s = Session()
    try:
        p = s.get(Product, pid)
        if not p or not p.active or p.archived: abort(404)
        terkait = s.execute(select(Product).where(Product.active == True, Product.archived == False,  # noqa
                            Product.id != pid).order_by(Product.name).limit(4)).scalars().all()
        stok = {x.id: stock_count(s, x.id) for x in terkait}
        return render_template("produk.html", p=p, stok_p=stock_count(s, pid), terkait=terkait, stok=stok)
    finally: s.close()

# ---------- keranjang ----------
@app.route("/api/keranjang/tambah", methods=["POST"])
def k_tambah():
    s = Session()
    try:
        pid = int(request.form.get("pid", 0)); qty = max(1, min(99, int(request.form.get("qty", 1))))
        p = s.get(Product, pid)
        if not p or not p.active or p.archived:
            return jsonify(ok=False, error="Produk tidak tersedia"), 400
        cart = session.get("cart", {})
        if stock_count(s, pid) < cart.get(str(pid), 0) + qty:
            return jsonify(ok=False, error="Stok tidak cukup"), 400
        cart[str(pid)] = cart.get(str(pid), 0) + qty
        session["cart"] = cart
        return jsonify(ok=True, n=sum(cart.values()))
    finally: s.close()

@app.route("/api/keranjang/hapus", methods=["POST"])
def k_hapus():
    cart = session.get("cart", {}); cart.pop(str(request.form.get("pid", "")), None)
    session["cart"] = cart
    return jsonify(ok=True, n=sum(cart.values()))

@app.route("/api/keranjang/ubah", methods=["POST"])
def k_ubah():
    """Ubah jumlah di keranjang (qty 0 = hapus), dibatasi stok tersedia."""
    s = Session()
    try:
        pid = int(request.form.get("pid", 0))
        qty = max(0, min(99, int(request.form.get("qty", 1))))
        cart = session.get("cart", {})
        if qty == 0:
            cart.pop(str(pid), None)
        else:
            p = s.get(Product, pid)
            if not p or not p.active or p.archived:
                return jsonify(ok=False, error="Produk tidak tersedia"), 400
            qty = min(qty, stock_count(s, pid))
            if qty <= 0:
                return jsonify(ok=False, error="Stok habis"), 400
            cart[str(pid)] = qty
        session["cart"] = cart
        items, total = cart_items(s)
        return jsonify(ok=True, n=sum(cart.values()), qty=cart.get(str(pid), 0),
                       total=int(total))
    finally: s.close()

@app.route("/beli/<int:pid>", methods=["GET", "POST"])
def beli(pid):
    """Beli Sekarang: langsung checkout item ini (keranjang tidak disentuh).
    Wajib login; bila belum, daftar/masuk dulu lalu lanjut checkout."""
    s = Session()
    try:
        p = s.get(Product, pid)
        if not p or not p.active or p.archived: abort(404)
        qty = max(1, min(99, int(request.values.get("qty", 1) or 1)))
        if stock_count(s, pid) < qty:
            flash(f"Stok {p.name} tidak cukup.")
            return redirect(url_for("produk", pid=pid))
        session["buy_now"] = {str(pid): qty}
        if not session.get("web_uid"):
            flash("Daftar atau masuk dulu ya, biar produknya langsung masuk ke profil kamu.")
            return redirect(url_for("daftar", next="/checkout"))
        return redirect(url_for("checkout"))
    finally: s.close()

def cart_items(s, sumber=None):
    items, total = [], Decimal(0)
    for pid_s, qty in (sumber if sumber is not None else session.get("cart", {})).items():
        p = s.get(Product, int(pid_s))
        if not p or not p.active or p.archived: continue
        total += p.price * qty
        items.append({"product": p, "qty": qty, "subtotal": p.price * qty, "stok": stock_count(s, p.id)})
    return items, total

@app.route("/keranjang")
def keranjang():
    s = Session()
    try:
        items, total = cart_items(s)
        return render_template("keranjang.html", items=items, total=total)
    finally: s.close()

# ---------- order / stok / pengiriman ----------
def next_unique_code(s):
    used = set()
    for ua in s.execute(select(Invoice.unique_amount).where(Invoice.status == "OPEN")).scalars():
        try: used.add(int(Decimal(str(ua)) % 100))
        except Exception: pass
    return next((i for i in range(1, 100) if i not in used), 1)

def make_invoice_no(s, product):
    product.sold_seq = int(product.sold_seq or 0) + 1; s.flush()
    return f"INV-EXC-{datetime.now().strftime('%Y%m%d')}-{(product.code or 'PRD').upper()}-{product.sold_seq:04d}"

def release_locks(s, order):
    for st in s.execute(select(StockItem).where(StockItem.locked_order_id == order.id,
                        StockItem.status == "LOCKED")).scalars():
        st.status = "AVAILABLE"; st.locked_order_id = None

def try_expire(s, order):
    if order.state == "WAITING_PAYMENT" and order.expires_at:
        exp = order.expires_at if order.expires_at.tzinfo else order.expires_at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) > exp:
            order.state = "EXPIRED"
            if order.invoice and order.invoice.status == "OPEN":
                order.invoice.status = "EXPIRED"
            release_locks(s, order); s.commit(); notify_order_batal(order); return True
    return False

def deliver(s, order):
    """Kirim stok untuk order lunas. Idempoten + transaksional.
    Menghormati pengiriman yang mungkin sudah dilakukan bot."""
    delivered = supplier_fulfill(s, order)
    supplier_done = {d["nama"] for d in delivered}
    for item in order.items:
        if item.product.name in supplier_done:
            continue
        sudah = s.execute(select(StockItem).where(StockItem.locked_order_id == order.id,
                          StockItem.product_id == item.product_id,
                          StockItem.status == "SOLD")).scalars().all()
        delivered += [{"nama": item.product.name, "payload": st.payload} for st in sudah]
        kurang = item.qty - len(sudah)
        if kurang <= 0:
            # bot sudah mengirim; lepas kunci sisa agar stok tidak tertahan
            for st in s.execute(select(StockItem).where(StockItem.locked_order_id == order.id,
                                StockItem.product_id == item.product_id,
                                StockItem.status == "LOCKED")).scalars():
                st.status = "AVAILABLE"; st.locked_order_id = None
            continue
        # utamakan stok yang dikunci untuk order ini, lalu AVAILABLE
        for status in ("LOCKED", "AVAILABLE"):
            if kurang <= 0: break
            q = select(StockItem).where(StockItem.product_id == item.product_id,
                                        StockItem.status == status)
            if status == "LOCKED": q = q.where(StockItem.locked_order_id == order.id)
            for st in s.execute(q.order_by(StockItem.id).limit(kurang)).scalars():
                st.status = "SOLD"; st.locked_order_id = order.id
                delivered.append({"nama": item.product.name, "payload": st.payload}); kurang -= 1
    baru_lunas = bool(delivered) and order.state == "PAID"
    if baru_lunas:
        order.state = "COMPLETED"
    s.commit()
    if baru_lunas:
        notify_order_lunas(order)
        maybe_wa_kirim(order, delivered)
    return delivered

def sync_paid(s, order):
    """Bila bot/gateway sudah menandai lunas di DB, kirim produknya."""
    inv_paid = order.invoice and order.invoice.status == "PAID"
    if order.state in ("PAID", "COMPLETED") or inv_paid:
        if order.state == "WAITING_PAYMENT": order.state = "PAID"
        return deliver(s, order)
    return None

PAY_METHODS = ("qris", "ewallet_bank")

_ACCOUNTS_CACHE = {"t": 0, "data": None}
def _kv_bool(v):
    # Sama persis kv_service.get_bool bot.
    return str(v or "") in ("1", "true", "on", "yes")

def accounts_toko():
    """Daftar EWALLET/BANK aktif dari DB bot — cermin persis
    app/payments/unified.py::_entries + bank_accounts.active_accounts:
    kv pay.accounts/list (kind/name/number/holder/note/enabled) hanya bila
    saklar besar pay.bank.enabled ON dan rekeningnya enabled, ditambah
    DANA lama (pay.dana) bila aktif dan belum ada entri DANA. Rekening
    tunggal lama pay.bank dipakai bila list belum termigrasi.
    Fallback config ACCOUNTS HANYA bila tabel kv tidak ada (mode demo);
    bila DB bot terbaca, daftar kosong berarti memang tidak ada yang
    aktif — config tidak menghidupkan lagi yang dimatikan admin."""
    now = time.time()
    if _ACCOUNTS_CACHE["data"] is not None and now - _ACCOUNTS_CACHE["t"] < 60:
        return _ACCOUNTS_CACHE["data"]
    hasil = None
    try:
        from sqlalchemy import text as _t
        with engine.connect() as c:
            rows = c.execute(_t(
                "SELECT ns, key, value FROM kv_config WHERE "
                "(ns='pay.accounts' AND key='list') OR ns IN ('pay.bank','pay.dana')"
            )).fetchall()
        kv = {(r[0], r[1]): r[2] for r in rows}
        hasil = []
        master = _kv_bool(kv.get(("pay.bank", "enabled")))
        raw_list = kv.get(("pay.accounts", "list"))
        items = []
        if raw_list:
            try:
                parsed = json.loads(raw_list)
                items = parsed if isinstance(parsed, list) else []
            except Exception:
                items = []
        elif kv.get(("pay.bank", "account_no")):
            # Belum termigrasi bot: rekening tunggal lama (ensure_migrated).
            items = [{"kind": "bank",
                      "name": kv.get(("pay.bank", "bank_name")) or "Bank",
                      "number": kv.get(("pay.bank", "account_no")),
                      "holder": kv.get(("pay.bank", "account_name")) or "",
                      "note": kv.get(("pay.bank", "note")) or "",
                      "enabled": master}]
        if master:
            for a in items:
                if isinstance(a, dict) and a.get("enabled") and a.get("number"):
                    hasil.append({
                        "nama": a.get("name") or "-",
                        "nomor": str(a["number"]),
                        "pemilik": a.get("holder") or "",
                        "jenis": "E-Wallet" if a.get("kind") == "ewallet" else "Bank",
                        "catatan": a.get("note") or "",
                    })
        # DANA lama (nomor tunggal) — tetap didukung bot bila masih aktif.
        if (_kv_bool(kv.get(("pay.dana", "enabled")))
                and kv.get(("pay.dana", "phone"))
                and not any("dana" in str(a["nama"]).lower() for a in hasil)):
            hasil.append({
                "nama": "DANA",
                "nomor": str(kv[("pay.dana", "phone")]),
                "pemilik": kv.get(("pay.dana", "account_name")) or "",
                "jenis": "E-Wallet",
                "catatan": kv.get(("pay.dana", "note")) or "",
            })
    except Exception:
        log.warning("gagal baca daftar rekening dari DB bot")
        hasil = None
    if hasil is None:
        hasil = [dict(a) for a in CFG["accounts"]]
    _ACCOUNTS_CACHE.update(t=now, data=hasil)
    return hasil

def pay_methods():
    """Tepat 2 opsi pembayaran: QRIS dan EWALLET/BANK."""
    return [
        {"code": "qris", "nama": "QRIS",
         "desc": "Scan QR — semua e-wallet & m-banking, berlaku 15 menit"},
        {"code": "ewallet_bank", "nama": "EWALLET/BANK",
         "desc": "Transfer ke e-wallet / rekening toko, nominal unik persis seperti invoice"},
    ]

def norm_method(m):
    return m if m in PAY_METHODS else "qris"  # order lama 'transfer' dll -> QRIS

def qr_svg(payload):
    """Render QR sebagai SVG inline (server-side, tanpa CDN)."""
    if not payload:
        return ""
    try:
        import qrcode
        from qrcode.image.svg import SvgPathImage
        img = qrcode.make(payload, image_factory=SvgPathImage, border=2)
        buf = io.BytesIO(); img.save(buf)
        return buf.getvalue().decode("utf-8", "ignore")
    except Exception:
        return ""


def voucher_terpakai(s, code):
    return s.execute(select(func.count(Order.id)).where(Order.coupon_code==code, Order.state.in_(["PAID","COMPLETED"]))).scalar() or 0
def voucher_reservasi(s, code):
    return s.execute(select(func.count(Order.id)).where(Order.coupon_code==code, Order.state.in_(["PAID","COMPLETED","WAITING_PAYMENT"]))).scalar() or 0
def hitung_voucher(s, ws, kode, items, total):
    kode=(kode or "").strip().upper()
    if not kode: return None,0,""
    v=ws.execute(select(Voucher).where(Voucher.code==kode)).scalar_one_or_none()
    if not v or not v.active: return None,0,"Kode voucher tidak ditemukan atau nonaktif."
    if v.expires_at:
        exp=v.expires_at if v.expires_at.tzinfo else v.expires_at.replace(tzinfo=timezone.utc)
        if exp < datetime.now(timezone.utc): return None,0,"Kode voucher sudah kedaluwarsa."
    if v.quota and voucher_reservasi(s,kode) >= v.quota: return None,0,"Kuota voucher sudah habis."
    basis=total
    if v.product_id:
        cocok=[it for it in items if it["product"].id==v.product_id]
        if not cocok: return None,0,"Voucher ini hanya untuk produk tertentu."
        basis=sum(it["subtotal"] for it in cocok)
    diskon=int(basis*v.value/100) if v.kind=="persen" else int(v.value)
    diskon=max(0,min(diskon,int(total)-1)) if int(total)>1 else 0
    return v,diskon,""
@app.route("/checkout/voucher", methods=["POST"])
@login_required
def checkout_voucher():
    s,ws=Session(),WebSession()
    try:
        items,total=cart_items(s, session.get("buy_now") if session.get("buy_now") else None)
        v,diskon,err=hitung_voucher(s,ws,request.form.get("voucher"),items,total)
        if err: session.pop("voucher",None); flash(err)
        elif v: session["voucher"]=v.code; flash(f"Voucher {v.code} dipakai, hemat Rp{diskon:,}.".replace(",","."))
        return redirect(url_for("checkout"))
    finally: s.close(); ws.close()
@app.route("/checkout", methods=["GET", "POST"])
@login_required
def checkout():
    s, ws = Session(), WebSession()
    try:
        wu = current_web_user(ws)
        langsung = bool(session.get("buy_now"))
        items, total = cart_items(s, session.get("buy_now") if langsung else None)
        if not items:
            session.pop("buy_now", None)
            return redirect(url_for("index"))
        methods = pay_methods()
        voucher_obj, diskon, _verr = hitung_voucher(s, ws, session.get("voucher"), items, total)
        if session.get("voucher") and not voucher_obj: session.pop("voucher", None); diskon=0
        total_bayar = total - diskon
        if request.method == "POST":
            # Kode promo dari form checkout berlaku langsung, walau pembeli
            # belum menekan Pakai Promo. Kosong = promo dilepas.
            if "voucher" in request.form:
                kode_form = (request.form.get("voucher") or "").strip().upper()
                if kode_form:
                    v2, d2, err2 = hitung_voucher(s, ws, kode_form, items, total)
                    if err2:
                        session.pop("voucher", None)
                        flash(err2)
                        return render_template("checkout.html", items=items, total=total, diskon=0, total_bayar=total, voucher_kode=kode_form, methods=methods, wu=wu, langsung=langsung)
                    voucher_obj, diskon = v2, d2
                    session["voucher"] = v2.code
                else:
                    voucher_obj, diskon = None, 0
                    session.pop("voucher", None)
                total_bayar = total - diskon
            # Centang kirim info produk ke WhatsApp (bisa diubah tiap checkout)
            wa_number = norm_wa(wu.wa_number or wu.kontak)
            if wa_number:
                wu.wa_number = wa_number
                wu.wa_opt_in = bool(request.form.get("wa_opt_in"))
                ws.commit()
            # Metode dipilih di halaman pembayaran; checkout cukup
            # memakai metode pertama yang tersedia sebagai bawaan.
            method = request.form.get("method") or (methods[0]["code"] if methods else "")
            if method not in [m["code"] for m in methods]:
                flash("Metode pembayaran belum tersedia. Hubungi penjual ya.")
                return render_template("checkout.html", items=items, total=total, diskon=diskon, total_bayar=total_bayar, voucher_kode=(voucher_obj.code if voucher_obj else ""), methods=methods, wu=wu, langsung=langsung)
            for it in items:
                if it["stok"] < it["qty"]:
                    flash(f"Stok {it['product'].name} tidak cukup.")
                    return render_template("checkout.html", items=items, total=total, diskon=diskon, total_bayar=total_bayar, voucher_kode=(voucher_obj.code if voucher_obj else ""), methods=methods, wu=wu, langsung=langsung)
            user = bot_user_for(s, wu)
            inv_no = make_invoice_no(s, items[0]["product"])
            unique = int(total_bayar) + next_unique_code(s)
            order = Order(invoice_no=inv_no, user_id=user.id, state="WAITING_PAYMENT",
                          subtotal=total, total=total_bayar, discount=diskon, coupon_code=(voucher_obj.code if voucher_obj else ""), pay_method=method,
                          expires_at=datetime.now(timezone.utc) + timedelta(minutes=CFG["expiry_min"]))
            s.add(order); s.flush()
            for it in items:
                s.add(OrderItem(order_id=order.id, product_id=it["product"].id,
                                qty=it["qty"], unit_price=it["product"].price))
                # kunci stok untuk order ini
                for st in s.execute(select(StockItem).where(
                        StockItem.product_id == it["product"].id,
                        StockItem.status == "AVAILABLE").order_by(StockItem.id)
                        .limit(it["qty"])).scalars():
                    st.status = "LOCKED"; st.locked_order_id = order.id
            s.add(Invoice(order_id=order.id, total=total_bayar,
                          unique_amount=Decimal(unique), status="OPEN"))
            s.commit()
            if not wu.bot_user_id:
                wu.bot_user_id = user.id; ws.commit()
            if langsung: session.pop("buy_now", None)
            else: session.pop("cart", None); session.pop("voucher", None)
            record_event(ws, wu, inv_no, "order_baru", "Pesanan dibuat")
            notify_order_baru(order, wu)
            # QRIS: buat order di GoPay gateway agar pembayaran terdeteksi
            # poller + callback melunasi order. Gagal -> QRIS statis.
            if method == "qris":
                simpan_qris_gateway(ws, inv_no, unique)
            # Pre-render QRIS ringan di latar agar halaman bayar langsung tampil
            if CFG["static_qris"] or qris_gateway_tersimpan(inv_no):
                threading.Thread(target=_hangatkan_qris,
                                 args=(inv_no, unique), daemon=True).start()
            return redirect(url_for("bayar", invoice=inv_no))
        return render_template("checkout.html", items=items, total=total, diskon=diskon, total_bayar=total_bayar, voucher_kode=(voucher_obj.code if voucher_obj else ""), methods=methods, wu=wu, langsung=langsung)
    finally: s.close(); ws.close()

def own_order(s, ws, invoice):
    wu = current_web_user(ws)
    order = s.execute(select(Order).where(Order.invoice_no == invoice)).scalar_one_or_none()
    if not order: abort(404)
    if not wu or not wu.bot_user_id or order.user_id != wu.bot_user_id: abort(403)
    return order

@app.route("/bayar/<invoice>")
@login_required
def bayar(invoice):
    s, ws = Session(), WebSession()
    try:
        order = own_order(s, ws, invoice)
        try_expire(s, order); sync_paid(s, order)
        if order.state in ("PAID", "COMPLETED"):
            return redirect(url_for("profil", tab="produk"))
        # tab metode: bisa ganti QRIS <-> EWALLET/BANK sebelum lunas
        method = norm_method(request.args.get("method") or order.pay_method)
        if order.state == "WAITING_PAYMENT" and order.pay_method != method:
            order.pay_method = method; s.commit()
        amount = int(order.invoice.unique_amount) if order.invoice else int(order.total)
        qris_str = qris_gateway_tersimpan(invoice)
        if method == "qris" and order.state == "WAITING_PAYMENT" and not qris_str:
            # Pembeli baru memilih QRIS di halaman pembayaran: buat order
            # gateway sekarang agar pembayaran terdeteksi poller.
            simpan_qris_gateway(ws, invoice, amount)
            qris_str = qris_gateway_tersimpan(invoice)
        if not qris_str and CFG["static_qris"]:
            from qris import make_dynamic
            try: qris_str = make_dynamic(CFG["static_qris"], amount)
            except Exception: qris_str = ""
        sisa = 0
        if order.expires_at:
            exp = order.expires_at if order.expires_at.tzinfo else order.expires_at.replace(tzinfo=timezone.utc)
            sisa = max(0, int((exp - datetime.now(timezone.utc)).total_seconds()))
        return render_template("bayar.html", order=order, method=method,
                               methods=pay_methods(), qris_ready=bool(qris_str),
                               merchant=CFG["merchant_name"], amount=amount,
                               sisa=sisa, accounts=accounts_toko(),
                               kedaluwarsa=order.state == "EXPIRED" or sisa <= 0)
    finally: s.close(); ws.close()


_QRIS_CACHE = {}
def _qris_bytes(invoice, amount, ringan=False):
    """Render+cache QRIS. ringan=JPEG 900px tampilan, penuh=PNG unduhan."""
    qris_str = qris_gateway_tersimpan(invoice)
    if not qris_str:
        if not CFG["static_qris"]:
            return None
        from qris import make_dynamic
        try:
            qris_str = make_dynamic(CFG["static_qris"], amount)
        except Exception:
            return None
    key = (invoice, amount, ringan)
    data = _QRIS_CACHE.get(key)
    if data is None:
        if ringan:
            from qr_frame import render_qris_preview
            data = render_qris_preview(qris_str, amount)
        else:
            from qr_frame import render_qris
            data = render_qris(qris_str, amount)
        if len(_QRIS_CACHE) > 64:
            _QRIS_CACHE.clear()
        _QRIS_CACHE[key] = data
    return data

def _hangatkan_qris(invoice, amount):
    try:
        _qris_bytes(invoice, amount, ringan=True)
    except Exception:
        log.exception("pre-render QRIS gagal")

@app.route("/bayar/<invoice>/qris.jpg")
@login_required
def bayar_qris_jpg(invoice):
    """QRIS ber-frame versi ringan untuk tampilan halaman bayar."""
    s, ws = Session(), WebSession()
    try:
        order = own_order(s, ws, invoice)
        try_expire(s, order)
        amount = int(order.invoice.unique_amount) if order.invoice else int(order.total)
        data = _qris_bytes(invoice, amount, ringan=True)
        if data is None:
            abort(404)
        return Response(data, mimetype="image/jpeg", headers={
            "Content-Disposition": "inline", "Cache-Control": "private, max-age=300"})
    finally: s.close(); ws.close()

@app.route("/bayar/<invoice>/qris.png")
@login_required
def bayar_qris_png(invoice):
    """QRIS ber-frame PNG resolusi penuh. ?unduh=1 = unduh file.
    Hanya pemilik order yang login."""
    s, ws = Session(), WebSession()
    try:
        order = own_order(s, ws, invoice)
        try_expire(s, order)
        amount = int(order.invoice.unique_amount) if order.invoice else int(order.total)
        png = _qris_bytes(invoice, amount, ringan=False)
        if png is None:
            abort(404)
        unduh = request.args.get("unduh") == "1"
        disp = f'attachment; filename="qris-{invoice}.png"' if unduh else "inline"
        return Response(png, mimetype="image/png", headers={
            "Content-Disposition": disp, "Cache-Control": "private, max-age=300"})
    finally: s.close(); ws.close()

@app.route("/api/order/<invoice>/status")
@login_required
def api_status(invoice):
    s, ws = Session(), WebSession()
    try:
        order = own_order(s, ws, invoice)
        try_expire(s, order); sync_paid(s, order)
        return jsonify(ok=True, state=order.state, invoice=order.invoice_no)
    finally: s.close(); ws.close()

# ---------- profil / dashboard pembeli ----------
@app.route("/profil")
@login_required
def profil():
    s, ws = Session(), WebSession()
    try:
        wu = current_web_user(ws)
        orders, produk_saya, ringkas, riwayat = muat_dashboard(s, ws, wu)
        tab = request.args.get("tab", "ringkasan")
        if tab not in ("ringkasan", "pesanan", "produk", "riwayat", "pengaturan"):
            tab = "ringkasan"
        status = request.args.get("status", "menunggu")
        if tab == "riwayat" and status not in ("belum", "kadaluarsa", "dibatalkan"):
            status = "belum"
        if status in ("semua", "batal"):
            status = "riwayat"
        grup = {"menunggu": ("WAITING_PAYMENT", "PENDING"),
                "belum": ("WAITING_PAYMENT", "PENDING"),
                "kadaluarsa": ("EXPIRED",),
                "dibatalkan": ("CANCELLED",),
                "selesai": ("PAID", "COMPLETED"),
                "batal": ("CANCELLED", "EXPIRED")}
        tampil = [order_ringkas(o) for o in orders
                  if status == "riwayat" or o.state in grup.get(status, ())]
        hitung = {"riwayat": len(orders),
                  **{k: sum(1 for o in orders if o.state in v) for k, v in grup.items()}}
        return render_template("profil.html", wu=wu, orders=tampil,
                               produk_saya=produk_saya, ringkas=ringkas,
                               riwayat=riwayat, tab=tab, status=status, hitung=hitung,
                               terbaru=[order_ringkas(o) for o in orders[:3]])
    finally: s.close(); ws.close()

@app.route("/profil/pengaturan", methods=["POST"])
@login_required
def profil_pengaturan():
    ws = WebSession()
    try:
        wu = current_web_user(ws)
        aksi = request.form.get("aksi", "profil")
        if aksi == "sandi":
            lama = request.form.get("sandi_lama") or ""
            baru = request.form.get("sandi_baru") or ""
            ulang = request.form.get("sandi_ulang") or ""
            if not check_password_hash(wu.password_hash, lama):
                flash("Kata sandi lama salah.")
            elif len(baru) < 6:
                flash("Kata sandi baru minimal 6 karakter.")
            elif baru != ulang:
                flash("Kata sandi baru tidak sama dengan ulangannya.")
            else:
                wu.password_hash = generate_password_hash(baru); ws.commit()
                record_event(ws, wu, "", "akun", "Kata sandi diganti")
                flash("Kata sandi berhasil diganti.")
        elif aksi == "bahasa":
            wu.lang = "en" if request.form.get("lang") == "en" else "id"
            session["lang"] = wu.lang; ws.commit()
            flash("Bahasa tersimpan." if wu.lang == "id" else "Language saved.")
        else:
            nama = (request.form.get("nama") or "").strip()
            kontak = (request.form.get("kontak") or "").strip()
            wa_number = norm_wa(request.form.get("wa_number") or "")
            username = re.sub(r"[^A-Za-z0-9_-]", "", (request.form.get("username") or "").strip())
            bentrok = username and ws.execute(select(WebUser).where(
                func.lower(WebUser.username) == username.lower(),
                WebUser.id != wu.id)).scalar_one_or_none()
            if not nama:
                flash("Nama tidak boleh kosong.")
            elif username and len(username) < 3:
                flash("Username minimal 3 karakter (huruf, angka, strip, _).")
            elif bentrok:
                flash("Username sudah dipakai, pilih yang lain.")
            elif request.form.get("wa_opt_in") and not wa_number:
                flash("Isi nomor WhatsApp yang valid dulu untuk mengaktifkan kirim ke WA.")
            else:
                wu.nama, wu.kontak = nama, kontak
                # Username kosong = generate otomatis dari nama, unik.
                wu.username = username or (wu.username if (wu.username or "").strip() else buat_username(ws, nama, wu.email))
                wu.wa_number = wa_number
                wu.wa_opt_in = bool(request.form.get("wa_opt_in")) and bool(wa_number)
                berkas = request.files.get("avatar")
                if berkas and berkas.filename:
                    ext = berkas.filename.rsplit(".", 1)[-1].lower()
                    if ext in ("jpg", "jpeg", "png", "webp"):
                        folder = os.path.join(BASE_DIR, "static", "uploads", "avatars")
                        os.makedirs(folder, exist_ok=True)
                        nama_berkas = f"user-{wu.id}.{ext}"
                        berkas.save(os.path.join(folder, nama_berkas))
                        wu.avatar = nama_berkas
                    else:
                        flash("Foto profil harus JPG/PNG/WebP.")
                ws.commit()
                flash("Profil tersimpan.")
        return redirect(url_for("profil", tab="pengaturan"))
    finally: ws.close()

@app.route("/pesanan/<invoice>")
@login_required
def detail_pesanan(invoice):
    s, ws = Session(), WebSession()
    try:
        order = own_order(s, ws, invoice)
        try_expire(s, order); sync_paid(s, order)
        terkirim = []
        if order.state in ("PAID", "COMPLETED"):
            for st in s.execute(select(StockItem).where(
                    StockItem.locked_order_id == order.id,
                    StockItem.status == "SOLD")).scalars():
                p = s.get(Product, st.product_id)
                wu_d = current_web_user(ws)
                nama_t = p.name if p else "Produk"
                terkirim.append({"nama": nama_t,
                                 "lines": payload_lines(st.payload),
                                 "wa_url": ""})
        bayar = s.execute(select(Payment).where(Payment.order_id == order.id,
                          Payment.state == "PAID")).scalars().first()
        return render_template("pesanan.html", o=order_ringkas(order), order=order,
                               terkirim=terkirim, bayar=bayar)
    finally: s.close(); ws.close()

@app.route("/pesanan/<invoice>/batal", methods=["POST"])
@login_required
def batal_pesanan(invoice):
    """Pembeli membatalkan order menunggu pembayaran. Mengikuti bot:
    state CANCELLED, invoice CLOSED, stok LOCKED kembali AVAILABLE.
    Ditolak bila pembayaran sudah diterima."""
    s, ws = Session(), WebSession()
    try:
        wu = current_web_user(ws)
        order = own_order(s, ws, invoice)
        try_expire(s, order); sync_paid(s, order)
        if order.state not in ("WAITING_PAYMENT", "PENDING"):
            flash(f"Pesanan ini sudah {STATE_LABEL.get(order.state, order.state).lower()}, tidak bisa dibatalkan.")
            return redirect(url_for("detail_pesanan", invoice=invoice))
        money_in = s.execute(select(Payment).where(
            Payment.order_id == order.id, Payment.state == "PAID")).scalars().first()
        if money_in or (order.invoice and order.invoice.status == "PAID"):
            flash("Pembayaran sudah diterima, pesanan tidak bisa dibatalkan. Hubungi penjual ya.")
            return redirect(url_for("detail_pesanan", invoice=invoice))
        order.state = "CANCELLED"
        if order.invoice and order.invoice.status == "OPEN":
            order.invoice.status = "CLOSED"
        release_locks(s, order); s.commit()
        record_event(ws, wu, invoice, "order_batal", "Pesanan dibatalkan")
        notify_order_batal(order, wu, oleh="pembeli")
        nomor_wa = norm_wa(wu.wa_number or wu.kontak) if wu else ""
        if nomor_wa and wu.wa_opt_in:
            teks_wa = (f"Halo {wu.nama}, pesanan {invoice} di Excellent Store "
                       f"sudah dibatalkan. Kamu bisa pesan ulang kapan saja.")
            if CFG["wa_gateway_url"]:
                threading.Thread(target=_kirim_wa_gateway,
                    args=(nomor_wa, teks_wa, invoice, ""), daemon=True).start()
                record_event(ws, wu, invoice, "wa_kirim", "Info pembatalan dikirim ke WhatsApp")
            else:
                ws.add(WaPending(web_user_id=wu.id, nomor=nomor_wa,
                    invoice_no=invoice, kind="order_batal", text=teks_wa))
                ws.commit()
                record_event(ws, wu, invoice, "wa_pending",
                    "Info pembatalan antre kirim WhatsApp (gateway belum aktif)")
        flash("Pesanan dibatalkan, stok kembali tersedia. Kamu bisa pesan ulang kapan saja.")
        return redirect(url_for("profil", tab="riwayat", status="dibatalkan"))
    finally: s.close(); ws.close()

# ---------- asisten Otong (aturan) ----------
@app.route("/api/asisten", methods=["POST"])
def asisten():
    teks = ((request.get_json(silent=True) or {}).get("teks") or "").lower()
    s = Session()
    try:
        if any(k in teks for k in ("daftar", "akun", "register")):
            return jsonify(jawaban="Daftarnya gampang: ketuk Daftar, isi nama, email, nomor WA/Telegram, dan kata sandi. Sesudah itu checkout langsung terisi otomatis dan produk terkirim ke Profil > Produk Saya.",
                           aksi={"label": "Daftar sekarang", "url": "/daftar"})
        if "produk saya" in teks or "library" in teks:
            if session.get("web_uid"):
                return jsonify(jawaban="Produk yang sudah kamu beli ada di Profil > Produk Saya, lengkap detail akunnya.",
                               aksi={"label": "Buka Produk Saya", "url": "/profil?tab=produk"})
            return jsonify(jawaban="Masuk dulu ya, nanti produkmu tampil di Profil > Produk Saya.",
                           aksi={"label": "Masuk", "url": "/masuk"})
        if any(k in teks for k in ("beli", "cara", "checkout", "order")):
            return jsonify(jawaban="Cara belinya: 1) Pilih produk. 2) Daftar/masuk dulu. 3) Checkout, lalu bayar pakai QRIS atau EWALLET/BANK sesuai nominal unik. 4) Produk terkirim otomatis ke Profil > Produk Saya.")
        if any(k in teks for k in ("bayar", "qris", "pembayaran", "transfer", "ewallet", "bank", "dana", "gopay", "ovo", "seabank")):
            return jsonify(jawaban="Pembayaran ada 2 pilihan: QRIS (scan QR di frame QRIS, semua e-wallet & m-banking) atau EWALLET/BANK (transfer ke e-wallet/rekening toko). Nominalnya unik dan harus persis, berlaku 15 menit; sesudah terdeteksi, produk langsung terkirim otomatis ke profil.")
        if "garansi" in teks or "refund" in teks:
            return jsonify(jawaban="Semua produk bergaransi penuh selama masa aktif. Kalau bermasalah, klaim lewat Chat Penjual, diganti baru.")
        if "stok" in teks or "stock" in teks or "ada" in teks:
            kata = re.sub(r"[^a-z0-9 ]", " ", teks)
            for p in s.execute(select(Product).where(Product.active == True, Product.archived == False)).scalars():  # noqa
                if p.name.split()[0].lower() in kata:
                    return jsonify(jawaban=f"{p.name} stoknya {stock_count(s, p.id)}, harga {rupiah(p.price)}.",
                                   aksi={"label": "Lihat produk", "url": f"/produk/{p.id}"})
            total = s.execute(select(func.count()).select_from(StockItem).where(StockItem.status == "AVAILABLE")).scalar()
            return jsonify(jawaban=f"Total stok siap kirim sekarang {total}. Sebut nama produknya ya, misal: stok Gemini?")
        return jsonify(jawaban="Halo, aku Otong, asisten Excellent Store. Tanya aja soal produk, stok, cara beli, pembayaran, atau garansi.")
    finally: s.close()

# ---------- notify web (opsional, nonaktif default) ----------
@app.route("/notify", methods=["POST"])
def notify():
    if not CFG["notify_enabled"]:
        return jsonify(ok=False, error="notify web nonaktif"), 404
    if CFG["notify_secret"] and request.headers.get("X-Secret", "") != CFG["notify_secret"]:
        return jsonify(ok=False, error="unauthorized"), 401
    data = request.get_json(force=True, silent=True) or {}
    amount, ref = data.get("amount"), str(data.get("ref") or data.get("event_id") or f"web-{int(time.time())}")
    s = Session()
    try:
        for o in s.execute(select(Order).where(Order.state == "WAITING_PAYMENT")).scalars():
            try_expire(s, o)
            if o.state != "WAITING_PAYMENT" or not o.invoice or amount is None: continue
            if abs(float(amount) - float(o.invoice.unique_amount)) <= CFG["tolerance"]:
                if s.execute(select(Payment).where(Payment.order_id == o.id,
                             Payment.provider_ref == ref)).scalar_one_or_none():
                    return jsonify(ok=True, duplicate=True)
                o.invoice.status = "PAID"; o.state = "PAID"
                s.add(Payment(order_id=o.id, adapter=o.pay_method or "qris", state="PAID",
                              amount=Decimal(str(amount)), provider_ref=ref, note="notify web"))
                s.commit(); deliver(s, o)
                return jsonify(ok=True, matched=True, invoice=o.invoice_no)
        return jsonify(ok=True, matched=False)
    finally: s.close()

HALAMAN_BANTUAN = {
    "cara-transaksi": ("Cara Transaksi", [
        ("1. Daftar atau masuk", "Buat akun dengan email aktif. Akun dipakai untuk menyimpan produk yang kamu beli di menu Produk Saya."),
        ("2. Pilih produk", "Ketuk produk, cek stok dan masa garansinya, lalu Beli Sekarang atau masukkan ke keranjang."),
        ("3. Bayar", "Pilih QRIS atau EWALLET/BANK. Bayar persis nominal unik di invoice sebelum batas waktu 15 menit berakhir."),
        ("4. Produk terkirim otomatis", "Begitu pembayaran terdeteksi, produk langsung masuk ke Profil > Produk Saya dan bisa disalin kapan saja."),
    ]),
    "cara-pembayaran": ("Cara Pembayaran", [
        ("QRIS", "Scan kode QR dengan e-wallet atau m-banking apa pun, atau unduh gambarnya lalu scan dari galeri. Nominal sudah terisi otomatis dan pembayaran terdeteksi otomatis."),
        ("EWALLET/BANK", "Transfer ke e-wallet atau rekening toko yang tampil di halaman pembayaran, persis nominal unik invoice (termasuk kode unik di belakangnya) agar terdeteksi otomatis."),
        ("Sudah bayar tapi belum lunas?", "Tunggu ±30 detik lalu ketuk tombol Cek Pembayaran di halaman bayar. Bila masih belum berubah, hubungi penjual lewat Telegram dengan menyebut nomor invoice."),
        ("Jangan bayar invoice kedaluwarsa", "Invoice berlaku 15 menit. Bila sudah kedaluwarsa atau dibatalkan, buat pesanan baru dari katalog."),
    ]),
    "faq": ("Bantuan / FAQ", [
        ("Produk saya di mana?", "Semua produk yang sudah lunas tersimpan di Profil > Produk Saya, lengkap dengan detail akunnya."),
        ("Berapa lama pengiriman?", "Otomatis hitungan detik setelah pembayaran terdeteksi, selama stok tersedia."),
        ("Akun bermasalah?", "Selama masa aktif, klaim garansi lewat tombol Klaim Garansi di Produk Saya atau chat penjual di Telegram. Akun diganti baru sesuai ketentuan garansi."),
        ("Butuh bantuan lain?", "Ketuk asisten Otong di pojok layar atau chat penjual langsung di Telegram."),
    ]),
    "syarat": ("Syarat & Ketentuan", [
        ("Akun pembeli", "Satu akun untuk satu pembeli. Jaga kata sandi dan detail produk yang kamu beli, jangan dibagikan ke orang lain."),
        ("Pesanan & pembayaran", "Pesanan dianggap sah setelah pembayaran terdeteksi sistem. Invoice yang kedaluwarsa atau dibatalkan tidak bisa dibayar ulang."),
        ("Produk digital", "Produk yang dijual adalah akses/akun digital sesuai deskripsi dan masa aktif di halaman produk."),
        ("Penyalahgunaan", "Toko berhak membatalkan pesanan dan garansi bila ditemukan penyalahgunaan, termasuk membagikan akun ke banyak orang di luar ketentuan produk."),
    ]),
    "privasi": ("Kebijakan Privasi", [
        ("Data yang disimpan", "Nama, email, nomor WhatsApp bila kamu isi, riwayat pesanan, dan produk yang kamu beli. Data dipakai untuk memproses pesanan dan garansi."),
        ("WhatsApp", "Info produk hanya dikirim ke WhatsApp bila kamu mencentang izinnya. Tanpa izin, tidak ada pesan otomatis."),
        ("Keamanan", "Kata sandi disimpan ter-hash. Detail produk hanya tampil di akun pemiliknya."),
        ("Berbagi data", "Data pembeli tidak dijual atau dibagikan ke pihak lain, kecuali bila diwajibkan hukum."),
    ]),
    "refund": ("Kebijakan Refund", [
        ("Kapan refund berlaku", "Bila pembayaran sudah terdeteksi tetapi produk gagal terkirim dan stok pengganti tidak tersedia, dana dikembalikan penuh."),
        ("Garansi lebih dulu", "Akun bermasalah selama masa aktif diganti baru lewat garansi. Refund dipakai bila penggantian tidak memungkinkan."),
        ("Cara klaim", "Chat penjual di Telegram dengan nomor invoice dan bukti pembayaran. Refund diproses ke metode pembayaran asal atau e-wallet/rekening yang disepakati."),
        ("Tidak berlaku", "Refund tidak berlaku untuk invoice kedaluwarsa yang tetap dibayar, nominal transfer yang tidak sesuai, atau penyalahgunaan akun oleh pembeli."),
    ]),
    "garansi": ("Ketentuan Garansi", [
        ("Garansi penuh masa aktif", "Selama masa aktif produk, akun yang bermasalah (tidak bisa login, akses hilang, atau tidak sesuai deskripsi) diganti baru."),
        ("Cara klaim", "Ketuk Klaim Garansi di Produk Saya atau chat penjual di Telegram, sebut nomor invoice."),
        ("Syarat klaim", "Akun tidak diubah kata sandi/emailnya di luar ketentuan produk, tidak dibagikan ke banyak orang, dan masa aktif belum habis."),
    ]),
}

@app.route("/bantuan/<slug>")
def bantuan(slug):
    halaman = HALAMAN_BANTUAN.get(slug)
    if not halaman:
        abort(404)
    judul, isi = halaman
    return render_template("bantuan.html", judul=judul, isi=isi, slug=slug,
                           daftar=[(k, v[0]) for k, v in HALAMAN_BANTUAN.items()])

@app.route("/robots.txt")
def robots_txt():
    body = ("User-agent: *\nAllow: /\n"
            "Disallow: /excrilz\nDisallow: /profil\nDisallow: /pesanan\n"
            "Disallow: /checkout\nDisallow: /bayar\nDisallow: /masuk\n"
            "Disallow: /daftar\nDisallow: /keranjang\nDisallow: /api/\n"
            "Sitemap: https://excellentstore.biz.id/sitemap.xml\n")
    return app.response_class(body, mimetype="text/plain")

@app.route("/sitemap.xml")
def sitemap_xml():
    urls = ["/"] + [f"/bantuan/{slug}" for slug in HALAMAN_BANTUAN]
    try:
        s_ = Session()
        for prod in s_.execute(select(Product).where(
                Product.active == True,  # noqa
                Product.archived == False)).scalars():  # noqa
            urls.append(f"/produk/{prod.id}")
        s_.close()
    except Exception:
        pass
    items = "".join(
        f"<url><loc>https://excellentstore.biz.id{u}</loc></url>"
        for u in urls)
    body = ('<?xml version="1.0" encoding="UTF-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + items + "</urlset>")
    return app.response_class(body, mimetype="application/xml")

@app.route("/health")
def health():
    return jsonify(ok=True, demo=DEMO_MODE)

# ---------- panel admin ----------
def admin_required(f):
    @wraps(f)
    def w(*a, **kw):
        if not session.get("admin_ok"):
            return redirect(url_for("admin_login"))
        return f(*a, **kw)
    return w

def web_setting(key, default=""):
    ws = WebSession()
    try:
        row = ws.get(WebSetting, key)
        return row.value if row and row.value else default
    finally:
        ws.close()

def set_setting(key, value):
    ws = WebSession()
    try:
        row = ws.get(WebSetting, key)
        if row:
            row.value = str(value)
        else:
            ws.add(WebSetting(key=key, value=str(value)))
        ws.commit()
    finally:
        ws.close()


BANNER_KEYS = ["banner1", "banner2", "bannerstatis"]

def tampilan_toko():
    """Pengaturan tampilan dari admin panel (web_settings), fallback config."""
    d = {}
    for k in BANNER_KEYS:
        d[k] = {"img": web_setting(k + "_img", ""),
                "aktif": web_setting(k + "_aktif", "1") != "0",
                "teks": web_setting(k + "_teks", "")}
    d["running_on"] = web_setting("running_on", "1") != "0"
    d["running_text_admin"] = web_setting("running_text", "")
    try: d["running_speed"] = max(5, min(120, int(web_setting("running_speed", "28"))))
    except Exception: d["running_speed"] = 28
    try: d["running_size"] = max(10, min(24, int(web_setting("running_size", "13"))))
    except Exception: d["running_size"] = 13
    d["channel_telegram_admin"] = web_setting("channel_telegram", "")
    d["channel_whatsapp_admin"] = web_setting("channel_whatsapp", "")
    d["bot_telegram_admin"] = web_setting("bot_telegram", "")
    return d

def _wib(iso):
    try:
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone(timedelta(hours=7))).strftime(
            "%d %b %Y %H:%M")
    except Exception:
        return iso[:16].replace("T", " ")

def kurs_usd():
    try:
        return float(web_setting("kurs_usd", "18750")) or 18750
    except ValueError:
        return 18750

def prodseller_client():
    return ProdSeller(CFG["prodseller_key"])

def supplier_client(sup):
    key = os.environ.get(sup.api_key_config) or getattr(C, sup.api_key_config, "") or ""
    return ProdSeller(key, base_url=sup.base_url)

def daftar_supplier():
    ws = WebSession()
    try:
        return ws.execute(select(Supplier).order_by(Supplier.name)).scalars().all()
    finally:
        ws.close()

def nama_normal(nama):
    return re.sub(r"[^a-z0-9]+", " ", (nama or "").lower()).strip()

GUIDE_TEMPLATES = {
    "akun": ("Panduan penggunaan:\n"
             "1. Buka aplikasi/situs resmi produk ini.\n"
             "2. Login memakai email dan kata sandi yang kamu terima.\n"
             "3. Jangan ganti email/kata sandi akun, garansi bisa hangus.\n"
             "4. Bila login gagal, hubungi admin dengan nomor invoice."),
    "key": ("Panduan penggunaan:\n"
            "1. Buka halaman redeem/aktivasi resmi produk ini.\n"
            "2. Masuk ke akunmu sendiri, lalu masukkan key yang kamu terima.\n"
            "3. Key hanya bisa dipakai sekali, jangan dibagikan."),
    "email": ("Panduan aktivasi email:\n"
              "1. Produk diaktifkan ke email yang kamu pakai saat membeli.\n"
              "2. Aktivasi manual oleh supplier, tunggu sampai status selesai.\n"
              "3. Cek inbox/spam emailmu untuk undangan atau konfirmasi.\n"
              "4. Bila lewat dari estimasi belum aktif, hubungi admin "
              "dengan nomor invoice."),
    "sharing": ("Panduan akun sharing/family:\n"
                "1. Login memakai akun yang kamu terima.\n"
                "2. Gunakan hanya profil/slot yang ditentukan.\n"
                "3. Jangan ganti kata sandi, PIN, atau keluarkan anggota lain.\n"
                "4. Bila profil penuh/terkunci, hubungi admin."),
}

def guide_jenis(sp):
    if sp.guide_template and sp.guide_template != "auto":
        return sp.guide_template
    nama = (sp.name or "").lower()
    if sp.requires_email:
        return "email"
    if any(k in nama for k in ("family", "sharing", "shared", "slot")):
        return "sharing"
    if any(k in nama for k in ("key", "redeem", "code", "lisensi", "license")):
        return "key"
    return "akun"

def panduan_produk(sp):
    if sp.guide_custom:
        return sp.guide_custom
    return GUIDE_TEMPLATES.get(guide_jenis(sp), GUIDE_TEMPLATES["akun"])

def deskripsi_produk(sp):
    return sp.description_custom or sp.description or ""

def supplier_harga(sp, kurs=None):
    """(modal_idr, harga_jual, untung) dari harga supplier + margin."""
    kurs = kurs or kurs_usd()
    modal = sp.price_usd * kurs
    if getattr(sp, "sell_price", 0):
        harga = int(sp.sell_price)
        return modal, harga, harga - modal
    if sp.margin_mode == "pct":
        harga = modal * (1 + sp.margin_value / 100)
    else:
        harga = modal + sp.margin_value
    harga = int(-(-harga // 100) * 100)  # bulat ke atas per Rp100
    return modal, harga, harga - modal

def supplier_stock_display(sp):
    stok = sp.stock
    if stok is None:
        return sp.stock_value if sp.in_stock else 0
    if sp.stock_mode == "diff":
        return max(0, stok - sp.stock_value)
    return min(stok, sp.stock_value)

def supplier_sync(slug=None):
    """Tarik katalog+stok supplier ke web.db. Return (jumlah, error)."""
    total, errors = 0, []
    for sup in daftar_supplier():
        if slug and sup.slug != slug:
            continue
        if not sup.enabled:
            continue
        client = supplier_client(sup)
        if not client.configured:
            errors.append(f"{sup.name}: API key belum diisi")
            continue
        try:
            products = client.products()
            bal = client.balance()
        except ProdSellerError as e:
            errors.append(f"{sup.name}: {e.message}")
            continue
        # Ambil stok DULU (jaringan), tulis DB satu transaksi pendek.
        stocks = {}
        for item in products:
            pid = str(item.get("id"))
            try:
                stocks[pid] = client.product(pid).get("stock")
            except ProdSellerError:
                stocks[pid] = None
        ws = WebSession()
        try:
            for item in products:
                sp = ws.get(SupplierProduct, (str(item.get("id")), sup.slug))
                if not sp:
                    sp = SupplierProduct(
                        supplier_slug=sup.slug,
                        supplier_id=str(item.get("id")),
                        margin_mode=web_setting("margin_default_mode", "rp"),
                        margin_value=float(web_setting("margin_default_value", "0") or 0),
                        stock_mode=web_setting("stock_default_mode", "cap"),
                        stock_value=int(web_setting("stock_default_value", "99") or 99))
                    ws.add(sp)
                sp.name = item.get("name") or sp.name
                sp.description = item.get("description") or ""
                sp.image_url = item.get("imageUrl") or ""
                sp.price_usd = float(item.get("price") or 0)
                sp.public_price_usd = float(item.get("publicPrice") or 0)
                sp.sold = int(item.get("sold") or 0)
                sp.in_stock = bool(item.get("inStock"))
                sp.requires_email = bool(item.get("requiresEmailActivation"))
                if stocks.get(sp.supplier_id) is not None:
                    sp.stock = stocks[sp.supplier_id]
            row = ws.get(Supplier, sup.slug)
            if row:
                row.balance_usdt = float(bal.get("balance") or 0)
                row.last_sync = datetime.now(timezone.utc).isoformat()
            ws.commit()
            total += len(products)
        finally:
            ws.close()
    set_setting("supplier_last_sync", datetime.now(timezone.utc).isoformat())
    set_setting("supplier_last_sync_count", total)
    return total, "; ".join(errors)

def supplier_apply(sp, s):
    """Aktif/nonaktif produk supplier -> produk toko di DB bot."""
    modal, harga, untung = supplier_harga(sp)
    if sp.local_product_id:
        prod = s.get(Product, sp.local_product_id)
    else:
        prod = None
    if not sp.enabled:
        if prod:
            prod.active = False
        return prod
    if not prod:
        prod = Product(sku=f"PS-{sp.supplier_id[:24]}", name=sp.name[:128],
                       description=sp.description, price=Decimal(harga),
                       type="digital", active=True)
        s.add(prod); s.flush()
        sp.local_product_id = prod.id
    if getattr(sp, "product_code", ""):
        bentrok = s.execute(select(Product).where(
            Product.code == sp.product_code,
            Product.id != prod.id)).scalar_one_or_none()
        if not bentrok:
            prod.code = sp.product_code
    prod.name = sp.name[:128]
    prod.description = (deskripsi_produk(sp) + "\n\n" + panduan_produk(sp)).strip()
    prod.price = Decimal(harga)
    prod.active = True
    prod.archived = False
    return prod

def supplier_fulfill(s, order):
    """Order lunas produk supplier -> beli ke supplier termurah.

    Kandidat: produk supplier aktif dengan nama sama (produk toko
    yang sama), diurut harga modal termurah, stok ada, balance
    cukup. Gagal -> fallback supplier berikutnya. Idempotency-Key
    = invoice per supplier, tercatat EXC Activity.
    """
    delivered = []
    ws = WebSession()
    try:
        for item in order.items:
            sp_main = ws.execute(select(SupplierProduct).where(
                SupplierProduct.local_product_id == item.product_id,
                SupplierProduct.enabled == True)).scalars().first()  # noqa
            if not sp_main:
                continue
            sudah = s.execute(select(StockItem).where(
                StockItem.locked_order_id == order.id,
                StockItem.product_id == item.product_id,
                StockItem.status == "SOLD")).scalars().all()
            if sudah:
                continue
            so = ws.get(SupplierOrder, order.invoice_no)
            if so and so.status == "delivered" and so.delivered_key:
                key = so.delivered_key
            else:
                key = ""
                kandidat = [sp for sp in ws.execute(
                    select(SupplierProduct).where(
                        SupplierProduct.enabled == True)).scalars()  # noqa
                    if nama_normal(sp.name) == nama_normal(sp_main.name)
                    and sp.in_stock
                    and (sp.stock is None or sp.stock >= item.qty)]
                kandidat.sort(key=lambda sp: sp.price_usd)
                if not kandidat:
                    kandidat = [sp_main]
                terakhir = ""
                for sp in kandidat:
                    sup = ws.get(Supplier, sp.supplier_slug)
                    if not sup or not sup.enabled:
                        continue
                    client = supplier_client(sup)
                    try:
                        bal = client.balance()
                        if float(bal.get("balance") or 0) < sp.price_usd * item.qty:
                            raise ProdSellerError(
                                402, f"Saldo {sup.name} tidak cukup.")
                        email = None
                        if sp.requires_email:
                            wu = ws.execute(select(WebUser).where(
                                WebUser.bot_user_id == order.user_id)).scalar_one_or_none()
                            email = wu.email if wu else None
                            if not email:
                                raise ProdSellerError(
                                    400, "Produk aktivasi email butuh email pembeli.")
                        resp = client.create_order(
                            sp.supplier_id, quantity=item.qty, email=email,
                            idempotency_key=f"{order.invoice_no}-{sup.slug}")
                    except ProdSellerError as e:
                        terakhir = f"{sup.name}: {e.message}"
                        notify_activity(order, "⚠️ Supplier gagal, fallback",
                                        "#supplier #fallback", terakhir)
                        continue
                    if not so:
                        so = SupplierOrder(invoice_no=order.invoice_no,
                                           supplier_id=sp.supplier_id)
                        ws.add(so)
                    so.supplier_id = sp.supplier_id
                    so.supplier_order_id = str(resp.get("orderId") or "")
                    so.status = str(resp.get("status") or "paid")
                    so.amount_usd = float(resp.get("amount") or 0)
                    keys = resp.get("deliveredKeys") or (
                        [resp["deliveredKey"]] if resp.get("deliveredKey") else [])
                    so.delivered_key = "\n".join(keys)
                    so.activation_instructions = str(
                        resp.get("activationInstructions") or "")
                    so.activation_instructions = str(
                        resp.get("activationInstructions") or "")
                    so.error = ""
                    ws.commit()
                    key = so.delivered_key
                    notify_activity(
                        order, "📦 Order supplier",
                        "#supplier",
                        f"{sp.name} via {sup.name} status {so.status} "
                        f"(${so.amount_usd:.2f})")
                    break
                if not key and terakhir:
                    if not so:
                        so = SupplierOrder(invoice_no=order.invoice_no,
                                           supplier_id=sp_main.supplier_id)
                        ws.add(so)
                    so.status = "failed"; so.error = terakhir[:512]
                    ws.commit()
                    notify_activity(order, "⚠️ Semua supplier gagal",
                                    "#supplier #gagal", terakhir)
                    continue
            if key:
                instruksi = ""
                if so and so.activation_instructions:
                    instruksi = "\n\nInstruksi aktivasi:\n" + so.activation_instructions
                panduan = "\n\n" + panduan_produk(sp_main)
                for payload in key.split("\n"):
                    if payload.strip():
                        s.add(StockItem(
                            product_id=item.product_id,
                            payload=payload.strip(),
                            checksum=hashlib.sha256(
                                payload.encode()).hexdigest(),
                            status="SOLD", locked_order_id=order.id))
                        delivered.append({"nama": item.product.name,
                                          "payload": payload.strip() + panduan + instruksi})
                s.commit()
    finally:
        ws.close()
    return delivered

@app.route("/admin")
def admin_lama():
    return redirect("/excrilz")

@app.route("/excrilz", methods=["GET", "POST"])
def admin_login():
    if session.get("admin_ok"):
        return redirect(url_for("admin_dash"))
    if request.method == "POST":
        user_ok = (request.form.get("username", "").strip().lower()
                   == CFG["admin_username"].lower())
        pass_ok = bool(CFG["admin_password"]) and secrets.compare_digest(
            request.form.get("password", ""), CFG["admin_password"])
        if user_ok and pass_ok:
            session["admin_ok"] = True
            return redirect(url_for("admin_dash"))
        flash("Username atau kata sandi salah.")
    return render_template("admin_login.html", username=CFG["admin_username"])

@app.route("/excrilz/keluar")
def admin_keluar():
    session.pop("admin_ok", None)
    return redirect(url_for("admin_login"))

@app.route("/excrilz/dashboard")
@admin_required
def admin_dash():
    s = Session(); ws = WebSession()
    try:
        orders = s.execute(select(Order).order_by(Order.id.desc())
                           .limit(10)).scalars().all()
        total_order = s.execute(select(func.count()).select_from(Order)).scalar() or 0
        menunggu = s.execute(select(func.count()).select_from(Order).where(
            Order.state == "WAITING_PAYMENT")).scalar() or 0
        penjualan = s.execute(select(func.coalesce(func.sum(Order.total), 0))
                              .where(Order.state == "COMPLETED")).scalar() or 0
        supplier_orders = ws.execute(select(SupplierOrder).order_by(
            SupplierOrder.created_at.desc()).limit(10)).scalars().all()
        balance = None; balance_error = ""
        client = prodseller_client()
        if client.configured:
            try:
                balance = client.balance()
            except ProdSellerError as e:
                balance_error = e.message
        else:
            balance_error = "API key ProdSeller belum diisi (excmenu Configuration)."
        return render_template(
            "admin_dashboard.html", orders=orders, total_order=total_order,
            menunggu=menunggu, penjualan=penjualan, balance=balance,
            balance_error=balance_error, supplier_orders=supplier_orders,
            saldo_rendah=(balance is not None and float(balance.get("balance") or 0)
                          < float(web_setting("saldo_min_usdt", "5") or 5)),
            saldo_min=web_setting("saldo_min_usdt", "5"),
            last_sync=web_setting("supplier_last_sync", ""),
            last_sync_wib=_wib(web_setting("supplier_last_sync", "")),
            kurs=kurs_usd(),
            kurs_mode=web_setting("kurs_mode", "auto"),
        tampilan=tampilan_toko(),
            kurs_sumber=web_setting("kurs_sumber", ""),
            kurs_updated_wib=_wib(web_setting("kurs_updated", "")),
            kurs_status=web_setting("kurs_status", ""),
            supplier_aktif=ws.execute(select(func.count()).select_from(
                SupplierProduct).where(SupplierProduct.enabled == True)).scalar() or 0,  # noqa
            belum_disortir=ws.execute(select(func.count()).select_from(
                SupplierProduct).where(SupplierProduct.enabled == False)).scalar() or 0,  # noqa
            stok_bermasalah=sum(
                1 for sp in ws.execute(select(SupplierProduct).where(
                    SupplierProduct.enabled == True)).scalars()  # noqa
                if not sp.in_stock or (sp.stock is not None and sp.stock <= 0)),
            suppliers=daftar_supplier())
    finally:
        s.close(); ws.close()

@app.route("/excrilz/pesanan")
@admin_required
def admin_pesanan():
    status = request.args.get("status", "")
    s = Session()
    try:
        stmt = select(Order).order_by(Order.id.desc()).limit(100)
        if status:
            stmt = stmt.where(Order.state == status)
        orders = s.execute(stmt).scalars().all()
        return render_template("admin_pesanan.html", orders=orders,
                               status=status)
    finally:
        s.close()

@app.route("/excrilz/produk")
@admin_required
def admin_produk():
    s = Session()
    try:
        products = s.execute(select(Product).where(Product.archived == False)  # noqa
                             .order_by(Product.name)).scalars().all()
        stok = {p.id: stock_count(s, p.id) for p in products}
        return render_template("admin_produk.html", products=products,
                               stok=stok)
    finally:
        s.close()

@app.route("/excrilz/supplier", methods=["GET", "POST"])
@admin_required
def admin_supplier():
    ws = WebSession(); s = Session()
    try:
        if request.method == "POST":
            aksi = request.form.get("aksi", "")
            if aksi == "sinkron":
                n, err = supplier_sync()
                flash(f"Sinkron selesai: {n} produk supplier." if not err
                      else f"Sinkron gagal: {err}")
                return redirect(url_for("admin_supplier"))
            sp = ws.get(SupplierProduct, (request.form.get("supplier_id", ""),
                                          request.form.get("supplier_slug", "prodseller")))
            if sp:
                sp.enabled = request.form.get("enabled") == "1"
                kode = "".join(c for c in request.form.get(
                    "product_code", "").upper() if c.isalnum())[:10]
                sp.product_code = kode
                modal, _h, _u = supplier_harga(sp)
                try:
                    harga_jual = int(float(request.form.get("harga_jual") or 0))
                except ValueError:
                    harga_jual = 0
                if harga_jual > 0:
                    sp.sell_price = harga_jual
                    sp.margin_mode = "rp"
                    sp.margin_value = harga_jual - modal
                else:
                    sp.sell_price = 0
                    sp.margin_mode = "pct" if request.form.get("margin_mode") == "pct" else "rp"
                    try:
                        sp.margin_value = float(request.form.get("margin_value") or 0)
                    except ValueError:
                        sp.margin_value = 0
                _modal, harga, _untung = supplier_harga(sp)
                sp.coret_mode = "persen" if request.form.get("coret_mode") == "persen" else "harga"
                try:
                    sp.coret_value = float(request.form.get("coret_value") or 0)
                except ValueError:
                    sp.coret_value = 0
                if sp.coret_value > 0:
                    sp.price_coret = int(round(
                        harga * (1 + sp.coret_value / 100)
                        if sp.coret_mode == "persen" else sp.coret_value))
                else:
                    sp.price_coret = int(request.form.get("price_coret") or 0)
                sp.stock_mode = "cap"
                sp.stock_value = max(0, int(request.form.get("stock_value") or 0))
                try:
                    urut = int(request.form.get("sort_order") or 0)
                except ValueError:
                    urut = 0
                if urut <= 0:
                    maks = ws.execute(select(func.max(
                        SupplierProduct.sort_order)).where(
                        SupplierProduct.enabled == True)).scalar() or 0  # noqa
                    urut = int(maks) + 1
                sp.sort_order = urut
                sp.description_custom = request.form.get(
                    "description_custom", "").strip()
                sp.guide_template = request.form.get(
                    "guide_template", "auto") or "auto"
                sp.guide_custom = request.form.get(
                    "guide_custom", "").strip()
                sp.description_custom = request.form.get(
                    "description_custom", "").strip()
                sp.guide_template = request.form.get(
                    "guide_template", "auto") or "auto"
                sp.guide_custom = request.form.get(
                    "guide_custom", "").strip()
                supplier_apply(sp, s)
                ws.commit(); s.commit()
                flash(f"{sp.name} tersimpan"
                      + (" dan aktif dijual." if sp.enabled else " (nonaktif)."))
            return redirect(url_for("admin_supplier"))
        q = request.args.get("q", "").strip().lower()
        f = request.args.get("f", "")
        items = ws.execute(select(SupplierProduct).order_by(
            SupplierProduct.sort_order, SupplierProduct.name)).scalars().all()
        if q:
            items = [sp for sp in items if q in sp.name.lower()]
        if f == "aktif":
            items = [sp for sp in items if sp.enabled]
        elif f == "nonaktif":
            items = [sp for sp in items if not sp.enabled]
        elif f == "email":
            items = [sp for sp in items if sp.requires_email]
        elif f == "habis":
            items = [sp for sp in items if not sp.in_stock]
        kurs = kurs_usd()
        rows = []
        for sp in items:
            modal, harga, untung = supplier_harga(sp, kurs)
            rows.append({"sp": sp, "modal": modal, "harga": harga,
                         "untung": untung,
                         "stok_tampil": supplier_stock_display(sp),
                         "diskon": (round((1 - harga / sp.price_coret) * 100)
                                    if sp.price_coret > harga else 0)})
        produk_ke = int(ws.execute(select(func.max(
            SupplierProduct.sort_order)).where(
            SupplierProduct.enabled == True)).scalar() or 0) + 1  # noqa
        return render_template("admin_supplier.html", rows=rows, kurs=kurs,
                               produk_ke=produk_ke,
                               q=q, f=f,
                               last_sync=web_setting("supplier_last_sync", ""),
                               configured=prodseller_client().configured)
    finally:
        ws.close(); s.close()


@app.route("/excrilz/voucher", methods=["GET","POST"])
@admin_required
def admin_voucher():
    s,ws=Session(),WebSession()
    try:
        if request.method=="POST":
            aksi=request.form.get("aksi","buat")
            if aksi=="buat":
                kode=(request.form.get("code") or "").strip().upper()
                if kode and not ws.execute(select(Voucher).where(Voucher.code==kode)).scalar_one_or_none():
                    exp=request.form.get("expires_at") or ""
                    ws.add(Voucher(code=kode, kind=request.form.get("kind","persen"),
                        value=max(0,int(request.form.get("value") or 0)),
                        product_id=(int(request.form["product_id"]) if request.form.get("product_id") else None),
                        quota=max(0,int(request.form.get("quota") or 0)),
                        expires_at=(datetime.fromisoformat(exp).replace(tzinfo=timezone.utc) if exp else None),
                        active=bool(request.form.get("active"))))
                    ws.commit(); flash("Voucher dibuat.")
                else: flash("Kode kosong atau sudah ada.")
            elif aksi in ("toggle","hapus"):
                v=ws.get(Voucher,int(request.form.get("id") or 0))
                if v:
                    if aksi=="toggle": v.active=not v.active
                    else: ws.delete(v)
                    ws.commit()
            return redirect(url_for("admin_voucher"))
        vouchers=ws.execute(select(Voucher).order_by(Voucher.id.desc())).scalars().all()
        for v in vouchers: v.terpakai=voucher_terpakai(s,v.code)
        produk=s.execute(select(Product).where(Product.active==True).order_by(Product.name)).scalars().all()
        return render_template("admin_voucher.html", vouchers=vouchers, produk=produk)
    finally: s.close(); ws.close()
@app.route("/excrilz/pengaturan", methods=["GET", "POST"])
@admin_required
def admin_pengaturan():
    if request.method == "POST":
        form = request.form.get("_form", "")
        if form == "tampilan":
            for k in BANNER_KEYS:
                set_setting(k + "_aktif", "1" if request.form.get(k + "_aktif") else "0")
                set_setting(k + "_teks", (request.form.get(k + "_teks") or "").strip()[:200])
                f = request.files.get(k + "_img")
                if f and f.filename:
                    ext = os.path.splitext(f.filename)[1].lower()
                    if ext in (".jpg", ".jpeg", ".png", ".webp"):
                        folder = os.path.join(BASE_DIR, "static", "uploads", "banners")
                        os.makedirs(folder, exist_ok=True)
                        fn = k + "-" + secrets.token_hex(4) + ext
                        f.save(os.path.join(folder, fn))
                        set_setting(k + "_img", fn)
                if request.form.get(k + "_hapus_img"):
                    set_setting(k + "_img", "")
            set_setting("running_on", "1" if request.form.get("running_on") else "0")
            set_setting("running_text", (request.form.get("running_text") or "").strip()[:400])
            set_setting("running_speed", (request.form.get("running_speed") or "28").strip())
            set_setting("running_size", (request.form.get("running_size") or "13").strip())
            set_setting("channel_telegram", (request.form.get("channel_telegram") or "").strip().lstrip("@")[:100])
            set_setting("channel_whatsapp", (request.form.get("channel_whatsapp") or "").strip()[:200])
            set_setting("bot_telegram", (request.form.get("bot_telegram") or "").strip().lstrip("@")[:100])
            flash("Tampilan toko tersimpan.")
            return redirect(url_for("admin_pengaturan"))
        for key in ("kurs_usd", "kurs_mode", "kurs_buffer_pct",
                    "margin_default_mode", "margin_default_value",
                    "stock_default_mode", "stock_default_value",
                    "saldo_min_usdt", "sync_interval_jam"):
            if key in request.form:
                set_setting(key, request.form.get(key, "").strip())
        flash("Pengaturan tersimpan.")
        return redirect(url_for("admin_pengaturan"))
    return render_template(
        "admin_pengaturan.html", kurs=kurs_usd(),
        username=CFG["admin_username"],
        prodseller_configured=prodseller_client().configured,
        margin_mode=web_setting("margin_default_mode", "rp"),
        margin_value=web_setting("margin_default_value", "0"),
        stock_mode=web_setting("stock_default_mode", "cap"),
        stock_value=web_setting("stock_default_value", "99"),
        saldo_min=web_setting("saldo_min_usdt", "5"),
        sync_jam=web_setting("sync_interval_jam", "6"),
        kurs_mode=web_setting("kurs_mode", "auto"),
        kurs_buffer=web_setting("kurs_buffer_pct", "1.5"),
        kurs_sumber=web_setting("kurs_sumber", ""),
        kurs_updated_wib=_wib(web_setting("kurs_updated", "")),
        last_sync=web_setting("supplier_last_sync", ""))



def kurs_fetch():
    """Ambil USDT/IDR terkini (CoinGecko). Return float atau None."""
    try:
        req = urllib.request.Request(
            "https://api.coingecko.com/api/v3/simple/price"
            "?ids=tether&vs_currencies=idr",
            headers={"User-Agent": "ExcellentStore/1.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode())
        nilai = float(data["tether"]["idr"])
        return nilai if nilai > 1000 else None
    except Exception:
        return None

def kurs_auto_update():
    """Mode otomatis: kurs = USDT/IDR + buffer %. Gagal -> kurs terakhir."""
    if web_setting("kurs_mode", "auto") != "auto":
        return None
    nilai = kurs_fetch()
    if not nilai:
        set_setting("kurs_status", "gagal ambil kurs, memakai kurs terakhir")
        return None
    try:
        buffer = float(web_setting("kurs_buffer_pct", "1.5") or 1.5)
    except ValueError:
        buffer = 1.5
    kurs = round(nilai * (1 + buffer / 100) / 50) * 50
    set_setting("kurs_usd", kurs)
    set_setting("kurs_sumber", f"USDT/IDR CoinGecko Rp{nilai:,.0f}")
    set_setting("kurs_updated", datetime.now(timezone.utc).isoformat())
    set_setting("kurs_status", "otomatis")
    ws, s = WebSession(), Session()
    try:
        for sp in ws.execute(select(SupplierProduct).where(
                SupplierProduct.enabled == True)).scalars():  # noqa
            supplier_apply(sp, s)
        ws.commit(); s.commit()
    except Exception:
        log.exception("hitung ulang harga supplier gagal")
    finally:
        ws.close(); s.close()
    return kurs

def _kurs_auto_loop():
    while True:
        try:
            kurs_auto_update()
        except Exception:
            log.exception("kurs otomatis gagal")
        time.sleep(3600)

threading.Thread(target=_kurs_auto_loop, daemon=True,
                 name="kurs-auto").start()

def _supplier_auto_sync():
    while True:
        try:
            jam = float(web_setting("sync_interval_jam", "6") or 6)
        except Exception:
            jam = 6
        time.sleep(max(1, jam) * 3600)
        try:
            supplier_sync()
        except Exception:
            log.exception("sinkron otomatis supplier gagal")

threading.Thread(target=_supplier_auto_sync, daemon=True,
                 name="supplier-auto-sync").start()

@app.route("/api/internal/supplier-fulfill/<invoice>", methods=["POST"])
def api_supplier_fulfill(invoice):
    token = CFG["gateway_token"]
    if not token or not secrets.compare_digest(
            request.headers.get("X-Internal-Token", ""), token):
        abort(403)
    s = Session()
    try:
        order = s.execute(select(Order).where(
            Order.invoice_no == invoice)).scalar_one_or_none()
        if not order:
            return jsonify(ok=False, error="order tidak ada"), 404
        delivered = supplier_fulfill(s, order)
        return jsonify(ok=bool(delivered), delivered=len(delivered))
    finally:
        s.close()

@app.route("/api/internal/supplier-sync", methods=["POST"])
def api_supplier_sync():
    if not CFG["gateway_token"] or not secrets.compare_digest(
            request.headers.get("X-Internal-Token", ""), CFG["gateway_token"]):
        abort(403)
    n, err = supplier_sync()
    return jsonify(ok=not err, produk=n, error=err)

@app.route("/api/internal/supplier-toggle/<int:pid>", methods=["POST"])
def api_supplier_toggle(pid):
    if not CFG["gateway_token"] or not secrets.compare_digest(
            request.headers.get("X-Internal-Token", ""), CFG["gateway_token"]):
        abort(403)
    ws, s = WebSession(), Session()
    try:
        sp = ws.execute(select(SupplierProduct).where(
            SupplierProduct.local_product_id == pid)).scalars().first()
        if not sp:
            return jsonify(ok=False), 404
        sp.enabled = not sp.enabled
        supplier_apply(sp, s)
        ws.commit(); s.commit()
        return jsonify(ok=True, enabled=sp.enabled)
    finally:
        ws.close(); s.close()

@app.route("/excrilz/siap-jual", methods=["GET", "POST"])
@admin_required
def admin_siap_jual():
    ws, s = WebSession(), Session()
    try:
        if request.method == "POST":
            sp = ws.get(SupplierProduct, (request.form.get("supplier_id", ""),
                                          request.form.get("supplier_slug", "prodseller")))
            aksi = request.form.get("aksi", "")
            if sp and aksi == "nonaktif":
                sp.enabled = False
                supplier_apply(sp, s)
                ws.commit(); s.commit()
                flash(f"{sp.name} dinonaktifkan dari toko.")
            elif sp and aksi in ("naik", "turun"):
                aktif = ws.execute(select(SupplierProduct).where(
                    SupplierProduct.enabled == True).order_by(  # noqa
                    SupplierProduct.sort_order, SupplierProduct.name)).scalars().all()
                for i, x in enumerate(aktif, 1):
                    x.sort_order = i
                idx = aktif.index(sp)
                j = idx - 1 if aksi == "naik" else idx + 1
                if 0 <= j < len(aktif):
                    aktif[idx].sort_order, aktif[j].sort_order = (
                        aktif[j].sort_order, aktif[idx].sort_order)
                ws.commit()
                flash(f"Urutan {sp.name} diubah.")
            return redirect(url_for("admin_siap_jual"))
        kurs = kurs_usd()
        rows = []
        for prod in s.execute(select(Product).where(
                Product.active == True, Product.archived == False)  # noqa
                .order_by(Product.name)).scalars():
            lokal = stock_count(s, prod.id)
            kandidat = [sp for sp in ws.execute(select(SupplierProduct).where(
                SupplierProduct.local_product_id == prod.id,
                SupplierProduct.enabled == True)).scalars()]  # noqa
            kandidat.sort(key=lambda sp: sp.price_usd)
            termurah = kandidat[0] if kandidat else None
            status = "siap"
            if lokal <= 0:
                status = "habis"
            modal = harga = untung = 0
            if termurah:
                modal, harga, untung = supplier_harga(termurah, kurs)
                sup = ws.get(Supplier, termurah.supplier_slug)
                if sup and sup.balance_usdt is not None and \
                        sup.balance_usdt < termurah.price_usd:
                    status = "saldo kurang"
                elif termurah.in_stock:
                    status = "siap"
            rows.append({"prod": prod, "stok": lokal, "sp": termurah,
                         "status": status, "modal": modal,
                         "harga": harga or int(prod.price or 0),
                         "untung": untung,
                         "terjual": int(prod.sold_seq or 0)})
        q = request.args.get("q", "").strip().lower()
        if q:
            rows = [r for r in rows if q in r["prod"].name.lower()]
        urut = request.args.get("urut", "urutan")
        arah = request.args.get("arah", "naik")
        kunci = {
            "harga": lambda r: r["harga"], "modal": lambda r: r["modal"],
            "untung": lambda r: r["untung"], "stok": lambda r: r["stok"],
            "terjual": lambda r: r["terjual"],
            "nama": lambda r: r["prod"].name.lower(),
            "urutan": lambda r: (r["sp"].sort_order if r["sp"] else 9999),
        }.get(urut, lambda r: (r["sp"].sort_order if r["sp"] else 9999))
        rows.sort(key=kunci, reverse=(arah == "turun"))
        return render_template("admin_siap_jual.html", rows=rows, kurs=kurs,
                               q=q, urut=urut, arah=arah)
    finally:
        ws.close(); s.close()

@app.route("/excrilz/suppliers", methods=["GET", "POST"])
@admin_required
def admin_suppliers():
    ws = WebSession()
    try:
        if request.method == "POST":
            aksi = request.form.get("aksi", "")
            if aksi == "tambah":
                slug = re.sub(r"[^a-z0-9-]", "-",
                              request.form.get("slug", "").strip().lower())
                if slug and not ws.get(Supplier, slug):
                    ws.add(Supplier(
                        slug=slug,
                        name=request.form.get("name", slug).strip() or slug,
                        base_url=request.form.get("base_url", "").strip()
                        or "https://prodseller.com/v1",
                        api_key_config=re.sub(
                            r"[^A-Z0-9_]", "_",
                            request.form.get("api_key_config", "").strip().upper())
                        or "PRODSELLER_API_KEY"))
                    ws.commit()
                    flash("Supplier ditambah. Isi API key-nya lewat "
                          "excmenu Configuration.")
            elif aksi == "toggle":
                sup = ws.get(Supplier, request.form.get("slug", ""))
                if sup:
                    sup.enabled = not sup.enabled
                    ws.commit()
            elif aksi == "sinkron":
                n, err = supplier_sync(request.form.get("slug") or None)
                flash(f"Sinkron selesai: {n} produk." if not err
                      else f"Sinkron: {n} produk. {err}")
            return redirect(url_for("admin_suppliers"))
        rows = []
        for sup in daftar_supplier():
            rows.append({
                "sup": sup,
                "configured": supplier_client(sup).configured,
                "produk": ws.execute(select(func.count()).select_from(
                    SupplierProduct).where(
                    SupplierProduct.supplier_slug == sup.slug)).scalar() or 0,
                "aktif": ws.execute(select(func.count()).select_from(
                    SupplierProduct).where(
                    SupplierProduct.supplier_slug == sup.slug,
                    SupplierProduct.enabled == True)).scalar() or 0})  # noqa
        return render_template("admin_suppliers.html", rows=rows)
    finally:
        ws.close()

@app.route("/excrilz/perbandingan")
@admin_required
def admin_perbandingan():
    ws = WebSession()
    try:
        grup = {}
        for sp in ws.execute(select(SupplierProduct)).scalars():
            grup.setdefault(nama_normal(sp.name), []).append(sp)
        rows = []
        for nama, items in sorted(grup.items()):
            if len(items) < 2:
                continue
            items.sort(key=lambda sp: sp.price_usd)
            rows.append({"nama": items[0].name, "daftar": items,
                         "termurah": items[0].supplier_slug})
        return render_template("admin_perbandingan.html", rows=rows)
    finally:
        ws.close()

@app.route("/excrilz/logo")
def admin_logo():
    if not session.get("admin_ok"): return redirect(url_for("admin_login"))
    s = Session()
    try:
        products = s.execute(select(Product).where(Product.archived == False)  # noqa
                             .order_by(Product.name)).scalars().all()
        return render_template("admin_logo.html", products=products, logos=logo_map())
    finally: s.close()

@app.route("/excrilz/logo/<int:pid>", methods=["POST"])
def admin_logo_upload(pid):
    if not session.get("admin_ok"): abort(403)
    f = request.files.get("logo")
    if not f or not f.filename:
        flash("Pilih file logo dulu."); return redirect(url_for("admin_logo"))
    ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
    data = f.read(2 * 1024 * 1024 + 1)
    if ext not in LOGO_EXT:
        flash("Format logo harus png, jpg, webp, atau svg."); return redirect(url_for("admin_logo"))
    if len(data) > 2 * 1024 * 1024:
        flash("Logo maksimal 2 MB."); return redirect(url_for("admin_logo"))
    if not _logo_valid(ext, data):
        flash("Isi file tidak cocok dengan formatnya, unggahan ditolak."); return redirect(url_for("admin_logo"))
    os.makedirs(LOGO_DIR, exist_ok=True)
    for lama in os.listdir(LOGO_DIR):
        if lama.startswith(f"product-{pid}."):
            os.remove(os.path.join(LOGO_DIR, lama))
    fn = f"product-{pid}.{ext}"
    with open(os.path.join(LOGO_DIR, fn), "wb") as out: out.write(data)
    ws = WebSession()
    try:
        row = ws.get(ProductLogo, pid)
        if row: row.filename = fn
        else: ws.add(ProductLogo(product_id=pid, filename=fn))
        ws.commit()
    finally: ws.close()
    flash("Logo produk tersimpan.")
    return redirect(url_for("admin_logo"))

@app.route("/excrilz/logo/<int:pid>/hapus", methods=["POST"])
def admin_logo_hapus(pid):
    if not session.get("admin_ok"): abort(403)
    ws = WebSession()
    try:
        row = ws.get(ProductLogo, pid)
        if row:
            path = os.path.join(LOGO_DIR, row.filename)
            if os.path.exists(path): os.remove(path)
            ws.delete(row); ws.commit()
    finally: ws.close()
    flash("Logo produk dihapus, kembali ke logo bawaan.")
    return redirect(url_for("admin_logo"))

# ---------- demo ----------
@app.route("/api/demo/bayar/<invoice>", methods=["POST"])
@login_required
def demo_bayar(invoice):
    if not DEMO_MODE: abort(403)
    s, ws = Session(), WebSession()
    try:
        o = own_order(s, ws, invoice)
        if o.state != "WAITING_PAYMENT": return jsonify(ok=False), 400
        if o.invoice: o.invoice.status = "PAID"
        o.state = "PAID"
        s.add(Payment(order_id=o.id, adapter="demo", state="PAID",
                      amount=o.invoice.unique_amount if o.invoice else o.total,
                      provider_ref=f"demo-{invoice}", note="simulasi demo"))
        s.commit(); deliver(s, o)
        return jsonify(ok=True, state=o.state)
    finally: s.close(); ws.close()

if __name__ == "__main__":
    print(f"DB aktif: {ACTIVE_DB} (demo={DEMO_MODE}) | web.db: {WEB_DB}")
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
