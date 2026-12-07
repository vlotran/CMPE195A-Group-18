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


# TEST TYPES: tag every test "unit" or "integration" so each type can be run
# (and measured for coverage) on its own:  python -m pytest tests -m unit
#
#   integration = uses the `client` fixture (HTTP requests through the FastAPI
#                 app and a temporary SQLite database) or `setup` (dosing
#                 manager against a real database), or is marked by hand
#   unit        = everything else: one function or class, hardware faked
INTEGRATION_FIXTURES = {"client", "setup"}


def pytest_collection_modifyitems(items):
    for item in items:
        if item.get_closest_marker("integration") or item.get_closest_marker("unit"):
            continue  # marked by hand
        if INTEGRATION_FIXTURES & set(item.fixturenames):
            item.add_marker(pytest.mark.integration)
        else:
            item.add_marker(pytest.mark.unit)
