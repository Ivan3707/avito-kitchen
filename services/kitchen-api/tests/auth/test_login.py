import asyncio
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from argon2.exceptions import VerificationError
from asyncpg.exceptions import InterfaceError, PostgresError
from sqlalchemy.exc import SQLAlchemyError

from app.modules.auth import login as login_module
from app.modules.auth.errors import (
    AuthTechnicalError,
    InvalidCredentialsError,
    TokenIssuanceError,
)
from app.modules.auth.services.login import LoginService
from app.modules.auth.tokens.refresh_tokens import (
    generate_refresh_token,
    hash_refresh_token,
)
from app.modules.users.models.user import UserRole

pytestmark = pytest.mark.unit


class FakeUow:
    def __init__(
        self,
        user=None,
        *,
        write=False,
        fail_commit=False,
        fail_commit_error=None,
        fail_token=False,
    ):
        self.user = user
        self.write = write
        self.fail_commit = fail_commit
        self.fail_commit_error = fail_commit_error
        self.fail_token = fail_token
        self.active = False
        self.committed = False
        self.sessions = []
        self.tokens = []
        self.users = SimpleNamespace(users=self)
        self.auth = SimpleNamespace(
            user_sessions=SimpleNamespace(add=self.add_session),
            refresh_tokens=SimpleNamespace(add=self.add_token),
        )

    async def __aenter__(self):
        self.active = True
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.active = False
        if exc_type is None and not self.fail_commit:
            self.committed = True
        if exc_type is None and self.fail_commit:
            raise self.fail_commit_error or SQLAlchemyError("commit failed")

    async def get_by_email(self, email):
        assert not self.write
        assert email == "customer@example.com"
        return self.user

    async def get_by_id_for_update(self, user_id):
        assert self.write
        return self.user

    def add_session(self, session):
        self.sessions.append(session)

    def add_token(self, token):
        if self.fail_token:
            from sqlalchemy.exc import SQLAlchemyError

            raise SQLAlchemyError("insert failed")
        self.tokens.append(token)


class FakeJwt:
    def __init__(self, *, fail=False):
        self.fail = fail
        self.calls = []

    def create_access_token(self, user_id, session_id, role):
        if self.fail:
            raise TokenIssuanceError("signing failed")
        self.calls.append((user_id, session_id, role))
        return "access-token"


def make_user(**changes):
    values = dict(
        id=uuid4(),
        password_hash="stored-hash",
        is_active=True,
        email_verified_at=datetime.now(timezone.utc),
        role=UserRole.CUSTOMER.value,
    )
    values.update(changes)
    return SimpleNamespace(**values)


def make_service(
    first_user,
    second_user=None,
    *,
    fail_commit=False,
    fail_commit_error=None,
    fail_token=False,
    jwt_fail=False,
):
    read = FakeUow(first_user)
    write = FakeUow(
        second_user if second_user is not None else first_user,
        write=True,
        fail_commit=fail_commit,
        fail_commit_error=fail_commit_error,
        fail_token=fail_token,
    )
    units = [read, write]
    jwt = FakeJwt(fail=jwt_fail)
    service = LoginService(lambda: units.pop(0), jwt, "dummy-hash")
    return service, read, write, jwt


@pytest.mark.asyncio
async def test_success_creates_session_token_and_uses_current_role(
    monkeypatch,
):
    user = make_user()
    changed = make_user(
        id=user.id, password_hash=user.password_hash, role=UserRole.ADMIN.value
    )
    service, read, write, jwt = make_service(user, changed)

    async def verify(password, hashed):
        assert password == "correct-password"
        assert hashed == "stored-hash"
        assert not read.active and not write.active
        return True

    monkeypatch.setattr(login_module, "verify_password", verify)
    monkeypatch.setattr(
        login_module, "generate_refresh_token", lambda: "opaque-secret"
    )
    result = await service.login(" CUSTOMER@EXAMPLE.COM ", "correct-password")
    assert read.committed and write.committed
    assert result.access_token == "access-token"
    assert result.refresh_token == "opaque-secret"
    assert "opaque-secret" not in repr(result)
    session = write.sessions[0]
    token = write.tokens[0]
    assert session.id == token.session_id == jwt.calls[0][1]
    assert session.user_id == user.id == jwt.calls[0][0]
    assert jwt.calls[0][2] is UserRole.ADMIN
    assert session.expires_at - session.created_at == timedelta(days=14)
    assert session.created_at.tzinfo is not None
    assert token.token_hash == hash_refresh_token("opaque-secret")
    assert token.token_hash != "opaque-secret"
    assert token.used_at is None


