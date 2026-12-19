import os
import tempfile
import unittest
from pathlib import Path

from werkzeug.security import generate_password_hash

os.environ["DIVIDEND_DISABLE_WORKER"] = "1"
os.environ["PANEL_PATH"] = "dividend-test"
os.environ["ADMIN_USERNAME"] = "paneladmin"
os.environ["ADMIN_PASSWORD_HASH"] = generate_password_hash("test-password-123")
os.environ["SECRET_KEY"] = "web-test-secret"

from dividend_watcher import db

_TEMP_DIR = tempfile.TemporaryDirectory()
db.DB_PATH = Path(_TEMP_DIR.name) / "web-test.sqlite3"

from dividend_watcher.web import create_app


class PanelWebTests(unittest.TestCase):
    def setUp(self):
        db.initialize()
        self.app = create_app(start_background_worker=False)
        self.app.config.update(TESTING=True)
        self.client = self.app.test_client()

    def test_login_page_is_mounted_under_configured_path(self):
        response = self.client.get("/dividend-test/login")
        self.assertEqual(response.status_code, 200)
        self.assertIn("ورود به پنل".encode(), response.data)

    def test_login_redirects_to_panel_dashboard(self):
        response = self.client.post(
            "/dividend-test/login",
            data={"username": "paneladmin", "password": "test-password-123"},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("اعلام زمان‌بندی پرداخت سود سهام".encode(), response.data)

    def test_login_cookie_is_unique_and_scoped_to_this_panel_path(self):
        response = self.client.post(
            "/dividend-test/login",
            data={"username": "paneladmin", "password": "test-password-123"},
        )
        self.assertEqual(response.status_code, 302)
        cookie = response.headers.get("Set-Cookie", "")
        self.assertIn("iranstock_dividend_session=", cookie)
        self.assertIn("Path=/dividend-test", cookie)
        self.assertNotIn("; session=", cookie)

    def test_saving_telegram_channel_watermark_keeps_session_authenticated(self):
        self.client.post(
            "/dividend-test/login",
            data={"username": "paneladmin", "password": "test-password-123"},
        )
        with self.client.session_transaction(path="/dividend-test") as session:
            csrf = session["csrf"]
            self.assertTrue(session.get("authenticated"))

        response = self.client.post(
            "/dividend-test/settings",
            data={
                "csrf": csrf,
                "telegram_channel_id": "@sodtse",
                "letter_type_ids": "30,2225",
                "poll_interval_seconds": "90",
                "pages_per_type": "1",
                "watermark_text": "https://t.me/sodtse",
            },
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("تنظیمات ذخیره شد.".encode(), response.data)
        self.assertEqual(db.get_setting("watermark_text"), "https://t.me/sodtse")
        with self.client.session_transaction(path="/dividend-test") as session:
            self.assertTrue(session.get("authenticated"))

    def test_saving_proxy_configuration_and_preserving_api_hash(self):
        self.client.post(
            "/dividend-test/login",
            data={"username": "paneladmin", "password": "test-password-123"},
        )
        with self.client.session_transaction(path="/dividend-test") as session:
            csrf = session["csrf"]

        first = self.client.post(
            "/dividend-test/settings",
            data={
                "csrf": csrf,
                "telegram_channel_id": "@sodtse",
                "telegram_proxy": "socks5h://user:pass@proxy.example:1080",
                "telegram_api_id": "123456",
                "telegram_api_hash": "mtproto-api-hash",
                "letter_type_ids": "30,2225",
                "poll_interval_seconds": "90",
                "pages_per_type": "1",
                "watermark_text": "https://t.me/sodtse",
            },
            follow_redirects=True,
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(
            db.get_setting("telegram_proxy"),
            "socks5h://user:pass@proxy.example:1080",
        )
        self.assertEqual(db.get_setting("telegram_api_id"), "123456")
        self.assertEqual(db.get_setting("telegram_api_hash"), "mtproto-api-hash")

        second = self.client.post(
            "/dividend-test/settings",
            data={
                "csrf": csrf,
                "telegram_channel_id": "@sodtse",
                "telegram_proxy": "https://t.me/proxy?server=1.2.3.4&port=443&secret=abcdef0123456789",
                "telegram_api_id": "123456",
                "telegram_api_hash": "",
                "letter_type_ids": "30,2225",
                "poll_interval_seconds": "90",
                "pages_per_type": "1",
                "watermark_text": "https://t.me/sodtse",
            },
            follow_redirects=True,
        )
        self.assertEqual(second.status_code, 200)
        self.assertEqual(db.get_setting("telegram_api_hash"), "mtproto-api-hash")
        self.assertEqual(
            db.get_setting("telegram_proxy"),
            "https://t.me/proxy?server=1.2.3.4&port=443&secret=abcdef0123456789",
        )

    def test_dashboard_redirects_when_not_authenticated(self):
        response = self.client.get("/dividend-test/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/dividend-test/login", response.headers["Location"])


if __name__ == "__main__":
    unittest.main()
