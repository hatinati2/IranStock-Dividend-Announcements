import io
import unittest
from unittest.mock import patch

from PIL import Image

from dividend_watcher.media import (
    _image_candidates,
    apply_watermark,
    build_disclosure_images,
)


def sample_png() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (480, 640), "white").save(output, format="PNG")
    return output.getvalue()


class MediaTests(unittest.TestCase):
    def test_direct_image_attachment_is_used_without_pdf_fetch(self):
        image_bytes = sample_png()
        with patch(
            "dividend_watcher.media._download",
            return_value=(image_bytes, "image/png"),
        ) as download:
            images = _image_candidates(
                object(),
                "https://www.codal.ir/Reports/Attachment.aspx?LetterSerial=abc",
            )
        self.assertEqual(images, [image_bytes])
        download.assert_called_once()

    def test_html_attachment_page_is_not_mistaken_for_report_images(self):
        with patch(
            "dividend_watcher.media._download",
            return_value=(b"<html><body><img src='/logo.png'></body></html>", "text/html"),
        ):
            images = _image_candidates(
                object(),
                "https://www.codal.ir/Reports/Attachment.aspx?LetterSerial=abc",
            )
        self.assertEqual(images, [])

    def test_english_watermark_is_not_reordered(self):
        from dividend_watcher.media import _shape_rtl
        self.assertEqual(_shape_rtl("MY WATERMARK 123"), "MY WATERMARK 123")

    def test_direct_image_is_watermarked_and_ready_to_send(self):
        image_bytes = sample_png()
        report = {
            "attachment_url": "https://www.codal.ir/Reports/Attachment.aspx?LetterSerial=abc",
            "pdf_url": "https://www.codal.ir/DownloadFile.aspx?hs=abc&ft=1005&let=30",
            "report_url": "https://www.codal.ir/Reports/Decision.aspx?LetterSerial=abc",
        }
        with patch(
            "dividend_watcher.media._download",
            return_value=(image_bytes, "image/png"),
        ) as download:
            rendered = build_disclosure_images(object(), report, "کانال زمان‌بندی سود")
        self.assertEqual(len(rendered), 1)
        with Image.open(io.BytesIO(rendered[0])) as output:
            self.assertEqual(output.format, "JPEG")
            self.assertEqual(output.size, (480, 640))
        download.assert_called_once()

    def test_pdf_signature_is_detected_with_octet_stream_and_leading_whitespace(self):
        from dividend_watcher.media import _looks_like_pdf
        self.assertTrue(_looks_like_pdf(b" \n%PDF-1.7\\nexample"))
        self.assertFalse(_looks_like_pdf(b"<html>not a PDF</html>"))

    def test_pdf_mime_with_non_pdf_content_is_rejected(self):
        report = {
            "attachment_url": "",
            "pdf_url": "https://www.codal.ir/DownloadFile.aspx?hs=abc&ft=1005&let=30",
            "report_url": "https://www.codal.ir/Reports/Decision.aspx?LetterSerial=abc",
        }
        with patch(
            "dividend_watcher.media._download",
            return_value=(b"<html>captcha</html>", "application/pdf"),
        ):
            with self.assertRaisesRegex(ValueError, "not a PDF"):
                build_disclosure_images(object(), report, "WATERMARK")

    def test_tsetmc_pdf_download_host_is_allowed(self):
        from dividend_watcher.media import _safe_codal_url
        url = "https://cdn.tsetmc.com/api/Codal/GetAttachmentContentFileByTracingNoAndRowOrder/1657523/2"
        self.assertEqual(_safe_codal_url(url), url)

    def test_apply_watermark_returns_valid_jpeg(self):
        result = apply_watermark(sample_png(), "اعلام زمان‌بندی پرداخت سود")
        with Image.open(io.BytesIO(result)) as output:
            self.assertEqual(output.format, "JPEG")
            self.assertEqual(output.size, (480, 640))

    def test_watermark_uses_high_contrast_gold_text(self):
        result = apply_watermark(sample_png(), "DIVIDEND NOTICE")
        with Image.open(io.BytesIO(result)) as output:
            pixels = list(output.convert("RGB").getdata())
        gold_pixels = sum(
            1 for red, green, blue in pixels
            if red > 220 and green > 150 and blue < 100
        )
        self.assertGreater(gold_pixels, 20)


if __name__ == "__main__":
    unittest.main()
