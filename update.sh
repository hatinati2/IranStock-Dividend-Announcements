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

echo "[1/3] دریافت نسخه جدید..."
git -c safe.directory="$APP_DIR" -C "$APP_DIR" pull --ff-only origin main

echo "[2/3] به‌روزرسانی وابستگی‌ها..."
"$VENV_DIR/bin/pip" install -r "$APP_DIR/requirements.txt"
chown -R iranstock:iranstock "$APP_DIR"

if [[ "$was_active" -eq 1 ]]; then
  echo "[3/3] راه‌اندازی مجدد سرویس فعال..."
  systemctl restart "$SERVICE_NAME"
else
  echo "[3/3] سرویس قبل از به‌روزرسانی فعال نبود؛ تغییری در وضعیت آن ندادم."
fi

echo "نسخه فعلی:"
git -c safe.directory="$APP_DIR" -C "$APP_DIR" rev-parse --short HEAD
