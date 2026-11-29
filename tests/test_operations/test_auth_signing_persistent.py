"""Signing-secret durability reporting (Phase 4, token-durability item).

Regression test for the /system/health contradiction: on a Linux host the
vault has no DPAPI backend, so vault.is_persistable() is False — but a
signing secret that comes from the AUTH_TOKEN_SECRET env fallback IS
durable (systemd reads it from .env at every boot), so the health field
signing_secret_persistent must report True for it. The old code reported
vault.is_persistable() in the `existing` branch of _signing_secret() and
vault_will_persist() before the first token operation, so both paths lied
on Linux while tokens survived restarts.

Hermetic: TRADERAIG_REVOCATION_FILE points at a temp dir (AuthService
probes revocation durability with a real write at construction), and the
vault singleton is only read, never written. governance.auth is imported
inside the tests (after the fixtures run) so the module-level AuthService
is built with the temp revocation path.
"""

import os
import tempfile

import pytest


@pytest.fixture(autouse=True)
def _revocation_tmp(monkeypatch):
    monkeypatch.setenv(
        "TRADERAIG_REVOCATION_FILE",
        os.path.join(tempfile.mkdtemp(prefix="revocations-"),
                     "session_revocations.json"))


def test_env_backed_secret_reports_persistent_on_linux(monkeypatch):
    """resolve() -> env value + is_persistable() False => persistent True."""
    monkeypatch.setenv("AUTH_TOKEN_SECRET", "test-env-secret-value")
    from core.secrets_vault import vault

    import governance.auth as auth_mod

    assert vault.is_persistable() is False  # Linux: no DPAPI backend
    assert vault.resolve("auth.token_secret") == "test-env-secret-value"
    svc = auth_mod.AuthService()
    assert svc._signing_secret() == b"test-env-secret-value"
    assert svc._secret_persistent is True


def test_health_fallback_reports_persistent_before_first_token(monkeypatch):
    """auth_policy() before any token op must say True with env var set."""
    monkeypatch.setenv("AUTH_TOKEN_SECRET", "test-env-secret-value")
    import governance.auth as auth_mod

    svc = auth_mod.AuthService()
    assert svc._secret is None
    assert svc.auth_policy()["signing_secret_persistent"] is True


def test_no_secret_source_reports_not_persistent(monkeypatch):
    """No vault entry and no env var => generated ephemeral secret, False."""
    monkeypatch.delenv("AUTH_TOKEN_SECRET", raising=False)
    from core.secrets_vault import vault

    import governance.auth as auth_mod

    assert vault.resolve("auth.token_secret") == ""
    svc = auth_mod.AuthService()
    svc._signing_secret()
    assert svc._secret_persistent is False
    assert svc.auth_policy()["signing_secret_persistent"] is False
