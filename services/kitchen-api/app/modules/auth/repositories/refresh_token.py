from app.infrastructure.repositories.base import BaseRepository
from app.modules.auth.models.refresh_token import RefreshToken


class RefreshTokenRepository(BaseRepository[RefreshToken]):
    model = RefreshToken
