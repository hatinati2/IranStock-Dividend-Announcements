from __future__ import annotations

import json
import re
import threading
import time
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

import jdatetime
import requests

CODAL_SEARCH_URL = "https://search.codal.ir/api/search/v2/q"
N13_LETTER_TYPE = 30


class CodalRateLimitError(RuntimeError):
    def __init__(self, cooldown_seconds: int, status_code: int = 429):
        self.cooldown_seconds = max(60, int(cooldown_seconds))
        self.status_code = status_code
        super().__init__(f"Codal rate limited the request; cooldown={self.cooldown_seconds}s")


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


def normalize_report(report: dict[str, Any]) -> dict[str, str] | None:
    raw_type = str(field(report, "LetterType", "letterType", default="") or "").strip()
    if raw_type.isdigit() and int(raw_type) != N13_LETTER_TYPE:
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

    report_url = absolute(field(report, "Url", "url", default=""))
    if not report_url:
        from urllib.parse import quote
        report_url = (
            "https://www.codal.ir/Reports/Decision.aspx?LetterSerial="
            + quote(serial, safe="")
            + f"&rt=0&let={N13_LETTER_TYPE}&ct=0&ft=-1"
        )

    pdf_url = absolute(field(report, "PdfUrl", "PDFUrl", "pdfUrl", default=""))
    if not pdf_url:
        from urllib.parse import quote
        pdf_url = (
            "https://www.codal.ir/DownloadFile.aspx?hs="
            + quote(serial, safe="")
            + f"&ft=1005&let={N13_LETTER_TYPE}"
        )

    attachment_url = absolute(field(report, "AttachmentUrl", "attachmentUrl", default=""))
    if not attachment_url:
        from urllib.parse import quote
        attachment_url = (
            "https://www.codal.ir/Reports/Attachment.aspx?LetterSerial="
            + quote(serial, safe="")
        )

    return {
        "tracing_no": tracing_no,
        "letter_serial": serial,
        "symbol": str(field(report, "Symbol", "symbol", default="") or "").strip(),
        "company_name": str(field(report, "CompanyName", "company", default="") or "").strip(),
        "title": str(field(report, "Title", "title", default="اطلاعیه زمان‌بندی پرداخت سود") or "").strip(),
        "published_at": str(
            field(report, "PublishDateTime", "SentDateTime", "publishDateTime_Gregorian", default="") or ""
        ).strip(),
        "report_url": report_url,
        "pdf_url": pdf_url,
        "attachment_url": attachment_url,
    }


class CodalClient:
    """Rate-limited all-market search for Codal issuer letter type N-13."""

    def __init__(
        self,
        *,
        session: requests.Session | None = None,
        min_request_interval: float = 2.5,
        default_cooldown_seconds: int = 1800,
        search_url: str = CODAL_SEARCH_URL,
    ):
        self.session = session or requests.Session()
        self.min_request_interval = max(1.0, float(min_request_interval))
        self.default_cooldown_seconds = max(60, int(default_cooldown_seconds))
        self.search_url = search_url
        self._lock = threading.Lock()
        self._last_request = 0.0

    def _wait_turn(self) -> None:
        with self._lock:
            elapsed = time.monotonic() - self._last_request
            delay = self.min_request_interval - elapsed
            if delay > 0:
                time.sleep(delay)
            self._last_request = time.monotonic()

    def search_page(self, page: int = 1) -> list[dict[str, Any]]:
        self._wait_turn()
        today = jdatetime.date.today().strftime("%Y/%m/%d")
        params = {
            "Audited": "true",
            "AuditorRef": -1,
            "Category": -1,
            "Childs": "false",
            "CompanyState": -1,
            "CompanyType": -1,
            "Consolidatable": "true",
            "IsNotAudited": "false",
            "Length": -1,
            "LetterType": N13_LETTER_TYPE,
            "Mains": "true",
            "NotAudited": "true",
            "PageNumber": max(1, int(page)),
            "Publisher": "false",
            "ReportingType": -1,
            "TracingNo": -1,
            "search": "true",
            "Symbol": "",
            "FromDate": "1400/01/01",
            "ToDate": today,
        }
        response = self.session.get(
            self.search_url,
            params=params,
            timeout=(15, 35),
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126 Safari/537.36",
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
                "Referer": "https://www.codal.ir/",
                "Origin": "https://www.codal.ir",
            },
        )
        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After", "")
            try:
                cooldown = int(retry_after)
            except (TypeError, ValueError):
                cooldown = self.default_cooldown_seconds
            raise CodalRateLimitError(cooldown)
        response.raise_for_status()

        try:
            payload = response.json()
        except (ValueError, json.JSONDecodeError):
            payload = _xml_search_payload(response.content)

        letters = payload.get("Letters") if isinstance(payload, dict) else None
        if not isinstance(letters, list):
            try:
                payload = _xml_search_payload(response.content)
                letters = payload.get("Letters", [])
            except Exception as exc:
                raise RuntimeError("Unexpected Codal search response format") from exc
        return [item for item in letters if isinstance(item, dict)]
