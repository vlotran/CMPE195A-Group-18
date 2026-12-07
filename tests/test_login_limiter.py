# tests/test_login_limiter.py
"""
Failed-login limit (services/login_limiter.py): counted per EMAIL, not per IP,
so one person's typos never lock out other visitors on the same Wi-Fi.
"""

import asyncio

import pytest
from fastapi.testclient import TestClient

from backend.src.config.settings import settings
from backend.src.main import app
from backend.src.services import login_limiter
from backend.src.storage import db_manager

PASSWORD = "correct-horse-9"


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Fresh database, and a small limit (3 failures) so tests stay short."""
    db_manager.db_path = str(tmp_path / "test.db")
    asyncio.run(db_manager.initialize())
    monkeypatch.setattr(settings, "login_max_failures", 3)
    monkeypatch.setattr(settings, "login_window_minutes", 15)
    c = TestClient(app)
    for email in ("ana@example.com", "bob@example.com"):
        res = c.post("/api/auth/register",
                     json={"name": "User", "email": email, "password": PASSWORD})
        assert res.status_code == 201, res.text
    return c


def attempt(client, email, password):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_locks_after_max_failures(client):
    for _ in range(3):
        assert attempt(client, "ana@example.com", "wrong").status_code == 401
    res = attempt(client, "ana@example.com", "wrong")
    assert res.status_code == 429
    assert int(res.headers["Retry-After"]) > 0


def test_correct_password_refused_while_locked(client):
    # Otherwise an attacker could keep guessing and spot the one that isn't a 429
    for _ in range(3):
        attempt(client, "ana@example.com", "wrong")
    assert attempt(client, "ana@example.com", PASSWORD).status_code == 429


def test_lock_is_per_email(client):
    for _ in range(3):
        attempt(client, "ana@example.com", "wrong")
    assert attempt(client, "bob@example.com", PASSWORD).status_code == 200


def test_email_case_and_spaces_share_one_count(client):
    attempt(client, "ana@example.com", "wrong")
    attempt(client, "ANA@example.com", "wrong")
    attempt(client, "  ana@example.com ", "wrong")
    assert attempt(client, "ana@example.com", PASSWORD).status_code == 429


def test_success_resets_count(client):
    for _ in range(2):
        attempt(client, "ana@example.com", "wrong")
    assert attempt(client, "ana@example.com", PASSWORD).status_code == 200
    for _ in range(2):  # 2 more would have hit the limit without the reset
        assert attempt(client, "ana@example.com", "wrong").status_code == 401


def test_unknown_email_is_counted_too(client):
    # Same behavior for real and fake emails, so 429s don't reveal who has an account
    for _ in range(3):
        assert attempt(client, "nobody@example.com", "wrong").status_code == 401
    assert attempt(client, "nobody@example.com", "wrong").status_code == 429


def test_lock_expires_after_window(client, monkeypatch):
    for _ in range(3):
        attempt(client, "ana@example.com", "wrong")
    # Pretend 16 minutes passed instead of sleeping
    real = login_limiter.time.monotonic()
    monkeypatch.setattr(login_limiter.time, "monotonic", lambda: real + 16 * 60)
    assert attempt(client, "ana@example.com", PASSWORD).status_code == 200


def test_zero_turns_limit_off(client, monkeypatch):
    monkeypatch.setattr(settings, "login_max_failures", 0)
    for _ in range(10):
        assert attempt(client, "ana@example.com", "wrong").status_code == 401
