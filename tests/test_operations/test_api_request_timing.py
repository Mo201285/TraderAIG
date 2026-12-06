"""Per-request timing middleware tests (operations/api.py).

The middleware logs method, path, status and duration for every
request, and warns above SLOW_REQUEST_MS, so the next thread-pool
stall names its culprit (2026-12-06 backend HTTP degradation).
"""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest

import operations.api as api


class _Log:
    """Recording stand-in for the module logger."""

    def __init__(self):
        self.infos = []
        self.warnings = []

    def info(self, msg, *args):
        self.infos.append(msg % args if args else msg)

    def warning(self, msg, *args):
        self.warnings.append(msg % args if args else msg)


def _request(path="/system/health", method="GET"):
    return SimpleNamespace(method=method, url=SimpleNamespace(path=path))


async def _ok_response(request):
    return SimpleNamespace(status_code=200)


def test_timing_middleware_logs_every_request(monkeypatch):
    log = _Log()
    monkeypatch.setattr(api, "log", log)
    response = asyncio.run(api._log_request_timing(_request(), _ok_response))
    assert response.status_code == 200
    assert len(log.infos) == 1
    assert log.warnings == []
    line = log.infos[0]
    assert "GET" in line and "/system/health" in line
    assert "200" in line and "ms" in line


def test_timing_middleware_warns_above_the_slow_threshold(monkeypatch):
    log = _Log()
    monkeypatch.setattr(api, "log", log)
    monkeypatch.setattr(api, "SLOW_REQUEST_MS", 0.0)

    async def slow_next(request):
        await asyncio.sleep(0.01)
        return SimpleNamespace(status_code=200)

    asyncio.run(api._log_request_timing(_request("/mt5/engine"), slow_next))
    assert log.infos == []
    assert len(log.warnings) == 1
    line = log.warnings[0]
    assert "slow request" in line and "/mt5/engine" in line
    assert "200" in line


def test_timing_middleware_still_times_a_raising_handler(monkeypatch):
    log = _Log()
    monkeypatch.setattr(api, "log", log)

    async def boom(request):
        raise RuntimeError("handler blew up")

    with pytest.raises(RuntimeError, match="handler blew up"):
        asyncio.run(api._log_request_timing(_request(), boom))
    assert len(log.warnings) == 1
    assert "raised after" in log.warnings[0]


def test_timing_middleware_is_registered_on_the_app():
    assert any(
        getattr(middleware, "kwargs", {}).get("dispatch")
        is api._log_request_timing
        for middleware in api.app.user_middleware
    )
