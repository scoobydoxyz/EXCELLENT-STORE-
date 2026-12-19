# Update Excellent Store Web di STB (tanpa menimpa config & data)

## Update 17 Des 2026: menu PP, EWALLET/BANK dari DB bot, beranda lengkap
- Menu PP/avatar tampil utuh di bawah header, 6 item berbaris 3 kolom
  (Dashboard, Pesanan Saya, Produk Saya, Riwayat, Pengaturan, Keluar)
  di Android dan desktop — tidak lagi terpotong tinggal Keluar.
- EWALLET/BANK dibaca langsung dari database bot (kv pay.accounts,
  saklar besar pay.bank, DANA lama pay.dana — cermin halaman bayar bot):
  hanya yang aktif, label/nomor/pemilik dalam kurung/catatan + tombol
  salin, nominal unik persis. Config ACCOUNTS hanya cadangan demo.
- Asisten Otong default mini saat dibuka; tombol expand baru fullscreen.
- Beranda lengkap: banner, strip keunggulan, Kategori Produk Digital,
  Produk Terlaris, Produk Terbaru, Semua Produk, Saluran Resmi, dan
  footer Marketplace / Komunitas & Penjual / Bantuan / Regulasi /
  Media Sosial + metode pembayaran yang benar-benar aktif (QRIS +
  e-wallet/bank aktif dari DB bot). Halaman bantuan: cara transaksi,
  cara pembayaran, FAQ, syarat, privasi, refund, garansi.
- Tombol Chat Penjual terlihat di HP dan desktop; elemen sedikit
  dikecilkan (ringkas) di kedua ukuran, target ketuk tetap >=40px.
- install.sh tidak lagi menghapus static/uploads/logos dan ikut
  menyalin qr_frame.py.
- Terverifikasi lokal mode demo 17 Des 2026: 51/51 pemeriksaan alur
  (beranda, daftar, menu PP 390+1280, asisten mini->fullscreen, detail,
  checkout 2 metode, bayar EWALLET/BANK+QRIS, profil, 7 halaman
  bantuan, tanpa overflow/pageerror) + 6/6 varian parsing rekening DB.


## Update terbaru: audit kerapian HP + desktop
- HP 360-430px: header tidak kepotong (ikon keranjang header disembunyikan
  karena sudah ada di navigasi bawah, Masuk/Daftar/profil tetap tampil),
  satu tombol melayang asisten saja (chat penjual tetap di footer),
  tombol beli lengket tidak tertutup asisten/toast, kartu produk, keranjang,
  checkout, bayar, dashboard semua tab, detail pesanan, admin dan logo
  tidak overflow untuk nama/email/invoice/nominal panjang.
- Label status dan istilah pesanan Bahasa Indonesia konsisten (termasuk
  admin dan riwayat), tanggal pembayaran/produk tampil WIB, keadaan kosong
  katalog/checkout/riwayat/admin rapi, tema terang kontrasnya diperbaiki,
  fokus keyboard dan efek tekan/hover ditambah.
- Halaman bayar pesanan yang sudah dibatalkan tidak lagi menampilkan QRIS,
  dan badge keranjang navigasi bawah ikut terupdate tanpa muat ulang.
- Terverifikasi runtime di demo lokal 15 Des 2026: alur daftar (centang
  WhatsApp) -> keranjang -> checkout -> bayar QRIS/EWALLET-BANK -> batal
  (stok kembali) dan lunas simulasi -> Produk Saya -> Riwayat lulus
  47/47 pemeriksaan; 71 pemeriksaan overflow halaman x lebar
  (360/390/430px + desktop) bersih, termasuk dashboard semua tab,
  detail pesanan, admin + logo, asisten, dan tema terang.

## Update terbaru: QRIS ringan, profil jelas, WhatsApp, tombol kembali
- **QRIS tidak loading lama lagi**: tampilan halaman bayar memakai JPEG
  900px (~120 KB, dari PNG penuh ~945 KB) yang di-render duluan saat order
  dibuat, dengan skeleton "Menyiapkan QRIS…" selama gambar dimuat.
  Tombol **Unduh QRIS** tetap PNG resolusi penuh 1818x2560.
- **Profil pengguna jelas**: sesudah login, header menampilkan avatar +
  nama (di HP juga, tidak hilang lagi); ketuk untuk menu Dashboard,
  Pesanan Saya, Produk Saya, Riwayat, Pengaturan, Keluar. Navigasi bawah
  HP: Beranda / Keranjang / Pesanan / Profil.
- **Barang terkirim** selalu masuk **Profil > Produk Saya** (ditegaskan di
  dashboard, detail pesanan, dan sesudah lunas pembeli diarahkan ke sana).
  Riwayat pembelian ada di tab **Riwayat**.
