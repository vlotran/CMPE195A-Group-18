# tests/conftest.py
"""Keep every test offline: no real DNS lookups and no real emails"""

import pytest

from backend.src.config.settings import settings

@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(settings, "check_email_domain", False)
    monkeypatch.setattr(settings, "smtp_username", "")
    monkeypatch.setattr(settings, "smtp_from", "")
    monkeypatch.setattr(settings, "dashboard_url", "")


@pytest.fixture(autouse=True)
def fresh_login_limiter():
    """Failed-login counts live in memory; clear them so tests don't affect each other"""
    from backend.src.services import login_limiter
    login_limiter.reset()
    yield
    login_limiter.reset()
