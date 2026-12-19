"""Render bingkai QRIS "EXCELLENT STORE" — SAMA PERSIS dengan bot.

Diadaptasi dari ExcellentStoreBot app/gopay/qr_frame.py:
Template : static/qris-frame.png (1818x2560 px, kotak QR kosong, tanpa NMID;
           salinan assets/qris/frame.png milik bot)
Font     : static/OpenSans-Regular.ttf (font yang sama dengan bot;
           fallback font sistem)
QR ditempel di area yang sama, NMID diambil dari string QRIS, nominal
ditulis di ruang yang sama seperti bot.
"""
import io
import os

from PIL import Image, ImageDraw, ImageFont

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(BASE_DIR, "static", "qris-frame.png")
FONT_CANDIDATES = [
    os.path.join(BASE_DIR, "static", "OpenSans-Regular.ttf"),
    "/usr/share/fonts/truetype/open-sans/OpenSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]

# Area QR di template (px): kiri-atas + ukuran persegi — sama dengan bot
AREA_X, AREA_Y, AREA_SIZE = 471, 892, 880
# Teks NMID: titik tengah, ukuran font, warna, lebar maksimum — sama bot
NMID_CX, NMID_CY, NMID_FONT_PX, NMID_COLOR = 909, 602, 87, (62, 62, 62)
NMID_MAX_W = 890
# Nominal di antara bawah kotak QR dan "SATU QRIS UNTUK SEMUA" — sama bot
AMOUNT_CX, AMOUNT_CY, AMOUNT_FONT_PX, AMOUNT_COLOR = 909, 1838, 84, (20, 20, 20)
AMOUNT_MAX_W = 1000


def _tlv(s):
    out, i = {}, 0
    while i + 4 <= len(s):
        tag, ln = s[i:i + 2], int(s[i + 2:i + 4])
        out[tag] = s[i + 4:i + 4 + ln]
        i += 4 + ln
    return out


def parse_nmid(qr_string):
    """Ambil NMID dari qr_string QRIS (EMV TLV, tag 26-51, sub-tag 02)."""
    try:
        root = _tlv(qr_string)
    except ValueError:
        return None
    for t in range(26, 52):
        sub = _tlv(root.get(f"{t:02d}", ""))
        if sub.get("00", "").upper().startswith("ID.CO.QRIS") and sub.get("02"):
            return sub["02"]
    return None


def _font(text, size0=NMID_FONT_PX, max_w=NMID_MAX_W):
    for p in FONT_CANDIDATES:
        try:
            size = size0
            f = ImageFont.truetype(p, size)
            while f.getlength(text) > max_w and size > 20:
                size -= 1
                f = ImageFont.truetype(p, size)
            return f
        except OSError:
            continue
    return ImageFont.load_default()


def rupiah(v):
    return "Rp " + f"{int(v):,}".replace(",", ".")


def render_qris_image(qr_string, amount=None):
    """Gambar PIL bingkai bot + QR dinamis + NMID (+ nominal), 1818x2560."""
    import qrcode
    from qrcode.constants import ERROR_CORRECT_M

    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, border=0, box_size=1)
    qr.add_data(qr_string)
    qr.make(fit=True)
    modules = qr.modules_count

    # Skala bilangan bulat agar tiap modul tajam (tidak blur) → mudah discan
    scale = max(AREA_SIZE // modules, 1)
    side = modules * scale
    qr_img = (qr.make_image(fill_color="black", back_color="white")
                .convert("RGB").resize((side, side), Image.NEAREST))

    base = Image.open(TEMPLATE).convert("RGB")
    off = max((AREA_SIZE - side) // 2, 0)
    base.paste(qr_img, (AREA_X + off, AREA_Y + off))

    nmid = parse_nmid(qr_string)
    if nmid:
        label = f"NMID : {nmid}"
        ImageDraw.Draw(base).text((NMID_CX, NMID_CY), label, font=_font(label),
                                  fill=NMID_COLOR, anchor="mm")

    if amount:
        label = rupiah(amount)
        ImageDraw.Draw(base).text((AMOUNT_CX, AMOUNT_CY), label,
                                  font=_font(label, AMOUNT_FONT_PX, AMOUNT_MAX_W),
                                  fill=AMOUNT_COLOR, anchor="mm")

    return base


def render_qris(qr_string, amount=None):
    """PNG resolusi penuh 1818x2560 — untuk tombol Unduh QRIS."""
    buf = io.BytesIO()
    render_qris_image(qr_string, amount).save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def render_qris_preview(qr_string, amount=None, width=900):
    """JPEG ringan untuk TAMPILAN halaman bayar (target <250 KB).

    Frame penuh PNG ~945 KB bikin kotak kosong lama di HP; versi 900px
    JPEG kualitas 82 tetap tajam untuk discan dari layar, jauh lebih
    cepat dimuat. Unduhan tetap PNG resolusi penuh."""
    img = render_qris_image(qr_string, amount)
    h = round(img.height * width / img.width)
    img = img.resize((width, h), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=82, optimize=True, progressive=True)
    return buf.getvalue()
