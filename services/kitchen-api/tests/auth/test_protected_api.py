from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.dependencies import (
    get_authentication_service,
    get_cart_service,
    get_catalog_service,
    get_order_service,
)
from app.core.errors import ResourceNotFoundError
from app.main import app
from app.modules.auth.errors import AuthTechnicalError, InvalidAccessTokenError
from app.modules.auth.permissions import ROLE_PERMISSIONS
from app.modules.auth.principal import Principal
from app.modules.cart.schemas import CartResponse
from app.modules.users.models.user import UserRole

pytestmark = pytest.mark.contract
BRANCH = uuid4()
USER = uuid4()


@pytest.fixture(autouse=True)
def _keys(configured_jwt_keys):
    pass


class FakeAuth:
    def __init__(self, role=UserRole.CUSTOMER, error=None):
        self.role = role
        self.error = error
        self.calls = []

    async def authenticate(self, token):
        self.calls.append(token)
        if self.error:
            raise self.error
        return Principal(USER, uuid4(), self.role)


class FakeCart:
    def __init__(self):
        self.calls = []

    async def get_cart_for_user(self, user_id, branch_id):
        self.calls.append((user_id, branch_id))
        return CartResponse(id=None, branch_id=branch_id, items=[])


class FakeOrder:
    def __init__(self):
        self.calls = []

    async def list_orders(self, user_id, limit, offset):
        self.calls.append((user_id, limit, offset))
        return []

    async def get_order_detail(self, order_id, user_id):
        self.calls.append((order_id, user_id))
        raise ResourceNotFoundError("Order not found")


def configure(auth=None, cart=None, order=None):
    auth, cart, order = (
        auth or FakeAuth(),
        cart or FakeCart(),
        order or FakeOrder(),
    )
    app.dependency_overrides[get_authentication_service] = lambda: auth
    app.dependency_overrides[get_cart_service] = lambda: cart
    app.dependency_overrides[get_order_service] = lambda: order
    return auth, cart, order


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer "}],
)
def test_missing_or_malformed_bearer_is_401_without_business_call(headers):
    auth, cart, _ = configure()
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/api/v1/branches/{BRANCH}/cart", headers=headers
            )
        assert response.status_code == 401
        assert response.json() == {"detail": "Invalid access token"}
        assert response.headers["WWW-Authenticate"] == "Bearer"
        assert response.headers["Cache-Control"] == "no-store"
        assert "set-cookie" not in response.headers
        assert auth.calls == [] and cart.calls == []
    finally:
        app.dependency_overrides.clear()


def test_ambiguous_authorization_is_rejected():
    auth, cart, _ = configure()
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/api/v1/branches/{BRANCH}/cart",
                headers=[
                    ("Authorization", "Bearer first"),
                    ("Authorization", "Bearer second"),
                ],
            )
        assert response.status_code == 401
        assert auth.calls == [] and cart.calls == []
    finally:
        app.dependency_overrides.clear()


def test_only_bearer_header_selects_identity_even_with_spoofed_email():
    auth, cart, order = configure()
    try:
        with TestClient(app) as client:
            headers = {
                "Authorization": "Bearer synthetic",
                "X-User-Email": "victim@example.com",
            }
            cart_response = client.get(
                f"/api/v1/branches/{BRANCH}/cart", headers=headers
            )
            order_response = client.get(
                "/api/v1/orders?limit=2&offset=1", headers=headers
            )
        assert (
            cart_response.status_code == 200
            and order_response.status_code == 200
        )
        assert cart.calls == [(USER, BRANCH)]
        assert order.calls == [(USER, 2, 1)]
        assert auth.calls == ["synthetic", "synthetic"]
        assert cart_response.headers["Cache-Control"] == "no-store"
    finally:
        app.dependency_overrides.clear()


