from uuid import UUID

from fastapi import APIRouter, Depends

from app.core.dependencies import get_cart_service
from app.modules.auth.api.dependencies import require_permission
from app.modules.auth.permissions import Permission
from app.modules.auth.principal import Principal
from app.modules.auth.api.protected_responses import (
    CONFLICT_RESPONSE,
    NOT_FOUND_RESPONSE,
    PROTECTED_RESPONSES,
)
from app.modules.cart.schemas import (
    AddCartItemRequest,
    CartResponse,
    UpdateCartItemRequest,
)
from app.modules.cart.service import CartService

router = APIRouter(prefix="/api/v1", tags=["cart"])


@router.get(
    "/branches/{branch_id}/cart",
    response_model=CartResponse,
    responses=PROTECTED_RESPONSES,
)
async def get_cart(
    branch_id: UUID,
    principal: Principal = Depends(require_permission(Permission.CART_READ)),
    service: CartService = Depends(get_cart_service),
) -> CartResponse:
    return await service.get_cart_for_user(principal.user_id, branch_id)


@router.post(
    "/branches/{branch_id}/cart/items",
    response_model=CartResponse,
    responses={
        **PROTECTED_RESPONSES,
        **NOT_FOUND_RESPONSE,
        **CONFLICT_RESPONSE,
    },
)
async def add_cart_item(
    branch_id: UUID,
    request: AddCartItemRequest,
    principal: Principal = Depends(require_permission(Permission.CART_WRITE)),
    service: CartService = Depends(get_cart_service),
) -> CartResponse:
    return await service.add_item_for_user(
        principal.user_id, branch_id, request
    )


@router.patch(
    "/branches/{branch_id}/cart/items/{menu_item_id}",
    response_model=CartResponse,
    responses={**PROTECTED_RESPONSES, **NOT_FOUND_RESPONSE},
)
async def update_cart_item(
    branch_id: UUID,
    menu_item_id: UUID,
    request: UpdateCartItemRequest,
    principal: Principal = Depends(require_permission(Permission.CART_WRITE)),
    service: CartService = Depends(get_cart_service),
) -> CartResponse:
    return await service.update_item_for_user(
        principal.user_id, branch_id, menu_item_id, request
    )


@router.delete(
    "/branches/{branch_id}/cart/items/{menu_item_id}",
    response_model=CartResponse,
    responses={**PROTECTED_RESPONSES, **NOT_FOUND_RESPONSE},
)
async def remove_cart_item(
    branch_id: UUID,
    menu_item_id: UUID,
    principal: Principal = Depends(require_permission(Permission.CART_WRITE)),
    service: CartService = Depends(get_cart_service),
) -> CartResponse:
    return await service.remove_item_for_user(
        principal.user_id, branch_id, menu_item_id
    )
