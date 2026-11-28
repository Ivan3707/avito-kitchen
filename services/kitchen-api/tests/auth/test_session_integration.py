import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError

from app.infrastructure.unit_of_work import UnitOfWork
from app.modules.auth import login as login_module
from app.modules.auth.errors import (
    AuthTechnicalError,
    InvalidCredentialsError,
    TokenIssuanceError,
)
from app.modules.auth.jwt import JwtTokenService
from app.modules.auth.login import LoginService
from app.modules.auth.models.refresh_token import RefreshToken
from app.modules.auth.models.user_session import UserSession
from app.modules.auth.refresh_tokens import hash_refresh_token
from app.modules.users.models.user import User

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def create_user(factory):
    user_id = uuid4()
    email = f"login-{user_id}@example.com"
    async with UnitOfWork(factory) as uow:
        uow.users.users.add(
            User(
                id=user_id,
                email=email,
                password_hash="stored-hash",
                role="customer",
                email_verified_at=datetime.now(timezone.utc),
                is_active=True,
            )
        )
    return user_id, email


def new_session(user_id, now=None):
    now = now or datetime.now(timezone.utc)
    return UserSession(
        id=uuid4(),
        user_id=user_id,
        created_at=now,
        expires_at=now + timedelta(days=14),
    )


def new_token(session_id, token_hash=None, used_at=None):
    return RefreshToken(
        id=uuid4(),
        session_id=session_id,
        token_hash=token_hash or hash_refresh_token(str(uuid4())),
        created_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        used_at=used_at,
    )


async def test_session_and_token_persist_together_without_raw_value(
    test_session_factory,
):
    user_id, _ = await create_user(test_session_factory)
    session = new_session(user_id)
    raw = "opaque-client-secret"
    async with UnitOfWork(test_session_factory) as uow:
        uow.auth.user_sessions.add(session)
        uow.auth.refresh_tokens.add(
            new_token(session.id, hash_refresh_token(raw))
        )
    async with UnitOfWork(test_session_factory) as uow:
        stored_session = await uow.auth.user_sessions.get_by_id(session.id)
        stored_token = await uow.session.scalar(
            select(RefreshToken).where(RefreshToken.session_id == session.id)
        )
        assert (
            stored_session.expires_at - stored_session.created_at
            == timedelta(days=14)
        )
        assert stored_token.token_hash == hash_refresh_token(raw)
        assert raw not in stored_token.token_hash


async def test_unique_current_token_and_used_history(test_session_factory):
    user_id, _ = await create_user(test_session_factory)
    session = new_session(user_id)
    async with UnitOfWork(test_session_factory) as uow:
        uow.auth.user_sessions.add(session)
        uow.auth.refresh_tokens.add(
            new_token(session.id, used_at=datetime.now(timezone.utc))
        )
        uow.auth.refresh_tokens.add(
            new_token(session.id, used_at=datetime.now(timezone.utc))
        )
    async with UnitOfWork(test_session_factory) as uow:
        uow.auth.refresh_tokens.add(new_token(session.id))
    with pytest.raises(IntegrityError):
        async with UnitOfWork(test_session_factory) as uow:
            uow.auth.refresh_tokens.add(new_token(session.id))


async def test_unique_hash_and_foreign_keys(test_session_factory):
    user_id, _ = await create_user(test_session_factory)
    session = new_session(user_id)
    token_hash = hash_refresh_token("same-raw-token")
    async with UnitOfWork(test_session_factory) as uow:
        uow.auth.user_sessions.add(session)
        uow.auth.refresh_tokens.add(new_token(session.id, token_hash))
    with pytest.raises(IntegrityError):
        async with UnitOfWork(test_session_factory) as uow:
            other = new_session(user_id)
            uow.auth.user_sessions.add(other)
            uow.auth.refresh_tokens.add(new_token(other.id, token_hash))
    with pytest.raises(IntegrityError):
        async with UnitOfWork(test_session_factory) as uow:
            uow.auth.refresh_tokens.add(new_token(uuid4()))
    with pytest.raises(IntegrityError):
        async with UnitOfWork(test_session_factory) as uow:
            uow.auth.user_sessions.add(new_session(uuid4()))


async def test_checks_and_cascade(test_session_factory):
    user_id, _ = await create_user(test_session_factory)
    now = datetime.now(timezone.utc)
    for bad_session in [
        UserSession(
            id=uuid4(), user_id=user_id, created_at=now, expires_at=now
        ),
        UserSession(
            id=uuid4(),
            user_id=user_id,
            created_at=now,
            expires_at=now + timedelta(days=1),
            revoked_at=now - timedelta(seconds=1),
        ),
    ]:
        with pytest.raises(IntegrityError):
            async with UnitOfWork(test_session_factory) as uow:
                uow.auth.user_sessions.add(bad_session)
    session = new_session(user_id)
    async with UnitOfWork(test_session_factory) as uow:
        uow.auth.user_sessions.add(session)
        uow.auth.refresh_tokens.add(new_token(session.id))
    with pytest.raises(IntegrityError):
        async with UnitOfWork(test_session_factory) as uow:
            uow.auth.refresh_tokens.add(
                RefreshToken(
                    id=uuid4(),
                    session_id=session.id,
                    token_hash=hash_refresh_token(str(uuid4())),
                    created_at=now,
                    used_at=now - timedelta(seconds=1),
                )
            )
    async with UnitOfWork(test_session_factory) as uow:
        await uow.session.execute(delete(User).where(User.id == user_id))
    async with UnitOfWork(test_session_factory) as uow:
        assert await uow.auth.user_sessions.get_by_id(session.id) is None
        assert (
            await uow.session.scalar(
                select(func.count())
                .select_from(RefreshToken)
                .where(RefreshToken.session_id == session.id)
            )
            == 0
        )


