#!/usr/bin/env bash
# Install Excellent Store Web di STB. TIDAK menyentuh bot/gateway/funnel/crontab.
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/excellent-web"
PORT=5000

command -v python3 >/dev/null || { echo "python3 tidak ada. Install dulu: sudo apt install -y python3 python3-venv"; exit 1; }

[ -f "$SRC/restore_assets.py" ] && python3 "$SRC/restore_assets.py"

echo "== Salin aplikasi ke $DEST =="
mkdir -p "$DEST"
for f in app.py models.py qris.py qr_frame.py prodseller.py seed_demo.py requirements.txt config.example.py README-DEPLOY.md UPDATE.md restore_assets.py; do
  [ -f "$SRC/$f" ] && cp "$SRC/$f" "$DEST/"
done
rm -rf "$DEST/templates"
cp -r "$SRC/templates" "$DEST/"
# static: perbarui aset TANPA menghapus logo unggahan admin.
mkdir -p "$DEST/static/uploads/logos"
cp -r "$SRC/static/." "$DEST/static/"

echo "== Virtualenv + dependensi =="
[ -d "$DEST/venv" ] || python3 -m venv "$DEST/venv" || {
  echo "venv gagal. Coba: sudo apt install -y python3-venv, lalu jalankan lagi."; exit 1; }
"$DEST/venv/bin/pip" install -q --upgrade pip
"$DEST/venv/bin/pip" install -q -r "$DEST/requirements.txt"

if [ ! -f "$DEST/config.py" ]; then
  echo "== Buat config.py (secret digenerate lokal) =="
  # Deteksi database bot: file .db terbesar di ~/EXC-BUSINESS
  DB_PATH=""
  if [ -d "$HOME/EXC-BUSINESS" ]; then
    DB_PATH="$(find "$HOME/EXC-BUSINESS" -name '*.db' -type f -printf '%s %p\n' 2>/dev/null | sort -rn | head -1 | cut -d' ' -f2- || true)"
  fi
  SECRET="$(python3 -c 'import secrets;print(secrets.token_hex(32))')"
  ADMIN_PW="$(python3 -c 'import secrets,string;print("".join(secrets.choice(string.ascii_letters+string.digits) for _ in range(16)))')"
  cat > "$DEST/config.py" <<EOF
DB_PATH = "$DB_PATH"
WEB_DB_PATH = ""
SECRET_KEY = "$SECRET"
ADMIN_PASSWORD = "$ADMIN_PW"
MERCHANT_NAME = "Excellent Store"
STATIC_QRIS = ""
ACCOUNTS = []
NOTIFY_ENABLED = False
NOTIFY_SECRET = ""
ORDER_EXPIRY_MINUTES = 15
TOLERANCE_RUPIAH = 0
CS_TELEGRAM = "excrilz"
EOF
  chmod 600 "$DEST/config.py"
  echo "DB bot terdeteksi: ${DB_PATH:-'(tidak ketemu — mode demo, isi DB_PATH manual di config.py)'}"
  echo "Password admin web (catat, hanya tampil sekali): $ADMIN_PW"
  echo "WAJIB isi STATIC_QRIS di $DEST/config.py agar QRIS tampil (string QRIS statis toko)."
else
  echo "config.py sudah ada — tidak ditimpa."
fi

echo "== systemd service excellent-web (port $PORT) =="
sudo tee /etc/systemd/system/excellent-web.service >/dev/null <<EOF
[Unit]
Description=Excellent Store Web
After=network.target
[Service]
User=$USER
WorkingDirectory=$DEST
ExecStart=$DEST/venv/bin/python $DEST/app.py
Environment=PORT=$PORT
Restart=on-failure
RestartSec=3
[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now excellent-web.service

echo "== Health check =="
for i in 1 2 3 4 5; do
  if curl -fs "http://127.0.0.1:$PORT/health"; then echo; echo "BERES: web jalan di port $PORT (LAN: http://$(hostname -I | awk '{print $1}'):$PORT)"; exit 0; fi
  sleep 2
done
echo "Health check gagal. Cek: sudo journalctl -u excellent-web -n 50 --no-pager"
exit 1
