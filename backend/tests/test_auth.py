import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl, urlencode

import pytest
from fastapi import HTTPException

from app.auth import validate_init_data
from app.config import get_settings


def signed_init_data(bot_token: str, auth_date: int, user_id: int = 42) -> str:
    fields = {"auth_date": str(auth_date), "user": json.dumps({"id": user_id, "first_name": "Test"}, separators=(",", ":"))}
    check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def test_valid_telegram_init_data(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:test-token")
    get_settings.cache_clear()
    result = validate_init_data(signed_init_data("123:test-token", int(time.time())))
    assert result["id"] == 42


def test_modified_telegram_init_data_is_rejected(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:test-token")
    get_settings.cache_clear()
    fields = dict(parse_qsl(signed_init_data("123:test-token", int(time.time()))))
    fields["user"] = fields["user"].replace("Test", "Attacker")
    init_data = urlencode(fields)
    with pytest.raises(HTTPException) as error:
        validate_init_data(init_data)
    assert error.value.status_code == 401


def test_expired_telegram_init_data_is_rejected(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:test-token")
    get_settings.cache_clear()
    init_data = signed_init_data("123:test-token", int(time.time()) - 90000)
    with pytest.raises(HTTPException) as error:
        validate_init_data(init_data)
    assert error.value.status_code == 401
