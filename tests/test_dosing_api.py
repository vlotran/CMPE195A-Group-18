"""Tests for the dosing API with the dosing board turned off (the default)."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from backend.src.config.settings import settings
from backend.src.main import app
from backend.src.storage import db_manager

PASSWORD = "correct-horse-9"


@pytest.fixture
def client(tmp_path, monkeypatch):
    # dosing actions need access (test_dosing_access.py); make the test user an admin
    monkeypatch.setattr(settings, "admin_emails", "doser@example.com")
    db_manager.db_path = str(tmp_path / "dosing-api-test.db")
    asyncio.run(db_manager.initialize())
    return TestClient(app)


def auth_headers(client):
    client.post("/api/auth/register",
                json={"name": "Doser", "email": "doser@example.com", "password": PASSWORD})
    token = client.post("/api/auth/login",
                        json={"email": "doser@example.com", "password": PASSWORD}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_dosing_requires_sign_in(client):
    assert client.get("/api/dosing/").status_code == 401
    assert client.post("/api/dosing/dose", json={"pump": "ph_up", "ml": 1}).status_code == 401


def test_dosing_reports_unavailable_when_turned_off(client):
    headers = auth_headers(client)
    state = client.get("/api/dosing/", headers=headers).json()
    assert state["available"] is False
    assert "DOSING_ENABLED" in state["block_reason"]
    assert state["shutoff"]["active"] is False
    assert len(state["pumps"]) == 4


def test_dose_is_refused_when_turned_off(client):
    headers = auth_headers(client)
    response = client.post("/api/dosing/dose", json={"pump": "ph_up", "ml": 1}, headers=headers)
    assert response.status_code == 409


def test_dose_request_is_validated(client):
    headers = auth_headers(client)
    assert client.post("/api/dosing/dose", json={"pump": "bleach", "ml": 1},
                        headers=headers).status_code == 422
    assert client.post("/api/dosing/dose", json={"pump": "ph_up", "ml": 0},
                        headers=headers).status_code == 422
