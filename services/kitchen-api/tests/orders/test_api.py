from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select, update

from app.modules.catalog.models.branch_menu_item import BranchMenuItem
from app.modules.catalog.models.menu_item import MenuItem
from app.modules.catalog.sync.schemas import SyncPayload
from app.modules.catalog.sync.service import SyncService
from app.modules.orders.errors import RestaurantTimeoutError
from app.modules.orders.models.order import Order
from app.modules.orders.schemas import (
    BusinessErrorCode,
    CreateOrderRequest,
    RestaurantOrderResponse,
    ValidationIssue,
)
from app.modules.users.models.user import User, UserRole

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_order_history_contract(protected_app_client):
    context = protected_app_client
    restaurant_id = f"restaurant-{uuid4()}"
    branch_id = f"branch-{uuid4()}"
    user_email = f"customer-{uuid4()}@example.com"
    payload = SyncPayload.model_validate(
        {
            "snapshot_id": uuid4(),
            "schema_version": 3,
            "catalog_revision": 0,
            "generated_at": datetime.now(UTC),
            "restaurant": {
                "external_id": restaurant_id,
                "name": "Restaurant",
                "description": None,
            },
            "branches": [
                {
                    "external_id": branch_id,
                    "name": "Branch",
                    "address": "Address",
                    "is_active": True,
                    "is_accepting_orders": True,
                }
            ],
            "menu": {
                "external_id": "menu-1",
                "name": "Menu",
                "items": [
                    {
                        "external_id": "item-1",
                        "name": "Item",
                        "description": None,
                        "is_active": True,
                    }
                ],
            },
            "availability": [
                {
                    "branch_external_id": branch_id,
                    "items": [
                        {
                            "menu_item_external_id": "item-1",
                            "is_available": True,
                            "price": 100,
                        }
                    ],
                }
            ],
        }
    )

    factory = context.factory

    async with factory() as uow:
        await SyncService(factory).sync(uow, payload)
        user = uow.users.users.add(
            User(
                email=user_email,
                password_hash="test-password-hash",
                email_verified_at=datetime.now(UTC),
            )
        )
        other = uow.users.users.add(
            User(
                email=f"other-{uuid4()}@example.com",
                password_hash="test-password-hash",
                email_verified_at=datetime.now(UTC),
                role=UserRole.ADMIN,
            )
        )
        empty_user = uow.users.users.add(
            User(
                email=f"empty-{uuid4()}@example.com",
                password_hash="test-password-hash",
                email_verified_at=datetime.now(UTC),
            )
        )

    service = context.order_service
    created = await service.create_order(
        CreateOrderRequest(
            order_id="order-1",
            restaurant_external_id=restaurant_id,
            branch_external_id=branch_id,
            items=[
                {
                    "menu_item_external_id": "item-1",
                    "quantity": 1,
                    "unit_price": 100,
                }
            ],
        ),
        user.id,
    )
    other_created = await service.create_order(
        CreateOrderRequest(
            order_id="order-2",
            restaurant_external_id=restaurant_id,
            branch_external_id=branch_id,
            items=[
                {
                    "menu_item_external_id": "item-1",
                    "quantity": 2,
                    "unit_price": 100,
                }
            ],
        ),
        other.id,
    )
    context.restaurant.result = RestaurantOrderResponse(
        accepted=False,
        reason=ValidationIssue(
            code=BusinessErrorCode.RESTAURANT_REJECTED,
            message="Restaurant rejected",
        ),
    )
    rejected = await service.create_order(
        CreateOrderRequest(
            order_id="order-3",
            restaurant_external_id=restaurant_id,
            branch_external_id=branch_id,
            items=[
                {
                    "menu_item_external_id": "item-1",
                    "quantity": 3,
                    "unit_price": 100,
                }
            ],
        ),
        user.id,
    )
    context.restaurant.result = RestaurantTimeoutError()
    await service.create_order(
        CreateOrderRequest(
            order_id="order-4",
            restaurant_external_id=restaurant_id,
            branch_external_id=branch_id,
            items=[
                {
                    "menu_item_external_id": "item-1",
                    "quantity": 1,
                    "unit_price": 100,
                }
            ],
        ),
        user.id,
    )
    context.restaurant.result = None
    async with factory() as uow:
        restaurant = await uow.catalog.restaurants.get_by_external_id(
            restaurant_id
        )
        pending = await uow.orders.orders.get_by_external_id(
            restaurant.id, "order-4"
        )
        menu = await uow.catalog.menus.get_by_restaurant_id(restaurant.id)
        item = await uow.catalog.menu_items.get_by_menu_and_external_id(
            menu.id, "item-1"
        )
        await uow.session.execute(
            update(MenuItem)
            .where(MenuItem.id == item.id)
            .values(name="New name")
        )
        await uow.session.execute(
            update(BranchMenuItem)
            .where(BranchMenuItem.menu_item_id == item.id)
            .values(price=999)
        )
        shared_time = datetime.now(UTC) + timedelta(days=1)
        await uow.session.execute(
            update(Order)
            .where(Order.id.in_([created.order_id, rejected.order_id]))
            .values(created_at=shared_time)
        )
    async with factory() as uow:
        assert (
            await uow.session.scalar(
                select(MenuItem.name).where(MenuItem.id == item.id)
            )
            == "New name"
        )
        assert (
            await uow.session.scalar(
                select(BranchMenuItem.price).where(
                    BranchMenuItem.menu_item_id == item.id
                )
            )
            == 999
        )
    user_headers = {
        "Authorization": f"Bearer {context.jwt.create_access_token(user.id, uuid4(), UserRole.CUSTOMER)}"
    }
    admin_headers = {
        "Authorization": f"Bearer {context.jwt.create_access_token(other.id, uuid4(), UserRole.ADMIN)}"
    }
    client = context.client
    response = await client.get("/api/v1/orders", headers=user_headers)
    detail = await client.get(
        f"/api/v1/orders/{created.order_id}", headers=user_headers
    )
    rejected_detail = await client.get(
        f"/api/v1/orders/{rejected.order_id}", headers=user_headers
    )
    pending_detail = await client.get(
        f"/api/v1/orders/{pending.id}", headers=user_headers
    )
    foreign = await client.get(
        f"/api/v1/orders/{other_created.order_id}", headers=user_headers
    )
    missing = await client.get(
        f"/api/v1/orders/{uuid4()}", headers=user_headers
    )
    empty_page = await client.get(
        "/api/v1/orders?limit=1&offset=99", headers=user_headers
    )
    first_page = await client.get(
        "/api/v1/orders?limit=1", headers=user_headers
    )
    second_page = await client.get(
        "/api/v1/orders?limit=1&offset=1", headers=user_headers
    )
    admin_foreign = await client.get(
        f"/api/v1/orders/{created.order_id}", headers=admin_headers
    )
    admin_list = await client.get("/api/v1/orders", headers=admin_headers)
    empty_list = await client.get(
        "/api/v1/orders",
        headers={
            "Authorization": f"Bearer {context.jwt.create_access_token(empty_user.id, uuid4(), UserRole.CUSTOMER)}"
        },
    )
    assert response.status_code == 200
    assert len(response.json()) == 3
    assert {row["status"] for row in response.json()} == {
        "confirmed",
        "rejected",
        "pending",
    }
    assert [row["id"] for row in response.json()[:2]] == [
        str(item)
        for item in sorted([created.order_id, rejected.order_id], reverse=True)
    ]
    assert first_page.json() + second_page.json() == response.json()[:2]
    assert detail.status_code == 200
    assert detail.json()["items"][0]["product_name"] == "Item"
    assert detail.json()["items"][0]["unit_price"] == 100
    assert detail.json()["total_price"] == 100
    assert rejected_detail.json()["reason"]["code"] == "RESTAURANT_REJECTED"
    assert rejected_detail.json()["total_price"] == 300
    assert pending_detail.json()["reason"] is None
    assert pending_detail.json()["total_price"] == 100
    assert (
        foreign.status_code
        == missing.status_code
        == admin_foreign.status_code
        == 404
    )
    assert (
        foreign.json()
        == missing.json()
        == admin_foreign.json()
        == {"detail": "Order not found"}
    )
    assert empty_page.json() == []
    assert empty_list.status_code == 200 and empty_list.json() == []
    assert [row["id"] for row in admin_list.json()] == [
        str(other_created.order_id)
    ]
