from __future__ import annotations

import os
import re
import secrets
from datetime import timedelta
from functools import wraps
from urllib.parse import urljoin

from flask import (
    Blueprint,
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash

from . import db
from .codal import parse_letter_type_ids
from .worker import start_worker


def _panel_path() -> str:
    value = os.environ.get("PANEL_PATH", "dividend").strip().strip("/")
    if not value:
        return ""
    if not re.fullmatch(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", value):
        raise RuntimeError("PANEL_PATH must contain URL-safe letters, numbers, underscores, or hyphens.")
    return "/" + value


def create_app(*, start_background_worker: bool = True) -> Flask:
    db.initialize()
    application = Flask(__name__, template_folder="../templates")
    application.secret_key = os.environ.get("SECRET_KEY") or secrets.token_urlsafe(48)
    prefix = _panel_path()
    application.config.update(
        SESSION_COOKIE_NAME="iranstock_dividend_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=False,
        SESSION_COOKIE_PATH=prefix or "/",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        SESSION_REFRESH_EACH_REQUEST=True,
        MAX_CONTENT_LENGTH=2 * 1024 * 1024,
    )

    panel = Blueprint("panel", __name__, url_prefix=prefix or None)

    def authenticated(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get("authenticated"):
                return redirect(url_for("panel.login"))
            return view(*args, **kwargs)
        return wrapped

    @panel.route("/", methods=["GET"])
    @authenticated
    def dashboard():
        settings = db.get_settings()
        return render_template(
            "dashboard.html",
            data=db.dashboard_data(),
            settings=settings,
            panel_path=prefix or "/",
        )

    @panel.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            username = request.form.get("username", "")
            password = request.form.get("password", "")
            expected_user = os.environ.get("ADMIN_USERNAME", "")
            password_hash = os.environ.get("ADMIN_PASSWORD_HASH", "")
            if (
                expected_user
                and username == expected_user
                and password_hash
                and check_password_hash(password_hash, password)
            ):
                session.clear()
                session.permanent = True
                session["authenticated"] = True
                session["csrf"] = secrets.token_urlsafe(24)
                return redirect(url_for("panel.dashboard"))
            flash("نام کاربری یا رمز عبور صحیح نیست.", "error")
        return render_template("login.html", panel_path=prefix or "/")

    @panel.post("/logout")
    @authenticated
    def logout():
        supplied = request.form.get("csrf", "")
        if not supplied or not secrets.compare_digest(supplied, session.get("csrf", "")):
            abort(400)
        session.clear()
        return redirect(url_for("panel.login"))

    @panel.post("/settings")
    @authenticated
    def save_panel_settings():
        supplied = request.form.get("csrf", "")
        if not supplied or not secrets.compare_digest(supplied, session.get("csrf", "")):
            abort(400)

        try:
            letter_types = parse_letter_type_ids(request.form.get("letter_type_ids", ""))
            interval = max(30, min(3600, int(request.form.get("poll_interval_seconds", "90"))))
            pages = max(1, min(20, int(request.form.get("pages_per_type", "1"))))
        except (ValueError, TypeError) as exc:
            flash(f"تنظیمات نامعتبر است: {exc}", "error")
            return redirect(url_for("panel.dashboard"))

        values = {
            "telegram_channel_id": request.form.get("telegram_channel_id", "").strip(),
            "watermark_text": request.form.get("watermark_text", "").strip(),
            "letter_type_ids": ",".join(str(item) for item in letter_types),
            "poll_interval_seconds": str(interval),
            "pages_per_type": str(pages),
        }
        token = request.form.get("telegram_bot_token", "").strip()
        if token:
            values["telegram_bot_token"] = token
        db.save_settings(values)
        db.log_event("INFO", "settings_saved", f"letter_types={values['letter_type_ids']}")
        flash("تنظیمات ذخیره شد.", "success")
        return redirect(url_for("panel.dashboard"))

    @panel.get("/health")
    def health():
        return {"status": "ok", "service": "iranstock-dividend"}, 200

    application.register_blueprint(panel)

    if start_background_worker and os.environ.get("DIVIDEND_DISABLE_WORKER") != "1":
        start_worker()

    return application


app = create_app()
