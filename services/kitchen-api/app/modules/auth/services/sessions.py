import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4

from app.infrastructure.unit_of_work import UowFactory
from app.modules.auth.database_errors import DATABASE_ERRORS
from app.modules.auth.errors import (
    AuthTechnicalError,
    InvalidRefreshTokenError,
    TokenIssuanceError,
)
from app.modules.auth.tokens.jwt import JwtTokenService
from app.modules.auth.models.refresh_token import RefreshToken
from app.modules.auth.models.user_session import UserSession
from app.modules.auth.tokens.refresh_tokens import (
    generate_refresh_token,
    hash_refresh_token,
)
from app.modules.auth.repositories.refresh_token import RefreshTokenIdentity
from app.modules.users.models.user import User, UserRole

logger = logging.getLogger(__name__)
_REFRESH_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}\Z", re.ASCII)


@dataclass(frozen=True)
class TokenPairResult:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    session_expires_at: datetime


class SessionService:
    def __init__(
        self, uow_factory: UowFactory, jwt_token_service: JwtTokenService
    ) -> None:
        self.uow_factory = uow_factory
        self.jwt_token_service = jwt_token_service

    @staticmethod
    def _valid_token(raw_refresh_token: str | None) -> bool:
        return bool(
            isinstance(raw_refresh_token, str)
            and _REFRESH_TOKEN_PATTERN.fullmatch(raw_refresh_token)
        )

    @staticmethod
    def _invalid_token() -> InvalidRefreshTokenError:
        return InvalidRefreshTokenError("Invalid refresh token")

    @staticmethod
    def _log_technical_error(
        operation: str, component: str, exc: Exception
    ) -> None:
        logger.error(
            "Auth technical failure component=%s operation=%s error_type=%s",
            component,
            operation,
            type(exc).__name__,
        )
        raise AuthTechnicalError("Authentication operation failed") from None

    @staticmethod
    async def _lookup_locked(uow, token_hash: str, *, lock_token: bool):
        identity = await uow.auth.refresh_tokens.get_identity_by_hash(
            token_hash
        )
        if identity is None:
            return None
        user = await uow.users.users.get_by_id_for_update(identity.user_id)
        if user is None:
            return None
        session = await uow.auth.user_sessions.get_by_id_for_update(
            identity.session_id
        )
        if session is None or session.user_id != user.id:
            return None
        if lock_token:
            token = await uow.auth.refresh_tokens.get_by_id_for_update(
                identity.token_id
            )
        else:
            token = await uow.auth.refresh_tokens.get_by_id(identity.token_id)
        if (
            token is None
            or token.session_id != session.id
            or token.token_hash != token_hash
        ):
            return None
        return identity, user, session, token

    @staticmethod
    def _session_active(session: UserSession, now: datetime) -> bool:
        return session.revoked_at is None and session.expires_at > now

    @staticmethod
    def _user_active(user: User) -> bool:
        return user.is_active and user.email_verified_at is not None

    async def refresh(self, raw_refresh_token: str | None) -> TokenPairResult:
        if not self._valid_token(raw_refresh_token):
            raise self._invalid_token()
        token_hash = hash_refresh_token(raw_refresh_token)
        replay: RefreshTokenIdentity | None = None
        try:
            async with self.uow_factory() as uow:
                locked = await self._lookup_locked(
                    uow, token_hash, lock_token=True
                )
                if locked is None:
                    raise self._invalid_token()
                identity, user, session, token = locked
                now = datetime.now(timezone.utc)
                if not self._session_active(session, now):
                    raise self._invalid_token()
                if token.used_at is not None:
                    session.revoked_at = now
                    replay = identity
                else:
                    if not self._user_active(user):
                        raise self._invalid_token()
                    try:
                        role = UserRole(user.role)
                    except ValueError:
                        raise self._invalid_token() from None
                    token.used_at = now
                    await uow.flush()
                    new_refresh = generate_refresh_token()
                    uow.auth.refresh_tokens.add(
                        RefreshToken(
                            id=uuid4(),
                            session_id=session.id,
                            token_hash=hash_refresh_token(new_refresh),
                            created_at=now,
                        )
                    )
                    access_token = self.jwt_token_service.create_access_token(
                        user.id, session.id, role
                    )
                    result = TokenPairResult(
                        access_token, new_refresh, session.expires_at
                    )
        except DATABASE_ERRORS as exc:
            self._log_technical_error("refresh", "database", exc)
        except TokenIssuanceError as exc:
            self._log_technical_error("refresh", "jwt", exc)
        if replay is not None:
            logger.warning(
                "Auth refresh replay detected user_id=%s session_id=%s",
                replay.user_id,
                replay.session_id,
            )
            raise self._invalid_token()
        return result

    async def logout(self, raw_refresh_token: str | None) -> None:
        if not self._valid_token(raw_refresh_token):
            return
        token_hash = hash_refresh_token(raw_refresh_token)
        try:
            async with self.uow_factory() as uow:
                locked = await self._lookup_locked(
                    uow, token_hash, lock_token=False
                )
                if locked is None:
                    return
                _, _, session, _ = locked
                now = datetime.now(timezone.utc)
                if self._session_active(session, now):
                    session.revoked_at = now
        except DATABASE_ERRORS as exc:
            self._log_technical_error("logout", "database", exc)

    async def logout_all(self, raw_refresh_token: str | None) -> None:
        if not self._valid_token(raw_refresh_token):
            raise self._invalid_token()
        token_hash = hash_refresh_token(raw_refresh_token)
        replay: RefreshTokenIdentity | None = None
        try:
            async with self.uow_factory() as uow:
                locked = await self._lookup_locked(
                    uow, token_hash, lock_token=False
                )
                if locked is None:
                    raise self._invalid_token()
                identity, user, session, token = locked
                now = datetime.now(timezone.utc)
                if not self._session_active(session, now):
                    raise self._invalid_token()
                if token.used_at is not None:
                    session.revoked_at = now
                    replay = identity
                else:
                    if not self._user_active(user):
                        raise self._invalid_token()
                    await uow.auth.user_sessions.revoke_active_for_user(
                        user.id, now
                    )
        except DATABASE_ERRORS as exc:
            self._log_technical_error("logout_all", "database", exc)
        if replay is not None:
            logger.warning(
                "Auth refresh replay detected user_id=%s session_id=%s",
                replay.user_id,
                replay.session_id,
            )
            raise self._invalid_token()
