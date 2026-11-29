import asyncio
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.modules.auth import sessions as session_module
from app.modules.auth.errors import (
    AuthTechnicalError,
    InvalidRefreshTokenError,
    TokenIssuanceError,
)
from app.modules.auth.repositories.refresh_token import RefreshTokenIdentity
from app.modules.auth.services.sessions import SessionService
from app.modules.users.models.user import UserRole

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]
RAW = "A" * 43
NOW = datetime.now(timezone.utc)


class FakeJwt:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def create_access_token(self, user_id, session_id, role):
        self.calls.append((user_id, session_id, role))
        if self.error:
            raise self.error
        return f"access-{len(self.calls)}"


class FakeRefreshRepository:
    def __init__(self, uow):
        self.uow = uow

    async def get_identity_by_hash(self, token_hash):
        self.uow.events.append("lookup")
        if self.uow.missing or token_hash != self.uow.token.token_hash:
            return None
        return RefreshTokenIdentity(
            self.uow.token.id, self.uow.session.id, self.uow.user.id
        )

    async def get_by_id_for_update(self, token_id):
        self.uow.events.append("lock_token")
        if self.uow.change_token:
            self.uow.token.session_id = uuid4()
        return self.uow.token

    async def get_by_id(self, token_id):
        self.uow.events.append("read_token")
        return self.uow.token

    def add(self, token):
        self.uow.events.append("add_token")
        self.uow.new_tokens.append(token)


class FakeSessionRepository:
    def __init__(self, uow):
        self.uow = uow

    async def get_by_id_for_update(self, session_id):
        self.uow.events.append("lock_session")
        if self.uow.change_session:
            self.uow.session.revoked_at = NOW
        return self.uow.session

    async def revoke_active_for_user(self, user_id, now):
        self.uow.events.append("bulk_revoke")
        for session in self.uow.sessions:
            if (
                session.user_id == user_id
                and session.revoked_at is None
                and session.expires_at > now
            ):
                session.revoked_at = now


class FakeUserRepository:
    def __init__(self, uow):
        self.uow = uow

    async def get_by_id_for_update(self, user_id):
        self.uow.events.append("lock_user")
        return self.uow.user


class FakeUow:
    def __init__(self, *, used=False, expired=False, revoked=False):
        self.user = SimpleNamespace(
            id=uuid4(), is_active=True, email_verified_at=NOW, role="customer"
        )
        self.session = SimpleNamespace(
            id=uuid4(),
            user_id=self.user.id,
            expires_at=NOW + timedelta(days=7),
            revoked_at=NOW if revoked else None,
        )
        if expired:
            self.session.expires_at = NOW - timedelta(seconds=1)
        self.token = SimpleNamespace(
            id=uuid4(),
            session_id=self.session.id,
            token_hash=session_module.hash_refresh_token(RAW),
            used_at=NOW if used else None,
        )
        self.sessions = [self.session]
        self.users = SimpleNamespace(users=FakeUserRepository(self))
        self.auth = SimpleNamespace(
            user_sessions=FakeSessionRepository(self),
            refresh_tokens=FakeRefreshRepository(self),
        )
        self.events = []
        self.new_tokens = []
        self.missing = False
        self.change_token = False
        self.change_session = False
        self.fail_flush = None
        self.fail_commit = None
        self.committed = False

    async def __aenter__(self):
        self.old_used_at = self.token.used_at
        self.old_revoked_at = self.session.revoked_at
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if exc_type is None and self.fail_commit is None:
            self.events.append("commit")
            self.committed = True
        else:
            self.events.append("rollback")
            self.token.used_at = self.old_used_at
            self.session.revoked_at = self.old_revoked_at
            self.new_tokens.clear()
            if exc_type is None:
                raise self.fail_commit

    async def flush(self):
        self.events.append("flush")
        if self.fail_flush:
            raise self.fail_flush


def make_service(uow=None, jwt=None):
    uow = uow or FakeUow()
    jwt = jwt or FakeJwt()
    return SessionService(lambda: uow, jwt), uow, jwt


