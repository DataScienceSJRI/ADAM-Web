"""The backend must not be able to reach the production Supabase project, and
the test suite must not be able to reach anything off this machine."""
import asyncio
import os
import socket

import pytest

from core import auth
from core.supabase_guard import PRODUCTION_PROJECT_REF, refuse_production
from services.food_id import identify_image_from_url

PRODUCTION_URL = f"https://{PRODUCTION_PROJECT_REF}.supabase.co"


def test_production_is_refused_whatever_the_case_or_path():
    for url in (PRODUCTION_URL, PRODUCTION_URL.upper(), f"{PRODUCTION_URL}/storage/v1/object/x.jpg"):
        with pytest.raises(RuntimeError):
            refuse_production(url)
    assert refuse_production("http://api-gw:8000") == "http://api-gw:8000"


def test_token_checking_refuses_a_production_url(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", PRODUCTION_URL)
    auth._jwks_client.cache_clear()
    with pytest.raises(RuntimeError):
        auth._jwks_client()
    auth._jwks_client.cache_clear()


def test_a_production_photo_link_is_not_downloaded():
    with pytest.raises(RuntimeError, match="production"):
        asyncio.run(identify_image_from_url(f"{PRODUCTION_URL}/storage/v1/object/x.jpg"))


def test_tests_run_with_dummy_settings_and_no_network():
    assert os.environ["SUPABASE_URL"] == "http://supabase.invalid"
    with pytest.raises(OSError, match="tests may not reach"):
        socket.create_connection(("192.0.2.1", 443), timeout=1)
    with pytest.raises(OSError, match="tests may not reach"):
        socket.getaddrinfo("example.com", 443)
