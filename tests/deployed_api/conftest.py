from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
TESTS = ROOT / "tests"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "deployed_smoke: deployed API smoke coverage")


@pytest.fixture(scope="session")
def deployed_api_key() -> str:
    api_key = (os.environ.get("DIFFIO_API_KEY") or "").strip()
    if not api_key:
        pytest.skip("Skipping deployed API smoke tests, set DIFFIO_API_KEY to run.")
    return api_key


@pytest.fixture(scope="session")
def deployed_base_url() -> str:
    return (os.environ.get("DIFFIO_API_BASE_URL") or "https://api.diffio.ai").strip()


@pytest.fixture(scope="session")
def smoke_timeout_seconds() -> float:
    raw = (os.environ.get("DIFFIO_DEPLOYED_SMOKE_TIMEOUT_SECONDS") or "420").strip()
    return float(raw)


@pytest.fixture(scope="session")
def smoke_poll_seconds() -> float:
    raw = (os.environ.get("DIFFIO_DEPLOYED_SMOKE_POLL_SECONDS") or "2").strip()
    return float(raw)