async def test_login_rollback_on_jwt_or_refresh_failure(
    test_session_factory, monkeypatch
):
    user_id, email = await create_user(test_session_factory)

    async def verified(password, hashed):
        return True

    monkeypatch.setattr(login_module, "verify_password", verified)

    class FailingJwt:
        def create_access_token(self, *args):
            raise TokenIssuanceError("signing failure")

    service = LoginService(
        lambda: UnitOfWork(test_session_factory), FailingJwt(), "dummy"
    )
    with pytest.raises(AuthTechnicalError):
        await service.login(email, "correct-password-123")
    async with UnitOfWork(test_session_factory) as uow:
        assert (
            await uow.session.scalar(
                select(func.count())
                .select_from(UserSession)
                .where(UserSession.user_id == user_id)
            )
            == 0
        )
    monkeypatch.setattr(
        login_module, "generate_refresh_token", lambda: "constant-raw"
    )

    class GoodJwt:
        def create_access_token(self, *args):
            return "access"

    service = LoginService(
        lambda: UnitOfWork(test_session_factory), GoodJwt(), "dummy"
    )
    await service.login(email, "correct-password-123")
    with pytest.raises(AuthTechnicalError):
        await service.login(email, "correct-password-123")
    async with UnitOfWork(test_session_factory) as uow:
        assert (
            await uow.session.scalar(
                select(func.count())
                .select_from(UserSession)
                .where(UserSession.user_id == user_id)
            )
            == 1
        )


async def test_concurrent_logins_have_independent_sessions(
    test_session_factory, jwt_key_files, monkeypatch
):
    user_id, email = await create_user(test_session_factory)

    async def verified(password, hashed):
        return True

    monkeypatch.setattr(login_module, "verify_password", verified)
    jwt_service = JwtTokenService.from_pem_files(
        *jwt_key_files, issuer="avito-kitchen", key_id="kitchen-key-1"
    )
    service = LoginService(
        lambda: UnitOfWork(test_session_factory), jwt_service, "dummy"
    )
    results = await asyncio.wait_for(
        asyncio.gather(
            service.login(email, "correct-password-123"),
            service.login(email, "correct-password-123"),
        ),
        timeout=10,
    )
    assert results[0].refresh_token != results[1].refresh_token
    async with UnitOfWork(test_session_factory) as uow:
        assert (
            await uow.session.scalar(
                select(func.count())
                .select_from(UserSession)
                .where(UserSession.user_id == user_id)
            )
            == 2
        )


async def test_password_change_between_transactions_rejects_login(
    test_session_factory, monkeypatch
):
    user_id, email = await create_user(test_session_factory)
    entered_verify = asyncio.Event()
    continue_verify = asyncio.Event()

    async def verified(password, hashed):
        entered_verify.set()
        await continue_verify.wait()
        return True

    monkeypatch.setattr(login_module, "verify_password", verified)

    class GoodJwt:
        def create_access_token(self, *args):
            return "access"

    service = LoginService(
        lambda: UnitOfWork(test_session_factory), GoodJwt(), "dummy"
    )
    task = asyncio.create_task(service.login(email, "correct-password-123"))
    try:
        await asyncio.wait_for(entered_verify.wait(), timeout=10)
        async with UnitOfWork(test_session_factory) as uow:
            user = await uow.users.users.get_by_id_for_update(user_id)
            user.password_hash = "changed-hash"
        continue_verify.set()
        with pytest.raises(InvalidCredentialsError):
            await asyncio.wait_for(task, timeout=10)
    finally:
        continue_verify.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    async with UnitOfWork(test_session_factory) as uow:
        assert (
            await uow.session.scalar(
                select(func.count())
                .select_from(UserSession)
                .where(UserSession.user_id == user_id)
            )
            == 0
        )
        assert (
            await uow.session.scalar(
                select(func.count())
                .select_from(RefreshToken)
                .join(UserSession)
                .where(UserSession.user_id == user_id)
            )
            == 0
        )


async def test_user_row_lock_serializes_auth_updates(test_session_factory):
    user_id, _ = await create_user(test_session_factory)
    attempting_lock = asyncio.Event()
    acquired_lock = asyncio.Event()
    second_pid = asyncio.Future()

    async def second_transaction():
        async with UnitOfWork(test_session_factory) as uow:
            pid = await uow.session.scalar(text("SELECT pg_backend_pid()"))
            second_pid.set_result(pid)
            attempting_lock.set()
            user = await uow.users.users.get_by_id_for_update(user_id)
            assert user is not None
            acquired_lock.set()

    async with UnitOfWork(test_session_factory) as first_uow:
        locked_user = await first_uow.users.users.get_by_id_for_update(user_id)
        assert locked_user is not None
        first_pid = await first_uow.session.scalar(
            text("SELECT pg_backend_pid()")
        )
        second = asyncio.create_task(second_transaction())
        try:
            await asyncio.wait_for(attempting_lock.wait(), timeout=10)
            pid = await asyncio.wait_for(second_pid, timeout=10)
            async with asyncio.timeout(10):
                while True:
                    async with UnitOfWork(test_session_factory) as observer:
                        blockers = await observer.session.scalar(
                            text("SELECT pg_blocking_pids(:pid)").bindparams(
                                pid=pid
                            )
                        )
                    if first_pid in blockers:
                        break
                    await asyncio.sleep(0.05)
            assert not acquired_lock.is_set()
        except BaseException:
            second.cancel()
            await asyncio.gather(second, return_exceptions=True)
            raise
    try:
        await asyncio.wait_for(second, timeout=10)
    finally:
        if not second.done():
            second.cancel()
        await asyncio.gather(second, return_exceptions=True)
    assert acquired_lock.is_set()
