from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql.asyncpg import dialect as AsyncpgDialect

from app.core.errors import ResourceNotFoundError
from app.modules.orders.models.order import Order
from app.modules.orders.repositories.order import OrderRepository
from app.modules.orders.schemas import BusinessErrorCode
from app.modules.orders.service import OrderService

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]


def order(status="pending", owner=None):
    return SimpleNamespace(
        id=uuid4(),
        user_id=owner or uuid4(),
        restaurant_id=uuid4(),
        branch_id=uuid4(),
        status=status,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        items=[
            SimpleNamespace(
                menu_item_id=uuid4(),
                product_name="Old name",
                unit_price=125,
                quantity=2,
            ),
            SimpleNamespace(
                menu_item_id=uuid4(),
                product_name="Old price",
                unit_price=50,
                quantity=3,
            ),
        ],
        rejection_code=BusinessErrorCode.RESTAURANT_REJECTED.value
        if status == "rejected"
        else None,
        rejection_message="Restaurant rejected"
        if status == "rejected"
        else None,
        rejection_menu_item_external_id=None,
        rejection_old_price=None,
        rejection_current_price=None,
    )


class FakeOrders:
    def __init__(self, orders):
        self.orders = orders
        self.calls = []

    async def list_by_user(self, user_id, limit, offset):
        self.calls.append(("list", user_id, limit, offset))
        return self.orders[offset : offset + limit]

    async def get_by_id_and_user(self, order_id, user_id):
        self.calls.append(("detail", order_id, user_id))
        return next(
            (
                item
                for item in self.orders
                if item.id == order_id and item.user_id == user_id
            ),
            None,
        )


class FakeUow:
    def __init__(self, repository):
        self.orders = SimpleNamespace(orders=repository)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass


@pytest.mark.parametrize("status", ["pending", "confirmed", "rejected"])
async def test_history_uses_saved_item_snapshots_and_status(status):
    user_id = uuid4()
    saved = order(status, user_id)
    repository = FakeOrders([saved])
    service = OrderService(lambda: FakeUow(repository), None)
    summaries = await service.list_orders(user_id, 20, 0)
    detail = await service.get_order_detail(saved.id, user_id)
    assert summaries[0].total_price == 400
    assert detail.total_price == 400
    assert [(item.product_name, item.unit_price) for item in detail.items] == [
        ("Old name", 125),
        ("Old price", 50),
    ]
    assert detail.status == status
    assert (detail.reason is not None) == (status == "rejected")
    assert repository.calls == [
        ("list", user_id, 20, 0),
        ("detail", saved.id, user_id),
    ]
    assert "request_hash" not in detail.model_dump()


async def test_missing_and_foreign_detail_have_same_error():
    user_id = uuid4()
    saved = order(owner=uuid4())
    service = OrderService(lambda: FakeUow(FakeOrders([saved])), None)
    for order_id in (saved.id, uuid4()):
        with pytest.raises(ResourceNotFoundError, match="Order not found"):
            await service.get_order_detail(order_id, user_id)


@pytest.mark.parametrize("offset", [2**63, 10**100])
async def test_unrepresentable_offset_is_empty_without_database_call(offset):
    def forbidden():
        raise AssertionError("unrepresentable offset must not reach SQL")

    service = OrderService(forbidden, None)
    assert await service.list_orders(uuid4(), 20, offset) == []


async def test_asyncpg_offset_uses_bigint_parameter():
    statement = select(Order).limit(20).offset(2**31)
    sql = str(statement.compile(dialect=AsyncpgDialect()))
    assert "OFFSET $2::BIGINT" in sql


class CapturingSession:
    def __init__(self):
        self.statements = []

    async def execute(self, statement):
        self.statements.append(statement)
        return SimpleNamespace(
            scalars=lambda: SimpleNamespace(all=lambda: []),
            scalar_one_or_none=lambda: None,
        )


async def test_repository_filters_owner_in_sql_and_orders_stably():
    session = CapturingSession()
    repository = OrderRepository(session)
    user_id = uuid4()
    await repository.list_by_user(user_id, 20, 5)
    await repository.get_by_id_and_user(uuid4(), user_id)
    statements = [
        str(statement.compile(dialect=postgresql.dialect()))
        for statement in session.statements
    ]
    assert all("orders.user_id =" in sql for sql in statements)
    assert "ORDER BY orders.created_at DESC, orders.id DESC" in statements[0]
    assert "orders.id =" in statements[1]
