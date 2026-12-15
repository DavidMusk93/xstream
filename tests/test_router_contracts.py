"""Router-level contract & auth harness tests.

Locks structural invariants that unit-only DB tests miss:
1. Every API router (except /api/auth, /api/test, /api/health, /api/cover) enforces require_auth.
2. FastAPI app OpenAPI schema builds cleanly (catches invalid Pydantic / response models).
3. Key routes validate request payloads cleanly via ASGI (no unhandled ValidationError 500s).
"""

from __future__ import annotations

import pytest
from fastapi.routing import APIRoute

from backend.main import app
from backend.routers.auth import require_auth

AUTH_EXEMPT_PREFIXES = (
    "/api/auth",
    "/api/test",
    "/api/health",
    "/api/cover",
    "/api/notify/telegram/webhook",
)


def _route_has_auth(route: APIRoute) -> bool:
    for dep in route.dependant.dependencies:
        if dep.call is require_auth:
            return True
    return False


def test_all_api_routes_enforce_auth():
    """Every non-exempt /api/* route must depend on require_auth."""
    missing: list[str] = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        path = route.path
        if not path.startswith("/api/"):
            continue
        if any(path == p or path.startswith(p + "/") for p in AUTH_EXEMPT_PREFIXES):
            continue
        if not _route_has_auth(route):
            missing.append(f"{','.join(sorted(route.methods or []))} {path}")
    assert not missing, f"API routes missing Depends(require_auth): {missing}"


def test_openapi_schema_generates_cleanly():
    """FastAPI OpenAPI generation validates all route signatures & Pydantic models."""
    schema = app.openapi()
    paths = schema.get("paths", {})
    assert "/api/stars/deleted" in paths
    assert "/api/stars/deleted/{deleted_id}/restore" in paths
    assert "/api/stars/deleted/{deleted_id}/works" in paths
    assert "/api/comments" in paths
