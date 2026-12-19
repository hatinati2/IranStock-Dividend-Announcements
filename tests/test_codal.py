import unittest

import requests

from dividend_watcher.codal import (
    DEFAULT_LETTER_TYPES,
    DEFAULT_CODAL_SEARCH_URLS,
    CodalClient,
    CodalConnectionError,
    CodalRateLimitError,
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



class SequenceResponse(FakeResponse):
    def __init__(self, payload=None, status_code=200, headers=None, content=b""):
        super().__init__(payload or {"Total": "0", "Letters": []})
        self.status_code = status_code
        self.headers = headers or {}
        self.content = content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


class SequenceSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, *, params, timeout, headers):
        self.calls.append({"url": url, "params": params})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class CodalFailoverTests(unittest.TestCase):
    def test_default_configuration_has_three_ordered_routes(self):
        self.assertEqual(len(DEFAULT_CODAL_SEARCH_URLS), 3)
        self.assertEqual(
            DEFAULT_CODAL_SEARCH_URLS[0],
            "https://search.codal.ir/api/search/v2/q",
        )

    def test_falls_back_to_second_route_after_http_error(self):
        payload = {"Total": "1", "Letters": [{"TracingNo": 123}]}
        session = SequenceSession([
            SequenceResponse(status_code=503),
            SequenceResponse(payload=payload),
            SequenceResponse(payload={"Total": "0", "Letters": []}),
        ])
        client = CodalClient(session=session, min_request_interval=1)
        result = client.search_page(30)
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["connection_host"], "www.codal.ir")
        self.assertTrue(client.last_success_url.startswith("https://www.codal.ir/"))

    def test_falls_back_after_rate_limit_if_alternate_route_works(self):
        payload = {"Total": "0", "Letters": []}
        session = SequenceSession([
            SequenceResponse(status_code=429, headers={"Retry-After": "120"}),
            SequenceResponse(payload=payload),
        ])
        client = CodalClient(session=session, min_request_interval=1)
        result = client.search_page(30)
        self.assertEqual(result["letters"], [])
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(result["connection_host"], "www.codal.ir")

    def test_tries_all_three_routes_before_raising_rate_limit(self):
        session = SequenceSession([
            SequenceResponse(status_code=429, headers={"Retry-After": "90"}),
            SequenceResponse(status_code=429, headers={"Retry-After": "180"}),
            SequenceResponse(status_code=429, headers={"Retry-After": "120"}),
        ])
        client = CodalClient(session=session, min_request_interval=1)
        with self.assertRaises(CodalRateLimitError) as caught:
            client.search_page(30)
        self.assertEqual(len(session.calls), 3)
        self.assertEqual(caught.exception.cooldown_seconds, 180)
        self.assertEqual(len(caught.exception.attempted_routes), 3)

    def test_raises_connection_error_only_after_all_routes_fail(self):
        session = SequenceSession([
            requests.ConnectionError("offline"),
            SequenceResponse(status_code=503),
            SequenceResponse(status_code=404),
        ])
        client = CodalClient(session=session, min_request_interval=1)
        with self.assertRaises(CodalConnectionError):
            client.search_page(30)
        self.assertEqual(len(session.calls), 3)


if __name__ == "__main__":
    unittest.main()
