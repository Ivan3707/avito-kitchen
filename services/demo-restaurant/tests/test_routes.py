from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.dependencies import get_catalog_sync_service, get_order_service
from app.infrastructure.clients.kitchen import KitchenClient
from app.main import app
from app.modules.catalog.sync.schemas import SyncPayload, SyncResponse
from app.modules.catalog.sync.service import CatalogSyncService
from app.modules.orders.schemas import RestaurantOrderResponse

pytestmark = pytest.mark.contract


def test_module_routes_dispatch_through_dependencies() -> None:
    class SyncService:
        async def sync(self):
            return SyncResponse(status="updated", snapshot_id=uuid4())

    class OrderService:
        async def create_order(self, order):
            assert order.order_id == "order-1"
            return RestaurantOrderResponse(
                accepted=True, restaurant_order_id=uuid4()
            )

    app.dependency_overrides[get_catalog_sync_service] = lambda: SyncService()
    app.dependency_overrides[get_order_service] = lambda: OrderService()
    try:
        with TestClient(app) as client:
            sync = client.post("/sync")
            order = client.post(
                "/orders",
                json={
                    "order_id": "order-1",
                    "branch_external_id": "branch-1",
                    "items": [
                        {
                            "menu_item_external_id": "item-1",
                            "quantity": 1,
                            "unit_price": 100,
                        }
                    ],
                },
            )
        assert sync.status_code == 200
        assert sync.json()["status"] == "updated"
        assert order.status_code == 200
        assert order.json()["accepted"] is True
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "status", "detail"),
    [
        ("timeout", 504, "Kitchen synchronization timed out"),
        ("http-status", 502, "Kitchen synchronization failed"),
        ("invalid-schema", 502, "Kitchen synchronization failed"),
    ],
)
async def test_sync_route_maps_kitchen_failures(
    monkeypatch, failure, status, detail
):
    payload = SyncPayload(
        snapshot_id=uuid4(),
        schema_version=3,
        catalog_revision=0,
        generated_at=datetime.now(UTC),
        restaurant={
            "external_id": "restaurant-1",
            "name": "Restaurant",
            "description": None,
        },
        branches=[],
        menu={"external_id": "menu-1", "name": "Menu", "items": []},
        availability=[],
    )

    def handle(request):
        if failure == "timeout":
            raise httpx.ReadTimeout("Kitchen took too long", request=request)
        if failure == "http-status":
            return httpx.Response(503)
        return httpx.Response(200, json={"status": "updated"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle)
    ) as kitchen_http:
        service = CatalogSyncService(
            None, KitchenClient(kitchen_http, "https://kitchen.example")
        )
        monkeypatch.setattr(
            service, "build_sync_payload", AsyncMock(return_value=payload)
        )
        monkeypatch.setitem(
            app.dependency_overrides, get_catalog_sync_service, lambda: service
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://restaurant.test",
        ) as client:
            response = await client.post("/sync")

    assert response.status_code == status
    assert response.json() == {"detail": detail}
