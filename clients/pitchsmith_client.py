from __future__ import annotations

import httpx


class PitchSmithClient:
    def __init__(self, base_url: str, api_key: str, *, client: httpx.AsyncClient | None = None):
        self._base_url = base_url.rstrip("/")
        self._headers = {"X-API-Key": api_key}
        self._client = client

    def tools_url(self, tenant_id: str) -> str:
        return f"{self._base_url}/mcp/tools?tenant_id={tenant_id}"

    async def tools(self, tenant_id: str) -> dict:
        if self._client is not None:
            response = await self._client.get(f"/mcp/tools?tenant_id={tenant_id}", headers=self._headers)
        else:
            async with httpx.AsyncClient(headers=self._headers) as client:
                response = await client.get(self.tools_url(tenant_id))
        response.raise_for_status()
        return response.json()
