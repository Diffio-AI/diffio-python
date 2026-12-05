import os
import sys

import httpx
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
TESTS = os.path.join(ROOT, "tests")
if SRC not in sys.path:
    sys.path.insert(0, SRC)
if TESTS not in sys.path:
    sys.path.insert(0, TESTS)


@pytest.fixture(autouse=True)
def _block_real_network_requests(monkeypatch):
    def _blocked(self, request):
        raise RuntimeError(
            f"Blocked real network request to {request.url}; "
            "unit tests must use FakeDiffioApi (httpx.MockTransport) and never hit live hosts."
        )

    async def _blocked_async(self, request):
        _blocked(self, request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _blocked)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _blocked_async)
