# IranStock Dividend Announcements

Standalone dividend-schedule monitoring panel and Telegram publisher. This repository is independent from IranStock-Watcher.

## Important deployment requirement

The panel is served directly over HTTP on the server IP and the port/path entered during installation:

    http://SERVER-IP:PORT/PATH/

It uses one Gunicorn process listening directly on 0.0.0.0. There is no Nginx, Caddy, Apache, reverse proxy, TLS/SSL termination, Certbot, domain requirement, or firewall configuration in the installer.

## Interactive installation

On a Debian/Ubuntu VPS, the one-line interactive installer is:

    curl -fsSL https://raw.githubusercontent.com/hatinati2/IranStock-Dividend-Announcements/main/install.sh -o /tmp/install-iranstock-dividend.sh && sudo bash /tmp/install-iranstock-dividend.sh

It downloads the installer to a temporary file (so its prompts remain attached to your terminal) and starts it with root privileges. The installer asks for the port, URL path, username, and password. It installs Git and Python prerequisites itself.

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

## Codal types

- 30: ن-۱۳ — زمان‌بندی پرداخت سود
- 2225: زمان‌بندی پرداخت سود سنوات گذشته

Additional verified IDs can be entered in the panel as comma-separated numeric IDs.

## Telegram and images

The panel searches all issuers for configured filing types. It detects Codal image attachments where available; otherwise it renders the report PDF pages to images, applies the configured watermark and sends the pages to the Telegram channel in albums.

The Telegram bot must be an administrator of the destination channel with permission to post messages.

## Initial baseline

On first startup, the most recent configured search pages are saved as a baseline without being posted. This avoids flooding the channel with old reports at initial installation. New disclosures discovered after that baseline are queued for delivery.

## Runtime commands

    systemctl status iranstock-dividend.service
    journalctl -u iranstock-dividend.service -f
