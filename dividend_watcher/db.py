from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))
DB_PATH = Path(os.environ.get("DATABASE_PATH", str(DATA_DIR / "dividend.sqlite3")))


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA journal_mode=WAL")
    return con


def initialize() -> None:
    with connect() as con:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS disclosures (
                tracing_no TEXT PRIMARY KEY,
                letter_serial TEXT NOT NULL,
                letter_type TEXT NOT NULL DEFAULT '30',
                symbol TEXT NOT NULL,
                company_name TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL,
                published_at TEXT NOT NULL DEFAULT '',
                report_url TEXT NOT NULL DEFAULT '',
                pdf_url TEXT NOT NULL DEFAULT '',
                attachment_url TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                attempts INTEGER NOT NULL DEFAULT 0,
                retry_at REAL NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                sent_at TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_disclosures_queue
                ON disclosures(status, retry_at, created_at);
            CREATE INDEX IF NOT EXISTS idx_disclosures_created
                ON disclosures(created_at DESC);
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                level TEXT NOT NULL,
                event TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT ''
            );
            """
        )
        columns = {
            row["name"] for row in con.execute("PRAGMA table_info(disclosures)")
        }
        if "letter_type" not in columns:
            con.execute(
                "ALTER TABLE disclosures ADD COLUMN letter_type TEXT NOT NULL DEFAULT '30'"
            )
        defaults = {
            "telegram_bot_token": os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(),
            "telegram_channel_id": os.environ.get("TELEGRAM_CHANNEL_ID", "").strip(),
            "telegram_proxy": os.environ.get("TELEGRAM_PROXY", "").strip(),
            "telegram_api_id": os.environ.get("TELEGRAM_API_ID", "").strip(),
            "telegram_api_hash": os.environ.get("TELEGRAM_API_HASH", "").strip(),
            "watermark_text": os.environ.get(
                "WATERMARK_TEXT", "اعلام زمان‌بندی پرداخت سود سهام"
            ).strip(),
            "poll_interval_seconds": os.environ.get("POLL_INTERVAL_SECONDS", "90"),
            "letter_type_ids": os.environ.get("CODAL_LETTER_TYPES", "30,2225").strip(),
            "pages_per_type": os.environ.get("CODAL_PAGES_PER_TYPE", "1").strip(),
        }
        for key, value in defaults.items():
            con.execute(
                "INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)",
                (key, str(value)),
            )


def get_setting(key: str, default: str = "") -> str:
    with connect() as con:
        row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return str(row["value"]) if row else default


def get_settings() -> dict[str, str]:
    with connect() as con:
        rows = con.execute("SELECT key, value FROM settings").fetchall()
    return {str(row["key"]): str(row["value"]) for row in rows}


def save_settings(values: dict[str, Any]) -> None:
    allowed = {
        "telegram_bot_token",
        "telegram_channel_id",
        "telegram_proxy",
        "telegram_api_id",
        "telegram_api_hash",
        "watermark_text",
        "poll_interval_seconds",
        "letter_type_ids",
        "pages_per_type",
    }
    with connect() as con:
        for key, value in values.items():
            if key in allowed:
                con.execute(
                    """
                    INSERT INTO settings(key, value) VALUES(?, ?)
                    ON CONFLICT(key) DO UPDATE SET value=excluded.value
                    """,
                    (key, str(value).strip()),
                )


def get_state(key: str, default: Any = None) -> Any:
    with connect() as con:
        row = con.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except (TypeError, ValueError):
        return row["value"]


def set_state(key: str, value: Any) -> None:
    with connect() as con:
        con.execute(
            """
            INSERT INTO state(key, value) VALUES(?, ?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value
            """,
            (key, json.dumps(value, ensure_ascii=False)),
        )


def log_event(level: str, event: str, details: str = "") -> None:
    from datetime import datetime

    with connect() as con:
        con.execute(
            "INSERT INTO events(created_at, level, event, details) VALUES(?, ?, ?, ?)",
            (datetime.now().astimezone().isoformat(timespec="seconds"), level, event, details[:4000]),
        )


def add_disclosure(report: dict[str, Any], *, baseline: bool = False, expired: bool = False) -> bool:
    from datetime import datetime

    status = "expired" if expired else ("baseline" if baseline else "pending")
    with connect() as con:
        cur = con.execute(
            """
            INSERT OR IGNORE INTO disclosures(
                tracing_no, letter_serial, letter_type, symbol, company_name, title,
                published_at, report_url, pdf_url, attachment_url, status, created_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(report["tracing_no"]),
                str(report["letter_serial"]),
                str(report.get("letter_type", "30")),
                str(report.get("symbol", "")),
                str(report.get("company_name", "")),
                str(report.get("title", "")),
                str(report.get("published_at", "")),
                str(report.get("report_url", "")),
                str(report.get("pdf_url", "")),
                str(report.get("attachment_url", "")),
                status,
                datetime.now().astimezone().isoformat(timespec="seconds"),
            ),
        )
        return cur.rowcount > 0


