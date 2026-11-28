from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.core.config import settings
from app.core.dependencies import get_login_service
from app.main import app
from app.modules.auth.errors import AuthTechnicalError, InvalidCredentialsError
from app.modules.auth.login import LoginResult

pytestmark = pytest.mark.contract
PATH = "/api/v1/auth/login"
ORIGIN = "http://127.0.0.1:8000"
BODY = {"email": " CUSTOMER@EXAMPLE.COM ", "password": "correct-password-123"}


@pytest.fixture(autouse=True)
def _configure_keys(configured_jwt_keys):
    pass


class FakeLoginService:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    async def login(self, email, password):
        self.calls.append((email, password))
        if self.error is not None:
            raise self.error
        return LoginResult(
            access_token="test-access-token",
            refresh_token="test-refresh-token",
            session_expires_at=datetime.now(timezone.utc) + timedelta(days=14),
        )


def test_login_contract_and_secure_cookie_by_default(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_COOKIE_SECURE", True)
    service = FakeLoginService()
    app.dependency_overrides[get_login_service] = lambda: service
    try:
        with TestClient(app) as client:
            response = client.post(PATH, json=BODY, headers={"Origin": ORIGIN})
        assert response.status_code == 200
        assert response.json() == {
            "access_token": "test-access-token",
            "token_type": "Bearer",
            "expires_in": 900,
        }
        cookie = response.headers["set-cookie"]
        assert "refresh_token=test-refresh-token" in cookie
        assert "HttpOnly" in cookie
        assert "Secure" in cookie
        assert "SameSite=strict" in cookie
        assert "Path=/api/v1/auth" in cookie
        assert "Domain=" not in cookie
        assert 0 < int(cookie.split("Max-Age=")[1].split(";")[0]) <= 14 * 86400
        assert response.headers["cache-control"] == "no-store"
        assert service.calls == [("customer@example.com", BODY["password"])]
    finally:
        app.dependency_overrides.clear()


def test_local_http_cookie_can_disable_secure(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_COOKIE_SECURE", False)
    app.dependency_overrides[get_login_service] = lambda: FakeLoginService()
    try:
        with TestClient(app) as client:
            response = client.post(PATH, json=BODY, headers={"Origin": ORIGIN})
        assert response.status_code == 200
        assert "Secure" not in response.headers["set-cookie"]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "origin", [None, "null", "http://attacker.invalid", ORIGIN + ".evil"]
)
def test_origin_rejected_before_service(origin):
    service = FakeLoginService()
    app.dependency_overrides[get_login_service] = lambda: service
    try:
        with TestClient(app) as client:
            headers = {"Origin": origin} if origin is not None else {}
            response = client.post(PATH, json=BODY, headers=headers)
        assert response.status_code == 403
        assert response.headers["cache-control"] == "no-store"
        assert "set-cookie" not in response.headers
        assert service.calls == []
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "content_type", [None, "text/plain", "application/xml"]
)
def test_content_type_rejected_before_service(content_type):
    service = FakeLoginService()
    app.dependency_overrides[get_login_service] = lambda: service
    try:
        with TestClient(app) as client:
            headers = {"Origin": ORIGIN}
            if content_type is not None:
                headers["Content-Type"] = content_type
            response = client.post(PATH, content=b"not json", headers=headers)
        assert response.status_code == 415
        assert service.calls == []
    finally:
        app.dependency_overrides.clear()


def test_origin_rejection_precedes_json_parsing():
    service = FakeLoginService()
    app.dependency_overrides[get_login_service] = lambda: service
    try:
        with TestClient(app) as client:
            response = client.post(
                PATH,
                content=b"not-json",
                headers={"Content-Type": "application/json"},
            )
        assert response.status_code == 403
        assert service.calls == []
    finally:
        app.dependency_overrides.clear()


def test_json_with_charset_is_accepted():
    app.dependency_overrides[get_login_service] = lambda: FakeLoginService()
    try:
        with TestClient(app) as client:
            response = client.post(
                PATH,
                content=b'{"email":"customer@example.com","password":"correct-password-123"}',
                headers={
                    "Origin": ORIGIN,
                    "Content-Type": "application/json; charset=utf-8",
                },
            )
        assert response.status_code == 200
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "body",
    [
        {"email": "bad-email", "password": "secret-password-123"},
        {"email": "customer@example.com", "password": "too-short"},
        {
            "email": "customer@example.com",
            "password": "secret-password-123",
            "role": "admin",
        },
    ],
)
def test_invalid_body_is_safe_422_without_service_call(body):
    service = FakeLoginService()
    app.dependency_overrides[get_login_service] = lambda: service
    try:
        with TestClient(app) as client:
            response = client.post(PATH, json=body, headers={"Origin": ORIGIN})
        assert response.status_code == 422
        assert body["password"] not in response.text
        assert service.calls == []
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "error,expected",
    [
        (InvalidCredentialsError("Invalid credentials"), 401),
        (AuthTechnicalError("internal"), 500),
    ],
)
def test_failures_have_no_cookie(error, expected):
    app.dependency_overrides[get_login_service] = lambda: FakeLoginService(
        error
    )
    try:
        with TestClient(app) as client:
            response = client.post(PATH, json=BODY, headers={"Origin": ORIGIN})
        assert response.status_code == expected
        assert "set-cookie" not in response.headers
        assert response.headers["cache-control"] == "no-store"
        if expected == 401:
            assert response.json() == {"detail": "Invalid credentials"}
        else:
            assert response.json() == {"detail": "Internal server error"}
            assert "test-access-token" not in response.text
    finally:
        app.dependency_overrides.clear()


