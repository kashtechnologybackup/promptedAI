"""Resend delivery and one-time email-link creation."""

import json
import secrets
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import parseaddr
from hashlib import sha256

from urllib.error import HTTPError
from urllib.request import Request, urlopen

import certifi
from flask import current_app, url_for

from .db import get_db


def verification_error():
    """Explain the test sender restriction without disclosing provider responses."""
    if not current_app.config["RESEND_API_KEY"]:
        return "Email verification is unavailable because email delivery isn’t configured."
    sender = parseaddr(current_app.config["RESEND_FROM"])[1]
    if sender.lower().endswith("@resend.dev"):
        return ("We couldn’t send the verification link. Resend’s test sender can only reach "
                "the Resend account email. Other inboxes require a verified sending domain.")
    return "We couldn’t send the verification link. Check your email address and try again."


def send_email(recipient, subject, body):
    api_key = current_app.config["RESEND_API_KEY"]
    if not api_key:
        return False
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = current_app.config["RESEND_FROM"]
    message["To"] = recipient
    message.set_content(body)
    try:
        context = ssl.create_default_context()
        context.load_verify_locations(cafile=certifi.where())
        if current_app.config["RESEND_USE_HTTPS"]:
            request = Request(
                "https://api.resend.com/emails",
                headers={"Authorization": "Bearer " + api_key, "Content-Type": "application/json",
                         "User-Agent": "PromptedAI/1.0"},
                data=json.dumps({"from": str(message["From"]), "to": [recipient],
                                 "subject": subject, "text": body}).encode("utf-8"),
            )
            with urlopen(request, timeout=15, context=context) as response:
                result = json.loads(response.read(65536))
                if isinstance(result, dict) and result.get("id"):
                    return True
                current_app.logger.warning("Resend did not return a message ID")
                return False
        with smtplib.SMTP("smtp.resend.com", 587, timeout=15) as client:
            client.starttls(context=context)
            client.login("resend", api_key)
            client.send_message(message)
        return True
    except HTTPError as error:
        current_app.logger.warning("Resend HTTPS delivery failed (HTTP %s)", error.code)
        error.close()
        return False
    except (OSError, ValueError, smtplib.SMTPException) as error:
        # Provider messages can contain the recipient or the Resend account address.
        current_app.logger.warning("Resend delivery failed (%s)", type(error).__name__)
        return False


def create_email_link(user_id, recipient, purpose):
    """Commit the pending email change and new token only if Resend accepts the message."""
    database = get_db()
    if not current_app.config["RESEND_API_KEY"]:
        database.rollback()
        return False
    token = secrets.token_urlsafe(32)
    token_hash = sha256(token.encode("utf-8")).hexdigest()
    expires_at = time.time() + 15 * 60
    database.execute(
        "DELETE FROM magic_link_tokens WHERE user_id = ? AND purpose = ?",
        (user_id, purpose),
    )
    # A concurrent email change must not issue a token for the previous address.
    issued = database.execute(
        """INSERT INTO magic_link_tokens (token_hash, user_id, purpose, expires_at)
           SELECT ?, id, ?, ? FROM users
           WHERE id = ? AND email = ? AND is_admin_workspace = 0
             AND (email_verified = 1 AND ? = 'login'
                  OR email_verified = 0 AND ? = 'verify_email' AND email_verification_expires_at > ?)""",
        (token_hash, purpose, expires_at, user_id, recipient, purpose, purpose, time.time()),
    )
    if issued.rowcount != 1:
        current_app.logger.warning("Email link was not issued: account or verification deadline did not match")
        database.rollback()
        return False
    relative_url = url_for("confirm_email_link", token=token)
    link = current_app.config["PUBLIC_BASE_URL"].rstrip("/") + relative_url
    if purpose == "login":
        subject = "Your sign-in link"
        instruction = "Use this one-time link to sign in. It expires in 15 minutes."
    else:
        subject = "Verify your email address"
        instruction = "Use this link to verify your email address. It expires in 15 minutes."
    sent = send_email(
        recipient,
        subject,
        f"{instruction}\n\n{link}\n\nIf you did not request this, you can ignore this email.",
    )
    if sent:
        database.commit()
    else:
        database.rollback()
    return sent
