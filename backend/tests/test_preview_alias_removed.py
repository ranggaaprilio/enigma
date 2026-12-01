"""Plan 10 A7: preview aliases are gone. Only the rotating capability host form remains, so
an alias-shaped host (including the old `editor-<12 hex>` family) is refused exactly like an
unknown capability: before any database access, with no cookie set and no upstream call."""

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.router import api_router
from app.core.config import Settings, removed_setting_names
from app.preview_proxy import PreviewProxyResolver, create_preview_proxy_app
from app.services.env_templates import EnvTemplateError, ServiceRef, TemplateContext, substitute

BASE_URL = "http://localhost:8001"
UNKNOWN_CAPABILITY_HOST = f"{'a' * 63}.localhost:8001"
ALIAS_SHAPED_HOSTS = [
    "demo-api-a1b2c3.localhost:8001",
    "editor-0123456789ab.localhost:8001",
]
ALIAS_SETTINGS = [
    "PREVIEW_ALIAS_COOKIE_NAME",
    "PREVIEW_ALIAS_COOKIE_TTL_SECONDS",
    "PREVIEW_ALIAS_GRANT_MAX_LIFETIME_SECONDS",
    "PREVIEW_ALIAS_CAPABILITY_QUERY_PARAM",
    "PREVIEW_ALIAS_STRICT_ORIGIN",
]


def _no_database():
    raise AssertionError("an alias-shaped host must be refused before any database access")


class _NoRuntime:
    async def preview_link(self, *_args, **_kwargs):
        raise AssertionError("an alias-shaped host must never reach the sandbox")

    async def close(self) -> None:
        return None


def _app(upstream_calls: list[str]):
    settings = Settings(preview_proxy_base_url=BASE_URL)

    def handler(request: httpx.Request) -> httpx.Response:
        upstream_calls.append(str(request.url))
        return httpx.Response(200)

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    app = create_preview_proxy_app(
        settings=settings,
        resolver=PreviewProxyResolver(settings, session_factory=_no_database),
        runtime=_NoRuntime(),  # type: ignore[arg-type]
        http_client=http_client,
    )
    return app, http_client


@pytest.mark.parametrize("host", ALIAS_SHAPED_HOSTS)
def test_an_alias_shaped_host_is_refused_like_an_unknown_capability(host):
    upstream_calls: list[str] = []
    app, http_client = _app(upstream_calls)

    with TestClient(app, base_url=f"http://{UNKNOWN_CAPABILITY_HOST}") as client:
        unknown = client.get("/")
    with TestClient(app, base_url=f"http://{host}") as client:
        # A leftover grant cookie and capability query parameter change nothing.
        client.cookies.set("enigma_preview_alias", "leftover-grant")
        response = client.get("/?__enigma_cap=anything")
        preflight = client.options(
            "/api", headers={"origin": "http://x", "access-control-request-method": "POST"}
        )

    asyncio.run(http_client.aclose())
    assert response.status_code == 404
    assert response.content == unknown.content
    assert "set-cookie" not in {k.lower() for k in response.headers.keys()}
    assert preflight.status_code == 404
    assert upstream_calls == []


@pytest.mark.parametrize("host", ALIAS_SHAPED_HOSTS)
def test_an_alias_shaped_host_websocket_is_refused(host):
    app, http_client = _app([])

    with TestClient(app, base_url=f"http://{host}") as client:
        client.cookies.set("enigma_preview_alias", "leftover-grant")
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws", headers={"host": host}):
                pass
    asyncio.run(http_client.aclose())


def test_stale_alias_settings_are_reported_not_fatal() -> None:
    environ = {name: "1" for name in ALIAS_SETTINGS} | {"PATH": "/bin"}
    assert removed_setting_names(environ, env_file=None) == ALIAS_SETTINGS
    fields = type(Settings()).model_fields
    assert not any(name.startswith("preview_alias_") for name in fields)


def test_no_alias_route_is_mounted() -> None:
    paths = [getattr(route, "path", "") for route in api_router.routes]
    assert not [path for path in paths if "/aliases" in path]


@pytest.mark.parametrize("function", ["ENIGMA_PREVIEW_URL", "ENIGMA_PREVIEW_HOST"])
def test_a_preview_url_template_is_refused_and_names_the_replacement(function):
    ref = ServiceRef(
        service_id="s1",
        custom_command_id=None,
        name="API",
        role="dev",
        status="running",
        running_port=8000,
        declared_port=8000,
        is_builtin=False,
    )
    context = TemplateContext(workspace_id="w1", branch="main", services=(ref,))
    with pytest.raises(EnvTemplateError) as exc_info:
        substitute({"API_BASE": f"${{{function}:API}}"}, context, strict=True)
    error = exc_info.value
    assert error.reason == "removed_function"
    assert "${ENIGMA_SERVICE_URL:API}" in error.message
