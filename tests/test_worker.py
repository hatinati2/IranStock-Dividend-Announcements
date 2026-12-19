import unittest

from dividend_watcher.worker import _is_recent_report, _parse_published_at


class PublicationDateTests(unittest.TestCase):
    def test_jalali_publish_timestamp_is_converted(self):
        parsed = _parse_published_at("۱۴۰۵/۰۲/۰۲ ۰۹:۳۷:۴۰")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.year, 2026)
        self.assertEqual(parsed.hour, 9)
        self.assertEqual(parsed.minute, 37)

    def test_gregorian_tsetmc_timestamp_is_parsed(self):
        parsed = _parse_published_at("2026-12-19T10:14:19")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.year, 2026)
        self.assertEqual(parsed.month, 12)
        self.assertEqual(parsed.day, 19)

    def test_old_jalali_report_is_not_recent(self):
        report = {"published_at": "1405/02/02 09:37:40"}
        self.assertFalse(_is_recent_report(report, max_age_days=30))

    def test_report_without_verified_publication_date_is_rejected(self):
        self.assertFalse(_is_recent_report({"published_at": ""}, max_age_days=30))


if __name__ == "__main__":
    unittest.main()
