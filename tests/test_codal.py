import unittest

from dividend_watcher.codal import (
    DEFAULT_LETTER_TYPES,
    CodalClient,
    normalize_report,
    parse_letter_type_ids,
)


class FakeResponse:
    status_code = 200
    headers = {}

    def __init__(self, payload):
        self.payload = payload
        self.content = b""

    def json(self):
        return self.payload

    def raise_for_status(self):
        return None


class FakeSession:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def get(self, url, *, params, timeout, headers):
        self.calls.append({"url": url, "params": params})
        return FakeResponse(self.payload)


class CodalTypesTests(unittest.TestCase):
    def test_default_types_include_current_and_past_year_schedule(self):
        self.assertEqual(DEFAULT_LETTER_TYPES, (30, 2225))

    def test_parse_configured_types_accepts_multiple_delimiters(self):
        self.assertEqual(parse_letter_type_ids("30, 2225، 3456"), (30, 2225, 3456))

    def test_parse_configured_types_deduplicates(self):
        self.assertEqual(parse_letter_type_ids("30,30,2225"), (30, 2225))

    def test_parse_configured_types_rejects_bad_values(self):
        with self.assertRaises(ValueError):
            parse_letter_type_ids("30,n13")

    def test_normalize_report_preserves_requested_type(self):
        report = {
            "TracingNo": 123456,
            "LetterType": 2225,
            "Url": "/Reports/Decision.aspx?LetterSerial=ABC%3D%3D",
            "Symbol": "نماد",
            "Title": "زمان‌بندی پرداخت سود سنوات گذشته",
        }
        normalized = normalize_report(report, 2225)
        self.assertIsNotNone(normalized)
        self.assertEqual(normalized["letter_type"], "2225")
        self.assertIn("let=2225", normalized["pdf_url"])

    def test_normalize_report_rejects_mismatched_response_type(self):
        report = {
            "TracingNo": 123456,
            "LetterType": 30,
            "Url": "/Reports/Decision.aspx?LetterSerial=ABC",
        }
        self.assertIsNone(normalize_report(report, 2225))

    def test_client_queries_requested_letter_type(self):
        payload = {
            "Total": "1",
            "Letters": [{
                "TracingNo": 123456,
                "LetterType": 2225,
                "Url": "/Reports/Decision.aspx?LetterSerial=ABC",
                "Symbol": "نماد",
                "Title": "زمان‌بندی پرداخت سود سنوات گذشته",
            }],
        }
        session = FakeSession(payload)
        client = CodalClient(session=session, min_request_interval=1)
        result = client.search_page(2225, page=1)
        self.assertEqual(result["letter_type"], 2225)
        self.assertEqual(result["total"], 1)
        self.assertEqual(session.calls[0]["params"]["LetterType"], 2225)


if __name__ == "__main__":
    unittest.main()