- **WhatsApp**: saat daftar ada nomor WA + centang "Kirim info produk yang
  saya beli ke WhatsApp saya" (juga bisa diubah di Pengaturan dan saat
  checkout). Jujur: tanpa WA gateway resmi, web tidak bisa mengirim
  otomatis dari nomor toko — pembeli menekan tombol **Kirim ke WhatsApp
  Saya** di Produk Saya/detail pesanan (wa.me ke nomornya sendiri, berisi
  nama produk, invoice, tautan Produk Saya; password produk tidak ikut).
  Bila admin punya WA gateway, isi `WA_GATEWAY_URL` (+ `WA_GATEWAY_TOKEN`)
  di config.py STB: info produk terkirim otomatis POST JSON saat lunas,
  hanya untuk pembeli yang mencentang. `WA_INCLUDE_PAYLOAD = True` hanya
  bila Rahmad mengizinkan detail akun ikut teks WA.
- **Tombol kembali 1 level** di semua halaman dalam dengan label tujuan
  yang benar (bayar -> Detail Pesanan, checkout -> Keranjang/katalog,
  detail produk -> katalog, keranjang/profil/daftar -> katalog,
  detail pesanan -> Pesanan Saya).
- Kolom WhatsApp di `web.db` lama ditambah otomatis saat web jalan;
  akun yang sudah ada tidak hilang.


Paket ini memperbarui: **dashboard pembeli ala marketplace** (Ringkasan,
Pesanan Saya ber-filter status, Produk Saya sebagai kartu akun AI dengan
salin per baris, Riwayat transaksi, Pengaturan Akun ganti nama/kontak/
kata sandi), **detail pesanan dengan timeline**, **batalkan order** dari
detail pesanan & halaman bayar (stok dilepas, notifikasi EXC Activity
ORDER DIBATALKAN oleh pembeli), checkout dua kolom ala marketplace,
navigasi bawah HP (Beranda/Keranjang/Pesanan/Profil), **frame QRIS sama
persis dengan bot** + tombol **Unduh QRIS**, Beli Sekarang + detail produk,
keranjang, logo aplikasi + menu **Logo Produk** admin, notifikasi order
web ke **EXC Activity**, keamanan (CSRF, header, cookie sesi), hitung
mundur kedaluwarsa, polling hemat, favicon/meta, dan cache aset.
Tabel `web_events` baru di `web.db` dibuat otomatis saat web jalan
(untuk Riwayat); skema database bot tidak diubah.

Yang TIDAK ditimpa saat update: `config.py` (QRIS, akun, secret),
`web.db` (akun web + pemetaan logo), `venv`, dan folder
`static/uploads/logos/` (logo unggahan admin). Folder uploads dibuat
otomatis bila belum ada dan harus dipertahankan.

## Langkah update di STB (satu per satu)
1. Kirim `excellent-web-deploy.tar.gz` baru ke folder Download STB.
2. `cd ~/Download`
3. `tar xzf excellent-web-deploy.tar.gz`
4. `cd excellent-web-deploy`
5. Salin file aplikasi saja ke folder web yang sudah jalan:
   `cp app.py models.py qris.py qr_frame.py requirements.txt ~/excellent-web/`
6. `cp -r templates static ~/excellent-web/`  (folder uploads di dalam
   static tujuan tidak terhapus oleh perintah ini)
7. Pasang dependensi (termasuk Pillow untuk frame QRIS):
   `~/excellent-web/venv/bin/pip install -r ~/excellent-web/requirements.txt`
8. `sudo systemctl restart excellent-web`
9. `systemctl is-active excellent-web`  (harus: active)
10. Buka `http://192.168.100.112:5000` dari HP, cek katalog, detail produk,
    Beli Sekarang, keranjang, checkout, frame QRIS + **Unduh QRIS**, lalu
    masuk akun dan cek dashboard: Ringkasan, Pesanan Saya, detail pesanan,
    tombol **Batalkan Order** pada order menunggu, Produk Saya, Riwayat,
    dan Pengaturan Akun.

## Admin: tambah logo produk
1. Buka `http://192.168.100.112:5000/admin`, masuk dengan password admin
   dari config (yang tampil sekali saat install).
2. Ketuk **Logo Produk**.
3. Pilih produk, pilih file logo (png/jpg/webp/svg aman, maks 2 MB),
   ketuk **Unggah Logo**. Pratinjau langsung tampil di daftar itu.
4. Ganti: unggah lagi file baru. Hapus: ketuk **Hapus**, tampilan kembali
   ke logo bawaan dari nama aplikasi.

## Notifikasi EXC Activity
Agar order web masuk channel EXC Activity, isi di
`~/excellent-web/config.py` langsung di STB (jangan lewat chat):

    EXC_ACTIVITY_BOT_TOKEN = "<token bot pengirim>"
    EXC_ACTIVITY_CHAT_ID = "-1004475402660"
    WEB_PUBLIC_URL = ""   # isi URL publik web bila ada, untuk tombol Buka Order

Lalu `sudo systemctl restart excellent-web`. Bot pengirim harus sudah
jadi admin/anggota channel EXC Activity. Token kosong = notifikasi
nonaktif; kegagalan kirim hanya dicatat di log, checkout tetap jalan.
Notifikasi terkirim saat order dibuat, saat lunas/produk terkirim, dan
saat order kedaluwarsa/dibatalkan, format sama log bot.

## Rollback
`sudo systemctl disable --now excellent-web` menghentikan web saja;
bot, gateway, funnel, dan database bot tidak terpengaruh.
