from __future__ import annotations

import io
import re
from urllib.parse import urljoin, urlparse

import fitz
import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont, ImageOps

MAX_DOWNLOAD_BYTES = 40 * 1024 * 1024
MAX_PDF_PAGES = 35
ALLOWED_HOSTS = {"codal.ir", "www.codal.ir", "search.codal.ir", "excel.codal.ir", "cdn.tsetmc.com"}


def _safe_codal_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"https", "http"} or parsed.hostname not in ALLOWED_HOSTS:
        raise ValueError("Refusing to fetch a non-Codal URL")
    return url


def _download(session: requests.Session, url: str, *, max_bytes: int = MAX_DOWNLOAD_BYTES) -> tuple[bytes, str]:
    safe_url = _safe_codal_url(url)
    response = session.get(
        safe_url,
        timeout=(15, 60),
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.codal.ir/"},
        stream=True,
    )
    response.raise_for_status()
    content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
    parts: list[bytes] = []
    total = 0
    for chunk in response.iter_content(chunk_size=64 * 1024):
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise ValueError(f"Downloaded Codal file exceeds {max_bytes} bytes")
        parts.append(chunk)
    return b"".join(parts), content_type


def _font(size: int, *, rtl: bool = False) -> ImageFont.ImageFont:
    if rtl:
        candidates = (
            "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
            "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "DejaVuSans.ttf",
        )
    else:
        candidates = (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
            "DejaVuSans.ttf",
        )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _contains_arabic(text: str) -> bool:
    return bool(re.search(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]", text))


def _shape_rtl(text: str) -> str:
    # English/Latin watermark text must remain left-to-right and must not be reshaped.
    if not _contains_arabic(text):
        return text
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        return get_display(arabic_reshaper.reshape(text))
    except Exception:
        return text


def apply_watermark(image_bytes: bytes, watermark: str) -> bytes:
    with Image.open(io.BytesIO(image_bytes)) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")

    if watermark.strip():
        width, height = image.size
        # Larger watermark baseline; the fit loop below still keeps it within the image.
        font_size = max(18, min(52, width // 26))
        has_arabic = _contains_arabic(watermark.strip())
        text = _shape_rtl(watermark.strip())
        overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        pad_x = max(12, width // 60)
        pad_y = max(8, height // 100)
        # Keep the whole watermark inside the image, including longer English text.
        while True:
            font = _font(font_size, rtl=has_arabic)
            stroke_width = max(2, font_size // 10)
            bbox = draw.textbbox(
                (0, 0), text, font=font, stroke_width=stroke_width
            )
            text_width = bbox[2] - bbox[0]
            text_height = bbox[3] - bbox[1]
            if text_width <= width - 2 * pad_x or font_size <= 9:
                break
            font_size -= 1
        x = max(pad_x - bbox[0], width - text_width - pad_x - bbox[0])
        y = max(pad_y, height - text_height - pad_y * 2)
        rect = (
            max(0, x + bbox[0] - pad_x),
            max(0, y - pad_y),
            min(width, x + bbox[2] + pad_x),
            min(height, y + text_height + pad_y),
        )
        draw.rounded_rectangle(rect, radius=max(4, font_size // 3), fill=(0, 0, 0, 105))
        # Bright gold fill with a thick near-black outline stays readable on
        # both light paper backgrounds and dark/colored parts of the report.
        draw.text(
            (x, y - bbox[1]),
            text,
            font=font,
            fill=(255, 215, 0, 255),
            stroke_width=stroke_width,
            stroke_fill=(8, 8, 8, 255),
        )
        image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")

    output = io.BytesIO()
    image.save(output, format="JPEG", quality=90, optimize=True)
    return output.getvalue()


def _image_candidates(session: requests.Session, attachment_url: str) -> list[bytes]:
    """Accept an attachment URL only when it directly returns an image.

    Codal's HTML attachment page can contain logos and UI images which are not
    part of the dividend notice. The actual notice is fetched from pdf_url.
    """
    if not attachment_url:
        return []
    try:
        data, content_type = _download(session, attachment_url, max_bytes=12 * 1024 * 1024)
    except Exception:
        return []
    is_image = (
        content_type.startswith("image/")
        or data[:8] == b"\x89PNG\r\n\x1a\n"
        or data[:3] == b"\xff\xd8\xff"
        or data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    )
    return [data] if is_image else []


def _looks_like_pdf(data: bytes) -> bool:
    # Some Codal/TSETMC download responses use octet-stream or prepend whitespace.
    return b"%PDF-" in data[:1024]


def _render_pdf(pdf_bytes: bytes) -> list[bytes]:
    document = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        if document.needs_pass:
            raise ValueError("Codal PDF is password protected")
        if document.page_count < 1:
            raise ValueError("Codal PDF has no pages")
        if document.page_count > MAX_PDF_PAGES:
            raise ValueError(f"Codal PDF has {document.page_count} pages; limit is {MAX_PDF_PAGES}")
        rendered: list[bytes] = []
        matrix = fitz.Matrix(1.65, 1.65)
        for page in document:
            pixmap = page.get_pixmap(matrix=matrix, alpha=False)
            rendered.append(pixmap.tobytes("png"))
        return rendered
    finally:
        document.close()


def _html_to_images(session: requests.Session, report_url: str) -> list[bytes]:
    html, _ = _download(session, report_url, max_bytes=12 * 1024 * 1024)
    soup = BeautifulSoup(html, "html.parser")
    for node in soup(["script", "style", "noscript", "svg"]):
        node.decompose()
    text = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
    if not text:
        raise ValueError("Codal report has no readable HTML content")

    # Last-resort readable rendering when Codal does not expose a PDF or image.
    from PIL import ImageDraw
    page_width, page_height, margin = 1400, 1900, 80
    font = _font(28)
    pages: list[bytes] = []
    lines: list[str] = []
    for paragraph in text.splitlines():
        words = paragraph.split()
        current = ""
        for word in words:
            trial = f"{current} {word}".strip()
            if len(trial) > 65 and current:
                lines.append(current)
                current = word
            else:
                current = trial
        if current:
            lines.append(current)
        lines.append("")
    per_page = 48
    for start in range(0, len(lines), per_page):
        page_lines = lines[start:start + per_page]
        image = Image.new("RGB", (page_width, page_height), "white")
        draw = ImageDraw.Draw(image)
        y = margin
        for line in page_lines:
            draw.text((page_width - margin, y), _shape_rtl(line), fill="black", font=font, anchor="ra")
            y += 34
        output = io.BytesIO()
        image.save(output, format="PNG")
        pages.append(output.getvalue())
    return pages


def build_disclosure_images(
    session: requests.Session,
    report: dict[str, str],
    watermark: str,
) -> list[bytes]:
    # Use a direct image attachment only; HTML pages are ignored to avoid Codal UI logos.
    originals = _image_candidates(session, report.get("attachment_url", ""))
    if not originals:
        pdf_url = report.get("pdf_url", "")
        if not pdf_url:
            raise ValueError("Codal report has no PDF URL")
        pdf_bytes, mime = _download(session, pdf_url)
        if _looks_like_pdf(pdf_bytes):
            originals = _render_pdf(pdf_bytes)
        elif "pdf" in mime:
            raise ValueError("Codal marked the attachment as PDF, but the downloaded content is not a PDF")
        elif mime.startswith("image/"):
            originals = [pdf_bytes]
        else:
            report_url = report.get("report_url", "")
            if not report_url:
                raise ValueError("Codal returned neither a PDF nor an image")
            originals = _html_to_images(session, report_url)

    if not originals:
        raise ValueError("No report images could be prepared")
    return [apply_watermark(item, watermark) for item in originals]