def test_ip_limit_precedes_email_limit(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_LOGIN_IP_RATE_LIMIT", 1)
    monkeypatch.setattr(settings, "AUTH_LOGIN_EMAIL_RATE_LIMIT", 5)
    app.dependency_overrides[get_login_service] = lambda: FakeLoginService()
    try:
        with TestClient(app) as client:
            first = client.post(PATH, json=BODY, headers={"Origin": ORIGIN})
            second = client.post(
                PATH,
                json={**BODY, "email": "other@example.com"},
                headers={"Origin": ORIGIN},
            )
            assert first.status_code == 200
            assert second.status_code == 429
            assert int(second.headers["Retry-After"]) > 0
            assert len(client.app.state.rate_limiter._buckets) == 2
    finally:
        app.dependency_overrides.clear()


def test_email_limit_uses_normalized_email_across_requests(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_LOGIN_IP_RATE_LIMIT", 10)
    monkeypatch.setattr(settings, "AUTH_LOGIN_EMAIL_RATE_LIMIT", 1)
    app.dependency_overrides[get_login_service] = lambda: FakeLoginService()
    try:
        with TestClient(app) as client:
            first = client.post(PATH, json=BODY, headers={"Origin": ORIGIN})
            second = client.post(
                PATH,
                json={**BODY, "email": "customer@example.com"},
                headers={"Origin": ORIGIN},
            )
            assert first.status_code == 200
            assert second.status_code == 429
            buckets = client.app.state.rate_limiter._buckets
            assert len(buckets) == 2
            assert all("customer@example.com" not in key[1] for key in buckets)
    finally:
        app.dependency_overrides.clear()


def test_failed_attempt_counts_toward_email_limit(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_LOGIN_EMAIL_RATE_LIMIT", 1)
    service = FakeLoginService(InvalidCredentialsError("Invalid credentials"))
    app.dependency_overrides[get_login_service] = lambda: service
    try:
        with TestClient(app) as client:
            first = client.post(PATH, json=BODY, headers={"Origin": ORIGIN})
            second = client.post(PATH, json=BODY, headers={"Origin": ORIGIN})
        assert first.status_code == 401
        assert second.status_code == 429
        assert len(service.calls) == 1
    finally:
        app.dependency_overrides.clear()


def test_invalid_json_counts_only_against_ip_limit(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_LOGIN_IP_RATE_LIMIT", 1)
    service = FakeLoginService()
    app.dependency_overrides[get_login_service] = lambda: service
    try:
        with TestClient(app) as client:
            first = client.post(
                PATH,
                content=b"invalid-json",
                headers={"Origin": ORIGIN, "Content-Type": "application/json"},
            )
            buckets = client.app.state.rate_limiter._buckets
            assert first.status_code == 422
            assert len(buckets) == 1
            assert {key[0] for key in buckets} == {"auth-login-ip"}
            second = client.post(PATH, json=BODY, headers={"Origin": ORIGIN})
            assert second.status_code == 429
            assert int(second.headers["Retry-After"]) > 0
            assert len(buckets) == 1
            assert service.calls == []
    finally:
        app.dependency_overrides.clear()


def test_invalid_body_counts_only_against_ip_limit(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_LOGIN_IP_RATE_LIMIT", 1)
    service = FakeLoginService()
    app.dependency_overrides[get_login_service] = lambda: service
    try:
        with TestClient(app) as client:
            first = client.post(
                PATH,
                json={"email": "bad-email", "password": BODY["password"]},
                headers={"Origin": ORIGIN},
            )
            second = client.post(PATH, json=BODY, headers={"Origin": ORIGIN})
            assert first.status_code == 422
            assert second.status_code == 429
            assert {
                key[0] for key in client.app.state.rate_limiter._buckets
            } == {"auth-login-ip"}
            assert service.calls == []
    finally:
        app.dependency_overrides.clear()


def test_ip_limit_precedes_body_parsing_and_origin_content_type_keep_priority(
    monkeypatch,
):
    monkeypatch.setattr(settings, "AUTH_LOGIN_IP_RATE_LIMIT", 1)
    parsed = []
    original_json = Request.json

    async def tracked_json(self):
        parsed.append(True)
        return await original_json(self)

    monkeypatch.setattr(Request, "json", tracked_json)
    service = FakeLoginService()
    app.dependency_overrides[get_login_service] = lambda: service
    try:
        with TestClient(app) as client:
            first = client.post(PATH, json=BODY, headers={"Origin": ORIGIN})
            blocked = client.post(PATH, json=BODY, headers={"Origin": ORIGIN})
            bad_origin = client.post(
                PATH, json=BODY, headers={"Origin": "null"}
            )
            bad_type = client.post(
                PATH,
                content=b"bad",
                headers={"Origin": ORIGIN, "Content-Type": "text/plain"},
            )
            assert [
                r.status_code for r in (first, blocked, bad_origin, bad_type)
            ] == [200, 429, 403, 415]
            assert len(parsed) == 1
            assert {
                key[0] for key in client.app.state.rate_limiter._buckets
            } == {"auth-login-ip", "auth-login-email"}
            assert service.calls == [
                ("customer@example.com", BODY["password"])
            ]
    finally:
        app.dependency_overrides.clear()
