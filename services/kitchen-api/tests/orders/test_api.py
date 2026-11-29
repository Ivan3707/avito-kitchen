from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.dependencies import get_order_service
from app.infrastructure.unit_of_work import UnitOfWork
from app.modules.auth.dependencies import get_current_principal
from app.modules.auth.principal import Principal
from app.modules.catalog.sync.schemas import SyncPayload
from app.modules.catalog.sync.service import SyncService
from app.modules.orders.ports import RestaurantOrderCommand
from app.modules.orders.router import router
from app.modules.orders.schemas import (
    CreateOrderRequest,
    RestaurantOrderResponse,
)
from app.modules.orders.service import OrderService
from app.modules.users.models.user import User, UserRole

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_order_history_contract(test_session_factory):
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

    def factory():
        return UnitOfWork(test_session_factory)

    async with factory() as uow:
        await SyncService(factory).sync(uow, payload)
        user = uow.users.users.add(
            User(email=user_email, password_hash="test-password-hash")
        )
        other = uow.users.users.add(
            User(
                email=f"other-{uuid4()}@example.com",
                password_hash="test-password-hash",
            )
        )

    class FakeRestaurantClient:
        async def create_order(self, order: RestaurantOrderCommand):
            return RestaurantOrderResponse(
                accepted=True,
                restaurant_order_id=f"restaurant-{order.order_id}",
            )

    service = OrderService(factory, FakeRestaurantClient())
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
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_order_service] = lambda: service
    current = [user.id, UserRole.CUSTOMER]
    app.dependency_overrides[get_current_principal] = lambda: Principal(
        current[0], uuid4(), current[1]
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/api/v1/orders")
        detail = await client.get(f"/api/v1/orders/{created.order_id}")
        foreign = await client.get(f"/api/v1/orders/{other_created.order_id}")
        missing = await client.get(f"/api/v1/orders/{uuid4()}")
        empty_page = await client.get("/api/v1/orders?limit=1&offset=1")
        current[0], current[1] = other.id, UserRole.ADMIN
        admin_foreign = await client.get(f"/api/v1/orders/{created.order_id}")
        admin_list = await client.get("/api/v1/orders")
    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["id"] == str(created.order_id)
    assert response.json()[0]["total_price"] == 100
    assert detail.status_code == 200
    assert detail.json()["items"][0]["product_name"] == "Item"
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
    assert [row["id"] for row in admin_list.json()] == [
        str(other_created.order_id)
    ]
