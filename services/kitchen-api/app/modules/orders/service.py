import json
from hashlib import sha256
from uuid import UUID

from app.core.errors import ResourceNotFoundError
from app.infrastructure.unit_of_work import UnitOfWork, UowFactory
from app.modules.orders.errors import (
    RestaurantCommunicationError,
    RestaurantTimeoutError,
)
from app.modules.orders.models.order import Order
from app.modules.orders.models.order_item import OrderItemSnapshot
from app.modules.orders.ports import (
    RestaurantOrderCommand,
    RestaurantOrderGateway,
    RestaurantOrderItemCommand,
)
from app.modules.orders.schemas import (
    BusinessErrorCode,
    CreateOrderRequest,
    CreateOrderResponse,
    OrderDetailResponse,
    OrderHistoryItemResponse,
    OrderSummaryResponse,
    OrderValidationRequest,
    OrderValidationResponse,
    ValidationIssue,
)


class OrderService:
    def __init__(
        self,
        uow_factory: UowFactory,
        restaurant_client: RestaurantOrderGateway,
    ) -> None:
        self.uow_factory = uow_factory
        self.restaurant_client = restaurant_client

    async def list_orders(
        self, user_id: UUID, limit: int, offset: int
    ) -> list[OrderSummaryResponse]:
        if offset > 2**63 - 1:
            return []
        async with self.uow_factory() as uow:
            orders = await uow.orders.orders.list_by_user(
                user_id, limit, offset
            )
            return [self._summary(order) for order in orders]

    async def get_order_detail(
        self, order_id: UUID, user_id: UUID
    ) -> OrderDetailResponse:
        async with self.uow_factory() as uow:
            order = await uow.orders.orders.get_by_id_and_user(
                order_id, user_id
            )
            if order is None:
                raise ResourceNotFoundError("Order not found")
            summary = self._summary(order)
            reason = None
            if order.status == "rejected":
                reason = ValidationIssue(
                    code=BusinessErrorCode(order.rejection_code),
                    message=order.rejection_message,
                    menu_item_external_id=order.rejection_menu_item_external_id,
                    old_price=order.rejection_old_price,
                    current_price=order.rejection_current_price,
                )
            return OrderDetailResponse(
                **summary.model_dump(),
                updated_at=order.updated_at,
                items=[
                    OrderHistoryItemResponse(
                        menu_item_id=item.menu_item_id,
                        product_name=item.product_name,
                        unit_price=item.unit_price,
                        quantity=item.quantity,
                    )
                    for item in order.items
                ],
                reason=reason,
            )

    @staticmethod
    def _summary(order: Order) -> OrderSummaryResponse:
        return OrderSummaryResponse(
            id=order.id,
            restaurant_id=order.restaurant_id,
            branch_id=order.branch_id,
            status=order.status,
            total_price=sum(
                item.unit_price * item.quantity for item in order.items
            ),
            created_at=order.created_at,
        )

    async def validate(
        self, request: OrderValidationRequest
    ) -> OrderValidationResponse:
        async with self.uow_factory() as uow:
            return await self.validate_order(uow, request)

    async def validate_order(
        self,
        uow: UnitOfWork,
        request: OrderValidationRequest,
    ) -> OrderValidationResponse:
        restaurant = await uow.catalog.restaurants.get_by_external_id(
            request.restaurant_external_id
        )
        if restaurant is None:
            return self._invalid_branch()
        branch = await uow.catalog.restaurant_branches.get_by_restaurant_and_external_id(
            restaurant.id,
            request.branch_external_id,
        )
        if (
            branch is None
            or not branch.is_active
            or not branch.is_accepting_orders
        ):
            return self._invalid_branch()

        menu = await uow.catalog.menus.get_by_restaurant_id(restaurant.id)
        if menu is None:
            return OrderValidationResponse(
                valid=False,
                issues=[
                    ValidationIssue(
                        code=BusinessErrorCode.PRODUCT_NOT_FOUND,
                        message="Restaurant menu not found",
                        menu_item_external_id=request.items[
                            0
                        ].menu_item_external_id,
                    )
                ],
            )

        issues: list[ValidationIssue] = []
        for requested_item in request.items:
            menu_item = (
                await uow.catalog.menu_items.get_by_menu_and_external_id(
                    menu.id, requested_item.menu_item_external_id
                )
            )
            if menu_item is None:
                issues.append(
                    ValidationIssue(
                        code=BusinessErrorCode.PRODUCT_NOT_FOUND,
                        message="Product not found",
                        menu_item_external_id=requested_item.menu_item_external_id,
                    )
                )
                continue
            if not menu_item.is_active:
                issues.append(
                    ValidationIssue(
                        code=BusinessErrorCode.PRODUCT_UNAVAILABLE,
                        message="Product is unavailable",
                        menu_item_external_id=requested_item.menu_item_external_id,
                    )
                )
                continue
            relation = await uow.catalog.branch_menu_items.get_by_branch_and_menu_item(
                branch.id, menu_item.id
            )
            if (
                relation is None
                or not relation.is_available
                or relation.price is None
            ):
                issues.append(
                    ValidationIssue(
                        code=BusinessErrorCode.PRODUCT_UNAVAILABLE,
                        message="Product is unavailable in this branch",
                        menu_item_external_id=requested_item.menu_item_external_id,
                    )
                )
                continue
            if relation.price != requested_item.unit_price:
                issues.append(
                    ValidationIssue(
                        code=BusinessErrorCode.PRICE_CHANGED,
                        message="Product price has changed",
                        menu_item_external_id=requested_item.menu_item_external_id,
                        old_price=requested_item.unit_price,
                        current_price=relation.price,
                    )
                )
        return OrderValidationResponse(valid=not issues, issues=issues)

    async def create_order(
        self,
        request: CreateOrderRequest,
        user_id: UUID,
    ) -> CreateOrderResponse:
        request_hash = self._calculate_request_hash(request)
        async with self.uow_factory() as uow:
            restaurant = await uow.catalog.restaurants.get_by_external_id(
                request.restaurant_external_id
            )
            if restaurant is None:
                return self._rejected(
                    BusinessErrorCode.BRANCH_UNAVAILABLE,
                    "Restaurant or branch is unavailable",
                )
            await uow.orders.orders.lock_external_id(
                restaurant.id, request.order_id
            )
            existing = await uow.orders.orders.get_by_external_id_for_update(
                restaurant.id, request.order_id
            )
            if existing is not None:
                self.ensure_owner(existing, user_id)
                if existing.request_hash != request_hash:
                    return self._rejected(
                        BusinessErrorCode.ORDER_ID_CONFLICT,
                        "Order ID was already used for another request",
                    )
                if existing.status != "pending":
                    return self.stored_response(existing)
                local_order_id = existing.id
            else:
                validation = await self.validate_order(
                    uow,
                    OrderValidationRequest(
                        restaurant_external_id=request.restaurant_external_id,
                        branch_external_id=request.branch_external_id,
                        items=request.items,
                    ),
                )
                if not validation.valid:
                    return CreateOrderResponse(
                        accepted=False, reason=validation.issues[0]
                    )
                branch = await uow.catalog.restaurant_branches.get_by_restaurant_and_external_id(
                    restaurant.id, request.branch_external_id
                )
                menu = await uow.catalog.menus.get_by_restaurant_id(
                    restaurant.id
                )
                snapshots = []
                for requested_item in request.items:
                    menu_item = await uow.catalog.menu_items.get_by_menu_and_external_id(
                        menu.id, requested_item.menu_item_external_id
                    )
                    snapshots.append(
                        OrderItemSnapshot(
                            menu_item_id=menu_item.id,
                            product_name=menu_item.name,
                            unit_price=requested_item.unit_price,
                            quantity=requested_item.quantity,
                        )
                    )
                order = uow.orders.orders.add(
                    Order.create_pending(
                        user_id=user_id,
                        restaurant_id=restaurant.id,
                        branch_id=branch.id,
                        external_order_id=request.order_id,
                        request_hash=request_hash,
                        items=snapshots,
                    )
                )
                await uow.flush()
                local_order_id = order.id

        try:
            restaurant_response = await self.restaurant_client.create_order(
                RestaurantOrderCommand(
                    order_id=request.order_id,
                    branch_external_id=request.branch_external_id,
                    items=tuple(
                        RestaurantOrderItemCommand(
                            menu_item_external_id=item.menu_item_external_id,
                            quantity=item.quantity,
                            unit_price=item.unit_price,
                        )
                        for item in request.items
                    ),
                )
            )
        except (RestaurantTimeoutError, RestaurantCommunicationError):
            return self._rejected(
                BusinessErrorCode.RESTAURANT_TIMEOUT,
                "Restaurant result is unknown; retry with the same order_id",
            )

        async with self.uow_factory() as uow:
            restaurant = await uow.catalog.restaurants.get_by_external_id(
                request.restaurant_external_id
            )
            await uow.orders.orders.lock_external_id(
                restaurant.id, request.order_id
            )
            order = await uow.orders.orders.get_by_external_id_for_update(
                restaurant.id, request.order_id
            )
            self.ensure_owner(order, user_id)
            if order.status != "pending":
                return self.stored_response(order)
            if restaurant_response.accepted:
                order.confirm(restaurant_response.restaurant_order_id)
            else:
                issue = restaurant_response.reason
                order.reject(
                    code=issue.code.value,
                    message=issue.message,
                    menu_item_external_id=issue.menu_item_external_id,
                    old_price=issue.old_price,
                    current_price=issue.current_price,
                )
            result = self.stored_response(order)
            result.order_id = local_order_id
            return result

    @staticmethod
    def _invalid_branch() -> OrderValidationResponse:
        return OrderValidationResponse(
            valid=False,
            issues=[
                ValidationIssue(
                    code=BusinessErrorCode.BRANCH_UNAVAILABLE,
                    message="Branch is unavailable",
                )
            ],
        )

    @staticmethod
    def stored_response(order: Order) -> CreateOrderResponse:
        if order.status == "confirmed":
            return CreateOrderResponse(
                accepted=True,
                order_id=order.id,
                restaurant_order_id=order.restaurant_order_id,
            )
        if order.status == "rejected":
            return CreateOrderResponse(
                accepted=False,
                order_id=order.id,
                reason=ValidationIssue(
                    code=BusinessErrorCode(order.rejection_code),
                    message=order.rejection_message,
                    menu_item_external_id=(
                        order.rejection_menu_item_external_id
                    ),
                    old_price=order.rejection_old_price,
                    current_price=order.rejection_current_price,
                ),
            )
        raise RuntimeError("pending order has no final response")

    @staticmethod
    def ensure_owner(order: Order, user_id: UUID) -> None:
        if order.user_id != user_id:
            raise ResourceNotFoundError("Order not found")

    @staticmethod
    def _calculate_request_hash(request: CreateOrderRequest) -> str:
        canonical = json.dumps(
            request.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
        )
        return sha256(canonical.encode()).hexdigest()

    @staticmethod
    def _rejected(
        code: BusinessErrorCode, message: str
    ) -> CreateOrderResponse:
        return CreateOrderResponse(
            accepted=False,
            reason=ValidationIssue(code=code, message=message),
        )
