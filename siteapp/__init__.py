"""Application setup for the Flask site."""

import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, g, request, session
from hmac import compare_digest

from .constants import PREMIUM_MONTHLY_USD, SUBSCRIPTION_TERMS_VERSION
from .db import close_db, get_db, init_db
from .avatars import AVATAR_OPTIONS
from .security import csrf_token


def load_local_environment(env_path):
    """Prefer environment variables, treating blank app and provider settings as missing."""
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key in {"OPENAI_API_KEY", "SECRET_KEY", "RESEND_API_KEY", "RESEND_FROM"} and not os.environ.get(key, "").strip():
            os.environ[key] = value
        else:
            os.environ.setdefault(key, value)


def load_app_environment(project_root):
    load_local_environment(Path("/etc/secrets/.env"))
    load_local_environment(project_root / ".env")


def create_app():
    project_root = Path(__file__).resolve().parent.parent
    load_app_environment(project_root)
    persistent_secret_key = os.environ.get("SECRET_KEY")
    port = int(os.environ.get("PORT", "5001"))
    public_base_url = (
        os.environ.get("BASE_URL", "").strip()
        or os.environ.get("PUBLIC_BASE_URL", "").strip()
        or f"http://127.0.0.1:{port}"
    ).rstrip("/")
    public_url = urlsplit(public_base_url)
    local_host = public_url.hostname in {"localhost", "127.0.0.1", "::1"}
    secure_session_cookie = (
        os.environ.get("SESSION_COOKIE_SECURE") == "1"
        or public_url.scheme == "https"
        or not local_host
    )
    adsense_client_id = os.environ.get("ADSENSE_CLIENT_ID", "").strip()
    if not re.fullmatch(r"ca-pub-\d{16}", adsense_client_id):
        adsense_client_id = ""
    app = Flask(
        __name__,
        instance_path=str(project_root / "instance"),
        template_folder=str(project_root / "templates"),
        static_folder=str(project_root / "static"),
    )
    app.config.update(
        SECRET_KEY=persistent_secret_key or secrets.token_hex(32),
        DATABASE="guestbook.sqlite3",
        DATABASE_URL=os.environ.get("DATABASE_URL"),
        ADMIN_PASSWORD_HASH=(
            (os.environ.get("LOCAL_ADMIN_PASSWORD_HASH") if local_host else None)
            or os.environ.get("ADMIN_PASSWORD_HASH")
        ),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=secure_session_cookie,
        MAX_CONTENT_LENGTH=2 * 1024 * 1024,
        RESEND_USE_HTTPS=os.environ.get("RENDER") == "true",
        RESEND_API_KEY=os.environ.get("RESEND_API_KEY", "").strip(),
        RESEND_FROM=os.environ.get("RESEND_FROM", "").strip() or "PromptedAI <onboarding@resend.dev>",
        PRIVACY_CONTACT_EMAIL=os.environ.get("PRIVACY_CONTACT_EMAIL", "").strip(),
        ADMIN_NOTIFICATION_EMAIL=os.environ.get("ADMIN_NOTIFICATION_EMAIL", "").strip(),
        STRIPE_SECRET_KEY=os.environ.get("STRIPE_SECRET_KEY"),
        STRIPE_WEBHOOK_SECRET=os.environ.get("STRIPE_WEBHOOK_SECRET"),
        STRIPE_PREMIUM_PRICE_ID=os.environ.get("STRIPE_PREMIUM_PRICE_ID"),
        OPENAI_API_KEY=os.environ.get("OPENAI_API_KEY", "").strip(),
        OPENAI_MODEL=os.environ.get("OPENAI_MODEL", "").strip() or "gpt-5.4-mini",
        PORT=port,
        PUBLIC_BASE_URL=public_base_url,
        ADSENSE_CLIENT_ID=adsense_client_id,
    )
    if app.config["RESEND_USE_HTTPS"]:
        if not app.config["RESEND_API_KEY"]:
            app.logger.warning("Email disabled: set RESEND_API_KEY on the Render web service.")
        elif app.config["RESEND_FROM"].lower().rstrip(">").endswith("@resend.dev"):
            app.logger.warning("Resend test sender in use: set RESEND_FROM to a verified domain.")
    if not app.config["OPENAI_API_KEY"]:
        app.logger.warning("OPENAI_API_KEY is missing or empty. OpenAI prompt generation is disabled.")
    if not persistent_secret_key:
        app.logger.warning("SECRET_KEY is unset; sessions will expire when this process restarts. Configure a persistent random key.")
    if not local_host and public_url.scheme != "https":
        app.logger.warning("PUBLIC_BASE_URL should use HTTPS outside local development.")

    app.teardown_appcontext(close_db)
    last_verification_cleanup = [0.0]

    @app.before_request
    def load_user_and_check_csrf():
        g.csp_nonce = secrets.token_urlsafe(18)
        now = time.time()
        if request.endpoint != "static" and now - last_verification_cleanup[0] >= 60:
            database = get_db()
            database.execute(
                """DELETE FROM users
                   WHERE email_verified = 0
                     AND is_demo = 0
                     AND email_verification_expires_at IS NOT NULL
                     AND email_verification_expires_at <= ?""",
                (now,),
            )
            database.commit()
            last_verification_cleanup[0] = now
        user_id = session.get("user_id")
        g.user = None
        if session.get("is_admin"):
            g.user = admin_workspace()
        elif user_id is not None:
            g.user = get_db().execute(
                """SELECT id, username, created_at, session_version,
                          subscription_plan, subscription_status, email, email_verified,
                          avatar_id, stripe_cancel_at_period_end, stripe_current_period_end
                   FROM users WHERE id = ? AND is_admin_workspace = 0""",
                (user_id,),
            ).fetchone()
            if g.user is None:
                session.pop("user_id", None)
            elif session.get("session_version", 0) != g.user["session_version"]:
                session.clear()
                g.user = None

        if g.user is not None and time.time() - session.get("last_seen_epoch", 0) >= 60:
            database = get_db()
            database.execute(
                "UPDATE users SET last_seen_at = CURRENT_TIMESTAMP WHERE id = ?",
                (g.user["id"],),
            )
            database.commit()
            session["last_seen_epoch"] = time.time()

        if request.method == "POST" and request.endpoint != "stripe_webhook":
            submitted = request.form.get("csrf_token", "") or request.headers.get("X-CSRF-Token", "")
            expected = session.get("csrf_token", "")
            if not submitted or not expected or not compare_digest(submitted, expected):
                return "Invalid or expired form token. Reload the page and try again.", 400

    @app.context_processor
    def inject_template_helpers():
        return {
            "terms_version": SUBSCRIPTION_TERMS_VERSION,
            "premium_price": f"${PREMIUM_MONTHLY_USD}",
            "csrf_token": csrf_token,
            "current_user": lambda: getattr(g, "user", None),
            "avatar_options": AVATAR_OPTIONS,
            "csp_nonce": lambda: getattr(g, "csp_nonce", ""),
            "adsense_client_id": app.config["ADSENSE_CLIENT_ID"],
        }

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        csp = (
            "default-src 'self'; style-src 'self'; img-src 'self'; "
            "form-action 'self'; frame-ancestors 'none'; "
            "base-uri 'self'; object-src 'none'"
        )
        if request.endpoint == "subscription":
            csp = csp.replace("form-action 'self';", "form-action 'self' https://billing.stripe.com;")
        if app.config["ADSENSE_CLIENT_ID"] and request.endpoint in {"home", "feed", "tool_comments"}:
            nonce = getattr(g, "csp_nonce", "")
            csp = (
                "default-src 'self'; "
                f"script-src 'self' 'nonce-{nonce}' 'strict-dynamic' 'unsafe-inline' 'unsafe-eval' https: http:; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; "
                "connect-src 'self' https:; frame-src 'self' https:; "
                "form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
            )
        response.headers.setdefault("Content-Security-Policy", csp)
        if g.user is not None or request.path.startswith("/admin") or request.path in {
            "/account", "/settings", "/subscription", "/magic-link", "/email-link"
        }:
            response.headers.setdefault("Cache-Control", "no-store")
        if app.config["SESSION_COOKIE_SECURE"]:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    with app.app_context():
        init_db()

    from .routes_admin import admin_workspace, register_admin_routes
    from .routes_auth import register_auth_routes
    from .routes_site import register_site_routes
    from .routes_tools import register_tools_routes
    from .routes_billing import register_billing_routes
    from .routes_generator import register_generator_routes
    from .routes_planner import register_planner_routes
    from .routes_feed import register_feed_routes

    register_auth_routes(app)
    register_site_routes(app)
    register_admin_routes(app)
    register_tools_routes(app)
    register_billing_routes(app)
    register_generator_routes(app)
    register_planner_routes(app)
    register_feed_routes(app)
    return app


__all__ = ["create_app"]
