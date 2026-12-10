from __future__ import annotations

import json
from typing import Any


TOOLS = [{
    "name": "search_knowledge_base",
    "description": "Search tenant-authorized knowledge base documents.",
    "inputSchema": {
        "type": "object",
        "required": ["tenant_id", "question"],
        "properties": {
            "tenant_id": {"type": "string"},
            "question": {"type": "string"},
            "user_id": {"type": "string"},
            "session_id": {"type": "string"},
            "file_path_prefix": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
        },
    },
}]


def list_tools() -> dict[str, list[dict[str, Any]]]:
    return {"tools": TOOLS}


async def call_tool(query_service, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name != "search_knowledge_base":
        raise ValueError("UNKNOWN_TOOL")
    tenant_id = arguments.get("tenant_id")
    question = arguments.get("question")
    if not isinstance(tenant_id, str) or not tenant_id or not isinstance(question, str) or not question:
        raise ValueError("INVALID_ARGUMENTS")
    limit = arguments.get("limit", 10)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("INVALID_ARGUMENTS")
    for field in ("user_id", "session_id", "file_path_prefix"):
        value = arguments.get(field)
        if value is not None and not isinstance(value, str):
            raise ValueError("INVALID_ARGUMENTS")
    result = await query_service.query(
        tenant_id=tenant_id,
        question=question,
        user_id=arguments.get("user_id"),
        session_id=arguments.get("session_id"),
        # MCP clients do not provide trusted role claims; until identity-to-role
        # mapping exists, QueryService sees the least-privileged role set.
        user_roles=(),
        file_path_prefix=arguments.get("file_path_prefix"),
        limit=limit,
    )
    return {
        "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
        "structuredContent": result,
        "isError": False,
    }
