from __future__ import annotations

import json
import threading
import time
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit

import jdatetime
import requests

CODAL_SEARCH_URL = "https://search.codal.ir/api/search/v2/q"

# Current verified types directly related to the schedule/payment of dividends.
# Additional types can be added from the panel or CODAL_LETTER_TYPES env setting.
DEFAULT_LETTER_TYPES = (30, 2225)
LETTER_TYPE_LABELS = {
    30: "ن-۱۳: زمان‌بندی پرداخت سود",
    2225: "زمان‌بندی پرداخت سود سنوات گذشته",
}


class CodalRateLimitError(RuntimeError):
    def __init__(
        self,
        cooldown_seconds: int,
        status_code: int = 429,
        attempted_routes: list[str] | None = None,
    ):
        self.cooldown_seconds = max(60, int(cooldown_seconds))
        self.status_code = status_code
        self.attempted_routes = attempted_routes or []
        super().__init__(f"Codal rate limited the request; cooldown={self.cooldown_seconds}s")


def parse_letter_type_ids(value: Any = None) -> tuple[int, ...]:
    """Parse configurable Codal LetterType IDs; default to the two dividend schedule types."""
    if value is None or str(value).strip() == "":
        return DEFAULT_LETTER_TYPES
    if isinstance(value, (tuple, list, set)):
        raw_items = value
    else:
        raw_items = str(value).replace("؛", ",").replace("،", ",").split(",")

    parsed: list[int] = []
    for item in raw_items:
        text = str(item).strip()
        if not text:
            continue
        if not text.isdigit():
            raise ValueError(f"Invalid Codal LetterType ID: {text!r}")
        number = int(text)
        if number <= 0 or number > 100000:
            raise ValueError(f"Codal LetterType ID is out of range: {number}")
        if number not in parsed:
            parsed.append(number)
    if not parsed:
        raise ValueError("At least one Codal LetterType ID must be configured")
    return tuple(parsed)


def field(data: dict[str, Any], *names: str, default: Any = "") -> Any:
    for name in names:
        if name in data and data[name] not in (None, ""):
            return data[name]
    folded = {str(key).casefold(): value for key, value in data.items()}
    for name in names:
        value = folded.get(name.casefold())
        if value not in (None, ""):
            return value
    return default


def _xml_search_payload(raw: bytes) -> dict[str, Any]:
    root = ET.fromstring(raw)
    output: dict[str, Any] = {"Letters": [], "Total": "0"}
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1]
        if tag == "Total":
            output["Total"] = node.text or "0"
        elif tag == "CodalLetterHeaderDto":
            item: dict[str, Any] = {}
            for child in list(node):
                name = child.tag.rsplit("}", 1)[-1]
                if not list(child):
                    item[name] = child.text or ""
            if item:
                output["Letters"].append(item)
    return output


def extract_letter_serial(report: dict[str, Any]) -> str:
    serial = str(field(report, "LetterSerial", "letterSerial", default="") or "").strip()
    if serial:
        return unquote(serial)
    for candidate in (
        field(report, "Url", "url", default=""),
        field(report, "PdfUrl", "pdfUrl", default=""),
        field(report, "AttachmentUrl", "attachmentUrl", default=""),
    ):
        candidate = str(candidate or "")
        if not candidate:
            continue
        query = parse_qs(urlsplit(candidate).query)
        for key in ("LetterSerial", "hs"):
            values = query.get(key) or query.get(key.lower())
            if values:
                return unquote(values[0])
    return ""


