from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.dependencies import get_session_service
from app.main import app
from app.modules.auth.errors import (
    AuthTechnicalError,
    InvalidRefreshTokenError,
)
from app.modules.auth.sessions import TokenPairResult

pytestmark = pytest.mark.contract
ORIGIN = "http://127.0.0.1:8000"
RAW = "A" * 43
HEADERS = {"Origin": ORIGIN}


@pytest.fixture(autouse=True)
def _configure_keys(configured_jwt_keys):
    pass


class FakeSessionService:
    def __init__(self, error=None, expires_at=None):
        self.error = error
        self.expires_at = expires_at or datetime.now(timezone.utc) + timedelta(
            days=7
        )
        self.calls = []

    async def refresh(self, token):
        self.calls.append(("refresh", token))
        if self.error:
            raise self.error
        return TokenPairResult("access", "B" * 43, self.expires_at)

    async def logout(self, token):
        self.calls.append(("logout", token))
        if self.error:
            raise self.error

    async def logout_all(self, token):
        self.calls.append(("logout_all", token))
        if self.error:
            raise self.error


def _use_service(service):
    app.dependency_overrides[get_session_service] = lambda: service


def test_refresh_contract_and_cookie_max_age(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_COOKIE_SECURE", True)
    service = FakeSessionService()
    _use_service(service)
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/auth/refresh",
                headers={**HEADERS, "Cookie": f"refresh_token={RAW}"},
            )
        assert response.status_code == 200
        assert response.json() == {
            "access_token": "access",
            "token_type": "Bearer",
            "expires_in": 900,
        }
        assert RAW not in response.text and "B" * 43 not in response.text
        cookie = response.headers["set-cookie"]
        assert "refresh_token=" + "B" * 43 in cookie
        assert all(
            part in cookie
            for part in (
                "HttpOnly",
                "Secure",
                "SameSite=strict",
                "Path=/api/v1/auth",
            )
        )
        assert "Domain=" not in cookie
        assert 0 < int(cookie.split("Max-Age=")[1].split(";")[0]) < 8 * 86400
        assert response.headers["Cache-Control"] == "no-store"
        assert service.calls == [("refresh", RAW)]
    finally:
        app.dependency_overrides.clear()


def test_refresh_cookie_max_age_uses_remaining_session_lifetime():
    service = FakeSessionService(
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1)
    )
    _use_service(service)
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/auth/refresh",
                headers={**HEADERS, "Cookie": f"refresh_token={RAW}"},
            )
        assert response.status_code == 200
        max_age = int(
            response.headers["set-cookie"].split("Max-Age=")[1].split(";")[0]
        )
        assert 0 < max_age <= 3600
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "path,operation", [("logout", "logout"), ("logout-all", "logout_all")]
)
def test_logout_returns_empty_204_and_deletes_cookie(
    monkeypatch, path, operation
):
    monkeypatch.setattr(settings, "AUTH_COOKIE_SECURE", True)
    service = FakeSessionService()
    _use_service(service)
    try:
        with TestClient(app) as client:
            response = client.post(
                f"/api/v1/auth/{path}",
                headers={**HEADERS, "Cookie": f"refresh_token={RAW}"},
            )
        assert response.status_code == 204 and response.content == b""
        cookie = response.headers["set-cookie"]
        assert all(
            part in cookie
            for part in (
                "refresh_token=",
                "Max-Age=0",
                "HttpOnly",
                "Secure",
                "SameSite=strict",
                "Path=/api/v1/auth",
            )
        )
        assert response.headers["Cache-Control"] == "no-store"
        assert service.calls == [(operation, RAW)]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("path", ["refresh", "logout", "logout-all"])
