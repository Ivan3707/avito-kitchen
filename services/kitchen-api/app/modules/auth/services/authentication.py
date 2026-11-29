import logging

from app.infrastructure.unit_of_work import UowFactory
from app.modules.auth.database_errors import DATABASE_ERRORS
from app.modules.auth.errors import AuthTechnicalError, InvalidAccessTokenError
from app.modules.auth.tokens.jwt import JwtTokenService
from app.modules.auth.principal import Principal
from app.modules.users.models.user import UserRole

logger = logging.getLogger(__name__)


class AuthenticationService:
    def __init__(self, uow_factory: UowFactory, jwt_service: JwtTokenService):
        self.uow_factory = uow_factory
        self.jwt_service = jwt_service

    async def authenticate(self, token: str) -> Principal:
        claims = self.jwt_service.verify_access_token(token)
        try:
            async with self.uow_factory() as uow:
                user = await uow.users.users.get_by_id(claims.user_id)
                if (
                    user is None
                    or not user.is_active
                    or user.email_verified_at is None
                ):
                    raise InvalidAccessTokenError("Invalid access token")
                try:
                    role = UserRole(user.role)
                except ValueError:
                    raise InvalidAccessTokenError(
                        "Invalid access token"
                    ) from None
                if role is not claims.role:
                    raise InvalidAccessTokenError("Invalid access token")
                principal = Principal(user.id, claims.session_id, role)
        except DATABASE_ERRORS as exc:
            logger.error(
                "Auth technical failure component=database operation=authenticate error_type=%s",
                type(exc).__name__,
            )
            raise AuthTechnicalError(
                "Authentication operation failed"
            ) from None
        return principal
