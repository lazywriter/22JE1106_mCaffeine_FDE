"""Test setup: a throwaway SQLite database and local-disk storage (both only allowed outside production)."""
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="po-tests-")
os.environ.update({
    "APP_ENV": "test",
    # Set TEST_DATABASE_URL to run the same tests against a real (empty, throwaway) Postgres.
    "DATABASE_URL": os.environ.get("TEST_DATABASE_URL", f"sqlite:///{_tmp}/test.db"),
    "JWT_SECRET": "test-secret-" + "x" * 40,
    "STORAGE_BACKEND": "local",
    "LOCAL_STORAGE_DIR": f"{_tmp}/files",
    "SEED_USER_PASSWORD": "Test@12345",
    "OCR_ENABLED": os.environ.get("OCR_ENABLED", "false"),
    "LOG_LEVEL": "WARNING",
})

FIXTURES = ROOT / "tests" / "fixtures"
PASSWORD = "Test@12345"


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:  # runs startup: creates tables and seeds the 4 users
        yield c


@pytest.fixture(scope="session")
def tokens(client):
    out = {}
    for u in ("creator1", "creator2", "approver1", "lead1"):
        r = client.post("/api/auth/login", json={"username": u, "password": PASSWORD})
        assert r.status_code == 200, r.text
        out[u] = r.json()["token"]
    return out


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def sample(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()
