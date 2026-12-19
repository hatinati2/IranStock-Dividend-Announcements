import unittest

import requests

from dividend_watcher.codal import (
    DEFAULT_LETTER_TYPES,
    DEFAULT_CODAL_SEARCH_URLS,
    CodalClient,
    CodalConnectionError,
    CodalRateLimitError,
    classify_tsetmc_dividend_type,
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
    def test_only_real_codal_api_is_primary(self):
        self.assertEqual(DEFAULT_CODAL_SEARCH_URLS, (
            "https://search.codal.ir/api/search/v2/q",
        ))

    def test_direct_codal_rate_limit_falls_back_to_global_tsetmc(self):
        sample = {
            "id": 779748, "symbol": "اسیاتک", "name": "شرکت نمونه",
            "title": "زمانبندی پرداخت سود دوره 12 ماهه منتهی به 1404/12/29",
            "publishDateTime_Gregorian": "2026-12-19T10:14:19",
            "mainTableRowID": 787000, "tracingNo": "1657523",
        }
        session = SequenceSession([
            SequenceResponse(status_code=429, headers={"Retry-After": "600"}),
            SequenceResponse(payload={"preparedData": [sample]}),
            SequenceResponse(payload={"fileAttachment": [
                {"fileExtension": "pdf", "tracingNo": "1657523", "rowOrder": 2}
            ]}),
        ])
        client = CodalClient(session=session, min_request_interval=1)
        reports = client.search_configured_types((30, 2225))
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0]["tracing_no"], "1657523")
        self.assertEqual(reports[0]["letter_type"], "30")
        self.assertTrue(reports[0]["pdf_url"].endswith("/1657523/2"))
        self.assertEqual(client.last_source, "tsetmc-global")
        self.assertEqual(client.primary_cooldown_seconds, 600)

    def test_tsetmc_title_classification(self):
        self.assertEqual(classify_tsetmc_dividend_type("زمانبندی پرداخت سود دوره سالانه"), 30)
        self.assertEqual(classify_tsetmc_dividend_type("پرداخت سود سهام سنوات گذشته"), 2225)
        self.assertIsNone(classify_tsetmc_dividend_type("افشای اطلاعات بااهمیت"))

    def test_tsetmc_resubmission_is_excluded(self):
        self.assertIsNone(
            classify_tsetmc_dividend_type("ارسال مجدد زمان‌بندی پرداخت سود دوره سالانه")
        )

    def test_direct_codal_resubmission_is_excluded(self):
        report = {
            "TracingNo": 123456,
            "LetterType": 30,
            "Url": "/Reports/Decision.aspx?LetterSerial=ABC",
            "Title": "ارسال مجدد زمان‌بندی پرداخت سود",
        }
        self.assertIsNone(normalize_report(report, 30))

    def test_pdf_attachment_is_preferred_over_matching_image(self):
        session = SequenceSession([
            SequenceResponse(payload={"fileAttachment": [
                {
                    "fileExtension": "png",
                    "fileName": "زمان‌بندی پرداخت سود.png",
                    "rowOrder": 1,
                },
                {
                    "fileExtension": "pdf",
                    "fileName": "گزارش اصلی.pdf",
                    "rowOrder": 2,
                },
            ]})
        ])
        client = CodalClient(session=session, min_request_interval=1)
        url = client._attachment_url("1657523", "", "زمان‌بندی پرداخت سود")
        self.assertTrue(url.endswith("/1657523/2"))

    def test_pdf_extension_can_be_inferred_from_filename(self):
        session = SequenceSession([
            SequenceResponse(payload={"fileAttachment": [
                {"fileName": "report.PDF", "rowOrder": 3},
            ]})
        ])
        client = CodalClient(session=session, min_request_interval=1)
        url = client._attachment_url("1657523", "", "گزارش")
        self.assertTrue(url.endswith("/1657523/3"))

    def test_skips_primary_during_saved_cooldown(self):
        sample = {
            "tracingNo": "1657523", "symbol": "اسیاتک",
            "title": "زمانبندی پرداخت سود دوره 12 ماهه", "mainTableRowID": 787000,
        }
        session = SequenceSession([
            SequenceResponse(payload={"preparedData": [sample]}),
            SequenceResponse(payload={"fileAttachment": [{"fileExtension": "pdf", "rowOrder": 2}]}),
        ])
        client = CodalClient(session=session, min_request_interval=1)
        reports = client.search_configured_types((30,), skip_primary=True)
        self.assertEqual(len(reports), 1)
        self.assertEqual(len(session.calls), 2)
        self.assertIn("GetPreparedData/1000", session.calls[0]["url"])

    def test_falls_back_to_per_symbol_when_global_tsetmc_is_unavailable(self):
        sample = {
            "tracingNo": "1657523", "symbol": "اسیاتک",
            "title": "زمانبندی پرداخت سود دوره 12 ماهه", "mainTableRowID": 787000,
        }
        session = SequenceSession([
            requests.ConnectionError("codal blocked"),
            requests.ConnectionError("global TSETMC unavailable"),
            SequenceResponse(payload={"instrumentSearch": [
                {"insCode": "46348559193224090", "lVal18AFC": "اسیاتک"}
            ]}),
            SequenceResponse(payload={"preparedData": [sample]}),
            SequenceResponse(payload={"fileAttachment": [
                {"fileExtension": "pdf", "rowOrder": 2}
            ]}),
        ])
        client = CodalClient(session=session, min_request_interval=1)
        reports = client.search_configured_types((30,), known_symbols=["اسیاتک"])
        self.assertEqual(len(reports), 1)
        self.assertEqual(client.last_source, "tsetmc-symbols")
        self.assertIn(
            "GetPreparedDataByInsCode/1000/46348559193224090",
            session.calls[3]["url"],
        )



if __name__ == "__main__":
    unittest.main()