@pytest.mark.asyncio
async def test_missing_user_uses_dummy_hash_and_rejects_even_if_it_matches(
    monkeypatch,
):
    service, read, _, _ = make_service(None)

    async def verify(password, hashed):
        assert hashed == "dummy-hash"
        assert not read.active
        return True

    monkeypatch.setattr(login_module, "verify_password", verify)
    with pytest.raises(InvalidCredentialsError):
        await service.login("customer@example.com", "correct-password")


@pytest.mark.asyncio
async def test_wrong_password_rejects_without_second_transaction(monkeypatch):
    service, _, _, _ = make_service(make_user())

    async def verify(password, hashed):
        return False

    monkeypatch.setattr(login_module, "verify_password", verify)
    with pytest.raises(InvalidCredentialsError):
        await service.login("customer@example.com", "wrong-password")


@pytest.mark.parametrize(
    "change", [{"is_active": False}, {"email_verified_at": None}]
)
@pytest.mark.asyncio
async def test_initially_ineligible_user_still_gets_password_check(
    monkeypatch, change
):
    service, read, write, _ = make_service(make_user(**change))
    checked = []

    async def verify(password, hashed):
        checked.append(hashed)
        assert not read.active and not write.active
        return True

    monkeypatch.setattr(login_module, "verify_password", verify)
    with pytest.raises(InvalidCredentialsError):
        await service.login("customer@example.com", "correct-password")
    assert checked == ["stored-hash"]


@pytest.mark.parametrize(
    "changed",
    [
        {"is_active": False},
        {"email_verified_at": None},
        {"password_hash": "new-hash"},
        {"role": "unsupported"},
    ],
)
@pytest.mark.asyncio
async def test_recheck_rejects_changed_user(monkeypatch, changed):
    user = make_user()
    current = make_user(id=user.id, **changed)
    service, _, write, _ = make_service(user, current)

    async def verify(password, hashed):
        return True

    monkeypatch.setattr(login_module, "verify_password", verify)
    with pytest.raises(InvalidCredentialsError):
        await service.login("customer@example.com", "correct-password")
    assert not write.sessions and not write.tokens and not write.committed


@pytest.mark.asyncio
async def test_deleted_user_rejected_after_password_check(monkeypatch):
    user = make_user()
    service, _, write, _ = make_service(user)
    write.user = None

    async def verify(password, hashed):
        return True

    monkeypatch.setattr(login_module, "verify_password", verify)
    with pytest.raises(InvalidCredentialsError):
        await service.login("customer@example.com", "correct-password")


@pytest.mark.asyncio
async def test_argon_failure_is_technical(monkeypatch):
    service, _, _, _ = make_service(make_user())

    async def verify(password, hashed):
        raise VerificationError("internal")

    monkeypatch.setattr(login_module, "verify_password", verify)
    with pytest.raises(AuthTechnicalError):
        await service.login("customer@example.com", "correct-password")


@pytest.mark.parametrize("failure", ["jwt", "token", "commit"])
@pytest.mark.asyncio
async def test_transaction_failures_do_not_return_tokens(monkeypatch, failure):
    service, _, write, _ = make_service(
        make_user(),
        fail_commit=failure == "commit",
        fail_token=failure == "token",
        jwt_fail=failure == "jwt",
    )

    async def verify(password, hashed):
        return True

    monkeypatch.setattr(login_module, "verify_password", verify)
    with pytest.raises(AuthTechnicalError):
        await service.login("customer@example.com", "correct-password")
    assert not write.committed


