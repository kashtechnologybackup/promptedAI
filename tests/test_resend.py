"""Check Resend delivery and one-time sign-in without sending real email."""

import json
import os
import smtplib
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from flask import Flask
from werkzeug.security import generate_password_hash

import siteapp
from siteapp.mailer import send_email


class ResendSettings(unittest.TestCase):
    def make_app(self, **settings):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)

        def isolated_app(*args, **kwargs):
            kwargs["instance_path"] = directory.name
            return Flask(*args, **kwargs)

        env = dict(RENDER="", BASE_URL="", DATABASE_URL="", SECRET_KEY="test", PUBLIC_BASE_URL="http://localhost",
                   RESEND_FROM="", RESEND_API_KEY="")
        env.update(settings)
        with patch.object(siteapp, "Flask", isolated_app), patch.object(siteapp, "load_local_environment"), \
                patch.dict(os.environ, env):
            return siteapp.create_app()

    def test_render_uses_https_for_sign_in(self):
        app = self.make_app(RENDER="true", RESEND_API_KEY="re_test", RESEND_FROM="hello@example.org")
        with patch("siteapp.mailer.urlopen") as send, patch("siteapp.mailer.smtplib.SMTP") as smtp:
            send.return_value.__enter__.return_value.read.return_value = b'{"id":"accepted"}'
            self.request_sign_in(app)
            smtp.assert_not_called()
            request = send.call_args.args[0]
            self.assertEqual(request.full_url, "https://api.resend.com/emails")
            self.assertEqual(request.get_header("Authorization"), "Bearer re_test")
            data = json.loads(request.data)
            self.assertEqual(data["from"], "hello@example.org")
            self.assertEqual(data["to"], ["member@example.org"])
            self.assertIn("/email-link?", data["text"])

    def test_render_signup_resend_and_verify(self):
        app = self.make_app(RENDER="true", RESEND_API_KEY="re_test", RESEND_FROM="<hello@example.org>",
                            PUBLIC_BASE_URL="https://example.org")
        client = app.test_client()
        client.get("/register")
        with client.session_transaction() as session:
            csrf = session["csrf_token"]
        with patch("siteapp.mailer.urlopen") as send:
            send.return_value.__enter__.return_value.read.return_value = b'{"id":"accepted"}'
            page = client.post("/register", data=dict(username="member", email="person@example.org",
                password="example-pass123", confirm_password="example-pass123", csrf_token=csrf),
                follow_redirects=True)
            self.assertIn(b"Resend verification email", page.data)
            with client.session_transaction() as session:
                csrf = session["csrf_token"]
            resent = client.post("/subscription/verify-email", data=dict(csrf_token=csrf, return_to="account"))
            self.assertEqual(resent.location, "/account")
            messages = [json.loads(call.args[0].data) for call in send.call_args_list]
        old, new = [msg["text"].splitlines()[2] for msg in messages]
        self.assertEqual(messages[1]["from"], "hello@example.org")
        self.assertTrue(new.startswith("https://example.org/email-link?"))
        self.assertEqual(client.get(old).status_code, 400)
        self.assertEqual(client.get(new).status_code, 200)
        token = parse_qs(urlsplit(new).query)["token"][0]
        result = client.post("/email-link", data=dict(token=token, csrf_token=csrf), follow_redirects=True)
        self.assertIn(b"Your email is verified", result.data)
        self.assertNotIn(b"Resend verification email", result.data)

    def test_render_rejection_rolls_back_token(self):
        app = self.make_app(RENDER="true", RESEND_API_KEY="re_test")
        failure = HTTPError("https://api.resend.com/emails", 403, "private details", {}, None)
        with patch("siteapp.mailer.urlopen", side_effect=failure), self.assertLogs(app.logger, "WARNING") as logs:
            self.request_sign_in(app)
        self.assertIn("HTTP 403", str(logs.output))
        self.assertNotIn("private details", str(logs.output))
        with app.app_context():
            self.assertEqual(siteapp.get_db().execute("SELECT COUNT(*) FROM magic_link_tokens").fetchone()[0], 0)

    def test_resend_delivery(self):
        app = self.make_app(RESEND_API_KEY="re_test")
        with app.app_context(), patch("siteapp.mailer.smtplib.SMTP") as smtp:
            self.assertTrue(send_email("recipient@example.org", "Test", "Test link"))
            smtp.assert_called_once_with("smtp.resend.com", 587, timeout=15)
            client = smtp.return_value.__enter__.return_value
            client.starttls.assert_called_once()
            client.login.assert_called_once_with("resend", "re_test")
            message = client.send_message.call_args.args[0]
            self.assertEqual(str(message["From"]), "PromptedAI <onboarding@resend.dev>")

    def test_custom_sender(self):
        app = self.make_app(RESEND_API_KEY="re_test", RESEND_FROM="hello@example.org")
        with app.app_context(), patch("siteapp.mailer.smtplib.SMTP") as smtp:
            self.assertTrue(send_email("recipient@example.org", "Test", "Test link"))
            message = smtp.return_value.__enter__.return_value.send_message.call_args.args[0]
            self.assertEqual(str(message["From"]), "hello@example.org")

    def test_missing_key_does_not_issue_a_link(self):
        app = self.make_app()
        with patch("siteapp.mailer.smtplib.SMTP") as smtp:
            self.request_sign_in(app)
            smtp.assert_not_called()
        with app.app_context():
            rows = siteapp.get_db().execute("SELECT COUNT(*) FROM magic_link_tokens")
            self.assertEqual(rows.fetchone()[0], 0)

    def request_sign_in(self, app):
        with app.app_context():
            db = siteapp.get_db()
            db.execute("""INSERT INTO users (username, password_hash, email, email_verified)
                          VALUES ('member', 'unused', 'member@example.org', 1)""")
            db.commit()
        client = app.test_client()
        client.get("/magic-link")
        with client.session_transaction() as session:
            csrf = session["csrf_token"]
        response = client.post("/magic-link", data={"email": "member@example.org", "csrf_token": csrf})
        self.assertIn(b"Request received", response.data)

    def test_magic_link_skips_unknown_and_unverified_addresses(self):
        app = self.make_app(RESEND_API_KEY="re_test")
        with app.app_context():
            db = siteapp.get_db()
            db.execute("""INSERT INTO users (username, password_hash, email, email_verified)
                          VALUES ('pending', 'unused', 'pending@example.org', 0),
                                 ('member', 'unused', 'member@example.org', 1)""")
            db.commit()
        client = app.test_client()
        client.get("/magic-link")
        with client.session_transaction() as session:
            csrf = session["csrf_token"]
        with patch("siteapp.mailer.send_email") as send:
            for email in ("unknown@example.org", "pending@example.org"):
                response = client.post("/magic-link", data={"email": email, "csrf_token": csrf})
                self.assertIn(b"Request received", response.data)
                send.assert_not_called()
        with app.app_context():
            count = siteapp.get_db().execute("SELECT COUNT(*) FROM magic_link_tokens").fetchone()[0]
            self.assertEqual(count, 0)

    def test_magic_link_signs_in_once(self):
        app = self.make_app(RESEND_API_KEY="re_test")
        with patch("siteapp.mailer.smtplib.SMTP") as smtp:
            self.request_sign_in(app)
        send = smtp.return_value.__enter__.return_value.send_message
        send.assert_called_once()
        message = send.call_args.args[0]
        self.assertEqual(str(message["To"]), "member@example.org")
        link = next(line for line in message.get_content().splitlines() if line.startswith("http"))
        url = urlsplit(link)
        self.assertEqual((url.netloc, url.path), ("localhost", "/email-link"))
        token = parse_qs(url.query)["token"][0]
        client = app.test_client()
        self.assertEqual(client.get(link).status_code, 200)
        with client.session_transaction() as session:
            self.assertNotIn("user_id", session)
            csrf = session["csrf_token"]
        response = client.post(url.path, data={"token": token, "csrf_token": csrf})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.location, "http://localhost/")
        with client.session_transaction() as session:
            self.assertIn("user_id", session)
        self.assertEqual(app.test_client().get(link).status_code, 400)

    def test_magic_link_returns_to_configured_https_home(self):
        self.check_magic_link_home(PUBLIC_BASE_URL="https://example.org/")

    def test_magic_link_prefers_base_url(self):
        self.check_magic_link_home(BASE_URL=" https://example.org/ ", PUBLIC_BASE_URL="https://old.example")

    def check_magic_link_home(self, **settings):
        base = "https://example.org/"
        app = self.make_app(RESEND_API_KEY="re_test", **settings)
        with patch("siteapp.mailer.send_email", return_value=True) as send:
            self.request_sign_in(app)
        link = send.call_args.args[2].splitlines()[2]
        self.assertTrue(link.startswith(base + "email-link?"))
        client = app.test_client()
        self.assertEqual(client.get(link).status_code, 200)
        with client.session_transaction(base_url=base) as session:
            csrf = session["csrf_token"]
        token = parse_qs(urlsplit(link).query)["token"][0]
        response = client.post("/email-link", base_url=base, data={
            "token": token, "csrf_token": csrf, "next": "https://other.example/"
        })
        self.assertEqual(response.location, base)
        with client.session_transaction(base_url=base) as session:
            self.assertEqual(session["user_id"], 1)

    def test_failed_delivery_leaves_no_login_token(self):
        app = self.make_app(RESEND_API_KEY="re_test")
        with patch("siteapp.mailer.smtplib.SMTP") as smtp, self.assertLogs(app.logger, "WARNING") as logs:
            smtp.return_value.__enter__.return_value.send_message.side_effect = smtplib.SMTPDataError(550, b"rejected")
            self.request_sign_in(app)
        self.assertNotIn("token=", " ".join(logs.output))
        with app.app_context():
            rows = siteapp.get_db().execute("SELECT COUNT(*) FROM magic_link_tokens")
            self.assertEqual(rows.fetchone()[0], 0)

    def test_subscription_requires_confirmation_before_checkout(self):
        app = self.make_app(RESEND_API_KEY="re_test", STRIPE_SECRET_KEY="test",
                            STRIPE_PREMIUM_PRICE_ID="test", STRIPE_WEBHOOK_SECRET="test")
        deadline = time.time() + 3600
        with app.app_context():
            db = siteapp.get_db()
            db.execute("""INSERT INTO users (username, password_hash, email, email_verification_expires_at)
                          VALUES ('member', 'unused', 'member@example.org', ?)""", (deadline,))
            db.commit()
        client = app.test_client()
        with client.session_transaction() as session:
            session.update(user_id=1, csrf_token="test")
        page = client.get("/subscription")
        self.assertIn(b"Send verification link", page.data)
        self.assertNotIn(b"/subscription/checkout", page.data)
        with patch("siteapp.routes_billing.stripe.checkout.Session.create") as checkout:
            blocked = client.post("/subscription/checkout", data={"csrf_token": "test"})
            self.assertEqual(blocked.location, "/subscription")
            checkout.assert_not_called()

        data = {"csrf_token": "test", "email": "different@example.org"}
        with patch("siteapp.mailer.smtplib.SMTP") as smtp:
            response = client.post("/subscription/verify-email", data=data, follow_redirects=True)
            self.assertIn(b"Check your inbox", response.data)
            send = smtp.return_value.__enter__.return_value.send_message
            send.assert_called_once()
            message = send.call_args.args[0]
            self.assertEqual(str(message["To"]), "member@example.org")
            self.assertEqual(str(message["Subject"]), "Verify your email address")
        with app.app_context():
            user = siteapp.get_db().execute("SELECT * FROM users WHERE id = 1").fetchone()
            self.assertEqual(user["email_verification_expires_at"], deadline)
            self.assertFalse(user["email_verified"])
        link = next(line for line in message.get_content().splitlines() if line.startswith("http"))
        self.assertEqual(client.get(link).status_code, 200)
        token = parse_qs(urlsplit(link).query)["token"][0]
        confirmed = client.post("/email-link", data={"token": token, "csrf_token": "test"})
        self.assertEqual(confirmed.location, "/subscription")
        page = client.get(confirmed.location)
        self.assertIn(b"/subscription/checkout", page.data)
        self.assertNotIn(b"Send verification link", page.data)
        self.assertEqual(client.get(link).status_code, 400)

    def test_inline_verification_feedback(self):
        app = self.make_app(RESEND_API_KEY="re_test", RESEND_FROM="hello@example.org")
        with app.app_context():
            db = siteapp.get_db()
            db.execute("""INSERT INTO users (username, password_hash, email, email_verification_expires_at)
                          VALUES ('member', 'unused', 'member@example.org', ?)""", (time.time()+3600,))
            db.commit()
        client = app.test_client()
        with client.session_transaction() as session:
            session.update(user_id=1, csrf_token="test")
        for page in ("/account", "/subscription"):
            self.assertIn(b"verification.js", client.get(page).data)

        def submit():
            return client.post("/subscription/verify-email", data={"csrf_token": "test"},
                               headers={"Accept": "application/json"})

        with patch("siteapp.mailer.send_email", side_effect=[True, False]) as send:
            response = submit()
            self.assertEqual(response.status_code, 200)
            self.assertIn("Check your inbox", response.json["message"])
            response = submit()
            self.assertEqual(response.status_code, 503)
            self.assertIn("couldn’t send", response.json["message"])
            with patch("siteapp.routes_auth.LOGIN_LIMIT", 1):
                self.assertEqual(submit().status_code, 429)
            self.assertEqual(send.call_count, 2)

    def test_subscription_verification_requires_session_and_csrf(self):
        app = self.make_app(RESEND_API_KEY="re_test")
        client = app.test_client()
        with patch("siteapp.mailer.smtplib.SMTP") as smtp:
            self.assertEqual(client.post("/subscription/verify-email").status_code, 400)
            with client.session_transaction() as session:
                session["csrf_token"] = "test"
            response = client.post("/subscription/verify-email", data={"csrf_token": "test"})
            self.assertEqual(response.location, "/login")
            smtp.assert_not_called()

    def test_settings_preserve_verified_address_when_resend_rejects_change(self):
        app = self.make_app(RESEND_API_KEY="re_test")
        with app.app_context():
            db = siteapp.get_db()
            db.execute("""INSERT INTO users(username,password_hash,email,email_verified)
                          VALUES ('member', ?, 'member@example.org', 1)""",
                       (generate_password_hash("test-password"),))
            db.commit()
        client = app.test_client()
        with client.session_transaction() as session:
            session.update(user_id=1, csrf_token="test")
        data = dict(csrf_token="test", action="email", current_password="test-password",
                    email="member@example.org")
        with patch("siteapp.mailer.smtplib.SMTP") as smtp:
            response = client.post("/settings", data=data, follow_redirects=True)
            self.assertIn(b"already verified", response.data)
            smtp.assert_not_called()
            data["email"] = "other@example.org"
            send = smtp.return_value.__enter__.return_value.send_message
            send.side_effect = smtplib.SMTPDataError(550, b"private provider detail")
            with self.assertLogs(app.logger, "WARNING") as logs:
                response = client.post("/settings", data=data, follow_redirects=True)
            self.assertIn(b"Resend account email", response.data)
            self.assertNotIn(b"private provider detail", response.data)
            self.assertNotIn("private provider detail", " ".join(logs.output))
        with app.app_context():
            row = siteapp.get_db().execute("SELECT email,email_verified,email_verification_expires_at FROM users WHERE id=1").fetchone()
            self.assertEqual(tuple(row), ("member@example.org", 1, None))
