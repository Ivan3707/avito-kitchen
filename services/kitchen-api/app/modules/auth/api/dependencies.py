from collections.abc import Callable
from hashlib import sha256

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import settings
from app.core.dependencies import get_authentication_service
from app.core.errors import RateLimitExceeded
from app.modules.auth.services.authentication import AuthenticationService
from app.modules.auth.errors import InvalidAccessTokenError
from app.modules.auth.permissions import Permission, has_permission
from app.modules.auth.principal import Principal

bearer_scheme = HTTPBearer(auto_error=False, scheme_name="AccessBearer")


async def get_current_principal(
    request: Request,
    credential: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    service: AuthenticationService = Depends(get_authentication_service),
) -> Principal:
    headers = request.headers.getlist("authorization")
    if (
        len(headers) != 1
        or credential is None
        or credential.scheme.lower() != "bearer"
        or not credential.credentials
    ):
        raise InvalidAccessTokenError("Invalid access token")
    return await service.authenticate(credential.credentials)


def require_permission(permission: Permission) -> Callable:
    async def check(
        principal: Principal = Depends(get_current_principal),
    ) -> Principal:
        if not has_permission(principal, permission):
            raise HTTPException(status_code=403, detail="Forbidden")
        return principal

    return check


async def _enforce_rate_limit(
    request: Request, scope: str, limit: int
) -> None:
    client_ip = (
        request.client.host if request.client is not None else "unknown"
    )
    retry_after = await request.app.state.rate_limiter.check(
        scope, client_ip, limit, settings.AUTH_RATE_LIMIT_WINDOW_SECONDS
    )
    if retry_after is not None:
        raise RateLimitExceeded(retry_after)


async def _limit_registration(request: Request) -> None:
    await _enforce_rate_limit(
        request, "auth-register", settings.AUTH_REGISTER_RATE_LIMIT
    )


async def _limit_verification(request: Request) -> None:
    await _enforce_rate_limit(
        request, "auth-verify-email", settings.AUTH_VERIFY_RATE_LIMIT
    )


async def _limit_resend(request: Request) -> None:
    await _enforce_rate_limit(
        request, "auth-resend-verification", settings.AUTH_RESEND_RATE_LIMIT
    )


def require_trusted_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if (
        not origin
        or origin == "null"
        or origin not in settings.AUTH_TRUSTED_ORIGINS
    ):
        raise HTTPException(status_code=403, detail="Untrusted origin")


async def limit_login_ip(request: Request) -> None:
    await _enforce_rate_limit(
        request, "auth-login-ip", settings.AUTH_LOGIN_IP_RATE_LIMIT
    )


async def limit_login_email(request: Request, normalized_email: str) -> None:
    email_key = sha256(normalized_email.encode()).hexdigest()
    retry_after = await request.app.state.rate_limiter.check(
        "auth-login-email",
        email_key,
        settings.AUTH_LOGIN_EMAIL_RATE_LIMIT,
        settings.AUTH_RATE_LIMIT_WINDOW_SECONDS,
    )
    if retry_after is not None:
        raise RateLimitExceeded(retry_after)


async def limit_refresh_ip(request: Request) -> None:
    await _enforce_rate_limit(
        request, "auth-refresh-ip", settings.AUTH_REFRESH_IP_RATE_LIMIT
    )


async def limit_logout_ip(request: Request) -> None:
    await _enforce_rate_limit(
        request, "auth-logout-ip", settings.AUTH_LOGOUT_IP_RATE_LIMIT
    )


async def limit_logout_all_ip(request: Request) -> None:
    await _enforce_rate_limit(
        request, "auth-logout-all-ip", settings.AUTH_LOGOUT_ALL_IP_RATE_LIMIT
    )
