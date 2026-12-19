# Salin jadi config.py DI STB SAJA (install.sh membuatnya otomatis).
# Jangan pernah commit/kirim config.py asli ke mana pun.
DB_PATH = ""            # path SQLite bot, mis. /home/user/EXC-BUSINESS/data/bot.db ; kosong = mode demo
WEB_DB_PATH = ""        # kosong = web.db di folder aplikasi (akun web)
SECRET_KEY = "digenerate-otomatis-oleh-install"
ADMIN_PASSWORD = "digenerate-otomatis-oleh-install"

# Pembayaran HANYA 2 opsi: QRIS dan EWALLET/BANK.
MERCHANT_NAME = "Excellent Store"   # tampil di frame QRIS
STATIC_QRIS = ""        # string QRIS statis toko (GoPay/DANA Bisnis); kosong = QRIS tidak tampil
ACCOUNTS = [            # CADANGAN saja: daftar EWALLET/BANK utama dibaca dari DB bot (kv pay.accounts); ini hanya dipakai bila DB bot tidak terbaca/demo
    # {"nama": "DANA / GoPay / ShopeePay", "nomor": "08xxxxxxxxxx",
    #  "pemilik": "Nama Pemilik", "jenis": "ewallet"},
    # {"nama": "SeaBank", "nomor": "901xxxxxxxxx",
    #  "pemilik": "Nama Pemilik", "jenis": "bank"},
]

NOTIFY_ENABLED = False  # JANGAN aktifkan tanpa keputusan Rahmad (jalur notifikasi bot tetap utama)
NOTIFY_SECRET = ""
ORDER_EXPIRY_MINUTES = 15
TOLERANCE_RUPIAH = 0
CS_TELEGRAM = "excrilz"

# Notifikasi order web ke channel Telegram EXC Activity.
# Token bot pengirim diisi LANGSUNG di config.py di STB (jangan lewat chat).
# Kosong = notifikasi nonaktif. Gagal kirim tidak menggagalkan checkout.
EXC_ACTIVITY_BOT_TOKEN = ""
EXC_ACTIVITY_CHAT_ID = "-1004475402660"
WEB_PUBLIC_URL = ""     # mis. https://armbian.taile9b9d5.ts.net/toko ; kosong = tanpa tombol Buka Order

# WhatsApp pembeli.
# Tanpa WA gateway resmi, web TIDAK bisa mengirim otomatis dari nomor toko.
# Pembeli tetap bisa menekan tombol "Kirim ke WhatsApp Saya" (wa.me ke
# nomornya sendiri) di Produk Saya / detail pesanan — berisi nama produk,
# invoice, dan tautan Produk Saya. Password produk TIDAK ikut terkirim
# kecuali WA_INCLUDE_PAYLOAD = True.
# Bila admin punya WA gateway sendiri, isi URL-nya: web akan POST JSON
# {"to": "62...", "message": "...", "invoice": "...", "products": "..."}
# saat produk terkirim, hanya untuk pembeli yang mencentang izin WA.
# Kosong = kirim otomatis nonaktif; gagal kirim tidak mengganggu order.
WA_GATEWAY_URL = ""
WA_GATEWAY_TOKEN = ""
WA_INCLUDE_PAYLOAD = False

GATEWAY_TOKEN_FILE = ""        # mis. /home/excrilz/EXC-BUSINESS/store-bot/secrets.json (key gateway_gopay_token)

GATEWAY_URL = ""               # mis. http://127.0.0.1:3002 ; kosong = QRIS statis saja
EXC_ACTIVITY_TOKEN_FILE = ""   # file secrets bot berisi bot_token (alternatif EXC_ACTIVITY_BOT_TOKEN)

# OTP reset sandi via Gmail/SMTP (isi di config STB, jangan lewat chat).
# Kosong = OTP dibuat tapi tidak terkirim; pembeli diarahkan hubungi penjual.
SMTP_HOST = ""          # mis. smtp.gmail.com
SMTP_PORT = 587
SMTP_USER = ""          # alamat Gmail pengirim
SMTP_PASSWORD = ""      # App Password Gmail (bukan sandi akun)
SMTP_FROM = ""          # biasanya sama dengan SMTP_USER

# Saluran resmi home (kosong = tombol tidak tampil).
CS_WHATSAPP = "6285121310787"
CHANNEL_TELEGRAM = "https://t.me/excellentstoregroup"   # username channel tanpa @
CHANNEL_WHATSAPP = "https://whatsapp.com/channel/0029VbEMhr5C6ZviNljfXw0D"   # URL saluran WhatsApp
BOT_TELEGRAM = "excrilz"       # username bot toko tanpa @
PROMO_BANNER = ""       # teks banner promo home
RUNNING_TEXT = ""       # teks berjalan home; kosong = teks bawaan
