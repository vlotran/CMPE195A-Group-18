"""
Failed-login limit, counted per EMAIL (not per IP).

Why per email: at the Expo every visitor shares the campus Wi-Fi's public IP,
and behind ngrok the backend may see ngrok's address on every request. A
per-IP limit would lock everyone out after a few typos. Counting per account
only slows down someone guessing ONE account's password.

Rule: after LOGIN_MAX_FAILURES wrong passwords for the same email within
LOGIN_WINDOW_MINUTES, that email gets HTTP 429 until the oldest failure in the
window expires. A successful login clears the count.

Kept in memory on purpose: no database change, and a backend restart clears
every lock (handy if a teammate locks themselves out during the demo).
Set LOGIN_MAX_FAILURES=0 in .env to turn the limit off.
"""

import time
from collections import deque

from backend.src.config.settings import settings

# email -> timestamps (time.monotonic()) of recent failed attempts, oldest first
_failures: dict[str, deque] = {}

# Stop the dict from growing forever if someone tries thousands of fake emails
_MAX_TRACKED_EMAILS = 5000


def _window_seconds() -> float:
    return settings.login_window_minutes * 60


def _prune(email: str, now: float) -> deque | None:
    """Drop failures older than the window; forget the email if none are left"""
    attempts = _failures.get(email)
    if attempts is None:
        return None
    while attempts and now - attempts[0] > _window_seconds():
        attempts.popleft()
    if not attempts:
        del _failures[email]
        return None
    return attempts


def seconds_until_allowed(email: str) -> int:
    """0 if this email may try to log in now, else how many seconds to wait"""
    if settings.login_max_failures <= 0:  # limit turned off
        return 0
    now = time.monotonic()
    attempts = _prune(email, now)
    if attempts is None or len(attempts) < settings.login_max_failures:
        return 0
    # Locked until the oldest failure in the window ages out
    return max(1, int(_window_seconds() - (now - attempts[0])) + 1)


def record_failure(email: str) -> None:
    """Count one wrong password (or unknown email) for this address."""
    if settings.login_max_failures <= 0:
        return
    now = time.monotonic()
    if email not in _failures and len(_failures) >= _MAX_TRACKED_EMAILS:
        # Clean out expired entries; if still full, drop the oldest-tracked email
        for tracked in list(_failures):
            _prune(tracked, now)
        if len(_failures) >= _MAX_TRACKED_EMAILS:
            _failures.pop(next(iter(_failures)))
    _failures.setdefault(email, deque()).append(now)


def record_success(email: str) -> None:
    """Correct password: start counting from zero again."""
    _failures.pop(email, None)


def reset() -> None:
    """Clear all counts (used by tests)."""
    _failures.clear()