def test_origin_is_required_before_service(path):
    service = FakeSessionService()
    _use_service(service)
    try:
        with TestClient(app) as client:
            for origin in (
                None,
                "null",
                "http://attacker.invalid",
                ORIGIN + ".evil",
            ):
                headers = {"Origin": origin} if origin else {}
                response = client.post(
                    f"/api/v1/auth/{path}",
                    headers={**headers, "Cookie": f"refresh_token={RAW}"},
                )
                assert response.status_code == 403
                assert "set-cookie" not in response.headers
                assert response.headers["Cache-Control"] == "no-store"
        assert service.calls == []
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("path", ["refresh", "logout", "logout-all"])
def test_no_json_body_or_access_jwt_required_and_other_sources_ignored(path):
    service = FakeSessionService()
    _use_service(service)
    try:
        with TestClient(app) as client:
            response = client.post(
                f"/api/v1/auth/{path}?refresh_token={RAW}&user_id=irrelevant",
                headers={**HEADERS, "Authorization": f"Bearer {RAW}"},
                json={"refresh_token": RAW, "user_id": "irrelevant"},
            )
        assert response.status_code in (200, 204)
        assert service.calls == [(path.replace("-", "_"), None)]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("path", ["refresh", "logout-all"])
def test_invalid_token_401_is_uniform_and_clears_cookie(path):
    service = FakeSessionService(InvalidRefreshTokenError("secret"))
    _use_service(service)
    try:
        with TestClient(app) as client:
            response = client.post(f"/api/v1/auth/{path}", headers=HEADERS)
        assert response.status_code == 401
        assert response.json() == {"detail": "Invalid refresh token"}
        assert "Max-Age=0" in response.headers["set-cookie"]
        assert response.headers["Cache-Control"] == "no-store"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("path", ["refresh", "logout", "logout-all"])
def test_technical_failure_is_safe_and_preserves_cookie(path):
    service = FakeSessionService(AuthTechnicalError("secret"))
    _use_service(service)
    try:
        with TestClient(app) as client:
            response = client.post(
                f"/api/v1/auth/{path}",
                headers={**HEADERS, "Cookie": f"refresh_token={RAW}"},
            )
        assert response.status_code == 500
        assert response.json() == {"detail": "Internal server error"}
        assert "set-cookie" not in response.headers
        assert response.headers["Cache-Control"] == "no-store"
        assert "secret" not in response.text
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "path,setting",
    [
        ("refresh", "AUTH_REFRESH_IP_RATE_LIMIT"),
        ("logout", "AUTH_LOGOUT_IP_RATE_LIMIT"),
        ("logout-all", "AUTH_LOGOUT_ALL_IP_RATE_LIMIT"),
    ],
)
def test_rate_limit_precedes_cookie_and_service(monkeypatch, path, setting):
    monkeypatch.setattr(settings, setting, 1)
    service = FakeSessionService()
    _use_service(service)
    try:
        with TestClient(app) as client:
            first = client.post(f"/api/v1/auth/{path}", headers=HEADERS)
            second = client.post(f"/api/v1/auth/{path}", headers=HEADERS)
            assert first.status_code in (200, 204)
            assert second.status_code == 429
            assert int(second.headers["Retry-After"]) > 0
            assert "set-cookie" not in second.headers
            assert second.headers["Cache-Control"] == "no-store"
            assert len(service.calls) == 1
    finally:
        app.dependency_overrides.clear()


def test_rate_limit_scopes_are_independent(monkeypatch):
    for setting in (
        "AUTH_REFRESH_IP_RATE_LIMIT",
        "AUTH_LOGOUT_IP_RATE_LIMIT",
        "AUTH_LOGOUT_ALL_IP_RATE_LIMIT",
    ):
        monkeypatch.setattr(settings, setting, 1)
    service = FakeSessionService()
    _use_service(service)
    try:
        with TestClient(app) as client:
            statuses = [
                client.post(
                    f"/api/v1/auth/{path}", headers=HEADERS
                ).status_code
                for path in ("refresh", "logout", "logout-all")
            ]
            assert statuses == [200, 204, 204]
            assert {
                scope for scope, _ in client.app.state.rate_limiter._buckets
            } == {"auth-refresh-ip", "auth-logout-ip", "auth-logout-all-ip"}
    finally:
        app.dependency_overrides.clear()
