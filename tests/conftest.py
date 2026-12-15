"""Pytest configuration and isolated SQLite database fixtures."""

from collections.abc import Generator
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest

PROJ_DIR = Path(__file__).resolve().parent.parent
if str(PROJ_DIR) not in sys.path:
    sys.path.insert(0, str(PROJ_DIR))

from backend.app import create_app  # noqa: E402
from backend.db import configure_engine  # noqa: E402


@pytest.fixture()
def client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[TestClient, None, None]:
    """Provide a TestClient backed by an isolated temporary SQLite database."""
    db_file = tmp_path / "test_queueless.db"
    monkeypatch.setenv("QUEUELESS_DB_PATH", str(db_file))
    monkeypatch.setenv("QUEUELESS_AUTO_SEED", "true")
    monkeypatch.setenv("QUEUELESS_SEED_SAMPLE_TOKENS", "false")
    monkeypatch.setenv("QUEUELESS_MOVING_AVG_WINDOW", "3")

    configure_engine(db_file)
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def seeded_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[TestClient, None, None]:
    """Provide a TestClient pre-populated with synthetic sample tokens."""
    db_file = tmp_path / "test_queueless_seeded.db"
    monkeypatch.setenv("QUEUELESS_DB_PATH", str(db_file))
    monkeypatch.setenv("QUEUELESS_AUTO_SEED", "true")
    monkeypatch.setenv("QUEUELESS_SEED_SAMPLE_TOKENS", "true")
    monkeypatch.setenv("QUEUELESS_MOVING_AVG_WINDOW", "10")

    configure_engine(db_file)
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client