def normalize_report(
    report: dict[str, Any],
    requested_letter_type: int,
) -> dict[str, str] | None:
    title = str(field(report, "Title", "title", default="اطلاعیه مرتبط با سود سهام") or "").strip()
    if _is_resubmission_title(title):
        return None

    raw_type = str(field(report, "LetterType", "letterType", default="") or "").strip()
    if raw_type.isdigit() and int(raw_type) != int(requested_letter_type):
        return None

    serial = extract_letter_serial(report)
    if not serial:
        return None

    tracing_no = str(field(report, "TracingNo", "tracing_no", "tracingNo", default="") or "").strip()
    if not tracing_no:
        tracing_no = serial

    def absolute(value: Any) -> str:
        value = str(value or "").strip()
        return urljoin("https://www.codal.ir/", value) if value else ""

    from urllib.parse import quote

    report_url = absolute(field(report, "Url", "url", default=""))
    if not report_url:
        report_url = (
            "https://www.codal.ir/Reports/Decision.aspx?LetterSerial="
            + quote(serial, safe="")
            + f"&rt=0&let={requested_letter_type}&ct=0&ft=-1"
        )

    pdf_url = absolute(field(report, "PdfUrl", "PDFUrl", "pdfUrl", default=""))
    if not pdf_url:
        pdf_url = (
            "https://www.codal.ir/DownloadFile.aspx?hs="
            + quote(serial, safe="")
            + f"&ft=1005&let={requested_letter_type}"
        )

    attachment_url = absolute(field(report, "AttachmentUrl", "attachmentUrl", default=""))
    if not attachment_url:
        attachment_url = (
            "https://www.codal.ir/Reports/Attachment.aspx?LetterSerial="
            + quote(serial, safe="")
        )

    return {
        "tracing_no": tracing_no,
        "letter_serial": serial,
        "letter_type": str(requested_letter_type),
        "letter_type_label": LETTER_TYPE_LABELS.get(
            int(requested_letter_type), f"نوع اطلاعیه {requested_letter_type}"
        ),
        "symbol": str(field(report, "Symbol", "symbol", default="") or "").strip(),
        "company_name": str(field(report, "CompanyName", "company", default="") or "").strip(),
        "title": title,
        "published_at": str(
            field(report, "PublishDateTime", "SentDateTime", "publishDateTime_Gregorian", default="") or ""
        ).strip(),
        "report_url": report_url,
        "pdf_url": pdf_url,
        "attachment_url": attachment_url,
    }


class CodalConnectionError(RuntimeError):
    """Raised when all configured Codal/TSETMC retrieval methods fail."""


DEFAULT_CODAL_SEARCH_URLS = (CODAL_SEARCH_URL,)
TSETMC_API_BASE = "https://cdn.tsetmc.com/api"
TSETMC_CODAL_TOP = 1000
TSETMC_SYMBOL_FALLBACK_LIMIT = 10

_TSETMC_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
}


def _normalise_persian_title(value: Any) -> str:
    text = str(value or "").strip()
    return (
        text.replace("ي", "ی").replace("ى", "ی").replace("ك", "ک")
        .replace("\u200c", "").replace("\u200f", "").replace("\u200e", "")
        .replace(" ", "").replace("\t", "").replace("\n", "").lower()
    )


def _is_resubmission_title(title: Any) -> bool:
    """Return True for notices explicitly marked as resubmissions/re-sends."""
    normalized = _normalise_persian_title(title)
    return any(marker in normalized for marker in (
        "ارسالمجدد",
        "مجدداًارسال",
        "مجددارسال",
        "ارسالتکراری",
    ))


def classify_tsetmc_dividend_type(title: Any) -> int | None:
    """Map TSETMC's title-only Codal feed to the supported dividend notice types."""
    normalized = _normalise_persian_title(title)
    if not normalized or _is_resubmission_title(title):
        return None
    if "پرداختسود" not in normalized and "زمانبندیپرداختسود" not in normalized:
        return None
    if any(token in normalized for token in (
        "سنواتگذشته", "سنواتقبل", "سالهایگذشته", "سالهایقبل", "سالگذشته", "سالقبل"
    )):
        return 2225
    if "زمانبندیپرداختسود" in normalized or "زمانپرداختسود" in normalized:
        return 30
    return None


def _safe_tsetmc_payload(response: Any, key: str) -> list[dict[str, Any]]:
    response.raise_for_status()
    payload = response.json()
    values = payload.get(key) if isinstance(payload, dict) else None
    if not isinstance(values, list):
        raise RuntimeError(f"TSETMC response does not contain a valid {key} list")
    return [item for item in values if isinstance(item, dict)]


