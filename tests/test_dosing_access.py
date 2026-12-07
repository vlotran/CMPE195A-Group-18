# tests/test_dosing_access.py
"""
Dosing access (services/dosing_access.py): dosing is locked unless the user is
an admin (ADMIN_EMAILS) or typed in a code that "Get the code" emailed to the admins.
The dosing board is turned off in tests, so an allowed dose answers 409
("turned off"), while a locked one answers 403.
"""

import asyncio
import re

import pytest
from fastapi.testclient import TestClient

from backend.src.api.routes import dosing as dosing_routes
from backend.src.config.settings import settings
from backend.src.main import app
from backend.src.services import dosing_access
from backend.src.storage import db_manager

PASSWORD = "correct-horse-9"
ADMINS = "thai@example.com, Teammate@Example.com"
DOSE = {"pump": "ph_up", "ml": 1}


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_manager.db_path = str(tmp_path / "test.db")
    asyncio.run(db_manager.initialize())
    monkeypatch.setattr(settings, "admin_emails", ADMINS)
    monkeypatch.setattr(settings, "smtp_username", "sender")  # "email is set up"
    return TestClient(app)


@pytest.fixture
def mails(monkeypatch):
    """Every email the dosing routes send: (to, subject, text, html)."""
    sent = []

    async def fake_send(*args):
        sent.append(args)

    monkeypatch.setattr(dosing_routes, "send_email", fake_send)
    return sent


def login(client, email="ana@example.com", name="Ana"):
    client.post("/api/auth/register", json={"name": name, "email": email, "password": PASSWORD})
    token = client.post("/api/auth/login",
                        json={"email": email, "password": PASSWORD}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def access(client, headers):
    return client.get("/api/dosing/", headers=headers).json()["access"]


def get_code(client, headers):
    return client.post("/api/dosing/access/request", headers=headers)


def verify(client, headers, code):
    return client.post("/api/dosing/access/verify", json={"code": code}, headers=headers)


def code_from(mail):
    return re.search(r"\b(\d{6})\b", mail[2]).group(1)


def test_new_user_is_locked(client):
    ana = login(client)
    info = access(client, ana)
    assert info["unlocked"] is False and info["is_admin"] is False
    assert info["can_request"] is True


@pytest.mark.parametrize("method, path, body", [
    ("post", "/api/dosing/dose", DOSE),
    ("post", "/api/dosing/stop", None),
    ("put", "/api/dosing/automatic", {"ph": True, "nutrients": False}),
    ("post", "/api/dosing/nutrient-added", None),
    ("post", "/api/dosing/balance", None),
    ("post", "/api/dosing/reset", None),
])
def test_every_action_is_refused_while_locked(client, method, path, body):
    ana = login(client)
    res = getattr(client, method)(path, json=body, headers=ana)
    assert res.status_code == 403
    assert "Get the code" in res.json()["detail"]


def test_locked_user_can_still_read_the_state(client):
    assert client.get("/api/dosing/", headers=login(client)).status_code == 200


def test_admin_is_unlocked_without_a_code(client):
    # case-insensitive match against ADMIN_EMAILS
    admin = login(client, email="teammate@example.com", name="Teammate")
    info = access(client, admin)
    assert info["unlocked"] is True and info["is_admin"] is True
    assert client.post("/api/dosing/dose", json=DOSE, headers=admin).status_code == 409


def test_get_the_code_emails_every_admin(client, mails):
    ana = login(client)
    assert get_code(client, ana).status_code == 200
    assert sorted(m[0] for m in mails) == ["teammate@example.com", "thai@example.com"]
    assert "ana@example.com" in mails[0][2]          # admins see who asked
    assert code_from(mails[0]) == code_from(mails[1])  # same code to both
    info = access(client, ana)
    assert info["code_requested"] is True and info["resend_after_seconds"] > 0


def test_correct_code_unlocks_for_good(client, mails):
    ana = login(client)
    get_code(client, ana)
    code = code_from(mails[0])
    res = verify(client, ana, f" {code[:3]} {code[3:]} ")   # spaces are ignored
    assert res.status_code == 200
    assert res.json()["access"]["unlocked"] is True
    assert client.post("/api/dosing/dose", json=DOSE, headers=ana).status_code == 409
    # still unlocked after signing in again
    assert access(client, login(client))["unlocked"] is True


def test_code_only_works_for_the_account_that_asked(client, mails):
    ana = login(client)
    bob = login(client, email="bob@example.com", name="Bob")
    get_code(client, ana)
    assert verify(client, bob, code_from(mails[0])).status_code == 400
    assert access(client, bob)["unlocked"] is False


def test_wrong_codes_use_up_the_code(client, mails):
    ana = login(client)
    get_code(client, ana)
    code = code_from(mails[0])
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(dosing_access.CODE_MAX_ATTEMPTS):
        assert verify(client, ana, wrong).status_code == 400
    assert verify(client, ana, code).status_code == 400   # thrown away now
    assert access(client, ana)["unlocked"] is False


def test_verify_without_a_code_fails(client):
    assert verify(client, login(client), "123456").status_code == 400


def test_get_the_code_has_a_resend_wait(client, mails):
    ana = login(client)
    get_code(client, ana)
    res = get_code(client, ana)
    assert res.status_code == 429
    assert int(res.headers["Retry-After"]) > 0
    assert len(mails) == 2   # only the first request emailed the 2 admins


def test_no_admins_configured(client, monkeypatch, mails):
    monkeypatch.setattr(settings, "admin_emails", "")
    ana = login(client)
    assert access(client, ana)["can_request"] is False
    assert get_code(client, ana).status_code == 503
    assert mails == []


def test_deleting_an_account_removes_its_code(client, mails):
    ana = login(client)
    get_code(client, ana)
    assert client.request("DELETE", "/api/auth/me", headers=ana,
                          json={"password": PASSWORD}).status_code in (200, 204)
    rows = asyncio.run(_count_codes())
    assert rows == 0


async def _count_codes():
    import aiosqlite
    async with aiosqlite.connect(db_manager.db_path) as db:
        cursor = await db.execute("SELECT COUNT(*) FROM dosing_access_codes")
        return (await cursor.fetchone())[0]


@pytest.mark.integration   # real SQLite database, no fixture to detect it by
def test_old_database_gets_the_new_column(tmp_path):
    """A DB made before this change (no users.dosing_unlocked) is upgraded on start."""
    import sqlite3
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, email TEXT, "
                "password_hash TEXT, created_at DATETIME)")
    con.execute("INSERT INTO users (name, email, password_hash) VALUES ('Old', 'old@x.com', 'h')")
    con.commit()
    con.close()
    db_manager.db_path = str(path)
    asyncio.run(db_manager.initialize())
    assert asyncio.run(db_manager.is_dosing_unlocked(1)) is False
