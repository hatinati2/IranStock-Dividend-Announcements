# IranStock Dividend Announcements

Standalone Codal dividend-payment disclosure watcher. This repository is intentionally independent from IranStock-Watcher.

## Scope

- Monitors Codal issuer filings across configurable LetterType IDs.
- Default types:
  - 30: ن-۱۳، زمان‌بندی پرداخت سود
  - 2225: زمان‌بندی پرداخت سود سنوات گذشته
- Additional types can be configured without changing application code. Only add types after checking that they carry dividend-payment timing information; AGM decision types may report the dividend amount without specifying the payment timetable.
- Downloads Codal attachments/PDFs, renders PDF pages to images, applies a channel watermark, and sends photos to a Telegram channel.
- Deduplicates by TracingNo, retains publication/collection/send times, and retries failed sends.
- Uses a separate SQLite database and service configuration.

## Configuration

Copy .env.example to .env and set Telegram credentials and channel ID.

Important settings:

- CODAL_LETTER_TYPES=30,2225 — comma-separated Codal LetterType IDs.
- CODAL_PAGES_PER_TYPE=1 — newest pages to inspect for each selected type during a scan.
- POLL_INTERVAL_SECONDS=90
- WATERMARK_TEXT — the watermark text printed on each image.

The same settings are persisted in the separate database so a web settings page can later update them without touching the old project.

## Codal type notes

Current default selection is deliberately narrow:

| LetterType | Codal type | Purpose |
|---:|---|---|
| 30 | ن-۱۳ | Dividend payment schedule |
| 2225 | زمان‌بندی پرداخت سود سنوات گذشته | Older-year dividend payment schedule |

The code accepts additional IDs as a comma-separated list. It does not silently include all AGM types because those may describe the dividend resolution/amount rather than the payment date.

## Development

Python 3.11+ is recommended.

    python -m venv .venv
    . .venv/bin/activate
    pip install -r requirements.txt
    python -m unittest discover -s tests -v

This initial repository layer contains the Codal client, SQLite persistence, PDF/image processing, watermarking, and Telegram photo delivery modules. The web panel, polling worker, deployment units, and end-to-end integration are still to be completed and tested before production use.

## Safety and operational notes

- Do not commit .env, Telegram bot tokens, database files, or downloaded reports.
- Keep Codal request spacing conservative; HTTP 429 cooldowns must be respected.
- Verify the correct LetterType IDs against Codal's categories before adding them to production monitoring.
