"""JWT helpers — round-trip, expiry, role gates, resolve_user_id."""
from __future__ import annotations

import os
import time
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from jose import jwt


from shared.utils import jwt_util


def test_access_token_round_trip():
    t = jwt_util.create_access_token("user-1", {"role": "user", "email": "a@b.c"})
    claims = jwt_util.decode_token(t)
    assert claims["sub"] == "user-1"
    assert claims["type"] == "access"
    assert claims["role"] == "user"


def test_refresh_token_round_trip():
    t, jti = jwt_util.create_refresh_token("user-1")
    claims = jwt_util.decode_token(t)
    assert claims["sub"] == "user-1"
    assert claims["type"] == "refresh"
    assert claims["jti"] == jti


def test_decode_rejects_bad_signature():
    good = jwt_util.create_access_token("user-1")
    tampered = good[:-3] + ("aaa" if not good.endswith("aaa") else "bbb")
    with pytest.raises(HTTPException) as exc:
        jwt_util.decode_token(tampered)
    assert exc.value.status_code == 401


def test_decode_rejects_wrong_algorithm():
    # Sign with a different algorithm — decode should fail.
    bad = jwt.encode({"sub": "user-1"}, "something", algorithm="HS512")
    with pytest.raises(HTTPException):
        jwt_util.decode_token(bad)


def test_decode_rejects_expired_token():
    # Bypass the helper to mint a pre-expired token.
    payload = {
        "sub": "user-1",
        "type": "access",
        "iat": int(time.time()) - 3600,
        "exp": int(time.time()) - 60,
    }
    token = jwt.encode(payload, jwt_util.JWT_SECRET, algorithm=jwt_util.JWT_ALG)
    with pytest.raises(HTTPException) as exc:
        jwt_util.decode_token(token)
    assert exc.value.status_code == 401


def test_resolve_user_id_prefers_authorization_over_header():
    t = jwt_util.create_access_token("real-user")
    uid = jwt_util.resolve_user_id(authorization=f"Bearer {t}", x_user_id="fake-user")
    assert uid == "real-user"   # bearer wins, header is ignored


def test_resolve_user_id_falls_back_to_header():
    uid = jwt_util.resolve_user_id(authorization="", x_user_id="u-42")
    assert uid == "u-42"


def test_resolve_user_id_rejects_when_neither_present():
    with pytest.raises(HTTPException) as exc:
        jwt_util.resolve_user_id("", "")
    assert exc.value.status_code == 401


def test_resolve_user_id_ignores_invalid_jwt_and_uses_header():
    uid = jwt_util.resolve_user_id(authorization="Bearer not-a-jwt", x_user_id="u-fallback")
    assert uid == "u-fallback"


def test_missing_jwt_secret_fails_in_production():
    # Simulate a fresh import with APP_ENV=production and no JWT_SECRET.
    with patch.dict(os.environ, {"APP_ENV": "production", "JWT_SECRET": ""}, clear=False):
        import importlib
        with pytest.raises(RuntimeError, match="JWT_SECRET is required"):
            importlib.reload(jwt_util)
    # Restore dev default for the remaining tests in this file.
    import importlib
    os.environ["APP_ENV"] = "test"
    os.environ["JWT_SECRET"] = "test-secret-32-bytes-min-1234567890"
    importlib.reload(jwt_util)
