from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest
from sqlalchemy import func, select

from app.modules.auth.models.refresh_token import RefreshToken
from app.modules.auth.models.user_session import UserSession
from app.modules.auth.refresh_tokens import (
    generate_refresh_token,
    hash_refresh_token,
)
from app.modules.cart.models.cart import Cart
from app.modules.catalog.models.branch_menu_item import BranchMenuItem
from app.modules.catalog.models.menu import Menu
from app.modules.catalog.models.menu_item import MenuItem
from app.modules.catalog.models.restaurant import Restaurant
from app.modules.catalog.models.restaurant_branch import RestaurantBranch
from app.modules.orders.models.order import Order
from app.modules.users.models.user import User, UserRole

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def seed(context):
    async with context.factory() as uow:
        users = [
            uow.users.users.add(
                User(
                    email=f"owned-{uuid4()}@example.com",
                    password_hash="test-password-hash",
                    role=role,
                    email_verified_at=datetime.now(UTC) if verified else None,
                    is_active=active,
                )
            )
            for role, verified, active in [
                (UserRole.CUSTOMER, True, True),
                (UserRole.ADMIN, True, True),
                (UserRole.CUSTOMER, True, True),
                (UserRole.CUSTOMER, False, True),
                (UserRole.CUSTOMER, True, False),
            ]
        ]
        restaurant = uow.catalog.restaurants.add(
            Restaurant(
                external_id=f"restaurant-{uuid4()}",
                name="Restaurant",
                description=None,
            )
        )
        await uow.flush()
        branches = [
            uow.catalog.restaurant_branches.add(
                RestaurantBranch(
                    restaurant_id=restaurant.id,
                    external_id=f"branch-{uuid4()}",
                    name="Branch",
                    address="Address",
                    is_active=True,
                    is_accepting_orders=True,
                )
            )
            for _ in range(2)
        ]
        menu = uow.catalog.menus.add(
            Menu(
                restaurant_id=restaurant.id,
                external_id=f"menu-{uuid4()}",
                name="Menu",
            )
        )
        await uow.flush()
        items = [
            uow.catalog.menu_items.add(
                MenuItem(
                    menu_id=menu.id,
                    external_id=f"item-{uuid4()}",
                    name=f"Item {number}",
                    description=None,
                    is_active=True,
                )
            )
            for number in range(2)
        ]
        await uow.flush()
        for branch in branches:
            for item in items:
                uow.catalog.branch_menu_items.add(
                    BranchMenuItem(
                        branch_id=branch.id,
                        menu_item_id=item.id,
                        is_available=True,
                        price=100,
                    )
                )
    return SimpleNamespace(
        users=users, restaurant=restaurant, branches=branches, items=items
    )


def headers(context, user, role=None, session_id=None):
    token = context.jwt.create_access_token(
        user.id, session_id or uuid4(), role or UserRole(user.role)
    )
    return {"Authorization": f"Bearer {token}"}


