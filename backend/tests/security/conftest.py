import pytest


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "integration: requires a dedicated external service or multi-worker runtime",
    )


@pytest.fixture(autouse=True)
def isolate_process_local_rate_limits(monkeypatch):
    from app.api import dependencies

    monkeypatch.setattr(dependencies, "_failed_attempts", {})
    monkeypatch.setattr(dependencies, "_chat_attempts", {})