def test_refresh_token_generation_and_hashing():
    first = generate_refresh_token()
    second = generate_refresh_token()
    assert first != second
    assert len(first) >= 32
    assert hash_refresh_token(first) != first
    assert hash_refresh_token(first) == hash_refresh_token(first)


@pytest.mark.parametrize(
    "error",
    [
        SQLAlchemyError("secret"),
        ConnectionRefusedError("secret"),
        OSError("secret"),
        TimeoutError("secret"),
        InterfaceError("secret"),
        PostgresError("secret"),
    ],
)
@pytest.mark.parametrize("phase", ["lookup", "create_session"])
@pytest.mark.asyncio
async def test_database_failures_are_safe_and_logged(
    monkeypatch, caplog, error, phase
):
    user = make_user()
    service, read, write, jwt = make_service(user)

    async def verify(password, hashed):
        return True

    async def fail_lookup(email):
        raise error

    async def fail_lock(user_id):
        raise error

    monkeypatch.setattr(login_module, "verify_password", verify)
    if phase == "lookup":
        monkeypatch.setattr(read, "get_by_email", fail_lookup)
    else:
        monkeypatch.setattr(write, "get_by_id_for_update", fail_lock)
    with caplog.at_level(logging.ERROR, logger=login_module.__name__):
        with pytest.raises(
            AuthTechnicalError, match="Authentication operation failed"
        ):
            await service.login("customer@example.com", "correct-password")
    assert not write.committed and not write.sessions and not write.tokens
    assert not jwt.calls
    assert "secret" not in caplog.text
    assert f"operation={phase}" in caplog.text
    assert f"error_type={type(error).__name__}" in caplog.text


@pytest.mark.asyncio
async def test_connection_failure_during_commit_is_technical(monkeypatch):
    service, _, write, _ = make_service(
        make_user(),
        fail_commit=True,
        fail_commit_error=ConnectionResetError("secret"),
    )

    async def verify(password, hashed):
        return True

    monkeypatch.setattr(login_module, "verify_password", verify)
    with pytest.raises(AuthTechnicalError):
        await service.login("customer@example.com", "correct-password")
    assert not write.committed


@pytest.mark.parametrize("phase", ["argon2", "jwt"])
@pytest.mark.asyncio
async def test_technical_error_log_omits_secret(monkeypatch, caplog, phase):
    service, _, write, _ = make_service(make_user(), jwt_fail=phase == "jwt")

    async def verify(password, hashed):
        if phase == "argon2":
            raise VerificationError("secret")
        return True

    monkeypatch.setattr(login_module, "verify_password", verify)
    with caplog.at_level(logging.ERROR, logger=login_module.__name__):
        with pytest.raises(AuthTechnicalError):
            await service.login("customer@example.com", "correct-password")
    assert (
        f"component={'argon2' if phase == 'argon2' else 'jwt'}" in caplog.text
    )
    assert "secret" not in caplog.text
    assert not write.committed


@pytest.mark.parametrize(
    "error", [ValueError("bug"), asyncio.CancelledError()]
)
@pytest.mark.asyncio
async def test_programming_errors_and_cancellation_propagate(
    monkeypatch, error
):
    service, read, _, _ = make_service(make_user())

    async def fail_lookup(email):
        raise error

    monkeypatch.setattr(read, "get_by_email", fail_lookup)
    with pytest.raises(type(error)):
        await service.login("customer@example.com", "correct-password")


@pytest.mark.asyncio
async def test_repeated_login_creates_independent_sessions(monkeypatch):
    user = make_user()
    writes = [FakeUow(user, write=True), FakeUow(user, write=True)]
    units = [FakeUow(user), writes[0], FakeUow(user), writes[1]]
    jwt = FakeJwt()
    service = LoginService(lambda: units.pop(0), jwt, "dummy-hash")

    async def verify(password, hashed):
        return True

    monkeypatch.setattr(login_module, "verify_password", verify)
    first = await service.login("customer@example.com", "correct-password")
    second = await service.login("customer@example.com", "correct-password")
    assert first.refresh_token != second.refresh_token
    assert writes[0].sessions[0].id != writes[1].sessions[0].id
    assert all(write.committed for write in writes)
