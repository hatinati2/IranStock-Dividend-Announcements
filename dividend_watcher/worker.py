from __future__ import annotations

import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import jdatetime
import requests

from . import db
from .codal import CODAL_SEARCH_URL, CodalClient, CodalRateLimitError, parse_letter_type_ids
from .media import build_disclosure_images
from .telegram import TelegramClient

_worker_thread: threading.Thread | None = None
_worker_lock = threading.Lock()
_stop_event = threading.Event()


def _now_text() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


_TEHRAN_TZ = ZoneInfo("Asia/Tehran")
_DIGIT_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)


def _parse_published_at(value: str) -> datetime | None:
    """Parse Codal Jalali dates and TSETMC Gregorian timestamps."""
    text = str(value or "").strip().translate(_DIGIT_TRANSLATION)
    if not text:
        return None

    match = re.search(
        r"(?P<year>\\d{4})[/-](?P<month>\\d{1,2})[/-](?P<day>\\d{1,2})"
        r"(?:[ T](?P<hour>\\d{1,2}):(?P<minute>\\d{2})(?::(?P<second>\\d{2}))?(?P<fraction>\\.\\d+)?)?",
        text,
    )
    if match:
        parts = match.groupdict()
        year, month, day = int(parts["year"]), int(parts["month"]), int(parts["day"])
        hour = int(parts["hour"] or 0)
        minute = int(parts["minute"] or 0)
        second = int(parts["second"] or 0)
        microsecond = int(float(parts["fraction"] or 0) * 1_000_000)
        try:
            if year < 1700:
                parsed = jdatetime.datetime(
                    year, month, day, hour, minute, second, microsecond
                ).togregorian()
                return parsed.replace(tzinfo=_TEHRAN_TZ)
            try:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                parsed = datetime(year, month, day, hour, minute, second, microsecond)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=_TEHRAN_TZ)
        except (ValueError, OverflowError):
            return None

    try:
        iso_text = text.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(iso_text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_TEHRAN_TZ)
    return parsed


def _is_recent_report(report: dict[str, str], max_age_days: int) -> bool:
    published = _parse_published_at(report.get("published_at", ""))
    if published is None:
        # Never deliver a disclosure when its publication date cannot be verified.
        return False
    age = datetime.now(_TEHRAN_TZ) - published.astimezone(_TEHRAN_TZ)
    return age <= timedelta(days=max_age_days) and age >= timedelta(days=-1)


def _max_report_age_days() -> int:
    try:
        return max(1, min(365, int(os.environ.get("MAX_REPORT_AGE_DAYS", "30") or 30)))
    except ValueError:
        return 30


def _expire_stale_pending(max_age_days: int) -> int:
    expired = 0
    for report in db.get_pending(limit=5000, include_retries=True):
        if not _is_recent_report(report, max_age_days):
            db.mark_expired(report["tracing_no"])
            expired += 1
    if expired:
        db.log_event(
            "INFO",
            "old_pending_reports_expired",
            f"count={expired} max_age_days={max_age_days}",
        )
    return expired


def _caption(report: dict[str, str]) -> str:
    lines = [
        "📢 اعلام زمان‌بندی پرداخت سود سهام",
        f"نماد: {report.get('symbol') or 'نامشخص'}",
    ]
    if report.get("company_name"):
        lines.append(f"شرکت: {report['company_name']}")
    lines.extend(
        [
            f"زمان انتشار: {report.get('published_at') or 'نامشخص'}",
            f"نوع اطلاعیه: {report.get('letter_type') or 'نامشخص'}",
            f"عنوان: {report.get('title') or 'اطلاعیه جدید'}",
            f"لینک کدال: {report.get('report_url') or ''}",
        ]
    )
    return "\n".join(lines)[:1000]


def _process_queue(session: requests.Session) -> None:
    settings = db.get_settings()
    token = settings.get("telegram_bot_token", "").strip()
    channel = settings.get("telegram_channel_id", "").strip()
    pending = db.get_pending(limit=5)
    if not token or not channel or not pending:
        return

    try:
        telegram = TelegramClient(
            token,
            channel,
            telegram_proxy=settings.get("telegram_proxy", ""),
            api_id=settings.get("telegram_api_id", ""),
            api_hash=settings.get("telegram_api_hash", ""),
        )
    except Exception as exc:
        safe_error = f"{type(exc).__name__}: {exc}"[:1000]
        for report in pending:
            db.mark_failed(report["tracing_no"], safe_error)
        db.log_event("ERROR", "telegram_transport_start_failed", safe_error)
        return

    watermark = settings.get(
        "watermark_text", "اعلام زمان‌بندی پرداخت سود سهام"
    )
    try:
        for report in pending:
            try:
                images = build_disclosure_images(session, report, watermark)
                telegram.send_images(images, _caption(report))
                db.mark_sent(report["tracing_no"])
                db.log_event(
                    "INFO",
                    "telegram_delivery_sent",
                    f"tracing_no={report['tracing_no']} symbol={report['symbol']} pages={len(images)}",
                )
            except Exception as exc:
                safe_error = f"{type(exc).__name__}: {exc}"[:1000]
                db.mark_failed(report["tracing_no"], safe_error)
                db.log_event(
                    "ERROR",
                    "telegram_delivery_failed",
                    f"tracing_no={report['tracing_no']} symbol={report['symbol']} error={safe_error}",
                )
    finally:
        telegram.close()


