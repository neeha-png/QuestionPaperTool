"""Daily cap on Gemini-backed calls (photo extraction, model-paper pattern analysis) --
the single biggest financial-exposure risk on a public site: every one of these is a
real, metered Gemini API hit, and uploading doesn't even require an account. Keyed by
user_id when signed in (so a school's teachers sharing a network don't throttle each
other), by request IP for guests, since IP is the only identity a guest has.
"""

from fastapi import HTTPException

DAILY_LIMIT = 10


def enforce(conn, user_id, ip_address):
    """Raises HTTPException(429) if the caller already hit today's cap. Call this
    BEFORE the actual Gemini call, not after, so a capped caller never reaches it."""
    if user_id is not None:
        count = conn.execute(
            "SELECT COUNT(*) FROM generation_log WHERE user_id = ? AND created_at >= date('now')",
            (user_id,),
        ).fetchone()[0]
    else:
        count = conn.execute(
            "SELECT COUNT(*) FROM generation_log WHERE user_id IS NULL AND ip_address = ? "
            "AND created_at >= date('now')",
            (ip_address,),
        ).fetchone()[0]
    if count >= DAILY_LIMIT:
        raise HTTPException(
            status_code=429,
            detail=f"You've reached today's limit of {DAILY_LIMIT} AI reads. Try again tomorrow.",
        )


def log(conn, user_id, ip_address, endpoint):
    """Call AFTER a Gemini call actually succeeds -- a failed/errored attempt (bad
    photo, transient API error) shouldn't cost the caller their quota."""
    conn.execute(
        "INSERT INTO generation_log (user_id, ip_address, endpoint) VALUES (?, ?, ?)",
        (user_id, ip_address, endpoint),
    )
    conn.commit()