async def test_real_authentication_tracks_account_state_and_refresh(
    protected_app_client,
):
    context = protected_app_client
    data = await seed(context)
    customer, admin, _, unverified, inactive = data.users
    path = f"/api/v1/branches/{data.branches[0].id}/cart"
    for user in (customer, admin):
        response = await context.client.get(
            path, headers=headers(context, user)
        )
        assert response.status_code == 200
    failures = [
        headers(context, SimpleNamespace(id=uuid4(), role=UserRole.CUSTOMER)),
        headers(context, unverified),
        headers(context, inactive),
    ]
    for bad_headers in failures:
        response = await context.client.post(
            f"/api/v1/branches/{data.branches[0].id}/cart/items",
            headers=bad_headers,
            json={"menu_item_id": str(data.items[0].id), "quantity": 1},
        )
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
        assert response.headers["Cache-Control"] == "no-store"
    old_customer = headers(context, customer)
    old_admin = headers(context, admin)
    async with context.factory() as uow:
        saved = await uow.users.users.get_by_id(customer.id)
        saved.is_active = False
    assert (
        await context.client.get(path, headers=old_customer)
    ).status_code == 401
    async with context.factory() as uow:
        saved = await uow.users.users.get_by_id(customer.id)
        saved.is_active = True
        saved.email_verified_at = None
    assert (
        await context.client.get(path, headers=old_customer)
    ).status_code == 401
    async with context.factory() as uow:
        saved = await uow.users.users.get_by_id(customer.id)
        saved.email_verified_at = datetime.now(UTC)
        saved.role = UserRole.ADMIN
        saved_admin = await uow.users.users.get_by_id(admin.id)
        saved_admin.role = UserRole.CUSTOMER
    assert (
        await context.client.get(path, headers=old_customer)
    ).status_code == 401
    assert (
        await context.client.get(path, headers=old_admin)
    ).status_code == 401

    session_id = uuid4()
    raw_refresh = generate_refresh_token()
    now = datetime.now(UTC)
    async with context.factory() as uow:
        uow.auth.user_sessions.add(
            UserSession(
                id=session_id,
                user_id=customer.id,
                created_at=now,
                expires_at=now + timedelta(days=14),
            )
        )
        await uow.flush()
        uow.auth.refresh_tokens.add(
            RefreshToken(
                session_id=session_id,
                token_hash=hash_refresh_token(raw_refresh),
                created_at=now,
            )
        )
    response = await context.client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": "http://127.0.0.1:8000"},
        cookies={"refresh_token": raw_refresh},
    )
    assert response.status_code == 200
    fresh_token = response.json()["access_token"]
    assert context.jwt.verify_access_token(fresh_token).role is UserRole.ADMIN
    assert (
        await context.client.get(
            path, headers={"Authorization": f"Bearer {fresh_token}"}
        )
    ).status_code == 200
    async with context.factory() as uow:
        session = await uow.auth.user_sessions.get_by_id(session_id)
        session.revoked_at = datetime.now(UTC)
    assert (
        await context.client.get(
            path, headers={"Authorization": f"Bearer {fresh_token}"}
        )
    ).status_code == 200

    payload = jwt.decode(fresh_token, options={"verify_signature": False})
    expired = jwt.encode(
        payload | {"iat": 1, "exp": 901},
        context.jwt._private_key,
        algorithm="RS256",
        headers={"typ": "at+jwt", "kid": context.jwt._key_id},
    )
    assert (
        await context.client.get(
            path, headers={"Authorization": f"Bearer {expired}"}
        )
    ).status_code == 401
    async with context.factory() as uow:
        assert (
            await uow.session.scalar(
                select(func.count())
                .select_from(Cart)
                .where(Cart.user_id.in_([user.id for user in data.users]))
            )
            == 0
        )
        assert (
            await uow.session.scalar(
                select(func.count())
                .select_from(Order)
                .where(Order.user_id.in_([user.id for user in data.users]))
            )
            == 0
        )
    assert context.restaurant.calls == []


