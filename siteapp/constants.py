"""Shared validation and rate-limit settings."""

import re

from werkzeug.security import generate_password_hash

USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
DUMMY_PASSWORD_HASH = generate_password_hash("not-a-real-user-password")
LOGIN_LIMIT = 5
LOGIN_WINDOW_SECONDS = 15 * 60
PREMIUM_MONTHLY_USD = 10
SUBSCRIPTION_TERMS_VERSION = "2026-12-13-v2"