async def test_rotation_preserves_session_and_flushes_before_insert(
    monkeypatch,
):
    service, uow, jwt = make_service()
    monkeypatch.setattr(
        session_module, "generate_refresh_token", lambda: "B" * 43
    )
    result = await service.refresh(RAW)
    assert result.access_token == "access-1"
    assert result.refresh_token == "B" * 43
    assert result.session_expires_at == uow.session.expires_at
    assert "B" * 43 not in repr(result)
    assert uow.token.used_at is not None
    assert len(uow.new_tokens) == 1
    assert uow.new_tokens[0].session_id == uow.session.id
    assert uow.new_tokens[0].token_hash == session_module.hash_refresh_token(
        "B" * 43
    )
    assert jwt.calls[0] == (uow.user.id, uow.session.id, "customer")
    assert uow.events == [
        "lookup",
        "lock_user",
        "lock_session",
        "lock_token",
        "flush",
        "add_token",
        "commit",
    ]


async def test_refresh_uses_current_locked_role():
    service, uow, jwt = make_service()
    uow.user.role = "admin"
    await service.refresh(RAW)
    assert jwt.calls[0][2] is UserRole.ADMIN


@pytest.mark.parametrize(
    "raw", [None, "", "x", "A" * 44, "A" * 42 + "!", "é" * 43, "a" * 64]
)
async def test_invalid_format_never_opens_uow(raw):
    def forbidden_uow():
        raise AssertionError("database must not be accessed")

    service = SessionService(forbidden_uow, FakeJwt())
    with pytest.raises(InvalidRefreshTokenError):
        await service.refresh(raw)
    with pytest.raises(InvalidRefreshTokenError):
        await service.logout_all(raw)
    await service.logout(raw)


async def test_unknown_token_is_invalid_but_logout_is_idempotent():
    service, uow, jwt = make_service()
    uow.missing = True
    with pytest.raises(InvalidRefreshTokenError):
        await service.refresh(RAW)
    with pytest.raises(InvalidRefreshTokenError):
        await service.logout_all(RAW)
    await service.logout(RAW)
    assert jwt.calls == []
    assert uow.session.revoked_at is None


@pytest.mark.parametrize("expired,revoked", [(True, False), (False, True)])
async def test_inactive_session_does_not_rotate(expired, revoked):
    service, uow, jwt = make_service(FakeUow(expired=expired, revoked=revoked))
    with pytest.raises(InvalidRefreshTokenError):
        await service.refresh(RAW)
    assert jwt.calls == []
    assert uow.token.used_at is None


@pytest.mark.parametrize("change", ["inactive", "unverified", "role"])
async def test_ineligible_user_does_not_rotate(change):
    service, uow, jwt = make_service()
    if change == "inactive":
        uow.user.is_active = False
    elif change == "unverified":
        uow.user.email_verified_at = None
    else:
        uow.user.role = "invalid"
    with pytest.raises(InvalidRefreshTokenError):
        await service.refresh(RAW)
    assert jwt.calls == []


@pytest.mark.parametrize("change", ["session", "token"])
async def test_rechecks_records_after_locks(change):
    service, uow, jwt = make_service()
    setattr(uow, f"change_{change}", True)
    with pytest.raises(InvalidRefreshTokenError):
        await service.refresh(RAW)
    assert jwt.calls == []
    assert not uow.committed


async def test_replay_commits_revoke_before_error_and_logs_only_ids(caplog):
    service, uow, jwt = make_service(FakeUow(used=True))
    with caplog.at_level(logging.WARNING, logger=session_module.__name__):
        with pytest.raises(InvalidRefreshTokenError):
            await service.refresh(RAW)
    assert uow.committed and uow.session.revoked_at is not None
    assert uow.events[-1] == "commit"
    assert jwt.calls == [] and uow.new_tokens == []
    assert str(uow.user.id) in caplog.text
    assert RAW not in caplog.text and uow.token.token_hash not in caplog.text
    with pytest.raises(InvalidRefreshTokenError):
        await service.refresh(RAW)


@pytest.mark.parametrize("operation", ["refresh", "logout_all"])
async def test_replay_commit_failure_is_technical(operation):
    service, uow, _ = make_service(FakeUow(used=True))
    uow.fail_commit = ConnectionResetError("secret")
    with pytest.raises(AuthTechnicalError):
        await getattr(service, operation)(RAW)
    assert uow.session.revoked_at is None
    assert not uow.committed


