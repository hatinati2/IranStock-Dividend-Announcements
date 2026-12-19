# IranStock Dividend Announcements

Standalone dividend-schedule monitoring panel and Telegram publisher. This repository is independent from IranStock-Watcher.

## Important deployment requirement

The panel is served directly over HTTP on the server IP and the port/path entered during installation:

    http://SERVER-IP:PORT/PATH/

It uses one Gunicorn process listening directly on 0.0.0.0. There is no Nginx, Caddy, Apache, reverse proxy, TLS/SSL termination, Certbot, domain requirement, or firewall configuration in the installer.

## Interactive installation

On a Debian/Ubuntu VPS, the one-line interactive installer is:

    curl -fsSL https://raw.githubusercontent.com/hatinati2/IranStock-Dividend-Announcements/main/install.sh -o /tmp/install-iranstock-dividend.sh && sudo bash /tmp/install-iranstock-dividend.sh

It downloads the installer to a temporary file (so its prompts remain attached to your terminal) and starts it with root privileges. The installer asks for the port, URL path, username, and password. It installs Git, Python prerequisites, and isolated sing-box/Xray binaries for Telegram proxy connectivity.

For a manual Git checkout instead:

    git clone https://github.com/hatinati2/IranStock-Dividend-Announcements.git
    cd IranStock-Dividend-Announcements
    sudo bash install.sh

The installer asks for:
- HTTP port
- URL path
- Panel username
- Panel password (hidden input and confirmation)

It stores a password hash rather than the plain password. It creates a separate systemd service, /opt/iranstock-dividend application/data directory, and SQLite database. It does not modify the existing IranStock-Watcher project or service.

The install script does not add firewall rules or install/configure any reverse proxy. The panel binds to 0.0.0.0 so it can be reached directly by the VPS IP and selected port.

## Single source of truth

The `main` branch of this repository is the canonical source for every shipped panel version: application code, templates, styles, installer, updater, and documentation. Any panel change intended for users must be committed to `main` first. The interactive one-line installer fetches `install.sh` from `main` and clones the same branch; existing installations update from that same branch with the update command below.

Server-specific secrets and data are deliberately not part of the repository: panel username/password hash, Flask secret key, Telegram bot token, channel ID, and the SQLite database remain local to each installation. The installation prompts let each new server choose its own port, path, and login credentials while receiving the same application version and panel interface.

## Update

    sudo bash /opt/iranstock-dividend/app/update.sh

The update script preserves the independent .env file and SQLite database. It restarts the dividend service only if it was active before the update.

## Codal connection failover

Every search page is tried against three ordered HTTPS host routes, using the same Codal search API contract:

1. `https://search.codal.ir/api/search/v2/q` (primary)
2. `https://www.codal.ir/api/search/v2/q` (alternate host)
3. `https://codal.ir/api/search/v2/q` (alternate host)

The client validates that a route returns a usable `Letters` response before accepting it, then automatically moves to the next route after connection/TLS failures, HTTP errors, rate limits, or invalid response bodies. The last successful host is shown in the dashboard. If every route is rate-limited, the panel respects the longest returned `Retry-After` cooldown instead of repeatedly polling Codal. The `CODAL_SEARCH_URLS` environment setting can override the ordered route list; `CODAL_SEARCH_URL` remains supported as the primary route for existing installations.

These are alternate host routes for the same Codal API, not separate data providers; the client only treats a host as available when it returns the expected response structure.

## Codal types

- 30: ن-۱۳ — زمان‌بندی پرداخت سود
- 2225: زمان‌بندی پرداخت سود سنوات گذشته

Additional verified IDs can be entered in the panel as comma-separated numeric IDs.

## Telegram and images

The panel searches all issuers for configured filing types. It detects Codal image attachments where available; otherwise it renders the report PDF pages to images, applies the configured watermark and sends the pages to the Telegram channel in albums.

The Telegram bot must be an administrator of the destination channel with permission to post messages.

## Telegram connectivity and proxy support

The dividend panel includes the same Telegram proxy connection families as the IranStock-Watcher panel:

- Direct connection, HTTP/HTTPS proxy, SOCKS4/SOCKS5/SOCKS5h, and Telegram `t.me/socks` links.
- VLESS, VMess, Trojan, Shadowsocks, TUIC, and Hysteria2 links through a private local sing-box SOCKS bridge.
- VLESS XHTTP/SplitHTTP links through a private local Xray-core SOCKS bridge.
- MTProxy links through MTProto; this mode requires Telegram API ID and API Hash in addition to the bot token. FakeTLS MTProxy secrets are supported.

The installation script downloads dedicated sing-box and Xray binaries into `/opt/iranstock-dividend/bin`. They are not installed over system-wide binaries and do not replace or restart the engines used by IranStock-Watcher. Runtime configuration and logs are kept under `/opt/iranstock-dividend/data/telegram-proxy`; no proxy daemon or additional systemd service is installed.

Enter the proxy URL or share link in the Telegram proxy field. Leave it empty for a direct connection. For MTProxy, also enter API ID and API Hash. The API Hash field is masked and leaving it empty preserves the saved value. Use the panel's **آزمایش ارسال تصویر به تلگرام** action to test channel permissions, connectivity, and watermark rendering.

## Initial baseline

On first startup, the most recent configured search pages are saved as a baseline without being posted. This avoids flooding the channel with old reports at initial installation. New disclosures discovered after that baseline are queued for delivery.

## Runtime commands

    systemctl status iranstock-dividend.service
    journalctl -u iranstock-dividend.service -f
