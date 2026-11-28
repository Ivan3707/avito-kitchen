from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.modules.catalog.models.branch_menu_item import BranchMenuItem
from app.modules.catalog.models.menu_item import MenuItem
from app.modules.catalog.models.restaurant_branch import RestaurantBranch
from app.modules.catalog.sync import service as sync_module
from app.modules.catalog.sync.schemas import SyncPayload, SyncResponse
from app.modules.catalog.sync.service import CatalogSyncService

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_sync_forwards_snapshot_after_uow_exit(monkeypatch) -> None:
    events = []
    session_factory = object()
    result = SyncResponse(status="updated", snapshot_id=uuid4())

    class FakeUow:
        def __init__(self, factory, *, isolation_level):
            assert factory is session_factory
            assert isolation_level == "REPEATABLE READ"
            self.catalog = SimpleNamespace(
                restaurant_branches=SimpleNamespace(
                    get_all=AsyncMock(return_value=[])
                ),
                menu_items=SimpleNamespace(get_all=AsyncMock(return_value=[])),
                branch_menu_items=SimpleNamespace(
                    get_all=AsyncMock(return_value=[])
                ),
                catalog_state=SimpleNamespace(
                    get_current=AsyncMock(
                        return_value=SimpleNamespace(
                            catalog_revision=11,
                            restaurant_name="Restaurant",
                            restaurant_description=None,
                            menu_name="Menu",
                        )
                    ),
                ),
            )

        async def __aenter__(self):
            events.append("enter")
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            assert exc_type is None
            events.append("exit")

    async def send(payload: SyncPayload) -> SyncResponse:
        assert isinstance(payload, SyncPayload)
        assert payload.catalog_revision == 11
        assert payload.schema_version == 3
        events.append("send")
        return result

    monkeypatch.setattr(sync_module, "UnitOfWork", FakeUow)
    gateway = SimpleNamespace(sync_catalog=AsyncMock(side_effect=send))
    response = await CatalogSyncService(session_factory, gateway).sync()

    assert events == ["enter", "exit", "send"]
    assert response is result


def test_snapshot_contains_branch_specific_prices() -> None:
    first_branch = RestaurantBranch(
        id=uuid4(),
        external_id="branch-1",
        name="First",
        address="Address 1",
        is_active=True,
        is_accepting_orders=True,
        branch_version=1,
    )
    second_branch = RestaurantBranch(
        id=uuid4(),
        external_id="branch-2",
        name="Second",
        address="Address 2",
        is_active=True,
        is_accepting_orders=True,
        branch_version=1,
    )
    item = MenuItem(
        id=uuid4(),
        external_id="item-1",
        name="Item",
        description=None,
        is_active=True,
    )
    relations = [
        BranchMenuItem(
            branch_id=first_branch.id,
            menu_item_id=item.id,
            is_available=True,
            price=100,
        ),
        BranchMenuItem(
            branch_id=second_branch.id,
            menu_item_id=item.id,
            is_available=True,
            price=175,
        ),
    ]

    availability = CatalogSyncService._build_availability(
        [first_branch, second_branch], [item], relations
    )

    assert availability[0].items[0].price == 100
    assert availability[1].items[0].price == 175


def test_snapshot_marks_missing_branch_item_relation_unavailable() -> None:
    branch = RestaurantBranch(
        id=uuid4(),
        external_id="branch-1",
        name="Branch",
        address="Address",
        is_active=True,
        is_accepting_orders=True,
        branch_version=1,
    )
    item = MenuItem(
        id=uuid4(),
        external_id="item-1",
        name="Item",
        description=None,
        is_active=True,
    )

    availability = CatalogSyncService._build_availability([branch], [item], [])

    assert availability[0].items[0].price is None
    assert availability[0].items[0].is_available is False