async def test_real_cart_ownership_for_customer_and_admin(
    protected_app_client,
):
    context = protected_app_client
    data = await seed(context)
    customer, admin = data.users[:2]
    branch = data.branches[0]
    base = f"/api/v1/branches/{branch.id}/cart"
    customer_headers = headers(context, customer) | {
        "X-User-Email": admin.email
    }
    admin_headers = headers(context, admin)
    customer_add = await context.client.post(
        f"{base}/items",
        headers=customer_headers,
        json={"menu_item_id": str(data.items[0].id), "quantity": 2},
    )
    admin_add = await context.client.post(
        f"{base}/items",
        headers=admin_headers,
        json={"menu_item_id": str(data.items[1].id), "quantity": 3},
    )
    assert customer_add.status_code == admin_add.status_code == 200
    assert [item["menu_item_id"] for item in customer_add.json()["items"]] == [
        str(data.items[0].id)
    ]
    assert [item["menu_item_id"] for item in admin_add.json()["items"]] == [
        str(data.items[1].id)
    ]
    assert (
        await context.client.patch(
            f"{base}/items/{data.items[0].id}",
            headers=customer_headers,
            json={"quantity": 4},
        )
    ).status_code == 200
    assert (
        await context.client.patch(
            f"{base}/items/{data.items[0].id}",
            headers=admin_headers,
            json={"quantity": 5},
        )
    ).status_code == 404
    assert (
        await context.client.delete(
            f"{base}/items/{data.items[0].id}", headers=admin_headers
        )
    ).status_code == 404
    assert (
        await context.client.delete(
            f"{base}/items/{data.items[0].id}", headers=customer_headers
        )
    ).status_code == 200
    admin_cart = await context.client.get(base, headers=admin_headers)
    assert admin_cart.json()["items"][0]["quantity"] == 3
    async with context.factory() as uow:
        own = await uow.cart.carts.get_by_user_and_branch(
            customer.id, branch.id
        )
        other = await uow.cart.carts.get_by_user_and_branch(
            admin.id, branch.id
        )
        assert own.items == []
        assert len(other.items) == 1 and other.items[0].quantity == 3


async def test_real_checkout_ownership_and_idempotency(protected_app_client):
    context = protected_app_client
    data = await seed(context)
    customer, admin, third = data.users[:3]
    branch, other_branch = data.branches
    base = f"/api/v1/branches/{branch.id}/cart"
    customer_headers = headers(context, customer)
    admin_headers = headers(context, admin)
    third_headers = headers(context, third)
    for user_headers, item_id in (
        (customer_headers, data.items[0].id),
        (admin_headers, data.items[1].id),
    ):
        assert (
            await context.client.post(
                f"{base}/items",
                headers=user_headers,
                json={"menu_item_id": str(item_id), "quantity": 2},
            )
        ).status_code == 200
    first = await context.client.post(
        f"{base}/checkout",
        headers=customer_headers,
        json={"order_id": "shared-key"},
    )
    assert first.status_code == 200 and first.json()["accepted"] is True
    assert len(context.restaurant.calls) == 1
    retry = await context.client.post(
        f"{base}/checkout",
        headers=customer_headers,
        json={"order_id": "shared-key"},
    )
    assert retry.json() == first.json()
    nonempty_foreign = await context.client.post(
        f"{base}/checkout",
        headers=admin_headers,
        json={"order_id": "shared-key"},
    )
    empty_foreign = await context.client.post(
        f"{base}/checkout",
        headers=third_headers,
        json={"order_id": "shared-key"},
    )
    wrong_branch = await context.client.post(
        f"/api/v1/branches/{other_branch.id}/cart/checkout",
        headers=customer_headers,
        json={"order_id": "shared-key"},
    )
    assert nonempty_foreign.status_code == empty_foreign.status_code == 404
    assert (
        nonempty_foreign.json()
        == empty_foreign.json()
        == {"detail": "Order not found"}
    )
    assert wrong_branch.status_code == 200
    assert wrong_branch.json() == {
        "accepted": False,
        "order_id": None,
        "restaurant_order_id": None,
        "reason": "Order ID was already used for another request",
    }
    assert len(context.restaurant.calls) == 1
    assert (await context.client.get(base, headers=admin_headers)).json()[
        "items"
    ][0]["quantity"] == 2
    assert (await context.client.get(base, headers=customer_headers)).json()[
        "items"
    ] == []
    async with context.factory() as uow:
        order = await uow.orders.orders.get_by_external_id(
            data.restaurant.id, "shared-key"
        )
        assert order.user_id == customer.id and order.branch_id == branch.id
        assert (
            await uow.session.scalar(
                select(func.count())
                .select_from(Order)
                .where(Order.restaurant_id == data.restaurant.id)
            )
            == 1
        )
        admin_cart = await uow.cart.carts.get_by_user_and_branch(
            admin.id, branch.id
        )
        assert admin_cart.items[0].quantity == 2
