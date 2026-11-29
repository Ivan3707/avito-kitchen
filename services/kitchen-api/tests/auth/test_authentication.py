import asyncio
from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.modules.auth.authentication import AuthenticationService
from app.modules.auth.errors import AuthTechnicalError, InvalidAccessTokenError
from app.modules.auth.jwt import JwtTokenService
from app.modules.auth.permissions import (
    ROLE_PERMISSIONS,
    Permission,
    has_permission,
)
from app.modules.auth.principal import Principal
from app.modules.users.models.user import UserRole

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]


class FakeUow:
    def __init__(self, user=None, error=None):
        self.user = user
        self.error = error
        self.active = False
        self.users = SimpleNamespace(users=self)

    async def __aenter__(self):
        self.active = True
        return self

    async def __aexit__(self, *args):
        self.active = False

    async def get_by_id(self, user_id):
        if self.error:
            raise self.error
        return self.user


class FakeJwt:
    def __init__(self, claims=None, error=None):
        self.claims = claims
        self.error = error

    def verify_access_token(self, token):
        if self.error:
            raise self.error
        return self.claims


@pytest.mark.parametrize("role", [UserRole.CUSTOMER, UserRole.ADMIN])
async def test_authentication_returns_principal_after_short_uow(role):
    user_id, session_id = uuid4(), uuid4()
    uow = FakeUow(
        SimpleNamespace(
            id=user_id,
            role=role.value,
            is_active=True,
            email_verified_at=object(),
        )
    )
    claims = SimpleNamespace(user_id=user_id, session_id=session_id, role=role)
    principal = await AuthenticationService(
        lambda: uow, FakeJwt(claims)
    ).authenticate("synthetic")
    assert principal == Principal(user_id, session_id, role)
    assert not uow.active


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "inactive",
        "unverified",
        "role_customer_to_admin",
        "role_admin_to_customer",
        "invalid_role",
    ],
)
async def test_authentication_rejects_invalid_account_state(change):
    user_id = uuid4()
    user = SimpleNamespace(
        id=user_id, role="customer", is_active=True, email_verified_at=object()
    )
    claimed_role = UserRole.CUSTOMER
    if change == "missing":
        user = None
    elif change == "inactive":
        user.is_active = False
    elif change == "unverified":
        user.email_verified_at = None
    elif change == "role_customer_to_admin":
        claimed_role = UserRole.ADMIN
    elif change == "role_admin_to_customer":
        user.role = "admin"
    else:
        user.role = "invalid"
    claims = SimpleNamespace(
        user_id=user_id, session_id=uuid4(), role=claimed_role
    )
    with pytest.raises(InvalidAccessTokenError):
        await AuthenticationService(
            lambda: FakeUow(user), FakeJwt(claims)
        ).authenticate("synthetic")


async def test_invalid_jwt_never_opens_database():
    def forbidden():
        raise AssertionError("database must not be opened")

    service = AuthenticationService(
        forbidden, FakeJwt(error=InvalidAccessTokenError("secret"))
    )
    with pytest.raises(InvalidAccessTokenError):
        await service.authenticate("synthetic")


@pytest.mark.parametrize(
    "error",
    [
        SQLAlchemyError("secret"),
        ConnectionRefusedError("secret"),
        TimeoutError("secret"),
    ],
)
async def test_database_error_is_technical_and_logged_without_details(
    caplog, error
):
    user_id = uuid4()
    claims = SimpleNamespace(
        user_id=user_id, session_id=uuid4(), role=UserRole.CUSTOMER
    )
    service = AuthenticationService(
        lambda: FakeUow(error=error), FakeJwt(claims)
    )
    with pytest.raises(AuthTechnicalError):
        await service.authenticate("synthetic")
    assert "secret" not in caplog.text


async def test_cancellation_propagates():
    claims = SimpleNamespace(
        user_id=uuid4(), session_id=uuid4(), role=UserRole.CUSTOMER
    )
    service = AuthenticationService(
        lambda: FakeUow(error=asyncio.CancelledError()), FakeJwt(claims)
    )
    with pytest.raises(asyncio.CancelledError):
        await service.authenticate("synthetic")


async def test_rbac_is_explicit_and_denies_unknown_role():
    expected = frozenset(
        {
            Permission.CART_READ,
            Permission.CART_WRITE,
            Permission.ORDER_CREATE,
            Permission.ORDER_READ,
        }
    )
    assert ROLE_PERMISSIONS == {
        UserRole.CUSTOMER: expected,
        UserRole.ADMIN: expected,
    }
    assert all(
        has_permission(Principal(uuid4(), uuid4(), role), permission)
        for role in UserRole
        for permission in Permission
    )
    assert not has_permission(
        Principal(uuid4(), uuid4(), "unknown"), Permission.CART_READ
    )


async def test_authentication_uses_verified_jwt_without_session_lookup(
    jwt_key_files,
):
    jwt_service = JwtTokenService.from_pem_files(
        *jwt_key_files, issuer="avito-kitchen", key_id="kitchen-key-1"
    )
    user_id, session_id = uuid4(), uuid4()
    token = jwt_service.create_access_token(
        user_id, session_id, UserRole.CUSTOMER
    )
    user = SimpleNamespace(
        id=user_id, role="customer", is_active=True, email_verified_at=object()
    )
    uow = FakeUow(user)
    assert await AuthenticationService(lambda: uow, jwt_service).authenticate(
        token
    ) == Principal(user_id, session_id, UserRole.CUSTOMER)
    assert not hasattr(uow, "sessions")

    def forbidden():
        raise AssertionError("invalid JWT must not access database")

    payload_part, signature_part = token.rsplit(".", 1)
    changed_signature = (
        "A" if signature_part[0] != "A" else "B"
    ) + signature_part[1:]
    with pytest.raises(InvalidAccessTokenError):
        await AuthenticationService(forbidden, jwt_service).authenticate(
            f"{payload_part}.{changed_signature}"
        )

    payload = jwt.decode(token, options={"verify_signature": False})
    for changed in (
        {"iss": "wrong"},
        {"aud": "wrong"},
        {"exp": 1},
        {"sub": "bad"},
    ):
        changed_token = jwt.encode(
            payload | changed,
            jwt_service._private_key,
            algorithm="RS256",
            headers={"typ": "at+jwt", "kid": "kitchen-key-1"},
        )
        with pytest.raises(InvalidAccessTokenError):
            await AuthenticationService(forbidden, jwt_service).authenticate(
                changed_token
            )