def get_known_symbols(limit: int = 30) -> list[str]:
    """Return recently observed issuer symbols for the final TSETMC by-symbol fallback."""
    with connect() as con:
        rows = con.execute(
            """
            SELECT symbol, MAX(created_at) AS latest_seen
            FROM disclosures
            WHERE symbol IS NOT NULL AND TRIM(symbol) <> ''
            GROUP BY symbol
            ORDER BY latest_seen DESC
            LIMIT ?
            """,
            (max(1, min(100, int(limit))),),
        ).fetchall()
    return [str(row["symbol"]).strip() for row in rows if str(row["symbol"] or "").strip()]


def disclosure_exists(tracing_no: str) -> bool:
    with connect() as con:
        row = con.execute(
            "SELECT 1 FROM disclosures WHERE tracing_no=?", (str(tracing_no),)
        ).fetchone()
    return row is not None


def get_pending(limit: int = 10, *, include_retries: bool = False) -> list[dict[str, Any]]:
    query = """
        SELECT * FROM disclosures
        WHERE status='pending'
    """
    params: list[Any] = []
    if not include_retries:
        query += " AND retry_at<=?"
        params.append(time.time())
    query += " ORDER BY published_at ASC, created_at ASC LIMIT ?"
    params.append(int(limit))
    with connect() as con:
        rows = con.execute(query, params).fetchall()
    return [dict(row) for row in rows]


def mark_expired(tracing_no: str, reason: str = "تاریخ انتشار خارج از بازه مجاز ارسال") -> None:
    with connect() as con:
        con.execute(
            """
            UPDATE disclosures
            SET status='expired', retry_at=0, last_error=?
            WHERE tracing_no=? AND status='pending'
            """,
            (str(reason)[:500], str(tracing_no)),
        )


def mark_sent(tracing_no: str) -> None:
    from datetime import datetime

    with connect() as con:
        con.execute(
            """
            UPDATE disclosures
            SET status='sent', sent_at=?, last_error='', retry_at=0
            WHERE tracing_no=?
            """,
            (datetime.now().astimezone().isoformat(timespec="seconds"), str(tracing_no)),
        )


def mark_failed(tracing_no: str, error: str) -> None:
    with connect() as con:
        row = con.execute(
            "SELECT attempts FROM disclosures WHERE tracing_no=?", (str(tracing_no),)
        ).fetchone()
        attempts = (int(row["attempts"]) if row else 0) + 1
        delay = min(3600, max(30, 2 ** min(attempts + 4, 12)))
        con.execute(
            """
            UPDATE disclosures
            SET status='pending', attempts=?, retry_at=?, last_error=?
            WHERE tracing_no=?
            """,
            (attempts, time.time() + delay, str(error)[:2000], str(tracing_no)),
        )


def dashboard_data() -> dict[str, Any]:
    with connect() as con:
        counts = {
            row["status"]: row["count"]
            for row in con.execute(
                "SELECT status, COUNT(*) AS count FROM disclosures GROUP BY status"
            )
        }
        total = con.execute("SELECT COUNT(*) FROM disclosures").fetchone()[0]
        recent = [
            dict(row)
            for row in con.execute(
                "SELECT * FROM disclosures ORDER BY created_at DESC LIMIT 25"
            )
        ]
        events = [
            dict(row)
            for row in con.execute(
                "SELECT * FROM events ORDER BY id DESC LIMIT 20"
            )
        ]
    return {
        "counts": counts,
        "total": total,
        "recent": recent,
        "events": events,
        "last_successful_poll": get_state("last_successful_poll", ""),
        "last_error": get_state("codal_last_error", ""),
        "connection_method": get_state("codal_connection_method", ""),
        "cooldown_until_epoch": get_state("codal_cooldown_until_epoch", 0),
    }
