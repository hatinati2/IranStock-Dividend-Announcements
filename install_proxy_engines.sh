#!/usr/bin/env bash
set -Eeuo pipefail

BASE_DIR="/opt/iranstock-dividend"
BIN_DIR="$BASE_DIR/bin"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

if [[ "${EUID}" -ne 0 ]]; then
  echo "این نصب‌کننده باید با root اجرا شود: sudo bash install_proxy_engines.sh"
  exit 1
fi

if ! command -v curl >/dev/null 2>&1 || ! command -v python3 >/dev/null 2>&1; then
  echo "curl و python3 باید نصب باشند."
  exit 1
fi

mkdir -p "$BIN_DIR"
chmod 0755 "$BIN_DIR"

case "$(dpkg --print-architecture)" in
  amd64) SINGBOX_SUFFIX="linux-amd64.tar.gz" ;;
  arm64) SINGBOX_SUFFIX="linux-arm64.tar.gz" ;;
  armhf) SINGBOX_SUFFIX="linux-armv7.tar.gz" ;;
  *)
    echo "معماری برای sing-box پشتیبانی نشده است."
    exit 1
    ;;
esac

echo "[1/2] نصب نسخه مستقل sing-box برای پنل اعلام سود..."
ASSET_URL="$(curl -fsSL --retry 3 https://api.github.com/repos/SagerNet/sing-box/releases/latest | python3 -c '
import json,sys
data=json.load(sys.stdin)
suffix=sys.argv[1]
matches=[a["browser_download_url"] for a in data.get("assets",[]) if a.get("name","").endswith(suffix)]
if not matches:
    raise SystemExit("sing-box Linux archive not found")
print(matches[0])
' "$SINGBOX_SUFFIX")"

curl -fL --retry 3 "$ASSET_URL" -o "$TMP_DIR/sing-box.tar.gz"
tar -xzf "$TMP_DIR/sing-box.tar.gz" -C "$TMP_DIR"
SINGBOX_BIN="$(find "$TMP_DIR" -type f -name sing-box -perm -u+x | head -n 1)"
if [[ -z "$SINGBOX_BIN" ]]; then
  echo "فایل اجرایی sing-box در آرشیو رسمی پیدا نشد."
  exit 1
fi
install -o root -g root -m 0755 "$SINGBOX_BIN" "$BIN_DIR/sing-box"
"$BIN_DIR/sing-box" version

case "$(uname -m)" in
  x86_64|amd64) XRAY_ARCH="64" ;;
  aarch64|arm64) XRAY_ARCH="arm64-v8a" ;;
  *)
    echo "معماری برای Xray پشتیبانی نشده است."
    exit 1
    ;;
esac

echo
echo "[2/2] نصب نسخه مستقل Xray-core برای VLESS XHTTP/SplitHTTP..."
XRAY_ARCHIVE="Xray-linux-${XRAY_ARCH}.zip"
XRAY_URL="https://github.com/XTLS/Xray-core/releases/latest/download/${XRAY_ARCHIVE}"
curl -fL --retry 3 "$XRAY_URL" -o "$TMP_DIR/$XRAY_ARCHIVE"
curl -fsSL --retry 3 "${XRAY_URL}.dgst" -o "$TMP_DIR/$XRAY_ARCHIVE.dgst"

EXPECTED="$(awk -F '= ' '/256=/ {print $2; exit}' "$TMP_DIR/$XRAY_ARCHIVE.dgst")"
ACTUAL="$(sha256sum "$TMP_DIR/$XRAY_ARCHIVE" | awk '{print $1}')"
if [[ -z "$EXPECTED" || "$EXPECTED" != "$ACTUAL" ]]; then
  echo "اعتبارسنجی SHA256 فایل Xray ناموفق بود؛ نصب متوقف شد."
  exit 1
fi

python3 - "$TMP_DIR/$XRAY_ARCHIVE" "$TMP_DIR/xray-extract" <<'PY'
import pathlib
import sys
import zipfile

archive = pathlib.Path(sys.argv[1])
target = pathlib.Path(sys.argv[2])
target.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(archive) as zipped:
    names = [name for name in zipped.namelist() if pathlib.PurePosixPath(name).name == "xray"]
    if len(names) != 1:
        raise SystemExit("فایل اجرایی xray در آرشیو رسمی پیدا نشد یا آرشیو مبهم است.")
    info = zipped.getinfo(names[0])
    if info.file_size <= 0 or info.file_size > 100 * 1024 * 1024:
        raise SystemExit("اندازه فایل اجرایی Xray غیرعادی است.")
    (target / "xray").write_bytes(zipped.read(info))
PY

install -o root -g root -m 0755 "$TMP_DIR/xray-extract/xray" "$BIN_DIR/xray"
"$BIN_DIR/xray" version 2>/dev/null || "$BIN_DIR/xray" -version

echo
echo "هر دو موتور به‌صورت مستقل در مسیر زیر نصب شدند:"
echo "$BIN_DIR"
echo "هیچ سرویس systemd، فایروال، وب‌سرور یا فایل اجرایی پنل دیگری تغییر نکرد."
