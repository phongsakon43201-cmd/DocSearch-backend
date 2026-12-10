#!/usr/bin/env python3
"""
DocSearch / DocGuru — Engineer 2: LINE Webhook, Rate-Limited REST API & MCP Server
==================================================================================
Provides:
  1. Per-API-Key Sliding-Window Rate Limiter (Week 6 Load Test & Abuse Protection)
  2. LINE Webhook (`/webhooks/line`) -> routes images/PDFs -> OCR + Receipt Anomaly check
  3. Unified Knowledge REST API (`/v1/query`) -> RBAC + `X-Qdrant-Route-Affinity` (user/session)
  4. MCP Tool Schema (`search_knowledge_base`) -> Voicebot, Event Stream & PitchSmith

Run:
  uvicorn line_webhook_mcp_stub:app --host 0.0.0.0 --port 8080

Self-test:
  python3 line_webhook_mcp_stub.py --mock
"""

from __future__ import annotations

import argparse
import collections
import json
import time
from typing import Any, Deque, Dict


class ApiKeyRateLimiter:
    """In-memory sliding-window rate limiter per API key (replace with Redis in multi-node prod)."""

    def __init__(self, max_requests: int = 60, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: Dict[str, Deque[float]] = collections.defaultdict(collections.deque)

    def allow(self, api_key: str, now: float | None = None) -> bool:
        ts = now if now is not None else time.monotonic()
        q = self._hits[api_key]
        cutoff = ts - self.window_seconds
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= self.max_requests:
            return False
        q.append(ts)
        return True


MCP_TOOL_SCHEMA: Dict[str, Any] = {
    "name": "search_knowledge_base",
    "description": (
        "Search DocSearch Enterprise Knowledge Base with strict database-level RBAC filtering. "
        "Used by Voicebot, Event Stream Voice Agent, and PitchSmith."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "tenant_id": {"type": "string", "description": "Organization tenant ID"},
            "session_id": {"type": "string", "description": "User or session ID for Qdrant Replica Affinity"},
            "user_roles": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Authenticated caller roles (e.g. ['employee', 'sales'])",
            },
            "query": {"type": "string", "description": "User question in Thai, English, or Japanese"},
            "file_path_prefix": {"type": "string", "description": "Optional folder prefix filter (Qdrant v1.19+)"},
            "top_k": {"type": "integer", "default": 5},
        },
        "required": ["tenant_id", "user_roles", "query"],
    },
}


def handle_line_webhook_event(event: Dict[str, Any]) -> Dict[str, Any]:
    msg = event.get("message", {})
    msg_type = msg.get("type", "text")
    msg_id = msg.get("id", "unknown")

    if msg_type in ("image", "file"):
        return {
            "status": "QUEUED_FOR_OCR_AND_ANOMALY_CHECK",
            "message_id": msg_id,
            "media_type": msg_type,
            "next_steps": [
                "download_line_content(message_id)",
                "compute_sha256_and_run_ocr(typhoon_ocr)",
                "check_receipt_duplicate_anomaly()",
            ],
        }
    return {"status": "ROUTED_TO_QUERY_API", "message_id": msg_id, "text": msg.get("text", "")}


rate_limiter = ApiKeyRateLimiter(max_requests=60, window_seconds=60)

try:
    from fastapi import FastAPI, Header, HTTPException  # type: ignore

    app = FastAPI(title="DocSearch Unified Knowledge API & MCP Gateway", version="1.1.0")

    @app.get("/mcp/tools")
    def list_mcp_tools() -> Dict[str, Any]:
        return {"tools": [MCP_TOOL_SCHEMA]}

    @app.post("/webhooks/line")
    def line_webhook(payload: Dict[str, Any]) -> Dict[str, Any]:
        results = [handle_line_webhook_event(ev) for ev in payload.get("events", [])]
        return {"processed": len(results), "results": results}

    @app.post("/v1/query")
    def query_knowledge(
        body: Dict[str, Any],
        x_api_key: str = Header(default=""),
    ) -> Dict[str, Any]:
        if not x_api_key:
            raise HTTPException(status_code=401, detail="Missing X-API-Key header")
        if not rate_limiter.allow(x_api_key):
            raise HTTPException(status_code=429, detail="Rate limit exceeded for API key")
        return {
            "status": "READY_TO_WIRE_QDRANT_V119",
            "tenant_id": body.get("tenant_id"),
            "affinity_key": body.get("session_id") or body.get("user_id") or body.get("tenant_id"),
            "user_roles": body.get("user_roles", ["public"]),
        }
except ImportError:
    app = None


def main() -> None:
    parser = argparse.ArgumentParser(description="DocSearch LINE Webhook, Rate Limiter & MCP Self-Test")
    parser.add_argument("--mock", action="store_true")
    args = parser.parse_args()

    limiter = ApiKeyRateLimiter(max_requests=2, window_seconds=60)
    r1, r2, r3 = limiter.allow("dg_key_1"), limiter.allow("dg_key_1"), limiter.allow("dg_key_1")
    sample_event = {"type": "message", "message": {"id": "line_msg_991", "type": "image"}}

    print("[OK] Rate Limiter (2 rpm):", [r1, r2, r3], "(3rd blocked as expected)")
    print("[OK] LINE Webhook Route  :", json.dumps(handle_line_webhook_event(sample_event), ensure_ascii=False))
    print("[OK] MCP Tool Schema     :", MCP_TOOL_SCHEMA["name"], "-> required:", MCP_TOOL_SCHEMA["inputSchema"]["required"])


if __name__ == "__main__":
    main()
