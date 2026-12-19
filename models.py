"""Model SQLAlchemy yang kompatibel dengan tabel SQLite ExcellentStoreBot.

Hanya memetakan kolom yang dipakai web. Nama tabel & kolom disamakan
dengan app/db/models.py milik bot agar bisa sharing satu file database.
"""
from __future__ import annotations
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (BigInteger, Boolean, DateTime, Float, ForeignKey,
                        Integer, Numeric, String, Text)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _now():
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sku: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    code: Mapped[str] = mapped_column(String(10), unique=True, nullable=True)
    sold_seq: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"), nullable=True)
    price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    type: Mapped[str] = mapped_column(String(32), nullable=False, default="digital")
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    category = relationship("Category", lazy="joined")

    @property
    def stock_count(self) -> int:
        return 0  # diisi via query terpisah agar ringan


class StockItem(Base):
    __tablename__ = "stock_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="AVAILABLE", nullable=False)
    locked_order_id: Mapped[int] = mapped_column(Integer, nullable=True)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tg_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    username: Mapped[str] = mapped_column(String(64), nullable=True)
    full_name: Mapped[str] = mapped_column(String(128), nullable=True)
    lang: Mapped[str] = mapped_column(String(8), default="id", nullable=False)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_no: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    state: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False)
    subtotal: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    total: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    coupon_code: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    discount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    pay_method: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    rate_locked: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    items = relationship("OrderItem", lazy="selectin", cascade="all, delete-orphan")
    invoice = relationship("Invoice", lazy="joined", uselist=False,
                           cascade="all, delete-orphan")


class OrderItem(Base):
    __tablename__ = "order_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    qty: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)

    product = relationship("Product", lazy="joined")


class Invoice(Base):
    __tablename__ = "invoices"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), unique=True, nullable=False)
    total: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    unique_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="OPEN", nullable=False)


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), nullable=False)
    adapter: Mapped[str] = mapped_column(String(24), nullable=False)
    state: Mapped[str] = mapped_column(String(24), default="RECEIVED", nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    provider_ref: Mapped[str] = mapped_column(String(128), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# ---- akun web (database web.db terpisah, BUKAN tabel bot) ----
class WebBase(DeclarativeBase):
    pass


class WebUser(WebBase):
    __tablename__ = "web_users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    nama: Mapped[str] = mapped_column(String(128), nullable=False)
    kontak: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    # Nomor WhatsApp pembeli + izin kirim info produk ke WA.
    # Kolom ditambah otomatis ke web.db lama saat web jalan (lihat app.py).
    wa_number: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    wa_opt_in: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    username: Mapped[str] = mapped_column(String(32), unique=True, nullable=True)
    lang: Mapped[str] = mapped_column(String(8), default="id", nullable=False)
    avatar: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    bot_user_id: Mapped[int] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class WebEvent(WebBase):
    """Event akun web (order dibuat/dibatalkan/dll) untuk Riwayat.
    Di web.db; riwayat juga digabung dari orders/payments DB bot."""
    __tablename__ = "web_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    web_user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    invoice_no: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    text: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ProductLogo(WebBase):
    """Logo unggahan admin per produk bot. Di web.db agar skema DB bot
    tidak diubah. File fisik di static/uploads/logos/product-<id>.<ext>."""
    __tablename__ = "product_logos"
    product_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    filename: Mapped[str] = mapped_column(String(128), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class WebQris(WebBase):
    """QRIS dinamis dari GoPay gateway per invoice web. Di web.db agar
    skema DB bot tidak diubah. Poller gateway yang mendeteksi bayar,
    callback gateway -> bot yang melunasi order."""
    __tablename__ = "web_qris"
    invoice_no: Mapped[str] = mapped_column(String(32), primary_key=True)
    qris_string: Mapped[str] = mapped_column(String(1024), default="", nullable=False)
    final_amount: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class SupplierProduct(WebBase):
    """Produk supplier ProdSeller yang disortir admin untuk dijual.
    Di web.db; produk toko dibuat di DB bot saat diaktifkan."""
    __tablename__ = "supplier_products"
    supplier_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    supplier_slug: Mapped[str] = mapped_column(String(32), default="prodseller", primary_key=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    description: Mapped[str] = mapped_column(String(1024), default="", nullable=False)
    image_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    price_usd: Mapped[float] = mapped_column(Float, default=0, nullable=False)
    public_price_usd: Mapped[float] = mapped_column(Float, default=0, nullable=False)
    stock: Mapped[int] = mapped_column(Integer, nullable=True)
    in_stock: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sold: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    requires_email: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Pengaturan admin:
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    margin_mode: Mapped[str] = mapped_column(String(8), default="rp", nullable=False)
    margin_value: Mapped[float] = mapped_column(Float, default=0, nullable=False)
    price_coret: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    stock_mode: Mapped[str] = mapped_column(String(8), default="cap", nullable=False)
    stock_value: Mapped[int] = mapped_column(Integer, default=99, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    description_custom: Mapped[str] = mapped_column(Text, default="", nullable=False)
    guide_template: Mapped[str] = mapped_column(String(32), default="auto", nullable=False)
    guide_custom: Mapped[str] = mapped_column(Text, default="", nullable=False)
    product_code: Mapped[str] = mapped_column(String(10), default="", nullable=False)
    sell_price: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    coret_mode: Mapped[str] = mapped_column(String(8), default="harga", nullable=False)
    coret_value: Mapped[float] = mapped_column(Float, default=0, nullable=False)
    local_product_id: Mapped[int] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class SupplierOrder(WebBase):
    """Order ke ProdSeller per invoice web. Idempotency-Key = invoice,
    jadi retry tidak pernah menagih saldo dua kali."""
    __tablename__ = "supplier_orders"
    invoice_no: Mapped[str] = mapped_column(String(32), primary_key=True)
    supplier_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    supplier_order_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    amount_usd: Mapped[float] = mapped_column(Float, default=0, nullable=False)
    delivered_key: Mapped[str] = mapped_column(String(2048), default="", nullable=False)
    error: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class WebSetting(WebBase):
    """Pengaturan admin web (kurs USD, dsb) di web.db."""
    __tablename__ = "web_settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), default="", nullable=False)


class Supplier(WebBase):
    """Supplier produk digital. API key TIDAK disimpan di sini:
    hanya nama variabel config STB (diisi via excmenu Configuration)."""
    __tablename__ = "suppliers"
    slug: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    base_url: Mapped[str] = mapped_column(String(255), default="https://prodseller.com/v1", nullable=False)
    api_key_config: Mapped[str] = mapped_column(String(64), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    balance_usdt: Mapped[float] = mapped_column(Float, nullable=True)
    last_sync: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class PasswordReset(WebBase):
    """OTP reset sandi: hanya hash, kedaluwarsa, maks percobaan."""
    __tablename__ = "password_resets"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    web_user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    otp_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class WaPending(WebBase):
    """Antrean notifikasi WA bila gateway belum dikonfigurasi."""
    __tablename__ = "wa_pending"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    web_user_id: Mapped[int] = mapped_column(Integer, nullable=True)
    nomor: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    invoice_no: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    kind: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

class Voucher(WebBase):
    """Kode voucher admin. Terpakai dihitung dari orders lunas."""
    __tablename__ = "vouchers"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(8), default="persen", nullable=False)
    value: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    product_id: Mapped[int] = mapped_column(Integer, nullable=True)
    quota: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
