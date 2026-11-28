import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.infrastructure.unit_of_work import UnitOfWork
from app.modules.auth import login as login_module
from app.modules.auth import sessions as sessions_module
from app.modules.auth.errors import (
    AuthTechnicalError,
    InvalidRefreshTokenError,
    TokenIssuanceError,
)
from app.modules.auth.jwt import JwtTokenService
from app.modules.auth.login import LoginService
from app.modules.auth.models.refresh_token import RefreshToken
from app.modules.auth.models.user_session import UserSession
from app.modules.auth.refresh_tokens import hash_refresh_token
from app.modules.auth.sessions import SessionService, TokenPairResult
from app.modules.users.models.user import User

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def make_services(factory, jwt_key_files):
    jwt = JwtTokenService.from_pem_files(
        *jwt_key_files, issuer="avito-kitchen", key_id="kitchen-key-1"
    )

    def uow_factory():
        return UnitOfWork(factory)

    return (
        LoginService(uow_factory, jwt, "dummy"),
        SessionService(uow_factory, jwt),
        jwt,
    )


async def create_user(factory):
    user_id = uuid4()
    email = f"session-{user_id}@example.com"
    async with UnitOfWork(factory) as uow:
        uow.users.users.add(
            User(
                id=user_id,
                email=email,
                password_hash="stored-hash",
                role="customer",
                is_active=True,
                email_verified_at=datetime.now(timezone.utc),
            )
        )
    return user_id, email


async def seed_session(factory, user_id):
    now = datetime.now(timezone.utc)
    raw = uuid4().hex + "A" * 11
    session = UserSession(
        id=uuid4(),
        user_id=user_id,
        created_at=now,
        expires_at=now + timedelta(days=14),
    )
    token = RefreshToken(
        id=uuid4(),
        session_id=session.id,
        token_hash=hash_refresh_token(raw),
        created_at=now,
    )
    async with UnitOfWork(factory) as uow:
        uow.auth.user_sessions.add(session)
        uow.auth.refresh_tokens.add(token)
    return session.id, raw


async def snapshot(factory, session_id):
    async with UnitOfWork(factory) as uow:
        session = await uow.auth.user_sessions.get_by_id(session_id)
        tokens = (
            await uow.session.scalars(
                select(RefreshToken)
                .where(RefreshToken.session_id == session_id)
                .order_by(RefreshToken.created_at, RefreshToken.id)
            )
        ).all()
        return session, tokens


async def together(*calls):
    gate = asyncio.Event()

    async def start(call):
        await gate.wait()
        return await call()

    tasks = [asyncio.create_task(start(call)) for call in calls]
    try:
        gate.set()
        return await asyncio.wait_for(
            asyncio.gather(*tasks, return_exceptions=True), timeout=15
        )
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def test_login_rotation_chain_history_and_absolute_expiry(
    test_session_factory, jwt_key_files, monkeypatch
):
    user_id, email = await create_user(test_session_factory)

    async def verified(password, hashed):
        return True

    monkeypatch.setattr(login_module, "verify_password", verified)
    login, service, jwt = make_services(test_session_factory, jwt_key_files)
    first = await login.login(email, "correct-password-123")
    first_claims = jwt.verify_access_token(first.access_token)
    second = await service.refresh(first.refresh_token)
    third = await service.refresh(second.refresh_token)
    assert first_claims.user_id == user_id
    assert (
        jwt.verify_access_token(second.access_token).session_id
        == first_claims.session_id
    )
    assert (
        jwt.verify_access_token(third.access_token).session_id
        == first_claims.session_id
    )
    assert (
        len({first.refresh_token, second.refresh_token, third.refresh_token})
        == 3
    )
    assert first.access_token != second.access_token != third.access_token
    assert (
        first.session_expires_at
        == second.session_expires_at
        == third.session_expires_at
    )
    session, tokens = await snapshot(
        test_session_factory, first_claims.session_id
    )
    assert (
        session.revoked_at is None
        and session.expires_at == first.session_expires_at
    )
    assert len(tokens) == 3 and sum(t.used_at is None for t in tokens) == 1
    assert {t.token_hash for t in tokens} == {
        hash_refresh_token(raw)
        for raw in (
            first.refresh_token,
            second.refresh_token,
            third.refresh_token,
        )
    }