class CodalClient:
    """Primary Codal API with TSETMC global and per-instrument fallback sources."""

    def __init__(
        self,
        *,
        session: requests.Session | None = None,
        min_request_interval: float = 2.5,
        default_cooldown_seconds: int = 1800,
        search_url: str = CODAL_SEARCH_URL,
        search_urls: Any = None,
        tsetmc_top: int = TSETMC_CODAL_TOP,
        symbol_fallback_limit: int = TSETMC_SYMBOL_FALLBACK_LIMIT,
    ):
        self.session = session or requests.Session()
        self.min_request_interval = max(1.0, float(min_request_interval))
        self.default_cooldown_seconds = max(60, int(default_cooldown_seconds))
        # Only the real Codal search endpoint is accepted as primary.
        # Previous hostname substitutions returned HTTP 404 and are intentionally ignored.
        self.search_url = str(search_url or CODAL_SEARCH_URL).strip() or CODAL_SEARCH_URL
        self.tsetmc_top = max(200, min(5000, int(tsetmc_top)))
        self.symbol_fallback_limit = max(1, min(50, int(symbol_fallback_limit)))
        self.last_success_url = ""
        self.last_source = ""
        self.last_source_label = ""
        self.last_attempts: list[str] = []
        self.primary_cooldown_seconds = 0
        self._lock = threading.Lock()
        self._last_request = 0.0

    def _wait_turn(self) -> None:
        with self._lock:
            elapsed = time.monotonic() - self._last_request
            delay = self.min_request_interval - elapsed
            if delay > 0:
                time.sleep(delay)
            self._last_request = time.monotonic()

    def _get(self, url: str, *, params: dict[str, Any] | None = None, timeout=(15, 35)) -> Any:
        self._wait_turn()
        return self.session.get(
            url,
            params=params,
            timeout=timeout,
            headers={
                **_TSETMC_HEADERS,
                "Referer": "https://www.codal.ir/",
                "Origin": "https://www.codal.ir",
            },
        )

    def _parse_retry_after(self, response: Any) -> int:
        retry_after = getattr(response, "headers", {}).get("Retry-After", "")
        try:
            return max(60, int(float(retry_after)))
        except (TypeError, ValueError):
            return self.default_cooldown_seconds

    @staticmethod
    def _response_payload(response: Any) -> dict[str, Any]:
        try:
            payload = response.json()
        except (ValueError, TypeError):
            payload = _xml_search_payload(response.content)
        if not isinstance(payload, dict) or not isinstance(payload.get("Letters"), list):
            try:
                payload = _xml_search_payload(response.content)
            except Exception as exc:
                raise RuntimeError("Unexpected Codal search response format") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("Letters"), list):
            raise RuntimeError("Codal response does not contain a Letters list")
        return payload

    def search_page(self, letter_type: int, page: int = 1) -> dict[str, Any]:
        today = jdatetime.date.today().strftime("%Y/%m/%d")
        params = {
            "Audited": "true", "AuditorRef": -1, "Category": -1, "Childs": "false",
            "CompanyState": -1, "CompanyType": -1, "Consolidatable": "true",
            "IsNotAudited": "false", "Length": -1, "LetterType": int(letter_type),
            "Mains": "true", "NotAudited": "true", "PageNumber": max(1, int(page)),
            "Publisher": "false", "ReportingType": -1, "TracingNo": -1,
            "search": "true", "Symbol": "", "FromDate": "1400/01/01", "ToDate": today,
        }
        try:
            response = self._get(self.search_url, params=params, timeout=(15, 35))
        except requests.RequestException as exc:
            raise CodalConnectionError(
                f"Codal primary connection failed: {type(exc).__name__}"
            ) from exc
        if response.status_code == 429:
            cooldown = self._parse_retry_after(response)
            self.primary_cooldown_seconds = max(self.primary_cooldown_seconds, cooldown)
            raise CodalRateLimitError(
                cooldown, status_code=429, attempted_routes=["codal-primary=HTTP 429"]
            )
        if response.status_code >= 400:
            raise CodalConnectionError(f"Codal primary returned HTTP {response.status_code}")
        try:
            payload = self._response_payload(response)
            total = int(str(payload.get("Total", "0") or "0").replace(",", ""))
        except Exception as exc:
            raise CodalConnectionError(
                f"Codal primary response invalid: {type(exc).__name__}"
            ) from exc
        self.last_success_url = self.search_url
        self.last_source = "codal-direct"
        self.last_source_label = "کدال مستقیم"
        return {
            "letters": [item for item in payload.get("Letters", []) if isinstance(item, dict)],
            "total": total, "page": int(page), "letter_type": int(letter_type),
        }

    def _search_direct(self, normalized_types: tuple[int, ...], pages_per_type: int) -> list[dict[str, str]]:
        results: dict[str, dict[str, str]] = {}
        for letter_type in normalized_types:
            for page in range(1, max(1, int(pages_per_type)) + 1):
                payload = self.search_page(letter_type, page)
                letters = payload["letters"]
                if not letters:
                    break
                for item in letters:
                    normalized = normalize_report(item, letter_type)
                    if normalized:
                        results.setdefault(normalized["tracing_no"], normalized)
                total = payload["total"]
                if total and page * len(letters) >= total:
                    break
        return sorted(results.values(), key=lambda item: item.get("published_at", ""), reverse=True)

    def _attachment_url(
        self, tracing_no: str, main_table_row_id: Any, title: str = ""
    ) -> str:
        metadata: list[dict[str, Any]] = []
        if tracing_no:
            try:
                response = self._get(
                    f"{TSETMC_API_BASE}/Codal/GetFileAttachmentByTracingNo/{quote(tracing_no, safe='')}"
                )
                metadata = _safe_tsetmc_payload(response, "fileAttachment")
            except Exception:
                metadata = []
        if not metadata and main_table_row_id not in (None, ""):
            try:
                response = self._get(
                    f"{TSETMC_API_BASE}/Codal/GetFileAttachmentByMainTableRowId/{quote(str(main_table_row_id), safe='')}"
                )
                metadata = _safe_tsetmc_payload(response, "fileAttachment")
            except Exception:
                metadata = []
        if not metadata or not tracing_no:
            return ""

        supported = {"pdf", "png", "jpg", "jpeg", "webp", "bmp"}

        def attachment_details(item: dict[str, Any]) -> tuple[str, str]:
            filename = str(field(
                item,
                "fileName", "FileName", "filename", "fileDescription", "FileDescription",
                "description", "Description", "attachmentName", "AttachmentName", "name", "Name",
                default="",
            ) or "").strip()
            raw_extension = str(field(
                item,
                "fileExtension", "FileExtension", "extension", "Extension",
                "contentType", "ContentType", "mimeType", "MimeType",
                default="",
            ) or "").strip().lower()
            extension = raw_extension.rsplit("/", 1)[-1].split(";", 1)[0].lstrip(".")
            if extension not in supported and "." in filename:
                filename_extension = filename.rsplit(".", 1)[-1].strip().lower().lstrip(".")
                if filename_extension in supported:
                    extension = filename_extension
            return filename, extension

        attachments = []
        for item in metadata:
            filename, extension = attachment_details(item)
            if extension in supported:
                attachments.append((item, filename, extension))
        if not attachments:
            return ""

        title_normalized = _normalise_persian_title(title)
        title_terms = [
            token for token in (
                "زمانبندی", "پرداخت", "سود", "سهام", "سنوات", "تقسیم", "آگهی", "اطلاعیه"
            )
            if token in title_normalized
        ]

        def attachment_rank(entry: tuple[dict[str, Any], str, str]) -> tuple[bool, bool, int, int, str]:
            item, filename, extension = entry
            normalized_name = _normalise_persian_title(filename)
            score = sum(3 for token in title_terms if token in normalized_name)
            lowered_name = filename.casefold()
            is_ui_asset = any(
                token in lowered_name
                for token in ("logo", "icon", "banner", "captcha", "favicon")
            )
            try:
                row_order = int(field(item, "rowOrder", "RowOrder", default=999999) or 999999)
            except (TypeError, ValueError):
                row_order = 999999
            # A PDF always outranks an image, even when the image filename
            # happens to share more words with the notice title.
            return (extension != "pdf", is_ui_asset, -score, row_order, filename.casefold())

        attachments.sort(key=attachment_rank)
        row_order = field(attachments[0][0], "rowOrder", "RowOrder", default=None)
        if row_order is None:
            return ""
        return (
            f"{TSETMC_API_BASE}/Codal/GetAttachmentContentFileByTracingNoAndRowOrder/"
            f"{quote(tracing_no, safe='')}/{quote(str(row_order), safe='')}"
        )

    def _normalise_tsetmc_report(
        self, item: dict[str, Any], requested_types: tuple[int, ...]
    ) -> dict[str, str] | None:
        title = str(field(item, "title", "Title", default="") or "").strip()
        inferred_type = classify_tsetmc_dividend_type(title)
        if inferred_type is None or inferred_type not in requested_types:
            return None
        tracing_no = str(field(item, "tracingNo", "TracingNo", default="") or "").strip()
        if not tracing_no:
            return None
        symbol = str(field(item, "symbol", "Symbol", default="") or "").strip()
        company_name = str(field(item, "name", "CompanyName", default="") or "").strip()
        main_table_row_id = field(item, "mainTableRowID", "MainTableRowID", default="")
        published_at = str(
            field(item, "publishDateTime_Gregorian", "sentDateTime_Gregorian", default="") or ""
        ).strip()
        pdf_url = self._attachment_url(tracing_no, main_table_row_id, title)
        return {
            "tracing_no": tracing_no,
            # TSETMC prepared data omits Codal LetterSerial; tracingNo is the stable local reference.
            "letter_serial": f"tsetmc-{tracing_no}",
            "letter_type": str(inferred_type),
            "letter_type_label": LETTER_TYPE_LABELS.get(inferred_type, "اطلاعیه مرتبط با سود سهام"),
            "symbol": symbol,
            "company_name": company_name,
            "title": title or "اطلاعیه مرتبط با سود سهام",
            "published_at": published_at,
            "report_url": (
                "https://www.codal.ir/ReportList.aspx?search&TracingNo=" + quote(tracing_no, safe="")
            ),
            "pdf_url": pdf_url,
            "attachment_url": "",
        }

    def _normalise_tsetmc_reports(
        self, records: list[dict[str, Any]], requested_types: tuple[int, ...]
    ) -> list[dict[str, str]]:
        results: dict[str, dict[str, str]] = {}
        for item in records:
            normalized = self._normalise_tsetmc_report(item, requested_types)
            if normalized:
                results.setdefault(normalized["tracing_no"], normalized)
        return sorted(results.values(), key=lambda item: item.get("published_at", ""), reverse=True)

    def _fetch_tsetmc_global(self, requested_types: tuple[int, ...]) -> list[dict[str, str]]:
        url = f"{TSETMC_API_BASE}/Codal/GetPreparedData/{self.tsetmc_top}"
        response = self._get(url, timeout=(15, 45))
        records = _safe_tsetmc_payload(response, "preparedData")
        reports = self._normalise_tsetmc_reports(records, requested_types)
        self.last_success_url = url
        self.last_source = "tsetmc-global"
        self.last_source_label = "TSETMC ـ فهرست سراسری اطلاعیه‌ها"
        return reports

    def _instrument_code_for_symbol(self, symbol: str) -> str:
        url = f"{TSETMC_API_BASE}/Instrument/GetInstrumentSearch/{quote(symbol, safe='')}"
        response = self._get(url)
        matches = _safe_tsetmc_payload(response, "instrumentSearch")
        exact = [
            item for item in matches
            if _normalise_persian_title(field(item, "lVal18AFC", "symbol", default="")) ==
               _normalise_persian_title(symbol)
        ]
        candidates = exact or matches
        if not candidates:
            return ""
        return str(field(candidates[0], "insCode", "InsCode", default="") or "").strip()

    def _fetch_tsetmc_by_symbols(
        self, requested_types: tuple[int, ...], known_symbols: list[str] | tuple[str, ...] | None
    ) -> list[dict[str, str]]:
        symbols = []
        for symbol in known_symbols or []:
            text = str(symbol or "").strip()
            if text and text not in symbols:
                symbols.append(text)
        symbols = symbols[: self.symbol_fallback_limit]
        if not symbols:
            raise CodalConnectionError("TSETMC per-symbol fallback has no cached symbols to query")

        results: dict[str, dict[str, str]] = {}
        successful_symbols = 0
        attempts: list[str] = []
        for symbol in symbols:
            try:
                ins_code = self._instrument_code_for_symbol(symbol)
                if not ins_code:
                    attempts.append(f"{symbol}=no-instrument-code")
                    continue
                url = (
                    f"{TSETMC_API_BASE}/Codal/GetPreparedDataByInsCode/"
                    f"{self.tsetmc_top}/{quote(ins_code, safe='')}"
                )
                response = self._get(url, timeout=(15, 45))
                records = _safe_tsetmc_payload(response, "preparedData")
                successful_symbols += 1
                for report in self._normalise_tsetmc_reports(records, requested_types):
                    results.setdefault(report["tracing_no"], report)
                attempts.append(f"{symbol}=OK")
            except Exception as exc:
                attempts.append(f"{symbol}={type(exc).__name__}")
        self.last_attempts.extend(attempts)
        if not successful_symbols:
            raise CodalConnectionError(
                "TSETMC per-symbol fallback failed for all cached symbols: " + ";".join(attempts)
            )
        return sorted(results.values(), key=lambda item: item.get("published_at", ""), reverse=True)

    def search_configured_types(
        self,
        letter_types: Any = None,
        *,
        pages_per_type: int = 1,
        skip_primary: bool = False,
        known_symbols: list[str] | tuple[str, ...] | None = None,
    ) -> list[dict[str, str]]:
        """Try Codal direct, TSETMC global feed, then cached-symbol TSETMC feed."""
        normalized_types = parse_letter_type_ids(letter_types)
        self.primary_cooldown_seconds = 0
        self.last_success_url = ""
        self.last_source = ""
        self.last_source_label = ""
        self.last_attempts = []
        errors: list[str] = []

        if skip_primary:
            errors.append("codal-primary=skipped-during-cooldown")
        else:
            try:
                reports = self._search_direct(normalized_types, pages_per_type)
                self.last_attempts = ["codal-primary=OK"]
                return reports
            except CodalRateLimitError as exc:
                self.primary_cooldown_seconds = exc.cooldown_seconds
                errors.append(f"codal-primary=HTTP 429 ({exc.cooldown_seconds}s)")
            except Exception as exc:
                errors.append(f"codal-primary={type(exc).__name__}")

        try:
            reports = self._fetch_tsetmc_global(normalized_types)
            self.last_attempts = errors + ["tsetmc-global=OK"]
            return reports
        except Exception as exc:
            errors.append(f"tsetmc-global={type(exc).__name__}")

        try:
            reports = self._fetch_tsetmc_by_symbols(normalized_types, known_symbols)
            self.last_source = "tsetmc-symbols"
            self.last_source_label = "TSETMC ـ دریافت نمادمحور"
            self.last_success_url = f"{TSETMC_API_BASE}/Codal/GetPreparedDataByInsCode/"
            self.last_attempts = errors + ["tsetmc-symbols=OK"] + self.last_attempts
            return reports
        except Exception as exc:
            errors.append(f"tsetmc-symbols={type(exc).__name__}")

        self.last_attempts = errors
        if self.primary_cooldown_seconds:
            raise CodalRateLimitError(
                self.primary_cooldown_seconds, status_code=429, attempted_routes=errors
            )
        raise CodalConnectionError("All Codal retrieval methods failed: " + "; ".join(errors))
