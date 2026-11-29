from dataclasses import dataclass
from uuid import UUID

from app.modules.users.models.user import UserRole


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    session_id: UUID
    role: UserRole