def _poll_once(
    client: CodalClient, *, skip_primary: bool = False, max_age_days: int = 30
) -> None:
    settings = db.get_settings()
    types = parse_letter_type_ids(settings.get("letter_type_ids", "30,2225"))
    try:
        pages_per_type = max(1, min(20, int(settings.get("pages_per_type", "1") or 1)))
    except ValueError:
        pages_per_type = 1

    reports = client.search_configured_types(
        types,
        pages_per_type=pages_per_type,
        skip_primary=skip_primary,
        known_symbols=db.get_known_symbols(limit=30),
    )
    baseline_complete = bool(db.get_state("baseline_complete", False))
    added = 0
    expired = 0
    for report in reports:
        if not _is_recent_report(report, max_age_days):
            if db.add_disclosure(report, expired=True):
                expired += 1
            continue
        if db.add_disclosure(report, baseline=not baseline_complete):
            added += 1
    if expired:
        db.log_event(
            "INFO",
            "old_reports_ignored",
            f"count={expired} max_age_days={max_age_days}",
        )
    if not baseline_complete:
        db.set_state("baseline_complete", True)
        db.log_event(
            "INFO",
            "initial_baseline_created",
            f"types={','.join(str(item) for item in types)} reports={len(reports)}; existing latest reports were not sent",
        )
    db.set_state("last_successful_poll", _now_text())
    if client.last_success_url:
        db.set_state("codal_connection_method", client.last_source_label)
        db.log_event(
            "INFO",
            "codal_connection_method",
            f"selected={client.last_source}; url={client.last_success_url}; attempted={';'.join(client.last_attempts)}",
        )
    db.log_event(
        "INFO",
        "codal_poll_completed",
        f"types={','.join(str(item) for item in types)} reports_seen={len(reports)} new_reports={added}",
    )


def worker_loop() -> None:
    db.initialize()
    session = requests.Session()
    try:
        min_interval = float(os.environ.get("CODAL_MIN_REQUEST_INTERVAL", "2.5"))
    except ValueError:
        min_interval = 2.5
    try:
        default_cooldown = int(os.environ.get("CODAL_DEFAULT_COOLDOWN_SECONDS", "1800"))
    except ValueError:
        default_cooldown = 1800
    client = CodalClient(
        session=session,
        min_request_interval=min_interval,
        default_cooldown_seconds=default_cooldown,
        search_url=os.environ.get("CODAL_SEARCH_URL", CODAL_SEARCH_URL),
        tsetmc_top=int(os.environ.get("CODAL_TSETMC_TOP", "1000") or 1000),
        symbol_fallback_limit=int(os.environ.get("CODAL_TSETMC_SYMBOL_FALLBACK_LIMIT", "10") or 10),
    )
    cooldown_until = float(db.get_state("codal_cooldown_until_epoch", 0) or 0)

    while not _stop_event.is_set():
        started = time.monotonic()
        settings = db.get_settings()
        try:
            skip_primary = cooldown_until > time.time()
            if skip_primary:
                remaining = max(1, int(cooldown_until - time.time()))
                db.set_state(
                    "codal_last_error",
                    f"اتصال مستقیم کدال در محدودیت است؛ مسیر جایگزین فعال است ({remaining}s)",
                )
            _poll_once(client, skip_primary=skip_primary, max_age_days=_max_report_age_days())

            if client.primary_cooldown_seconds:
                cooldown_until = time.time() + client.primary_cooldown_seconds
                db.set_state("codal_cooldown_until_epoch", cooldown_until)
            elif client.last_source == "codal-direct":
                cooldown_until = 0
                db.set_state("codal_cooldown_until_epoch", 0)

            # The successful route is shown separately in the dashboard; keep the error slot clear.
            db.set_state("codal_last_error", "")
        except CodalRateLimitError as exc:
            cooldown_until = time.time() + exc.cooldown_seconds
            db.set_state("codal_cooldown_until_epoch", cooldown_until)
            db.set_state(
                "codal_last_error",
                f"HTTP {exc.status_code}; cooldown {exc.cooldown_seconds}s؛ مسیرهای جایگزین هم ناموفق بودند",
            )
            db.log_event(
                "WARNING",
                "codal_rate_limit",
                f"http_status={exc.status_code} cooldown_seconds={exc.cooldown_seconds}; routes={';'.join(exc.attempted_routes)}",
            )
        except Exception as exc:
            db.set_state("codal_last_error", f"{type(exc).__name__}: {exc}"[:1000])
            db.log_event("ERROR", "codal_poll_failed", f"{type(exc).__name__}: {exc}")

        try:
            max_age_days = _max_report_age_days()
            _expire_stale_pending(max_age_days)
            _process_queue(session)
        except Exception as exc:
            db.log_event("ERROR", "queue_processing_failed", f"{type(exc).__name__}: {exc}")

        try:
            interval = max(30, min(3600, int(settings.get("poll_interval_seconds", "90") or 90)))
        except ValueError:
            interval = 90
        elapsed = time.monotonic() - started
        _stop_event.wait(max(5, interval - elapsed))


def start_worker() -> None:
    global _worker_thread
    with _worker_lock:
        if _worker_thread and _worker_thread.is_alive():
            return
        _stop_event.clear()
        _worker_thread = threading.Thread(
            target=worker_loop,
            name="dividend-codal-worker",
            daemon=True,
        )
        _worker_thread.start()


def stop_worker() -> None:
    _stop_event.set()