async def test_replay_revokes_only_own_session_and_old_jwt_stays_valid(
    test_session_factory, jwt_key_files
):
    user_id, _ = await create_user(test_session_factory)
    first_id, first_raw = await seed_session(test_session_factory, user_id)
    other_id, other_raw = await seed_session(test_session_factory, user_id)
    _, service, jwt = make_services(test_session_factory, jwt_key_files)
    second = await service.refresh(first_raw)
    third = await service.refresh(second.refresh_token)
    with pytest.raises(InvalidRefreshTokenError):
        await service.refresh(first_raw)
    first_session, tokens = await snapshot(test_session_factory, first_id)
    other_session, _ = await snapshot(test_session_factory, other_id)
    assert first_session.revoked_at is not None
    assert other_session.revoked_at is None
    assert len(tokens) == 3 and sum(t.used_at is None for t in tokens) == 1
    with pytest.raises(InvalidRefreshTokenError):
        await service.refresh(third.refresh_token)
    assert jwt.verify_access_token(third.access_token).session_id == first_id
    assert (
        await service.refresh(other_raw)
    ).session_expires_at == other_session.expires_at


async def test_concurrent_refresh_same_token_detects_replay(
    test_session_factory, jwt_key_files
):
    user_id, _ = await create_user(test_session_factory)
    session_id, raw = await seed_session(test_session_factory, user_id)
    _, service, _ = make_services(test_session_factory, jwt_key_files)
    results = await together(
        lambda: service.refresh(raw), lambda: service.refresh(raw)
    )
    assert sum(isinstance(result, TokenPairResult) for result in results) == 1
    assert (
        sum(isinstance(result, InvalidRefreshTokenError) for result in results)
        == 1
    )
    session, tokens = await snapshot(test_session_factory, session_id)
    assert session.revoked_at is not None
    assert len(tokens) == 2 and sum(t.used_at is None for t in tokens) == 1
    current = next(
        result for result in results if isinstance(result, TokenPairResult)
    )
    with pytest.raises(InvalidRefreshTokenError):
        await service.refresh(current.refresh_token)


async def test_concurrent_refresh_separate_sessions_remain_independent(
    test_session_factory, jwt_key_files
):
    user_id, _ = await create_user(test_session_factory)
    first_id, first_raw = await seed_session(test_session_factory, user_id)
    second_id, second_raw = await seed_session(test_session_factory, user_id)
    _, service, _ = make_services(test_session_factory, jwt_key_files)
    results = await together(
        lambda: service.refresh(first_raw), lambda: service.refresh(second_raw)
    )
    assert all(isinstance(result, TokenPairResult) for result in results)
    assert (await snapshot(test_session_factory, first_id))[
        0
    ].revoked_at is None
    assert (await snapshot(test_session_factory, second_id))[
        0
    ].revoked_at is None


@pytest.mark.parametrize("failure", ["jwt", "unique_hash"])
async def test_failed_rotation_rolls_back_old_token(
    test_session_factory, jwt_key_files, monkeypatch, failure
):
    user_id, _ = await create_user(test_session_factory)
    session_id, raw = await seed_session(test_session_factory, user_id)
    _, service, _ = make_services(test_session_factory, jwt_key_files)
    if failure == "jwt":

        class FailingJwt:
            def create_access_token(self, *args):
                raise TokenIssuanceError("secret")

        service.jwt_token_service = FailingJwt()
    else:
        monkeypatch.setattr(
            sessions_module, "generate_refresh_token", lambda: raw
        )
    with pytest.raises(AuthTechnicalError):
        await service.refresh(raw)
    session, tokens = await snapshot(test_session_factory, session_id)
    assert session.revoked_at is None
    assert len(tokens) == 1 and tokens[0].used_at is None


