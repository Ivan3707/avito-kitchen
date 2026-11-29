from uuid import UUID

from fastapi import APIRouter, Depends

from app.core.dependencies import get_checkout_service
from app.modules.auth.dependencies import require_permission
from app.modules.auth.permissions import Permission
from app.modules.auth.principal import Principal
from app.modules.checkout.schemas import CheckoutRequest, CheckoutResponse
from app.modules.checkout.service import CheckoutService

router = APIRouter(prefix="/api/v1", tags=["cart"])


@router.post(
    "/branches/{branch_id}/cart/checkout", response_model=CheckoutResponse
)
async def checkout_cart(
    branch_id: UUID,
    request: CheckoutRequest,
    principal: Principal = Depends(
        require_permission(Permission.ORDER_CREATE)
    ),
    service: CheckoutService = Depends(get_checkout_service),
) -> CheckoutResponse:
    return await service.checkout(
        user_id=principal.user_id, branch_id=branch_id, request=request
    )
