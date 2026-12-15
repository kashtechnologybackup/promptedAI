"""Daily Basic tries and weekly hosted AI costs, without prompts or responses."""

from datetime import datetime, timedelta, timezone
from secrets import token_hex
from zoneinfo import ZoneInfo

from .db import get_db

EASTERN = ZoneInfo("America/New_York")
BASIC_DAILY_TRIES = 3
# A worker crash must not consume a try for the rest of the day.
RESERVATION_SECONDS = 120


def daily_window(now=None):
    midnight = (now or datetime.now(timezone.utc)).astimezone(EASTERN).replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.timestamp(), (midnight + timedelta(days=1)).isoformat()


def remaining_tries(user_id, start):
    used = get_db().execute(
        "SELECT COUNT(*) FROM basic_ai_tries WHERE user_id = ? AND started_at >= ? AND completed = 1",
        (user_id, start),
    ).fetchone()[0]
    return max(0, BASIC_DAILY_TRIES - used)


def reserve_try(user_id, request_id, start):
    """Serialize the quota check and reservation, then release the lock before AI work."""
    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    now = datetime.now(timezone.utc).timestamp()
    db.execute(
        """DELETE FROM basic_ai_tries WHERE user_id = ?
           AND (started_at < ? OR (completed = 0 AND started_at < ?))""",
        (user_id, start, now - RESERVATION_SECONDS),
    )
    rows = db.execute(
        "SELECT request_id FROM basic_ai_tries WHERE user_id = ?", (user_id,)
    ).fetchall()
    if any(row["request_id"] == request_id for row in rows):
        error = "That request was already submitted. Generate again to use another try."
    elif len(rows) >= BASIC_DAILY_TRIES:
        error = "Your remaining tries are in progress. Wait for them to finish."
    else:
        db.execute(
            "INSERT INTO basic_ai_tries (user_id, request_id, started_at) VALUES (?, ?, ?)",
            (user_id, request_id, now),
        )
        error = None
    db.commit()
    return error


def finish_try(user_id, request_id, success):
    db = get_db()
    action = "UPDATE basic_ai_tries SET completed = 1" if success else "DELETE FROM basic_ai_tries"
    db.execute(
        action + " WHERE user_id = ? AND request_id = ? AND completed = 0",
        (user_id, request_id),
    )
    db.commit()


# Standard Responses text prices in billionths of a US dollar per token.
# https://developers.openai.com/api/docs/models/gpt-5.4-mini
DOLLAR = 1_000_000_000
WEEKLY_BUDGET = DOLLAR
# Display units only. Round down once after totaling all usage and pending holds.
NANO_PER_APP_TOKEN = 1_000
WEEKLY_APP_TOKENS = WEEKLY_BUDGET // NANO_PER_APP_TOKEN
TOKEN_RATES = {"gpt-5.4-mini": (750, 75, 4500)}


def token_cost(model, inputs, cached, outputs):
    regular_rate, cached_rate, output_rate = TOKEN_RATES[model]
    return (inputs - cached) * regular_rate + cached * cached_rate + outputs * output_rate


def weekly_window(now):
    now = now.astimezone(EASTERN)
    monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return monday.timestamp(), monday + timedelta(days=7)


def token_summary(user_id):
    start, reset = weekly_window(datetime.now(timezone.utc))
    db = get_db()
    row = db.execute(
        """SELECT COALESCE(SUM(cost_nano), 0) AS total,
                  COUNT(*) - COUNT(input_tokens) AS pending
           FROM ai_token_usage WHERE user_id = ? AND started_at >= ?""",
        (user_id, start),
    ).fetchone()
    # Even the smaller builder
    # request needs room for its output and the reserved input overhead.
    left = WEEKLY_BUDGET - int(row["total"])
    if left < token_cost("gpt-5.4-mini", 4096, 0, 5000):
        status = "Paused"
    elif left <= WEEKLY_BUDGET // 5:
        status = "Running low"
    else:
        status = "Available"
    project = db.execute(
        """SELECT f.id, f.name FROM prompt_folders f
           JOIN (
             SELECT folder_id, updated_at AS activity FROM project_prompts
             UNION ALL
             SELECT folder_id, saved_at FROM saved_community_prompts
           ) AS steps ON steps.folder_id = f.id
           WHERE f.user_id = ?
           ORDER BY steps.activity DESC, f.id DESC LIMIT 1""",
        (user_id,),
    ).fetchone()
    return dict(available=max(0, left) // NANO_PER_APP_TOKEN, total=WEEKLY_APP_TOKENS,
                status=status, pending=bool(row["pending"]), reset=reset, project=project)


def reserve_tokens(user_id, model, input_bound, output_limit):
    """Reserve the full request before sending, including concurrent requests."""
    if model not in TOKEN_RATES:
        return None, "This AI model is unavailable. Please contact support."
    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    now = datetime.now(timezone.utc)
    start, _ = weekly_window(now)
    total = db.execute(
        "SELECT COALESCE(SUM(cost_nano), 0) FROM ai_token_usage WHERE user_id = ? AND started_at >= ?",
        (user_id, start),
    ).fetchone()[0]
    maximum = token_cost(model, input_bound, 0, output_limit)
    if total + maximum > WEEKLY_BUDGET:
        db.rollback()
        return None, "This request needs more than your remaining weekly AI allowance. You can still edit saved projects."
    key = token_hex(16)
    db.execute(
        "INSERT INTO ai_token_usage (id, user_id, started_at, model, cost_nano) VALUES (?, ?, ?, ?, ?)",
        (key, user_id, now.timestamp(), model, maximum),
    )
    db.commit()
    return key, None


def settle_tokens(key, model, usage):
    """Unconfirmed requests retain their hold for the week of submission."""
    if not isinstance(usage, dict):
        return
    inputs, outputs = usage.get("input_tokens"), usage.get("output_tokens")
    details = usage.get("input_tokens_details")
    cached = details.get("cached_tokens", 0) if isinstance(details, dict) else 0
    if any(type(n) is not int or n < 0 for n in (inputs, cached, outputs)) or cached > inputs:
        return
    db = get_db()
    db.execute(
        """UPDATE ai_token_usage SET input_tokens = ?, cached_tokens = ?, output_tokens = ?, cost_nano = ?
           WHERE id = ? AND input_tokens IS NULL""",
        (inputs, cached, outputs, token_cost(model, inputs, cached, outputs), key),
    )
    db.commit()


def release_tokens(key):
    db = get_db()
    db.execute("DELETE FROM ai_token_usage WHERE id = ? AND input_tokens IS NULL", (key,))
    db.commit()
