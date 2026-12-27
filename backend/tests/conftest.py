"""Keeps the test suite away from every real service.

Runs before any application module is imported: Supabase settings are replaced
with dummies, .env files are not read, and connections off this machine fail.
"""
import ipaddress
import os
import socket

import dotenv

os.environ.update(
    SUPABASE_URL="http://supabase.invalid",
    SUPABASE_SERVICE_KEY="header.payload.signature",  # create_client() wants a JWT shape
    SUPABASE_KEY="header.payload.signature",
    NO_PROXY="*",  # a proxy on this machine would forward requests outside it
)
for _name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
    os.environ.pop(_name, None)
    os.environ.pop(_name.lower(), None)

# Application modules do `from dotenv import load_dotenv` after this.
dotenv.load_dotenv = lambda *args, **kwargs: False


def _is_local(host) -> bool:
    if isinstance(host, bytes):
        host = host.decode()
    if host in (None, "", "localhost"):
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def _require_local(host) -> None:
    if not _is_local(host):
        raise OSError(f"tests may not reach {host!r}")


_getaddrinfo = socket.getaddrinfo
_connect = socket.socket.connect
_connect_ex = socket.socket.connect_ex
_sendto = socket.socket.sendto
_INTERNET = (socket.AF_INET, socket.AF_INET6)


def _guarded_getaddrinfo(host, *args, **kwargs):
    _require_local(host)
    return _getaddrinfo(host, *args, **kwargs)


def _guarded_connect(self, address):
    if self.family in _INTERNET:
        _require_local(address[0])
    return _connect(self, address)


def _guarded_connect_ex(self, address):
    if self.family in _INTERNET:
        _require_local(address[0])
    return _connect_ex(self, address)


def _guarded_sendto(self, data, *args):
    if self.family in _INTERNET:
        _require_local(args[-1][0])
    return _sendto(self, data, *args)


socket.getaddrinfo = _guarded_getaddrinfo
socket.socket.connect = _guarded_connect
socket.socket.connect_ex = _guarded_connect_ex
socket.socket.sendto = _guarded_sendto


import pytest  # noqa: E402  (after the guards above)


@pytest.fixture
def use_db(monkeypatch):
    """Make a FakeDB the database for every module, with no waiting on retries."""
    import time

    import core.supabase
    from services import data_loader

    def install(db):
        monkeypatch.setattr(core.supabase, "_client", None, raising=False)
        monkeypatch.setattr(core.supabase, "_new_client", lambda: db)
        monkeypatch.setattr(core.supabase, "create_client", lambda *a, **k: db)
        monkeypatch.setattr(data_loader, "_cache", {})
        monkeypatch.setattr(time, "sleep", lambda *_: None)
        return db

    return install
