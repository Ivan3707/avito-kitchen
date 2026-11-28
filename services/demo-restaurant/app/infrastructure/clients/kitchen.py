import httpx
from pydantic import ValidationError

from app.modules.catalog.sync.errors import (
    KitchenCommunicationError,
    KitchenTimeoutError,
)
from app.modules.catalog.sync.schemas import SyncPayload, SyncResponse


class KitchenClient:
    def __init__(self, client: httpx.AsyncClient, base_url: str):
        self.client = client
        self.base_url = base_url.rstrip("/")

    async def sync_catalog(
        self,
        payload: SyncPayload,
    ) -> SyncResponse:
        try:
            response = await self.client.post(
                f"{self.base_url}/integration/v1/sync",
                json=payload.model_dump(mode="json"),
                timeout=5.0,
            )
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            raise KitchenTimeoutError from exc

        try:
            response.raise_for_status()
            result = response.json()
        except (httpx.HTTPStatusError, ValueError) as exc:
            raise KitchenCommunicationError from exc
        if not isinstance(result, dict):
            raise KitchenCommunicationError("Kitchen returned a non-object")
        try:
            return SyncResponse.model_validate(result)
        except ValidationError as exc:
            raise KitchenCommunicationError from exc