@pytest.mark.parametrize("failure", ["jwt", "flush", "commit"])
async def test_rotation_failure_rolls_back(failure):
    jwt = FakeJwt(TokenIssuanceError("secret") if failure == "jwt" else None)
    service, uow, _ = make_service(jwt=jwt)
    if failure == "flush":
        uow.fail_flush = SQLAlchemyError("secret")
    if failure == "commit":
        uow.fail_commit = TimeoutError("secret")
    with pytest.raises(AuthTechnicalError):
        await service.refresh(RAW)
    assert uow.token.used_at is None
    assert not uow.new_tokens and not uow.committed


async def test_logout_revokes_own_session_with_used_token_and_is_idempotent():
    service, uow, _ = make_service(FakeUow(used=True))
    uow.user.is_active = False
    await service.logout(RAW)
    revoked_at = uow.session.revoked_at
    assert revoked_at is not None
    await service.logout(RAW)
    assert uow.session.revoked_at == revoked_at
    assert "lock_token" not in uow.events


async def test_logout_all_bulk_revokes_only_active_own_sessions():
    service, uow, _ = make_service()
    other = SimpleNamespace(
        user_id=uuid4(), revoked_at=None, expires_at=NOW + timedelta(days=1)
    )
    second = SimpleNamespace(
        user_id=uow.user.id,
        revoked_at=None,
        expires_at=NOW + timedelta(days=1),
    )
    expired = SimpleNamespace(
        user_id=uow.user.id,
        revoked_at=None,
        expires_at=NOW - timedelta(days=1),
    )
    uow.sessions.extend([other, second, expired])
    await service.logout_all(RAW)
    assert uow.committed
    assert uow.session.revoked_at is not None and second.revoked_at is not None
    assert other.revoked_at is None and expired.revoked_at is None
    assert "bulk_revoke" in uow.events and "lock_token" not in uow.events


async def test_logout_all_used_token_revokes_only_its_session():
    service, uow, _ = make_service(FakeUow(used=True))
    second = SimpleNamespace(
        user_id=uow.user.id,
        revoked_at=None,
        expires_at=NOW + timedelta(days=1),
    )
    uow.sessions.append(second)
    with pytest.raises(InvalidRefreshTokenError):
        await service.logout_all(RAW)
    assert uow.committed and uow.session.revoked_at is not None
    assert second.revoked_at is None and "bulk_revoke" not in uow.events


@pytest.mark.parametrize("operation", ["logout", "logout_all"])
async def test_revoke_commit_failure_is_technical(operation):
    service, uow, _ = make_service()
    uow.fail_commit = TimeoutError("secret")
    with pytest.raises(AuthTechnicalError):
        await getattr(service, operation)(RAW)
    assert uow.session.revoked_at is None
    assert not uow.committed


@pytest.mark.parametrize("change", ["inactive", "unverified"])
async def test_logout_all_requires_active_verified_user(change):
    service, uow, _ = make_service()
    if change == "inactive":
        uow.user.is_active = False
    else:
        uow.user.email_verified_at = None
    with pytest.raises(InvalidRefreshTokenError):
        await service.logout_all(RAW)
    assert "bulk_revoke" not in uow.events


async def test_database_error_log_is_safe(monkeypatch, caplog):
    service, uow, _ = make_service()

    async def fail_lookup(token_hash):
        raise ConnectionRefusedError("secret token credentials")

    monkeypatch.setattr(
        uow.auth.refresh_tokens, "get_identity_by_hash", fail_lookup
    )
    with caplog.at_level(logging.ERROR, logger=session_module.__name__):
        with pytest.raises(AuthTechnicalError):
            await service.refresh(RAW)
    assert "secret" not in caplog.text and RAW not in caplog.text


async def test_cancellation_propagates(monkeypatch):
    service, uow, _ = make_service()

    async def cancelled(token_hash):
        raise asyncio.CancelledError()

    monkeypatch.setattr(
        uow.auth.refresh_tokens, "get_identity_by_hash", cancelled
    )
    with pytest.raises(asyncio.CancelledError):
        await service.refresh(RAW)
