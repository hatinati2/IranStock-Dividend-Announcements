#!/usr/bin/env bash
set -Eeuo pipefail

REPO_URL="https://github.com/hatinati2/IranStock-Dividend-Announcements.git"
BASE_DIR="/opt/iranstock-dividend"
APP_DIR="$BASE_DIR/app"
VENV_DIR="$BASE_DIR/venv"
ENV_FILE="$BASE_DIR/.env"
SERVICE_NAME="iranstock-dividend.service"
SERVICE_FILE="/etc/systemd/system/$SERVICE_NAME"

if [[ "${EUID}" -ne 0 ]]; then
  echo "این نصب‌کننده را با root اجرا کن:"
  echo "sudo bash install.sh"
  exit 1
fi

if ! command -v apt-get >/dev/null 2>&1; then
  echo "این نصب‌کننده برای سیستم‌های مبتنی بر Debian/Ubuntu آماده شده است."
  exit 1
fi

echo
echo "=============================================="
echo "  نصب پنل اعلام زمان‌بندی پرداخت سود سهام"
echo "=============================================="
echo
echo "پنل مستقیماً با HTTP روی IP و پورت سرور اجرا می‌شود."
echo "هیچ Nginx، Caddy، Apache، Reverse Proxy، SSL یا تنظیم فایروالی نصب/تغییر داده نمی‌شود."
echo

read -r -p "پورت پنل [8090]: " APP_PORT
APP_PORT="${APP_PORT:-8090}"
if [[ ! "$APP_PORT" =~ ^[0-9]{1,5}$ ]] || (( APP_PORT < 1024 || APP_PORT > 65535 )); then
  echo "پورت باید عددی بین 1024 تا 65535 باشد."
  exit 1
fi

