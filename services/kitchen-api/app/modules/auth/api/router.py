from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    Response,
    status,
)
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.core.dependencies import (
    get_login_service,
    get_registration_service,
    get_session_service,
)
from app.modules.auth.api.cookies import clear_refresh_cookie, set_refresh_cookie
from app.modules.auth.api.dependencies import (
    _limit_registration,
    _limit_resend,
    _limit_verification,
    limit_login_email,
    limit_login_ip,
    limit_logout_all_ip,
    limit_logout_ip,
    limit_refresh_ip,
    require_trusted_origin,
)
from app.modules.auth.services.login import LoginService
from app.modules.auth.services.registration import RegistrationService
from app.modules.auth.api.schemas import (
    LoginRequest,
    LoginResponse,
    MessageResponse,
    RefreshResponse,
    RegistrationRequest,
    ResendVerificationRequest,
    VerifyEmailRequest,
)
from app.modules.auth.services.sessions import SessionService

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post(
    "/login",
    response_model=LoginResponse,
    responses={
        401: {"description": "Invalid credentials"},
        403: {"description": "Untrusted origin"},
        415: {"description": "Unsupported media type"},
        422: {"description": "Invalid request"},
        429: {"description": "Rate limited"},
        500: {"description": "Technical failure"},
    },
    openapi_extra={
        "parameters": [
            {
                "name": "Origin",
                "in": "header",
                "required": True,
                "schema": {"type": "string"},
            }
        ],
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": LoginRequest.model_json_schema()
                }
            },
        },
    },
)
async def login(
    request: Request,
    response: Response,
    service: LoginService = Depends(get_login_service),
) -> LoginResponse:
    require_trusted_origin(request)
    content_type = (
        request.headers.get("content-type", "")
        .partition(";")[0]
        .strip()
        .lower()
    )
    if content_type != "application/json":
        raise HTTPException(status_code=415, detail="Unsupported media type")
    await limit_login_ip(request)
    try:
        body = LoginRequest.model_validate(await request.json())
    except (ValidationError, ValueError) as exc:
        raise RequestValidationError(
            exc.errors()
            if isinstance(exc, ValidationError)
            else [
                {
                    "loc": ("body",),
                    "msg": "Invalid JSON",
                    "type": "value_error",
                }
            ]
        ) from None
    await limit_login_email(request, str(body.email))
    result = await service.login(str(body.email), body.password)
    set_refresh_cookie(
        response, result.refresh_token, result.session_expires_at
    )
    return LoginResponse(
        access_token=result.access_token, token_type="Bearer", expires_in=900
    )


@router.post(
    "/refresh",
    response_model=RefreshResponse,
    responses={
        401: {"description": "Invalid refresh token"},
        403: {"description": "Untrusted origin"},
        429: {"description": "Rate limited"},
        500: {"description": "Technical failure"},
    },
)
async def refresh(
    request: Request,
    response: Response,
    service: SessionService = Depends(get_session_service),
) -> RefreshResponse:
    require_trusted_origin(request)
    await limit_refresh_ip(request)
    result = await service.refresh(request.cookies.get("refresh_token"))
    set_refresh_cookie(
        response, result.refresh_token, result.session_expires_at
    )
    return RefreshResponse(
        access_token=result.access_token, token_type="Bearer", expires_in=900
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        403: {"description": "Untrusted origin"},
        429: {"description": "Rate limited"},
        500: {"description": "Technical failure"},
    },
)
async def logout(
    request: Request,
    response: Response,
    service: SessionService = Depends(get_session_service),
) -> None:
    require_trusted_origin(request)
    await limit_logout_ip(request)
    await service.logout(request.cookies.get("refresh_token"))
    clear_refresh_cookie(response)


@router.post(
    "/logout-all",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {"description": "Invalid refresh token"},
        403: {"description": "Untrusted origin"},
        429: {"description": "Rate limited"},
        500: {"description": "Technical failure"},
    },
)
async def logout_all(
    request: Request,
    response: Response,
    service: SessionService = Depends(get_session_service),
) -> None:
    require_trusted_origin(request)
    await limit_logout_all_ip(request)
    await service.logout_all(request.cookies.get("refresh_token"))
    clear_refresh_cookie(response)


@router.post(
    "/register",
    response_model=MessageResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(_limit_registration)],
    responses={
        422: {"description": "Invalid request"},
        429: {"description": "Rate limited"},
        500: {"description": "Technical failure"},
    },
)
async def register(
    body: RegistrationRequest,
    service: RegistrationService = Depends(get_registration_service),
) -> MessageResponse:
    await service.register(str(body.email), body.password)
    return MessageResponse(
        message="If registration is available, a verification email will be sent"
    )


@router.post(
    "/verify-email",
    response_model=MessageResponse,
    dependencies=[Depends(_limit_verification)],
    responses={
        400: {"description": "Invalid or expired verification token"},
        422: {"description": "Invalid request"},
        429: {"description": "Rate limited"},
        500: {"description": "Technical failure"},
    },
)
async def verify_email(
    body: VerifyEmailRequest,
    service: RegistrationService = Depends(get_registration_service),
) -> MessageResponse:
    await service.verify_email(body.token, body.password)
    return MessageResponse(message="Email successfully verified")


@router.post(
    "/resend-verification",
    response_model=MessageResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(_limit_resend)],
    responses={
        422: {"description": "Invalid request"},
        429: {"description": "Rate limited"},
        500: {"description": "Technical failure"},
    },
)
async def resend_verification(
    body: ResendVerificationRequest,
    service: RegistrationService = Depends(get_registration_service),
) -> MessageResponse:
    await service.resend_verification(str(body.email))
    return MessageResponse(
        message="If verification is available, an email will be sent"
    )
