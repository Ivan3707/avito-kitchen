from enum import StrEnum

from app.modules.auth.principal import Principal
from app.modules.users.models.user import UserRole


class Permission(StrEnum):
    CART_READ = "cart:read"
    CART_WRITE = "cart:write"
    ORDER_CREATE = "orders:create"
    ORDER_READ = "orders:read"


_USER_PERMISSIONS = frozenset(
    {
        Permission.CART_READ,
        Permission.CART_WRITE,
        Permission.ORDER_CREATE,
        Permission.ORDER_READ,
    }
)
ROLE_PERMISSIONS: dict[UserRole, frozenset[Permission]] = {
    UserRole.CUSTOMER: _USER_PERMISSIONS,
    UserRole.ADMIN: _USER_PERMISSIONS,
}


def has_permission(principal: Principal, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS.get(principal.role, frozenset())