read -r -p "مسیر پنل (بدون اسلش ابتدا و انتها) [dividend]: " PANEL_PATH
PANEL_PATH="${PANEL_PATH:-dividend}"
PANEL_PATH="${PANEL_PATH#/}"
PANEL_PATH="${PANEL_PATH%/}"
if [[ ! "$PANEL_PATH" =~ ^[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*$ ]]; then
  echo "مسیر نامعتبر است. فقط حروف انگلیسی، عدد، خط تیره و زیرخط و / مجاز است."
  exit 1
fi

read -r -p "نام کاربری پنل [admin]: " ADMIN_USERNAME
ADMIN_USERNAME="${ADMIN_USERNAME:-admin}"
if [[ ! "$ADMIN_USERNAME" =~ ^[A-Za-z0-9_.-]{3,64}$ ]]; then
  echo "نام کاربری باید 3 تا 64 کاراکتر و شامل حروف انگلیسی، عدد، نقطه، خط تیره یا زیرخط باشد."
  exit 1
fi

while true; do
  read -r -s -p "رمز عبور پنل (حداقل 10 کاراکتر): " ADMIN_PASSWORD
  echo
  if (( ${#ADMIN_PASSWORD} < 10 )); then
    echo "رمز عبور باید حداقل 10 کاراکتر باشد."
    continue
  fi
  read -r -s -p "تکرار رمز عبور: " ADMIN_PASSWORD_CONFIRM
  echo
  if [[ "$ADMIN_PASSWORD" != "$ADMIN_PASSWORD_CONFIRM" ]]; then
    echo "رمزها یکسان نیستند. دوباره وارد کن."
    continue
  fi
  break
done

echo
echo "[1/6] نصب پیش‌نیازهای پایه..."
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends git curl ca-certificates tar python3 python3-venv python3-pip fonts-noto-core

echo
echo "[2/6] آماده‌سازی کاربر و پوشه مستقل..."
if ! id iranstock >/dev/null 2>&1; then
  useradd --system --user-group --create-home --home-dir "$BASE_DIR" --shell /usr/sbin/nologin iranstock
fi
install -d -o iranstock -g iranstock -m 0750 "$BASE_DIR"

echo
echo "[3/6] دریافت پروژه..."
if [[ -d "$APP_DIR/.git" ]]; then
  git -c safe.directory="$APP_DIR" -C "$APP_DIR" pull --ff-only origin main
elif [[ -e "$APP_DIR" ]]; then
  echo "مسیر $APP_DIR وجود دارد اما مخزن Git نیست؛ برای جلوگیری از حذف اطلاعات متوقف شدم."
  exit 1
else
  git clone --branch main "$REPO_URL" "$APP_DIR"
fi

echo
echo "[3.5/6] نصب موتورهای مستقل ارتباط تلگرام..."
bash "$APP_DIR/install_proxy_engines.sh"

chown -R iranstock:iranstock "$APP_DIR"

echo
echo "[4/6] نصب وابستگی‌های Python..."
python3 -m venv "$VENV_DIR"
"$VENV_DIR/bin/python" -m pip install --upgrade pip
"$VENV_DIR/bin/pip" install -r "$APP_DIR/requirements.txt"
chown -R iranstock:iranstock "$VENV_DIR"

echo
echo "[5/6] ذخیره تنظیمات نصب..."
SECRET_KEY="$("$VENV_DIR/bin/python" -c 'import secrets; print(secrets.token_urlsafe(48))')"
ADMIN_PASSWORD_HASH="$(printf '%s' "$ADMIN_PASSWORD" | "$VENV_DIR/bin/python" -c 'import sys; from werkzeug.security import generate_password_hash; print(generate_password_hash(sys.stdin.read()))')"
unset ADMIN_PASSWORD ADMIN_PASSWORD_CONFIRM

if [[ -e "$ENV_FILE" ]]; then
  cp -a "$ENV_FILE" "$ENV_FILE.backup.$(date +%Y%m%d%H%M%S)"
fi

cat > "$ENV_FILE" <<EOF
APP_HOST=0.0.0.0
APP_PORT=$APP_PORT
PANEL_PATH=$PANEL_PATH
SECRET_KEY=$SECRET_KEY
ADMIN_USERNAME=$ADMIN_USERNAME
ADMIN_PASSWORD_HASH='$ADMIN_PASSWORD_HASH'
DATA_DIR=$BASE_DIR/data
DATABASE_PATH=$BASE_DIR/data/dividend.sqlite3

CODAL_SEARCH_URL=https://search.codal.ir/api/search/v2/q
CODAL_SEARCH_URLS=https://search.codal.ir/api/search/v2/q,https://www.codal.ir/api/search/v2/q,https://codal.ir/api/search/v2/q
CODAL_LETTER_TYPES=30,2225
CODAL_PAGES_PER_TYPE=1
CODAL_MIN_REQUEST_INTERVAL=2.5
CODAL_DEFAULT_COOLDOWN_SECONDS=1800
POLL_INTERVAL_SECONDS=90

TELEGRAM_BOT_TOKEN=
TELEGRAM_CHANNEL_ID=
TELEGRAM_PROXY=
TELEGRAM_API_ID=
TELEGRAM_API_HASH=
SING_BOX_PATH=$BASE_DIR/bin/sing-box
XRAY_PATH=$BASE_DIR/bin/xray
WATERMARK_TEXT='اعلام زمان‌بندی پرداخت سود سهام'
EOF
chmod 0640 "$ENV_FILE"
chown root:iranstock "$ENV_FILE"
install -d -o iranstock -g iranstock -m 0750 "$BASE_DIR/data"

chmod 0750 "$APP_DIR/run.sh"

echo
echo "[6/6] ساخت سرویس مستقیم HTTP و راه‌اندازی پنل..."
cat > "$SERVICE_FILE" <<EOF
[Unit]
Description=IranStock Dividend Announcements Panel
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=iranstock
Group=iranstock
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/run.sh
Restart=always
RestartSec=5
TimeoutStartSec=60
TimeoutStopSec=30
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict
ReadWritePaths=$BASE_DIR

[Install]
WantedBy=multi-user.target
EOF

chmod 0644 "$SERVICE_FILE"
systemctl daemon-reload
systemctl enable --now "$SERVICE_NAME"

echo
echo "=============================================="
echo "نصب پنل تمام شد."
echo "آدرس ورود:"
echo "http://IP-SERVER:$APP_PORT/$PANEL_PATH/"
echo
echo "نام کاربری: $ADMIN_USERNAME"
echo "رمز عبور: همان رمزی که هنگام نصب وارد کردی"
echo
echo "وضعیت سرویس:"
systemctl --no-pager --full status "$SERVICE_NAME" || true
echo
echo "مشاهده لاگ:"
echo "journalctl -u $SERVICE_NAME -f"
echo
echo "این نصب‌کننده هیچ تغییری در فایروال یا وب‌سرور دیگری ایجاد نکرد."
echo "=============================================="
