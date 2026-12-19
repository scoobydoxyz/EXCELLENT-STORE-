# Excellent Store Web — Deploy ke STB

Web toko tersambung database bot yang sama: katalog/stok/order/invoice di DB bot,
akun web di `web.db` terpisah. Checkout wajib daftar/masuk; produk terkirim
otomatis ke Profil > Produk Saya.

## Metode pembayaran (2 opsi saja)
Halaman checkout/bayar hanya menampilkan **QRIS** dan **EWALLET/BANK** —
tidak ada Binance/transfer terpisah. QRIS dinamis (nominal unik invoice)
ditampilkan dalam frame QRIS merah/putih berisi nama merchant
(`MERCHANT_NAME`), nominal, dan QR. EWALLET/BANK menampilkan daftar rekening/e-wallet AKTIF langsung dari
database bot (kv `pay.accounts`, saklar `pay.bank`, DANA lama `pay.dana`
— sama persis halaman bayar bot) format label, nomor, pemilik dalam
kurung, catatan bila ada, dengan tombol salin nomor; nominal unik harus
ditransfer persis. `ACCOUNTS` di config hanya cadangan bila DB bot
tidak terbaca. Pembeli bisa
berganti tab QRIS ↔ EWALLET/BANK di halaman bayar sebelum lunas;
`pay_method` tersimpan sebagai `qris` / `ewallet_bank`. Isi `STATIC_QRIS` di `config.py` langsung di STB (jangan lewat chat);
daftar EWALLET/BANK diatur dari menu admin bot seperti biasa.

## Keputusan pembayaran (aman)
Jalur notifikasi yang hidup TIDAK diubah: GoPay gateway/notifier tetap ke bot
(funnel → port 8080), maintenance mode tidak disentuh. Web membuat order +
invoice nominal unik di DB bot, lalu **memantau status invoice/order di DB**.
Begitu bot/gateway menandai lunas, web mengirim stok ke profil pembeli
(idempoten). Endpoint `/notify` web ada tapi **nonaktif default**
(`NOTIFY_ENABLED = False`) — aktifkan hanya bila Rahmad memutuskan notifikasi
diduplikasi ke web. Admin bisa menandai lunas manual di `/admin` bila perlu.

Syarat agar deteksi otomatis jalan: `STATIC_QRIS` di config = string QRIS
statis yang sama dengan yang dipantau gateway/notifier, dan bot/gateway
mencocokkan nominal unik invoice di DB yang sama. Bila ternyata bot tidak
mencocokkan invoice web, fallback: tandai lunas manual di `/admin`, atau
aktifkan `/notify` web + duplikasi kiriman notifier (keputusan Rahmad).

## Pasang di STB (satu per satu)
1. Kirim `excellent-web-deploy.tar.gz` ke STB, lalu:
   `tar xzf excellent-web-deploy.tar.gz && cd excellent-web-deploy`
2. `bash install.sh` — menyalin ke `~/excellent-web`, buat venv, deteksi DB
   bot di `~/EXC-BUSINESS` (file .db terbesar), generate secret + password
   admin (tampil sekali, catat), pasang systemd `excellent-web` port 5000,
   health check. Tidak menyentuh bot/gateway/funnel/crontab.
3. Cek hasil deteksi DB di output install. Bila salah/kosong, edit
   `~/excellent-web/config.py`: `DB_PATH` = path SQLite bot yang benar.
4. Isi `STATIC_QRIS` di config.py (string QRIS statis toko, tempel langsung
   di STB — jangan lewat chat). Lalu `sudo systemctl restart excellent-web`.
5. Cek dari LAN: `http://192.168.100.112:5000` — daftar akun uji, checkout
   produk termurah, bayar, pastikan produk masuk Profil > Produk Saya dan
   order di bot/DB berstatus selesai. **Uji nominal kecil dulu sebelum dibuka
   ke pembeli.**

## Funnel publik (opsional, manual — jangan otomatis)
Agar bisa dibuka dari internet lewat hostname yang sama, path `/toko`:
`tailscale funnel --bg --https=443 --set-path=/toko 5000`
PERINGATAN: sesudah menambah path, verifikasi `tailscale funnel status`
menunjukkan "Funnel on" dan path lama utuh semua (`/`, `/aset`, `/login`
sesuai yang ada) — `tailscale serve` bisa melepas AllowFunnel. Funnel
memotong prefix: aplikasi harus melayani `/toko/...` — saat ini web melayani
di root, jadi uji dulu; bila path tidak diteruskan utuh, pakai subdomain/
port terpisah atau sesuaikan `APPLICATION_ROOT`. Jangan sampai funnel bot
(notifikasi pembayaran) terganggu.

## Cek & rollback
- Status: `systemctl status excellent-web` · Log: `journalctl -u excellent-web -n 50`
- Health: `curl http://127.0.0.1:5000/health`
- Rollback/stop: `sudo systemctl disable --now excellent-web`
  (bot, gateway, funnel, crontab tidak terpengaruh; order web yang belum
  lunas akan kedaluwarsa dan kunci stoknya lepas saat halaman/status diakses,
  atau lepas manual: update stock_items set status='AVAILABLE',
  locked_order_id=NULL where status='LOCKED'.)
- Update versi: jalankan lagi `bash install.sh` dari paket baru;
  `config.py` dan `web.db` tidak ditimpa.

## Mode demo (uji lokal)
`python3 seed_demo.py && python3 app.py` → http://127.0.0.1:5000
(DB_PATH kosong = demo, ada tombol Simulasi Bayar).

## Clone dari GitHub
Sesudah clone, pulihkan aset biner sekali: `python3 restore_assets.py` lalu ikuti langkah pasang di atas. `config.py`, database, dan rahasia tidak ada di repo ini.
