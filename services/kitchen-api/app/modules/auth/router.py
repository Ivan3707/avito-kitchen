from datetime import datetime, timezone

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

from app.core.config import settings
from app.core.dependencies import get_login_service, get_registration_service
from app.modules.auth.dependencies import (
    _limit_registration,
    _limit_resend,
    _limit_verification,
    limit_login_email,
    limit_login_ip,
    require_trusted_origin,
)
from app.modules.auth.login import LoginService
from app.modules.auth.registration import RegistrationService
from app.modules.auth.schemas import (
    LoginRequest,
    LoginResponse,
    MessageResponse,
    RegistrationRequest,
    ResendVerificationRequest,
    VerifyEmailRequest,
)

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
    max_age = max(
        0,
        int(
            (
                result.session_expires_at - datetime.now(timezone.utc)
            ).total_seconds()
        ),
    )
    response.set_cookie(
        key="refresh_token",
        value=result.refresh_token,
        httponly=True,
        secure=settings.AUTH_COOKIE_SECURE,
        samesite="strict",
        path="/api/v1/auth",
        max_age=max_age,
    )
    return LoginResponse(
        access_token=result.access_token, token_type="Bearer", expires_in=900
    )


@router.post(
    "/register",
    response_model=MessageResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(_limit_registration)],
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
)
async def resend_verification(
    body: ResendVerificationRequest,
    service: RegistrationService = Depends(get_registration_service),
) -> MessageResponse:
    await service.resend_verification(str(body.email))
    return MessageResponse(
        message="If verification is available, an email will be sent"
    )
