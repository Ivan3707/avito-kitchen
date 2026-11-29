from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import selectinload

from app.infrastructure.repositories.base import BaseRepository
from app.modules.orders.models.order import Order


class OrderRepository(BaseRepository[Order]):
    model = Order

    async def list_by_user(
        self, user_id: UUID, limit: int, offset: int
    ) -> list[Order]:
        result = await self.session.execute(
            select(Order)
            .options(selectinload(Order.items))
            .where(Order.user_id == user_id)
            .order_by(Order.created_at.desc(), Order.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all())

    async def get_by_id_and_user(
        self, order_id: UUID, user_id: UUID
    ) -> Order | None:
        result = await self.session.execute(
            select(Order)
            .options(selectinload(Order.items))
            .where(Order.id == order_id, Order.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def get_with_items(self, order_id: UUID) -> Order | None:
        result = await self.session.execute(
            select(self.model)
            .options(selectinload(Order.items))
            .where(self.model.id == order_id)
        )
        return result.scalar_one_or_none()

    async def lock_external_id(
        self,
        restaurant_id: UUID,
        external_order_id: str,
    ) -> None:
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"kitchen-order:{restaurant_id}:{external_order_id}"},
        )

    async def get_by_external_id(
        self,
        restaurant_id: UUID,
        external_order_id: str,
    ) -> Order | None:
        result = await self.session.execute(
            select(self.model).where(
                self.model.restaurant_id == restaurant_id,
                self.model.external_order_id == external_order_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_by_external_id_for_update(
        self,
        restaurant_id: UUID,
        external_order_id: str,
    ) -> Order | None:
        result = await self.session.execute(
            select(self.model)
            .options(selectinload(Order.items))
            .where(
                self.model.restaurant_id == restaurant_id,
                self.model.external_order_id == external_order_id,
            )
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def get_by_restaurant_order_id(
        self,
        restaurant_id: UUID,
        restaurant_order_id: str,
    ) -> Order | None:
        result = await self.session.execute(
            select(self.model).where(
                self.model.restaurant_id == restaurant_id,
                self.model.restaurant_order_id == restaurant_order_id,
            )
        )
        return result.scalar_one_or_none()
