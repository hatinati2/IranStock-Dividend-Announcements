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

    def test_dashboard_redirects_when_not_authenticated(self):
        response = self.client.get("/dividend-test/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/dividend-test/login", response.headers["Location"])


if __name__ == "__main__":
    unittest.main()
