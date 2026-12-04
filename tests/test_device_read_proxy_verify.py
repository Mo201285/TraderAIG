"""Device read proxy: the "verify" query (review step 12, C15).

The cloud's MT5 probe runs through this proxy over SSH: it logs into
the venue in a throwaway process and returns the verdict. The password
travels only in the probe subprocess stdin and must never appear in any
output, log, or error.
"""

import json
import os
import subprocess
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_PROXY_PATH = Path(__file__).resolve().parents[1] / "scripts" / "device_read_proxy.py"
# The proxy re-wraps sys.stdout at import time (it is a CLI: its stdout is
# its only output channel). That wrap breaks pytest's capture, so the
# in-process tests exec the file with that one line stripped; the
# end-to-end tests below run the real file as a subprocess, wrap included.
_WRAP_LINE = (
    "sys.stdout = io.TextIOWrapper(sys.stdout.buffer, " 'encoding="utf-8", errors="replace")'
)
_source = _PROXY_PATH.read_text(encoding="utf-8")
assert _WRAP_LINE in _source, "proxy stdout wrap moved; update the shim"
_source = _source.replace(_WRAP_LINE, "pass  # stdout wrap stripped for tests")
proxy = types.ModuleType("device_read_proxy")
proxy.__file__ = str(_PROXY_PATH)
exec(compile(_source, str(_PROXY_PATH), "exec"), proxy.__dict__)

SENTINEL = "SENTINEL-PW-7d2c9"
LOGIN = "12652979"
SERVER = "FivePercentOnline-Experience"

OK_PROBE = {
    "ok": True,
    "account": {
        "login": 12652979,
        "server": SERVER,
        "trade_mode": 1,
        "trade_allowed": True,
        "name": "T",
        "company": "The5ers",
        "currency": "USD",
        "balance": 100000.0,
        "equity": 100000.0,
        "margin_free": 100000.0,
        "leverage": 100,
        "trade_expert": False,
    },
    "terminal": {
        "company": "MetaQuotes",
        "name": "",
        "path": "",
        "connected": True,
        "trade_allowed": True,
    },
}
REJECT_PROBE = {"ok": False, "error_code": "mt5_initialize_failed", "error": "[6] Invalid login"}


def _verify_payload(**overrides):
    payload = {"query": "verify", "login": LOGIN, "password": SENTINEL, "server": SERVER}
    payload.update(overrides)
    return payload


def test_verify_is_in_the_allow_list():
    assert "verify" in proxy.QUERIES


def test_validate_verify_accepts_a_full_request():
    req, err = proxy.validate_request(json.dumps(_verify_payload()))
    assert err is None
    assert req["query"] == "verify"
    assert req["login"] == LOGIN
    assert req["server"] == SERVER
    assert req["password"] == SENTINEL


def test_validate_verify_rejects_a_missing_server():
    req, err = proxy.validate_request(
        json.dumps({"query": "verify", "login": LOGIN, "password": SENTINEL})
    )
    assert req is None
    assert err["error"] == "bad_request"


def test_validate_verify_rejects_a_non_string_password():
    req, err = proxy.validate_request(
        json.dumps({"query": "verify", "login": LOGIN, "password": 123, "server": SERVER})
    )
    assert req is None
    assert err["error"] == "bad_request"


def test_validate_verify_rejects_a_bad_login():
    req, err = proxy.validate_request(json.dumps(_verify_payload(login="bad login!")))
    assert req is None
    assert err["error"] == "bad_request"


def _run_with_stdout(stdout_text):
    proc = SimpleNamespace(stdout=stdout_text, stderr="", returncode=0)
    return mock.patch.object(proxy.subprocess, "run", return_value=proc)


def test_do_verify_success_returns_the_nested_verdict():
    req, _ = proxy.validate_request(json.dumps(_verify_payload()))
    with _run_with_stdout(json.dumps(OK_PROBE)):
        out = proxy.do_verify(req)
    assert out["ok"] is True
    assert out["query"] == "verify"
    assert out["login"] == LOGIN
    assert out["as_of"]
    assert out["probe"] == OK_PROBE


def test_do_verify_passes_credentials_on_stdin_only():
    req, _ = proxy.validate_request(json.dumps(_verify_payload()))
    with mock.patch.object(
        proxy.subprocess,
        "run",
        return_value=SimpleNamespace(stdout=json.dumps(OK_PROBE), stderr="", returncode=0),
    ) as run:
        proxy.do_verify(req)
    argv, kwargs = run.call_args[0], run.call_args[1]
    assert argv[0][0] == sys.executable
    assert str(argv[0][1]).endswith("mt5_account_probe.py")
    sent = json.loads(kwargs["input"])
    assert sent == {"login": LOGIN, "password": SENTINEL, "server": SERVER}
    assert kwargs["capture_output"] is True
    assert kwargs["timeout"] == proxy.VERIFY_PROBE_TIMEOUT_SECONDS


