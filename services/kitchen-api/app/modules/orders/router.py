from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.core.dependencies import get_order_service
from app.modules.auth.api.dependencies import require_permission
from app.modules.auth.permissions import Permission
from app.modules.auth.principal import Principal
from app.modules.auth.api.protected_responses import (
    NOT_FOUND_RESPONSE,
    PROTECTED_RESPONSES,
)
from app.modules.orders.schemas import (
    OrderDetailResponse,
    OrderSummaryResponse,
)
from app.modules.orders.service import OrderService

router = APIRouter(prefix="/api/v1/orders", tags=["orders"])


@router.get(
    "",
    response_model=list[OrderSummaryResponse],
    responses=PROTECTED_RESPONSES,
)
async def list_orders(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_permission(Permission.ORDER_READ)),
    service: OrderService = Depends(get_order_service),
) -> list[OrderSummaryResponse]:
    return await service.list_orders(principal.user_id, limit, offset)


@router.get(
    "/{order_id}",
    response_model=OrderDetailResponse,
    responses={**PROTECTED_RESPONSES, **NOT_FOUND_RESPONSE},
)
async def get_order_detail(
    order_id: UUID,
    principal: Principal = Depends(require_permission(Permission.ORDER_READ)),
    service: OrderService = Depends(get_order_service),
) -> OrderDetailResponse:
    return await service.get_order_detail(order_id, principal.user_id)
