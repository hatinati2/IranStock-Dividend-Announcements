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

The dividend watcher uses three ordered retrieval methods:

1. **Direct Codal search API**: `https://search.codal.ir/api/search/v2/q`.
2. **TSETMC global Codal feed**: `https://cdn.tsetmc.com/api/Codal/GetPreparedData/{top}`, default top=1000. This returns recent notices across issuers.
3. **TSETMC per-instrument Codal feed**: resolve cached issuer symbols through `Instrument/GetInstrumentSearch/{symbol}`, then fetch `Codal/GetPreparedDataByInsCode/{top}/{insCode}`. This final method is used if both the direct Codal API and the global TSETMC feed are unavailable; it covers symbols already known to the panel database.

A Codal HTTP 429 cooldown suppresses only the direct Codal API. The TSETMC fallback continues polling during that period. When the primary route is available again, the client tries it first. The dashboard records the last successful retrieval method.

TSETMC's prepared-data feed does not include Codal LetterSerial or LetterType. The fallback identifies only dividend-schedule titles, distinguishes type 2225 when the title mentions prior-year/previous-years dividends, and otherwise maps matching payment-schedule titles to type 30. It obtains attachment metadata using the tracing number or main table row ID and downloads PDF/image bytes through `GetAttachmentContentFileByTracingNoAndRowOrder/{tracingNo}/{rowOrder}`. PDF rendering and watermarking continue through the existing image pipeline.

These are alternate retrieval methods for Codal-published information, not three separate official data providers. TSETMC endpoints are reverse-engineered, may change without notice, and the per-instrument fallback is limited to symbols previously learned by the panel.

## Codal types

- 30: ن-۱۳ — زمان‌بندی پرداخت سود
- 2225: زمان‌بندی پرداخت سود سنوات گذشته

Additional verified IDs can be entered in the panel as comma-separated numeric IDs.

## Telegram and images

The panel searches all issuers for configured filing types. Notices explicitly marked as resubmissions (for example, titles containing «ارسال مجدد» or «ارسال تکراری») are excluded from both direct Codal and TSETMC feeds. When several attachments are available, a PDF is preferred over image files, with descriptive filename matching used to choose between candidates of the same kind. Downloaded files are checked for a real PDF signature before rendering; HTML/error pages are not treated as PDFs. Direct image attachments are used only when they actually return image bytes; images embedded in Codal HTML pages (which may be logos or interface assets) are ignored. The report's PDF pages are rendered to images, watermarked and sent to the Telegram channel in albums. English/Latin watermark text is kept left-to-right and scaled to fit the image.

The Telegram bot must be an administrator of the destination channel with permission to post messages.

## Telegram connectivity and proxy support

The dividend panel includes the same Telegram proxy connection families as the IranStock-Watcher panel:

- Direct connection, HTTP/HTTPS proxy, SOCKS4/SOCKS5/SOCKS5h, and Telegram `t.me/socks` links.
- VLESS, VMess, Trojan, Shadowsocks, TUIC, and Hysteria2 links through a private local sing-box SOCKS bridge.
- VLESS XHTTP/SplitHTTP links through a private local Xray-core SOCKS bridge.
- MTProxy links through MTProto; this mode requires Telegram API ID and API Hash in addition to the bot token. FakeTLS MTProxy secrets are supported.

The installation script downloads dedicated sing-box and Xray binaries into `/opt/iranstock-dividend/bin`. They are not installed over system-wide binaries and do not replace or restart the engines used by IranStock-Watcher. Runtime configuration and logs are kept under `/opt/iranstock-dividend/data/telegram-proxy`; no proxy daemon or additional systemd service is installed.

Enter the proxy URL or share link in the Telegram proxy field. Leave it empty for a direct connection. For MTProxy, also enter API ID and API Hash. The API Hash field is masked and leaving it empty preserves the saved value. Use the panel's **آزمایش ارسال تصویر به تلگرام** action to test channel permissions, connectivity, and watermark rendering.

## Publication age filter and initial baseline

Only notices published within the last 30 days are eligible for Telegram delivery by default. This filter handles both Jalali Codal timestamps and Gregorian TSETMC timestamps. Notices older than the cutoff, or without a verifiable publication timestamp, are stored as expired and never enter the send queue; existing pending notices that age out are also expired. Existing installations can change the cutoff by setting `MAX_REPORT_AGE_DAYS` in `/opt/iranstock-dividend/.env` (1–365; default 30).

On first startup, the latest eligible notices are saved as a baseline without being posted. This avoids flooding the channel with reports that predate the initial baseline. New eligible disclosures discovered after that baseline are queued for delivery.

## Runtime commands

    systemctl status iranstock-dividend.service
    journalctl -u iranstock-dividend.service -f
