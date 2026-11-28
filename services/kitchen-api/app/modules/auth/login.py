import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from argon2.exceptions import Argon2Error, InvalidHashError
from asyncpg.exceptions import (
    InterfaceError,
    InternalClientError,
    PostgresError,
)
from sqlalchemy.exc import SQLAlchemyError

from app.core.security.email import normalize_email
from app.core.security.passwords import verify_password
from app.infrastructure.unit_of_work import UowFactory
from app.modules.auth.errors import (
    AuthTechnicalError,
    InvalidCredentialsError,
    TokenIssuanceError,
)
from app.modules.auth.jwt import JwtTokenService
from app.modules.auth.models.refresh_token import RefreshToken
from app.modules.auth.models.user_session import UserSession
from app.modules.auth.refresh_tokens import (
    generate_refresh_token,
    hash_refresh_token,
)
from app.modules.users.models.user import UserRole

SESSION_TTL = timedelta(days=14)
DATABASE_ERRORS = (
    SQLAlchemyError,
    PostgresError,
    InterfaceError,
    InternalClientError,
    OSError,
    TimeoutError,
)
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LoginResult:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    session_expires_at: datetime


class LoginService:
    def __init__(
        self,
        uow_factory: UowFactory,
        jwt_token_service: JwtTokenService,
        dummy_password_hash: str,
    ) -> None:
        self.uow_factory = uow_factory
        self.jwt_token_service = jwt_token_service
        self.dummy_password_hash = dummy_password_hash

    async def login(self, email: str, password: str) -> LoginResult:
        email = normalize_email(email)
        try:
            async with self.uow_factory() as uow:
                user = await uow.users.users.get_by_email(email)
                user_id = user.id if user is not None else None
                checked_hash = (
                    user.password_hash
                    if user is not None
                    else self.dummy_password_hash
                )
        except DATABASE_ERRORS as exc:
            self._raise_technical_error("database", "lookup", exc)

        try:
            matches = await verify_password(password, checked_hash)
        except (InvalidHashError, Argon2Error) as exc:
            self._raise_technical_error("argon2", "verify", exc)
        if not matches or user_id is None:
            raise InvalidCredentialsError("Invalid credentials")

        try:
            async with self.uow_factory() as uow:
                user = await uow.users.users.get_by_id_for_update(user_id)
                if (
                    user is None
                    or not user.is_active
                    or user.email_verified_at is None
                    or user.password_hash != checked_hash
                ):
                    raise InvalidCredentialsError("Invalid credentials")
                try:
                    role = UserRole(user.role)
                except ValueError:
                    raise InvalidCredentialsError(
                        "Invalid credentials"
                    ) from None
                now = datetime.now(timezone.utc)
                session = UserSession(
                    id=uuid4(),
                    user_id=user_id,
                    created_at=now,
                    expires_at=now + SESSION_TTL,
                )
                raw_refresh = generate_refresh_token()
                uow.auth.user_sessions.add(session)
                uow.auth.refresh_tokens.add(
                    RefreshToken(
                        id=uuid4(),
                        session_id=session.id,
                        token_hash=hash_refresh_token(raw_refresh),
                        created_at=now,
                    )
                )
                access_token = self.jwt_token_service.create_access_token(
                    user_id, session.id, role
                )
                result = LoginResult(
                    access_token, raw_refresh, session.expires_at
                )
        except DATABASE_ERRORS as exc:
            self._raise_technical_error("database", "create_session", exc)
        except TokenIssuanceError as exc:
            self._raise_technical_error("jwt", "issue_access_token", exc)
        return result

    @staticmethod
    def _raise_technical_error(
        component: str, operation: str, exc: Exception
    ) -> None:
        logger.error(
            "Auth technical failure component=%s operation=%s error_type=%s",
            component,
            operation,
            type(exc).__name__,
        )
        raise AuthTechnicalError("Authentication operation failed") from None
