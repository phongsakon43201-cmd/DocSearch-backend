from __future__ import annotations

import os

import httpx
import pytest

from docguru_backend.api import create_app
from docguru_backend.local_env import load_local_env


def test_local_env_loads_missing_values_without_overriding_existing_values(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "DATABASE_URL=postgresql://local/db\nOVERRIDE=from-file\n# ignored\nINVALID_LINE\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("OVERRIDE", "from-process")

    load_local_env(env_file)

    assert os.environ["DATABASE_URL"] == "postgresql://local/db"
    assert os.environ["OVERRIDE"] == "from-process"


@pytest.mark.asyncio
@pytest.mark.parametrize("secret", [None, "too-short"])
@pytest.mark.parametrize(
    ("method", "path", "payload", "headers"),
    [
        (
            "POST",
            "/v1/auth/signup",
            {"email": "new@example.test", "password": "password123"},
            {},
        ),
        (
            "POST",
            "/v1/auth/login",
            {"email": "new@example.test", "password": "password123"},
            {},
        ),
        (
            "GET",
            "/v1/auth/me",
            None,
            {"Authorization": "Bearer invalid-token"},
        ),
    ],
)
async def test_auth_endpoints_report_unavailable_when_token_secret_is_invalid(
    monkeypatch, secret, method, path, payload, headers
):
    if secret is None:
        monkeypatch.delenv("AUTH_TOKEN_SECRET", raising=False)
    else:
        monkeypatch.setenv("AUTH_TOKEN_SECRET", secret)
    app = create_app("postgresql://unused")
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.request(method, path, json=payload, headers=headers)

    assert response.status_code == 503
    assert response.json() == {"error": "AUTH_TOKEN_SECRET_UNAVAILABLE"}
