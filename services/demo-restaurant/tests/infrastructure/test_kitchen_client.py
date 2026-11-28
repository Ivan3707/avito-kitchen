import json
from datetime import UTC, datetime
from uuid import UUID

import httpx
import pytest

from app.infrastructure.clients.kitchen import KitchenClient
from app.modules.catalog.sync.errors import (
    KitchenCommunicationError,
    KitchenTimeoutError,
)
from app.modules.catalog.sync.schemas import SyncPayload, SyncResponse

pytestmark = pytest.mark.unit

SNAPSHOT_ID = UUID("7e91d236-00bb-44a9-a01c-29a980ecebb4")
SNAPSHOT_JSON = {
    "snapshot_id": str(SNAPSHOT_ID),
    "schema_version": 3,
    "catalog_revision": 7,
    "generated_at": "2026-01-02T03:04:05Z",
    "restaurant": {
        "external_id": "restaurant-1",
        "name": "Restaurant",
        "description": None,
    },
    "branches": [
        {
            "external_id": "branch-1",
            "name": "Branch",
            "address": "Address",
            "is_active": True,
            "is_accepting_orders": True,
        },
    ],
    "menu": {
        "external_id": "menu-1",
        "name": "Menu",
        "items": [
            {
                "external_id": "item-2",
                "name": "Second",
                "description": "Special",
                "is_active": True,
            },
            {
                "external_id": "item-1",
                "name": "First",
                "description": None,
                "is_active": True,
            },
        ],
    },
    "availability": [
        {
            "branch_external_id": "branch-1",
            "items": [
                {
                    "menu_item_external_id": "item-2",
                    "is_available": True,
                    "price": 175,
                },
                {
                    "menu_item_external_id": "item-1",
                    "is_available": False,
                    "price": None,
                },
            ],
        },
    ],
}


@pytest.fixture
def snapshot() -> SyncPayload:
    return SyncPayload.model_validate(
        {
            **SNAPSHOT_JSON,
            "snapshot_id": SNAPSHOT_ID,
            "generated_at": datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
        }
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "reason"), [("updated", None), ("ignored", "STALE_SNAPSHOT")]
)
async def test_sync_preserves_wire_contract(snapshot, status, reason):
    def handle(request):
        assert request.method == "POST"
        assert request.url == "https://kitchen.example/integration/v1/sync"
        assert request.extensions["timeout"] == dict.fromkeys(
            ("connect", "read", "write", "pool"), 5.0
        )
        assert json.loads(request.content) == SNAPSHOT_JSON
        return httpx.Response(
            200,
            json={
                "status": status,
                "snapshot_id": str(SNAPSHOT_ID),
                "reason": reason,
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle)
    ) as http:
        result = await KitchenClient(
            http, "https://kitchen.example/"
        ).sync_catalog(snapshot)

    assert result == SyncResponse(
        status=status, snapshot_id=SNAPSHOT_ID, reason=reason
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("error_type", [httpx.ReadTimeout, httpx.ConnectError])
async def test_timeout_and_connect_failures(snapshot, error_type):
    def handle(request):
        raise error_type("Kitchen unavailable", request=request)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle)
    ) as http:
        with pytest.raises(KitchenTimeoutError) as error:
            await KitchenClient(http, "https://kitchen.example").sync_catalog(
                snapshot
            )

    assert isinstance(error.value.__cause__, error_type)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "body"),
    [
        (503, "{}"),
        (200, "{invalid"),
        (200, "[]"),
        (200, '{"status":"updated"}'),
    ],
    ids=["http-status", "invalid-json", "non-object", "invalid-schema"],
)
async def test_invalid_response_becomes_communication_error(
    snapshot, status_code, body
):
    def handle(request):
        return httpx.Response(status_code, content=body)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle)
    ) as http:
        with pytest.raises(KitchenCommunicationError):
            await KitchenClient(http, "https://kitchen.example").sync_catalog(
                snapshot
            )