def test_do_verify_rejection_passes_through():
    req, _ = proxy.validate_request(json.dumps(_verify_payload()))
    with _run_with_stdout(json.dumps(REJECT_PROBE)):
        out = proxy.do_verify(req)
    assert out["ok"] is True
    assert out["probe"] == REJECT_PROBE


def test_do_verify_timeout_is_probe_timeout():
    req, _ = proxy.validate_request(json.dumps(_verify_payload()))
    with mock.patch.object(
        proxy.subprocess, "run", side_effect=subprocess.TimeoutExpired("cmd", 25)
    ):
        out = proxy.do_verify(req)
    assert out == {"ok": False, "error": "probe_timeout"}


def test_do_verify_spawn_failure_is_probe_failed():
    req, _ = proxy.validate_request(json.dumps(_verify_payload()))
    with mock.patch.object(proxy.subprocess, "run", side_effect=OSError("no such file")):
        out = proxy.do_verify(req)
    assert out == {"ok": False, "error": "probe_failed"}


def test_do_verify_garbage_output_is_probe_no_result():
    req, _ = proxy.validate_request(json.dumps(_verify_payload()))
    with _run_with_stdout("this is not json\n"):
        out = proxy.do_verify(req)
    assert out == {"ok": False, "error": "probe_no_result"}


def test_do_verify_never_returns_or_logs_the_password(capsys):
    req, _ = proxy.validate_request(json.dumps(_verify_payload()))
    with _run_with_stdout(json.dumps(OK_PROBE)):
        out_ok = proxy.do_verify(req)
    with mock.patch.object(
        proxy.subprocess, "run", side_effect=subprocess.TimeoutExpired("cmd", 25)
    ):
        out_timeout = proxy.do_verify(req)
    captured = capsys.readouterr()
    assert SENTINEL not in json.dumps(out_ok)
    assert SENTINEL not in json.dumps(out_timeout)
    assert SENTINEL not in captured.out
    assert SENTINEL not in captured.err


def _fake_probe_script(tmp_path, body):
    path = tmp_path / "fake_probe.py"
    path.write_text(body, encoding="utf-8")
    return str(path)


def test_verify_end_to_end_with_a_fake_probe(tmp_path):
    script = _fake_probe_script(
        tmp_path,
        "import json, sys\n"
        "json.loads(sys.stdin.read() or '{}')\n"
        "print(" + repr(json.dumps(OK_PROBE)) + ")\n",
    )
    env = dict(os.environ)
    env["DEVICE_READ_PROXY_PROBE_SCRIPT"] = script
    proc = subprocess.run(
        [sys.executable, str(_PROXY_PATH)],
        input=json.dumps(_verify_payload()),
        text=True,
        capture_output=True,
        timeout=60,
        env=env,
    )
    assert proc.returncode == 0
    out = json.loads(proc.stdout)
    assert out["ok"] is True
    assert out["probe"]["account"]["login"] == 12652979
    assert out["probe"]["account"]["trade_mode"] == 1
    assert SENTINEL not in proc.stdout
    assert SENTINEL not in proc.stderr


def test_verify_end_to_end_timeout_is_fast(tmp_path):
    script = _fake_probe_script(tmp_path, "import time\ntime.sleep(30)\n")
    env = dict(os.environ)
    env["DEVICE_READ_PROXY_PROBE_SCRIPT"] = script
    env["DEVICE_READ_PROXY_PROBE_TIMEOUT"] = "0.2"
    proc = subprocess.run(
        [sys.executable, str(_PROXY_PATH)],
        input=json.dumps(_verify_payload()),
        text=True,
        capture_output=True,
        timeout=60,
        env=env,
    )
    assert proc.returncode == 0
    out = json.loads(proc.stdout)
    assert out == {"ok": False, "error": "probe_timeout"}
    assert SENTINEL not in proc.stdout
    assert SENTINEL not in proc.stderr


def test_round_trips_still_validate():
    req, err = proxy.validate_request(
        json.dumps({"query": "round-trips", "login": LOGIN, "limit": 50})
    )
    assert err is None
    assert req["query"] == "round-trips"
