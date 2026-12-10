from __future__ import annotations

import httpx


class EventStreamClient:
    def __init__(self, base_url: str, api_key: str, *, client: httpx.AsyncClient | None = None):
        self._base_url = base_url.rstrip("/")
        self._headers = {"X-API-Key": api_key}
        self._client = client

    def json_rpc_payload(self, tenant_id: str, question: str) -> dict:
        return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "search_knowledge_base",
            "arguments": {"tenant_id": tenant_id, "question": question},
        }}

    async def search(self, tenant_id: str, question: str) -> dict:
        if self._client is not None:
            response = await self._client.post("/mcp", json=self.json_rpc_payload(tenant_id, question), headers=self._headers)
        else:
            async with httpx.AsyncClient(base_url=self._base_url, headers=self._headers) as client:
                response = await client.post("/mcp", json=self.json_rpc_payload(tenant_id, question))
        response.raise_for_status()
        return response.json()
