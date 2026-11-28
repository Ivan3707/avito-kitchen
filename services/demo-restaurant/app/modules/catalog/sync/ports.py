from typing import Protocol

from app.modules.catalog.sync.schemas import SyncPayload, SyncResponse


class KitchenSyncGateway(Protocol):
    async def sync_catalog(self, payload: SyncPayload) -> SyncResponse: ...
