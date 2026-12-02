# tests/test_password_reset.py
"""
Password reset with an emailed 6-digit code (Account page + "Forgot password?").
Emails are captured instead of sent; each test gets its own empty database.
"""

import asyncio
import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from backend.src.api.routes import auth as auth_routes
from backend.src.main import app
from backend.src.storage import db_manager

EMAIL = "ana@gmail.com"
OLD = "correct-horse-9"
NEW = "brand-new-pass-7"
BAD = "That code is incorrect or has expired. Check the code or request a new one."


@pytest.fixture
def client(tmp_path):
    db_manager.db_path = str(tmp_path / "test.db")
    asyncio.run(db_manager.initialize())
    return TestClient(app)


@pytest.fixture
def mails(monkeypatch):
    """Every email the auth routes send: (to, subject, text, html)."""
    sent = []

    async def fake_send(*args):
        sent.append(args)

    monkeypatch.setattr(auth_routes, "send_email", fake_send)
    return sent


def sign_up(client):
    client.post("/api/auth/register", json={"name": "Ana", "email": EMAIL, "password": OLD})


def login(client, password):
    return client.post("/api/auth/login", json={"email": EMAIL, "password": password})


def request_code(client, email=EMAIL):
    return client.post("/api/auth/password-reset/request", json={"email": email})


def code_from(mail):
    return re.search(r"\b(\d{6})\b", mail[2]).group(1)


def confirm(client, code, password=NEW, email=EMAIL):
    return client.post("/api/auth/password-reset/confirm",
                        json={"email": email, "code": code, "new_password": password})


def age_code(seconds):
    """Pretend the code was sent `seconds` ago (and optionally expired)."""
    with sqlite3.connect(db_manager.db_path) as db:
        db.execute("UPDATE password_reset_codes SET created_at = datetime('now', ?)",
                    (f"-{seconds} seconds",))


def test_full_reset_flow(client, mails):
    sign_up(client)
    session = login(client, OLD).json()["token"]
    mails.clear()  # drop the welcome email

    assert request_code(client).status_code == 200
    assert len(mails) == 1
    to, subject, text, html = mails[0]
    assert to == EMAIL
    assert "password reset code" in subject
    assert "expires in 10 minutes" in text
    code = code_from(mails[0])
    assert code in html

    res = confirm(client, code)
    assert res.status_code == 200

    # new password works, old one doesn't
    assert login(client, NEW).status_code == 200
    assert login(client, OLD).status_code == 401
    # every session from before is signed out
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {session}"}).status_code == 401
    # "password changed" notice
    assert mails[-1][0] == EMAIL and "PASSWORD CHANGED" in mails[-1][2]
    # the code is used up
    assert confirm(client, code, password="another-pass-1").json()["detail"] == BAD


def test_unknown_email_gets_the_same_reply_and_no_email(client, mails):
    sign_up(client)
    mails.clear()
    known = request_code(client)
    unknown = request_code(client, "nobody@gmail.com")
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()
    assert [m[0] for m in mails] == [EMAIL]


def test_email_is_matched_ignoring_case_and_spaces(client, mails):
    sign_up(client)
    mails.clear()
    request_code(client, "  ANA@Gmail.com ")
    assert confirm(client, code_from(mails[0]), email=" Ana@GMAIL.com").status_code == 200


def test_wrong_code_and_unknown_email_look_the_same(client, mails):
    sign_up(client)
    request_code(client)
    wrong = confirm(client, "000000" if code_from(mails[-1]) != "000000" else "111111")
    nobody = confirm(client, "123456", email="nobody@gmail.com")
    assert wrong.status_code == nobody.status_code == 400
    assert wrong.json()["detail"] == nobody.json()["detail"] == BAD
    assert login(client, OLD).status_code == 200  # password unchanged


def test_five_wrong_codes_throw_the_code_away(client, mails):
    sign_up(client)
    request_code(client)
    code = code_from(mails[-1])
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert confirm(client, wrong).status_code == 400
    # even the right code no longer works
    assert confirm(client, code).status_code == 400
    assert login(client, OLD).status_code == 200


def test_code_expires(client, mails):
    sign_up(client)
    request_code(client)
    code = code_from(mails[-1])
    with sqlite3.connect(db_manager.db_path) as db:
        db.execute("UPDATE password_reset_codes SET expires_at = datetime('now', '-1 seconds')")
    assert confirm(client, code).json()["detail"] == BAD


def test_resend_waits_a_minute_then_replaces_the_code(client, mails):
    sign_up(client)
    mails.clear()
    request_code(client)
    first = code_from(mails[-1])

    request_code(client)            # right away: no second email
    assert len(mails) == 1

    age_code(61)
    request_code(client)            # after a minute: new code
    assert len(mails) == 2
    second = code_from(mails[-1])
    if second != first:
        assert confirm(client, first).status_code == 400   # old code stopped working
    assert confirm(client, second).status_code == 200


def test_new_password_follows_sign_up_rules(client, mails):
    sign_up(client)
    request_code(client)
    res = confirm(client, code_from(mails[-1]), password="short")
    assert res.status_code == 422
    assert login(client, OLD).status_code == 200


def test_code_must_be_six_digits(client, mails):
    sign_up(client)
    request_code(client)
    assert confirm(client, "12ab56").status_code == 422
    assert confirm(client, " " + " ".join(code_from(mails[-1])) + " ").status_code == 200  # spaces ok


def test_code_is_stored_hashed(client, mails):
    sign_up(client)
    request_code(client)
    code = code_from(mails[-1])
    with sqlite3.connect(db_manager.db_path) as db:
        stored = db.execute("SELECT code_hash FROM password_reset_codes").fetchone()[0]
    assert code not in stored and stored.startswith("scrypt$")


def test_deleting_the_account_removes_its_reset_code(client, mails):
    sign_up(client)
    token = login(client, OLD).json()["token"]
    request_code(client)
    client.request("DELETE", "/api/auth/me", headers={"Authorization": f"Bearer {token}"},
                    json={"password": OLD})
    with sqlite3.connect(db_manager.db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM password_reset_codes").fetchone()[0] == 0
