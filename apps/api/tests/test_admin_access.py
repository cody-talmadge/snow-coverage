import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from snow_melt_api.main import app


def test_admin_access_requires_verified_cloudflare_identity_without_password_session(monkeypatch):
    monkeypatch.setenv("API_ENV", "production")
    monkeypatch.setenv("CF_ACCESS_TEAM_DOMAIN", "https://team.example.com")
    monkeypatch.setenv("CF_ACCESS_AUDIENCE", "snow-admin")
    monkeypatch.setenv("API_ADMIN_ALLOWLIST", "owner@example.com")
    monkeypatch.setenv("API_ADMIN_PASSWORD", "long-enough-password")
    monkeypatch.setenv("API_ADMIN_SESSION_SECRET", "s" * 32)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(
        "snow_melt_api.admin.PyJWKClient",
        lambda _: SimpleNamespace(get_signing_key_from_jwt=lambda token: SimpleNamespace(key=key.public_key())),
    )
    client = TestClient(app)
    claims = {"iss": "https://team.example.com", "aud": "snow-admin", "exp": int(time.time()) + 60, "email": "owner@example.com"}

    def access(token):
        return client.get("/api/admin/access", headers={"Cf-Access-Jwt-Assertion": token})

    assert client.get("/api/admin/access").status_code == 403
    assert access(jwt.encode(claims, other_key, algorithm="RS256")).status_code == 403
    assert access(jwt.encode({**claims, "email": "other@example.com"}, key, algorithm="RS256")).status_code == 403
    assert access(jwt.encode({**claims, "exp": int(time.time()) - 60}, key, algorithm="RS256")).status_code == 403
    token = jwt.encode(claims, key, algorithm="RS256")
    response = access(token)
    assert response.status_code == 200
    assert response.json() == {"authenticated": True}
    assert response.headers["cache-control"] == "private, no-store"
    assert client.get("/api/admin/session", headers={"Cf-Access-Jwt-Assertion": token}).status_code == 401


def test_admin_access_fails_closed_when_production_is_unconfigured(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("API_ENV", "production")
    monkeypatch.delenv("CF_ACCESS_TEAM_DOMAIN", raising=False)
    monkeypatch.delenv("CF_ACCESS_AUDIENCE", raising=False)
    monkeypatch.setenv("API_ADMIN_PASSWORD", "long-enough-password")
    monkeypatch.setenv("API_ADMIN_SESSION_SECRET", "s" * 32)
    assert TestClient(app).get("/api/admin/access").status_code == 503
