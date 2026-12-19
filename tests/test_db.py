import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dividend_watcher import db


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "test.sqlite3"
        self.path_patch = patch.object(db, "DB_PATH", self.path)
        self.path_patch.start()
        db.initialize()

    def tearDown(self):
        self.path_patch.stop()
        self.temp.cleanup()

    def sample(self):
        return {
            "tracing_no": "10001",
            "letter_serial": "serial-1",
            "letter_type": "30",
            "symbol": "نماد",
            "title": "زمان‌بندی پرداخت سود",
            "published_at": "۱۴۰۵/۰۹/۲۸ ۱۰:۰۰:۰۰",
            "report_url": "https://www.codal.ir/report",
            "pdf_url": "https://www.codal.ir/pdf",
            "attachment_url": "https://www.codal.ir/attachment",
        }

    def test_baseline_is_not_counted_as_sent(self):
        self.assertTrue(db.add_disclosure(self.sample(), baseline=True))
        data = db.dashboard_data()
        self.assertEqual(data["counts"].get("baseline"), 1)
        self.assertEqual(data["counts"].get("sent", 0), 0)
        self.assertEqual(data["counts"].get("pending", 0), 0)

    def test_new_disclosure_enters_pending_queue(self):
        self.assertTrue(db.add_disclosure(self.sample(), baseline=False))
        self.assertEqual(len(db.get_pending()), 1)

    def test_tracing_number_deduplicates(self):
        self.assertTrue(db.add_disclosure(self.sample()))
        self.assertFalse(db.add_disclosure(self.sample()))
        self.assertEqual(db.dashboard_data()["total"], 1)


if __name__ == "__main__":
    unittest.main()
