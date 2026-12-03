# tests/test_change_email.py
"""
Change Email: current password -> 6-digit code to the NEW address -> confirm.
Emails are captured instead of sent; each test gets its own empty database.
"""

import asyncio
import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from backend.src.api.routes import auth as auth_routes
from backend.src.config.settings import settings
from backend.src.main import app
from backend.src.storage import db_manager

OLD = "ana@gmail.com"
NEW = "ana.new@gmail.com"
PASSWORD = "correct-horse-9"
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


@pytest.fixture
def ana(client, mails):
    """Signed-in user Ana; returns her auth headers."""
    client.post("/api/auth/register", json={"name": "Ana", "email": OLD, "password": PASSWORD})
    token = client.post("/api/auth/login", json={"email": OLD, "password": PASSWORD}).json()["token"]
    mails.clear()  # drop the welcome email
    return {"Authorization": f"Bearer {token}"}


def request(client, headers, new=NEW, password=PASSWORD):
    return client.post("/api/auth/email-change/request", headers=headers,
                       json={"new_email": new, "password": password})


def confirm(client, headers, code):
    return client.post("/api/auth/email-change/confirm", headers=headers, json={"code": code})


def code_from(mail):
    return re.search(r"\b(\d{6})\b", mail[2]).group(1)


def other(code):
    return "000000" if code != "000000" else "111111"


def test_full_change(client, mails, ana):
    assert request(client, ana).status_code == 200
    to, subject, text, html = mails[-1]
    assert to == NEW                                  # code goes to the NEW address
    assert "confirmation code" in subject and "CONFIRM YOUR NEW EMAIL" in text
    code = code_from(mails[-1])
    assert code in html

    res = confirm(client, ana, code)
    assert res.status_code == 200
    assert res.json()["email"] == NEW

    # still signed in, and the account now shows the new email
    assert client.get("/api/auth/me", headers=ana).json()["email"] == NEW
    # sign in works with the new email, not the old one
    assert client.post("/api/auth/login", json={"email": NEW, "password": PASSWORD}).status_code == 200
    assert client.post("/api/auth/login", json={"email": OLD, "password": PASSWORD}).status_code == 401
    # notice to the OLD address, with the new one masked
    to, subject, text, _ = mails[-1]
    assert to == OLD and "EMAIL CHANGED" in text
    assert "***.new@gmail.com" in text and NEW not in text
    # the code is used up
    assert confirm(client, ana, code).json()["detail"] == BAD


def test_email_is_unchanged_until_the_code_is_confirmed(client, mails, ana):
    request(client, ana)
    assert client.get("/api/auth/me", headers=ana).json()["email"] == OLD


def test_wrong_password(client, mails, ana):
    res = request(client, ana, password="wrong-password")
    # 403 (not 401) so the browser doesn't treat it as "logged out"
    assert res.status_code == 403 and res.json()["detail"] == "Incorrect password"
    assert mails == []


def test_same_email(client, mails, ana):
    res = request(client, ana, new=" ANA@gmail.com ")
    assert res.status_code == 400 and res.json()["detail"] == "That's already your email."


def test_email_used_by_another_account(client, mails, ana):
    client.post("/api/auth/register", json={"name": "Bob", "email": NEW, "password": PASSWORD})
    mails.clear()
    res = request(client, ana)
    assert res.status_code == 409
    assert mails == []


def test_invalid_email(client, mails, ana):
    assert request(client, ana, new="not-an-email").status_code == 422


def test_domain_that_cannot_receive_mail(client, mails, ana, monkeypatch):
    from email_validator import EmailUndeliverableError

    def reject(*args, **kwargs):
        raise EmailUndeliverableError("no mail")

    monkeypatch.setattr(settings, "check_email_domain", True)
    monkeypatch.setattr(auth_routes, "validate_email", reject)
    assert request(client, ana, new="ana@gmail.con").status_code == 422
    assert mails == []


def test_needs_sign_in(client):
    res = client.post("/api/auth/email-change/request", json={"new_email": NEW, "password": PASSWORD})
    assert res.status_code == 401


def test_wrong_code_then_right_code(client, mails, ana):
    request(client, ana)
    code = code_from(mails[-1])
    assert confirm(client, ana, other(code)).json()["detail"] == BAD
    assert confirm(client, ana, code).status_code == 200


def test_five_wrong_codes_cancel_the_change(client, mails, ana):
    request(client, ana)
    code = code_from(mails[-1])
    for _ in range(5):
        assert confirm(client, ana, other(code)).status_code == 400
    assert confirm(client, ana, code).status_code == 400
    assert client.get("/api/auth/me", headers=ana).json()["email"] == OLD


def test_code_expires(client, mails, ana):
    request(client, ana)
    code = code_from(mails[-1])
    with sqlite3.connect(db_manager.db_path) as db:
        db.execute("UPDATE email_change_codes SET expires_at = datetime('now', '-1 seconds')")
    assert confirm(client, ana, code).json()["detail"] == BAD


def test_resend_waits_a_minute(client, mails, ana):
    request(client, ana)
    res = request(client, ana)
    assert res.status_code == 429 and "Please wait" in res.json()["detail"]
    assert len(mails) == 1
    with sqlite3.connect(db_manager.db_path) as db:
        db.execute("UPDATE email_change_codes SET created_at = datetime('now', '-61 seconds')")
    assert request(client, ana).status_code == 200
    assert len(mails) == 2


def test_new_address_taken_before_confirming(client, mails, ana):
    request(client, ana)
    code = code_from(mails[-1])
    # someone signs up with that address while Ana is still confirming
    client.post("/api/auth/register", json={"name": "Bob", "email": NEW, "password": PASSWORD})
    assert confirm(client, ana, code).status_code == 409
    assert client.get("/api/auth/me", headers=ana).json()["email"] == OLD


def test_alerts_go_to_the_new_email(client, mails, ana):
    request(client, ana)
    confirm(client, ana, code_from(mails[-1]))
    user_id = client.get("/api/auth/me", headers=ana).json()["id"]
    assert asyncio.run(db_manager.get_user_email(user_id)) == NEW


def test_code_is_stored_hashed(client, mails, ana):
    request(client, ana)
    code = code_from(mails[-1])
    with sqlite3.connect(db_manager.db_path) as db:
        stored = db.execute("SELECT code_hash FROM email_change_codes").fetchone()[0]
    assert code not in stored and stored.startswith("scrypt$")


def test_deleting_the_account_removes_the_pending_change(client, mails, ana):
    request(client, ana)
    client.request("DELETE", "/api/auth/me", headers=ana, json={"password": PASSWORD})
    with sqlite3.connect(db_manager.db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM email_change_codes").fetchone()[0] == 0
