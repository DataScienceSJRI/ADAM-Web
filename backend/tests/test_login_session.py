"""Signing a user in must not leave this server holding on to their session."""

import time

from gotrue._sync.gotrue_client import SyncGoTrueClient

from core import supabase as core_supabase
from routers import auth


def _session_reply(self, method, path, **kwargs):
    """Stands in for Supabase Auth's answer to a password sign-in."""
    return kwargs["xform"]({
        "access_token": "access", "refresh_token": "refresh", "token_type": "bearer",
        "expires_in": 3600, "expires_at": int(time.time()) + 3600,
        "user": {
            "id": "1", "aud": "authenticated", "email": "p001@adam.participant",
            "app_metadata": {}, "user_metadata": {}, "created_at": "2026-01-01T00:00:00Z",
        },
    })


def test_login_does_not_schedule_a_token_refresh(monkeypatch):
    # create_client() only accepts a key shaped like a JWT.
    monkeypatch.setattr(core_supabase, "_SUPABASE_KEY", "header.payload.signature")
    monkeypatch.setattr(SyncGoTrueClient, "_request", _session_reply)

    clients = []

    def isolated():
        clients.append(core_supabase.get_isolated_supabase())
        return clients[-1]

    monkeypatch.setattr(auth, "get_isolated_supabase", isolated)

    resp = auth._supabase_login("P001", "password")

    timer = clients[0].auth._refresh_token_timer
    if timer:
        timer.cancel()
    assert resp.refresh_token == "refresh"
    assert timer is None
