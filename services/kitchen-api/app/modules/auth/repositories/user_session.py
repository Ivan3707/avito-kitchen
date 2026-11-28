from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update

from app.infrastructure.repositories.base import BaseRepository
from app.modules.auth.models.user_session import UserSession


class UserSessionRepository(BaseRepository[UserSession]):
    model = UserSession

    async def get_by_id_for_update(
        self, session_id: UUID
    ) -> UserSession | None:
        result = await self.session.execute(
            select(UserSession)
            .where(UserSession.id == session_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def revoke_active_for_user(
        self, user_id: UUID, now: datetime
    ) -> None:
        """Use inside the caller's UoW after locking the User row."""
        await self.session.execute(
            update(UserSession)
            .where(
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > now,
            )
            .values(revoked_at=now)
        )