async def test_logout_is_idempotent_and_used_token_revokes_only_own_session(
    test_session_factory, jwt_key_files
):
    user_id, _ = await create_user(test_session_factory)
    session_id, raw = await seed_session(test_session_factory, user_id)
    other_id, _ = await seed_session(test_session_factory, user_id)
    _, service, _ = make_services(test_session_factory, jwt_key_files)
    await service.refresh(raw)
    await service.logout(raw)
    first, tokens = await snapshot(test_session_factory, session_id)
    revoked_at = first.revoked_at
    assert revoked_at is not None and len(tokens) == 2
    await service.logout(raw)
    await service.logout(None)
    await service.logout("unknown")
    assert (await snapshot(test_session_factory, session_id))[
        0
    ].revoked_at == revoked_at
    assert (await snapshot(test_session_factory, other_id))[
        0
    ].revoked_at is None


async def test_logout_all_revokes_only_own_active_sessions(
    test_session_factory, jwt_key_files
):
    user_id, _ = await create_user(test_session_factory)
    other_user_id, _ = await create_user(test_session_factory)
    first_id, raw = await seed_session(test_session_factory, user_id)
    second_id, _ = await seed_session(test_session_factory, user_id)
    other_id, _ = await seed_session(test_session_factory, other_user_id)
    _, service, _ = make_services(test_session_factory, jwt_key_files)
    await service.logout_all(raw)
    assert (await snapshot(test_session_factory, first_id))[
        0
    ].revoked_at is not None
    assert (await snapshot(test_session_factory, second_id))[
        0
    ].revoked_at is not None
    assert (await snapshot(test_session_factory, other_id))[
        0
    ].revoked_at is None
    with pytest.raises(InvalidRefreshTokenError):
        await service.logout_all(raw)


async def test_logout_all_used_token_revokes_only_replayed_session(
    test_session_factory, jwt_key_files
):
    user_id, _ = await create_user(test_session_factory)
    first_id, raw = await seed_session(test_session_factory, user_id)
    second_id, _ = await seed_session(test_session_factory, user_id)
    _, service, _ = make_services(test_session_factory, jwt_key_files)
    await service.refresh(raw)
    with pytest.raises(InvalidRefreshTokenError):
        await service.logout_all(raw)
    assert (await snapshot(test_session_factory, first_id))[
        0
    ].revoked_at is not None
    assert (await snapshot(test_session_factory, second_id))[
        0
    ].revoked_at is None


@pytest.mark.parametrize("other", ["logout", "logout_all"])
async def test_concurrent_refresh_and_revoke_end_without_usable_token(
    test_session_factory, jwt_key_files, other
):
    user_id, _ = await create_user(test_session_factory)
    session_id, raw = await seed_session(test_session_factory, user_id)
    _, service, _ = make_services(test_session_factory, jwt_key_files)
    results = await together(
        lambda: service.refresh(raw), lambda: getattr(service, other)(raw)
    )
    assert all(
        not isinstance(result, AuthTechnicalError) for result in results
    )
    session, tokens = await snapshot(test_session_factory, session_id)
    assert session.revoked_at is not None
    assert sum(t.used_at is None for t in tokens) == 1
    current = next(t for t in tokens if t.used_at is None)
    assert current.session_id == session_id
    successful = next(
        (result for result in results if isinstance(result, TokenPairResult)),
        None,
    )
    if successful is not None:
        with pytest.raises(InvalidRefreshTokenError):
            await service.refresh(successful.refresh_token)


async def test_concurrent_login_and_logout_all_obey_user_lock(
    test_session_factory, jwt_key_files, monkeypatch
):
    user_id, email = await create_user(test_session_factory)
    old_id, raw = await seed_session(test_session_factory, user_id)

    async def verified(password, hashed):
        return True

    monkeypatch.setattr(login_module, "verify_password", verified)
    login, service, jwt = make_services(test_session_factory, jwt_key_files)
    results = await together(
        lambda: login.login(email, "correct-password-123"),
        lambda: service.logout_all(raw),
    )
    assert all(not isinstance(result, Exception) for result in results)
    new_id = jwt.verify_access_token(results[0].access_token).session_id
    assert new_id != old_id
    assert (await snapshot(test_session_factory, old_id))[
        0
    ].revoked_at is not None
    new_session, _ = await snapshot(test_session_factory, new_id)
    assert new_session.user_id == user_id
