#!/usr/bin/env bash
set -Eeuo pipefail

BASE_DIR="/opt/iranstock-dividend"
APP_DIR="$BASE_DIR/app"
VENV_DIR="$BASE_DIR/venv"
SERVICE_NAME="iranstock-dividend.service"

if [[ "${EUID}" -ne 0 ]]; then
  echo "اجرا با root لازم است: sudo bash update.sh"
  exit 1
fi

if [[ ! -d "$APP_DIR/.git" ]]; then
  echo "مخزن نصب‌شده پیدا نشد: $APP_DIR"
  exit 1
fi

was_active=0
if systemctl is-active --quiet "$SERVICE_NAME"; then
  was_active=1
fi

echo "[1/4] دریافت نسخه جدید..."
git -c safe.directory="$APP_DIR" -C "$APP_DIR" pull --ff-only origin main

echo "[2/4] به‌روزرسانی وابستگی‌های Python..."
"$VENV_DIR/bin/pip" install -r "$APP_DIR/requirements.txt"

echo "[3/4] بررسی موتورهای مستقل پراکسی تلگرام..."
install -d -o root -g root -m 0755 "$BASE_DIR/bin"
if [[ ! -x "$BASE_DIR/bin/sing-box" || ! -x "$BASE_DIR/bin/xray" ]]; then
  bash "$APP_DIR/install_proxy_engines.sh"
fi

# Add safe defaults without overwriting existing server choices.
for entry in "CODAL_TSETMC_TOP=1000" "CODAL_TSETMC_SYMBOL_FALLBACK_LIMIT=10" "MAX_REPORT_AGE_DAYS=30"; do
  key="${entry%%=*}"
  if ! grep -qE "^${key}=" "$BASE_DIR/.env"; then
    printf '%s\n' "$entry" >> "$BASE_DIR/.env"
  fi
done

# Add isolated engine paths without replacing any existing custom setting.
for entry in "SING_BOX_PATH=$BASE_DIR/bin/sing-box" "XRAY_PATH=$BASE_DIR/bin/xray"; do
  key="${entry%%=*}"
  if ! grep -qE "^\${key}=" "$BASE_DIR/.env"; then
    printf '%s\n' "$entry" >> "$BASE_DIR/.env"
  fi
done
chown -R iranstock:iranstock "$APP_DIR"
chown -R root:root "$BASE_DIR/bin"
chmod 0755 "$BASE_DIR/bin" "$BASE_DIR/bin/sing-box" "$BASE_DIR/bin/xray"

if [[ "$was_active" -eq 1 ]]; then
  echo "[4/4] راه‌اندازی مجدد سرویس فعال..."
  systemctl restart "$SERVICE_NAME"
else
  echo "[4/4] سرویس قبل از به‌روزرسانی فعال نبود؛ تغییری در وضعیت آن ندادم."
fi

echo "نسخه فعلی:"
git -c safe.directory="$APP_DIR" -C "$APP_DIR" rev-parse --short HEAD
