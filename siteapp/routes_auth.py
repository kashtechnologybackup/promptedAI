"""Registration, password login, and email-link authentication routes."""

import re
import sqlite3
import time
from hashlib import sha256

from flask import flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .constants import DUMMY_PASSWORD_HASH, LOGIN_LIMIT, USERNAME_PATTERN
from .db import get_db
from .mailer import create_email_link, verification_error
from .security import client_ip_key, count_recent_attempts, record_attempt


def register_auth_routes(app):
    @app.route("/register", methods=["GET", "POST"])
    def register():
        if g.user is not None:
            return redirect(url_for("account"))
        if request.method == "POST":
            now = time.time()
            ip_key = client_ip_key()
            if count_recent_attempts("registration_attempts", ip_key, now) >= LOGIN_LIMIT:
                flash("Too many account attempts. Wait 15 minutes before trying again.", "error")
                return render_template("register.html"), 429
            record_attempt("registration_attempts", ip_key, now)
            username = request.form.get("username", "").strip()
            email = request.form.get("email", "").strip()
            password = request.form.get("password", "")
            confirm_password = request.form.get("confirm_password", "")
            if not USERNAME_PATTERN.fullmatch(username):
                flash("Use 3–32 letters, numbers, dots, dashes, or underscores for your username.", "error")
            elif len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                flash("Enter a valid email address.", "error")
            elif len(password) < 12 or len(password) > 128:
                flash("Use a password between 12 and 128 characters.", "error")
            elif password != confirm_password:
                flash("The passwords do not match.", "error")
            else:
                try:
                    database = get_db()
                    insert_user_sql = """INSERT INTO users (
                           username, email, password_hash, email_verification_expires_at
                       ) VALUES (?, ?, ?, ?)"""
                    if getattr(database, "is_postgres", False):
                        insert_user_sql += " RETURNING id"
                    cursor = database.execute(
                        insert_user_sql,
                        (username, email, generate_password_hash(password), now + 86400),
                    )
                    user_id = cursor.fetchone()["id"] if getattr(database, "is_postgres", False) else cursor.lastrowid
                    database.commit()
                except sqlite3.IntegrityError:
                    flash("That username or email address is already in use.", "error")
                else:
                    session.clear()
                    session["user_id"] = user_id
                    session["session_version"] = 0
                    if create_email_link(user_id, email, "verify_email"):
                        flash("Account created. Check your inbox to verify your email for magic-link sign-in.", "success")
                    else:
                        flash("Account created. " + verification_error(), "error")
                    return redirect(url_for("account"))
        return render_template("register.html")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        destination = request.args.get("next")
        if destination not in ("prompt_generator", "feed"):
            destination = "account"
        if g.user is not None:
            return redirect(url_for(destination))
        if request.method == "POST":
            now = time.time()
            ip_key = client_ip_key()
            if count_recent_attempts("user_login_attempts", ip_key, now) >= LOGIN_LIMIT:
                flash("Too many sign-in attempts. Wait 15 minutes before trying again.", "error")
                return render_template("login.html"), 429
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            user = get_db().execute(
                "SELECT id, username, password_hash, session_version, is_demo FROM users WHERE username = ? AND is_admin_workspace = 0",
                (username,),
            ).fetchone()
            stored_hash = user["password_hash"] if user else DUMMY_PASSWORD_HASH
            valid_password = check_password_hash(
                stored_hash, password if len(password) <= 128 else "invalid-password-input"
            )
            if user and not user["is_demo"] and valid_password:
                database = get_db()
                database.execute("DELETE FROM user_login_attempts WHERE ip_key = ?", (ip_key,))
                database.commit()
                session.clear()
                session["user_id"] = user["id"]
                session["session_version"] = user["session_version"]
                return redirect(url_for(destination))
            record_attempt("user_login_attempts", ip_key, now)
            flash("Unable to sign in with those credentials.", "error")
        return render_template("login.html")

    @app.route("/magic-link", methods=["GET", "POST"])
    def magic_link():
        if g.user is not None:
            return redirect(url_for("account"))
        if request.method == "POST":
            now = time.time()
            ip_key = client_ip_key()
            attempts = count_recent_attempts("magic_link_attempts", ip_key, now)
            email = request.form.get("email", "").strip()
            if attempts < LOGIN_LIMIT:
                record_attempt("magic_link_attempts", ip_key, now)
                if len(email) <= 254 and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                    user = get_db().execute(
                        """SELECT id, email FROM users
                           WHERE email = ? COLLATE NOCASE AND email_verified = 1 AND is_admin_workspace = 0""",
                        (email,),
                    ).fetchone()
                    if user:
                        create_email_link(user["id"], user["email"], "login")
            return render_template("magic_link.html", submitted=True)
        return render_template("magic_link.html", submitted=False)

    @app.post("/subscription/verify-email")
    def send_subscription_verification():
        if g.user is None:
            return redirect(url_for("login"))
        if session.get("is_admin") or g.user["email_verified"]:
            return redirect(url_for("subscription"))
        if not g.user["email"]:
            flash("Add your email address to receive a verification link.", "error")
            return redirect(url_for("settings", _anchor="email-title"))
        destination = "account" if request.form.get("return_to") == "account" else "subscription"
        now = time.time()
        ip_key = client_ip_key()
        if count_recent_attempts("magic_link_attempts", ip_key, now) >= LOGIN_LIMIT:
            message = "Too many email requests. Wait 15 minutes before trying again."
            status = 429
        else:
            record_attempt("magic_link_attempts", ip_key, now)
            if create_email_link(g.user["id"], g.user["email"], "verify_email"):
                if destination == "subscription":
                    session["subscription_verification"] = g.user["id"]
                else:
                    session.pop("subscription_verification", None)
                message = "Check your inbox and spam folder. Confirm the newest link within 15 minutes."
                status = 200
            else:
                message = verification_error()
                status = 503
        if request.accept_mimetypes.best == "application/json":
            return {"message": message}, status
        flash(message, "success" if status == 200 else "error")
        return redirect(url_for(destination))

    @app.route("/email-link", methods=["GET", "POST"])
    def confirm_email_link():
        token = (
            request.form.get("token", "")
            if request.method == "POST"
            else request.args.get("token", "")
        )
        token_hash = sha256(token.encode("utf-8")).hexdigest() if len(token) <= 256 else ""
        entry = get_db().execute(
            """SELECT t.token_hash, t.user_id, t.purpose, t.expires_at, t.consumed_at,
                      u.username, u.email, u.email_verified, u.email_verification_expires_at,
                      u.session_version
               FROM magic_link_tokens AS t JOIN users AS u ON u.id = t.user_id
               WHERE t.token_hash = ? AND u.is_admin_workspace = 0""",
            (token_hash,),
        ).fetchone()
        valid = bool(
            entry
            and entry["consumed_at"] is None
            and entry["expires_at"] > time.time()
            and (entry["purpose"] != "login" or entry["email_verified"])
            and (
                entry["purpose"] != "verify_email"
                or (
                    not entry["email_verified"]
                    and entry["email_verification_expires_at"] is not None
                    and entry["email_verification_expires_at"] > time.time()
                )
            )
        )
        if request.method == "GET":
            if not valid:
                return render_template("email_link_confirm.html", valid=False), 400
            return render_template("email_link_confirm.html", valid=True, entry=entry, token=token)
        if not valid:
            return render_template("email_link_confirm.html", valid=False), 400

        database = get_db()
        database.execute("BEGIN IMMEDIATE")
        consumed = database.execute(
            """UPDATE magic_link_tokens SET consumed_at = ?
               WHERE token_hash = ? AND consumed_at IS NULL AND expires_at > ?""",
            (time.time(), token_hash, time.time()),
        )
        if consumed.rowcount != 1:
            database.rollback()
            flash("This link is invalid or expired. Request a new one.", "error")
            return redirect(url_for("magic_link"))
        if entry["purpose"] == "verify_email":
            verified = database.execute(
                """UPDATE users SET email_verified = 1, email_verification_expires_at = NULL
                   WHERE id = ? AND email_verified = 0 AND email_verification_expires_at > ?""",
                (entry["user_id"], time.time()),
            )
            if verified.rowcount != 1:
                database.rollback()
                flash("This verification link has expired. Create a new account to continue.", "error")
                return redirect(url_for("register"))
        database.commit()
        return_to_subscription = session.get("subscription_verification") == entry["user_id"]
        session.clear()
        session["user_id"] = entry["user_id"]
        session["session_version"] = entry["session_version"]
        if entry["purpose"] == "verify_email":
            flash("Your email is verified and you are signed in.", "success")
            if return_to_subscription:
                return redirect(url_for("subscription"))
            return redirect(url_for("account"))

        flash("You are signed in.", "success")
        return redirect(app.config["PUBLIC_BASE_URL"].rstrip("/") + "/", code=303)
