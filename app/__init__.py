"""Skinparadise: a small catalogue website with WhatsApp ordering."""
import os
import secrets
from datetime import timedelta
from pathlib import Path

import click
from flask import Flask, abort, render_template, request, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

from . import db


def create_app(test_config=None):
    app = Flask(__name__)
    root = Path(__file__).resolve().parent.parent
    data = Path(os.environ.get("SP_DATA_DIR", root / "data"))
    production = os.environ.get("SP_PRODUCTION") == "1"

    app.config.update(
        DATA_DIR=data,
        SITE_URL=os.environ.get("SP_SITE_URL", "").rstrip("/"),
        SECRET_KEY=os.environ.get("SP_SECRET_KEY"),
        MAX_CONTENT_LENGTH=30 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=production,
        PERMANENT_SESSION_LIFETIME=timedelta(days=7),
    )
    if test_config:
        app.config.update(test_config)

    data = app.config["DATA_DIR"] = Path(app.config["DATA_DIR"])
    (data / "uploads").mkdir(parents=True, exist_ok=True)
    app.config["DATABASE"] = data / "shop.db"

    if not app.config["SECRET_KEY"]:
        if production:
            raise RuntimeError("SP_SECRET_KEY must be set in production")
        key_file = data / "secret_key"
        if not key_file.exists():
            key_file.write_text(secrets.token_hex(32))
        app.config["SECRET_KEY"] = key_file.read_text().strip()

    if production:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)

    from .admin import bp as admin_bp
    from .shop import bp as shop_bp

    app.register_blueprint(shop_bp)
    app.register_blueprint(admin_bp, url_prefix="/admin")

    def csrf_token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(24)
        return session["csrf"]

    @app.before_request
    def check_csrf():
        if request.method == "POST":
            sent = request.form.get("csrf", "")
            expected = session.get("csrf", "")
            if not expected or not secrets.compare_digest(sent.encode(), expected.encode()):
                abort(400, "This form has expired. Go back, reload the page and try again.")

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; object-src 'none'; "
            "base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
        )
        if request.path.startswith("/admin"):
            resp.headers["Cache-Control"] = "no-store"
        elif request.path.startswith(("/static/", "/media/")) and resp.status_code == 200:
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp

    def asset(name):
        """Static URL with a version stamp, so browsers pick up changes."""
        stamp = int((Path(app.static_folder) / name).stat().st_mtime)
        return url_for("static", filename=name, v=stamp)

    def money(value):
        if value is None:
            return ""
        whole, paise = divmod(int(value), 100)
        digits = str(whole)
        if len(digits) > 3:  # Indian grouping: 1,23,456
            head, tail = digits[:-3], digits[-3:]
            groups = []
            while len(head) > 2:
                groups.insert(0, head[-2:])
                head = head[:-2]
            groups.insert(0, head)
            digits = ",".join(groups + [tail])
        return f"₹{digits}" + (f".{paise:02d}" if paise else "")

    app.jinja_env.filters["money"] = money
    app.jinja_env.globals.update(csrf_token=csrf_token, asset=asset)

    @app.errorhandler(400)
    @app.errorhandler(404)
    @app.errorhandler(413)
    def friendly_error(err):
        messages = {
            404: ("Page not found", "This page may have been moved or removed."),
            413: ("Upload too large", "Add fewer or smaller photos at a time (30 MB in total)."),
        }
        title, text = messages.get(err.code, ("That didn't work", err.description))
        return render_template("error.html", title=title, text=text), err.code

    @app.cli.command("set-password")
    @click.password_option(prompt="New admin password")
    def set_password(password):
        """Create or reset the admin password."""
        if len(password) < 10:
            raise click.ClickException("Use at least 10 characters.")
        db.set_admin_password(password)
        click.echo("Admin password saved.")

    @app.cli.command("add-samples")
    def add_samples():
        """Add example products so you can preview the design."""
        click.echo(db.add_samples())

    return app
