from app.infrastructure.repositories.base import BaseRepository
from app.modules.auth.models.user_session import UserSession


class UserSessionRepository(BaseRepository[UserSession]):
    model = UserSession
