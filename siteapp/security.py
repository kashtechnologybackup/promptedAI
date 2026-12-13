"""CSRF, client rate-limit helpers, and admin access protection."""

from functools import wraps
from hmac import new as hmac_new
import secrets

from flask import current_app, request, session

from .constants import LOGIN_WINDOW_SECONDS
from .db import get_db


def csrf_token():
    token = session.get("csrf_token")
    if token is None:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def client_ip_key():
    address = (request.remote_addr or "unknown").encode("utf-8")
    return hmac_new(current_app.config["SECRET_KEY"].encode(), address, "sha256").hexdigest()


def count_recent_attempts(table, ip_key, now):
    # Table names are fixed in this package, never supplied by request data.
    database = get_db()
    database.execute(f"DELETE FROM {table} WHERE attempted_at < ?", (now - 3600,))
    return database.execute(
        f"SELECT COUNT(*) FROM {table} WHERE ip_key = ? AND attempted_at >= ?",
        (ip_key, now - LOGIN_WINDOW_SECONDS),
    ).fetchone()[0]


def record_attempt(table, ip_key, now):
    database = get_db()
    database.execute(
        f"INSERT INTO {table} (ip_key, attempted_at) VALUES (?, ?)", (ip_key, now)
    )
    database.commit()


def admin_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if not session.get("is_admin"):
            from flask import redirect, url_for

            return redirect(url_for("admin_login"))
        return view(*args, **kwargs)

    return wrapped_view
