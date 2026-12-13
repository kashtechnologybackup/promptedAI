"""Per-account daily Prompt Generator quota. Never store users' briefs or cards."""

from datetime import datetime, timedelta, timezone

from .db import get_db

BASIC_DAILY_TRIES = 3
# A worker crash must not consume a try for the rest of the day.
RESERVATION_SECONDS = 120


def daily_window():
    midnight = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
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