def test_cookie_query_and_alternate_header_are_not_credentials():
    auth, cart, _ = configure()
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/api/v1/branches/{BRANCH}/cart?access_token=synthetic",
                headers={
                    "X-User-Email": "victim@example.com",
                    "X-Access-Token": "synthetic",
                    "Cookie": "access_token=synthetic",
                },
            )
        assert response.status_code == 401
        assert auth.calls == [] and cart.calls == []
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "error,expected",
    [
        (InvalidAccessTokenError("secret"), 401),
        (AuthTechnicalError("secret"), 500),
    ],
)
def test_auth_failure_is_safe_and_stops_business(error, expected):
    auth, cart, _ = configure(FakeAuth(error=error))
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/api/v1/branches/{BRANCH}/cart",
                headers={"Authorization": "Bearer synthetic"},
            )
        assert response.status_code == expected
        assert "secret" not in response.text
        assert "set-cookie" not in response.headers
        assert cart.calls == [] and auth.calls == ["synthetic"]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("role", [UserRole.CUSTOMER, UserRole.ADMIN])
def test_roles_can_read_only_their_principal_resources(role):
    auth, cart, _ = configure(FakeAuth(role=role))
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/api/v1/branches/{BRANCH}/cart",
                headers={"Authorization": "Bearer synthetic"},
            )
        assert response.status_code == 200
        assert cart.calls == [(USER, BRANCH)]
    finally:
        app.dependency_overrides.clear()


def test_missing_permission_is_403_even_for_admin(monkeypatch):
    monkeypatch.setitem(ROLE_PERMISSIONS, UserRole.ADMIN, frozenset())
    auth, cart, _ = configure(FakeAuth(role=UserRole.ADMIN))
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/api/v1/branches/{BRANCH}/cart",
                headers={"Authorization": "Bearer synthetic"},
            )
        assert response.status_code == 403
        assert response.json() == {"detail": "Forbidden"}
        assert cart.calls == []
    finally:
        app.dependency_overrides.clear()


def test_public_catalog_and_removed_order_routes():
    class Catalog:
        async def list_restaurants(self):
            return []

    app.dependency_overrides[get_catalog_service] = lambda: Catalog()
    try:
        with TestClient(app) as client:
            assert client.get("/api/v1/restaurants").status_code == 200
            assert (
                client.post("/integration/v1/orders", json={}).status_code
                == 404
            )
            assert (
                client.post(
                    "/integration/v1/orders/validate", json={}
                ).status_code
                == 404
            )
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "query", ["limit=0", "limit=101", "offset=-1", "limit=abc"]
)
def test_order_history_rejects_bad_pagination(query):
    _, _, order = configure()
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/api/v1/orders?{query}",
                headers={"Authorization": "Bearer synthetic"},
            )
        assert response.status_code == 422
        assert order.calls == []
    finally:
        app.dependency_overrides.clear()


def test_order_detail_404_is_neutral():
    _, _, order = configure()
    order_id = uuid4()
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/api/v1/orders/{order_id}",
                headers={"Authorization": "Bearer synthetic"},
            )
        assert response.status_code == 404
        assert response.json() == {"detail": "Order not found"}
        assert order.calls == [(order_id, USER)]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", f"/api/v1/branches/{BRANCH}/cart"),
        ("POST", f"/api/v1/branches/{BRANCH}/cart/items"),
        ("PATCH", f"/api/v1/branches/{BRANCH}/cart/items/{uuid4()}"),
        ("DELETE", f"/api/v1/branches/{BRANCH}/cart/items/{uuid4()}"),
        ("POST", f"/api/v1/branches/{BRANCH}/cart/checkout"),
        ("GET", "/api/v1/orders"),
        ("GET", f"/api/v1/orders/{uuid4()}"),
    ],
)
def test_all_business_routes_require_bearer_before_service(method, path):
    auth, cart, order = configure()
    try:
        with TestClient(app) as client:
            response = client.request(method, path, json={})
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
        assert response.headers["Cache-Control"] == "no-store"
        assert auth.calls == cart.calls == order.calls == []
    finally:
        app.dependency_overrides.clear()


def test_openapi_bearer_on_protected_routes_only():
    specification = app.openapi()
    paths = specification["paths"]
    for path, operations in paths.items():
        for method, operation in operations.items():
            if method not in {"get", "post", "patch", "delete"}:
                continue
            if path.startswith("/api/v1/orders") or "/cart" in path:
                assert operation["security"] == [{"AccessBearer": []}]
            elif path.startswith("/api/v1/restaurants") or path.endswith(
                "/menu"
            ):
                assert not operation.get("security")
