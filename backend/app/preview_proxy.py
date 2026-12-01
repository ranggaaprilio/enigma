import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

import httpx
from fastapi import FastAPI, HTTPException, Request, WebSocket, status
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from starlette.background import BackgroundTask
from websockets.asyncio.client import connect as ws_connect

from app.core.config import Settings, get_settings
from app.core.lifecycle import RETRY_AFTER_SECONDS, AppLifecycle, install_sigterm_drain
from app.core.logging import configure_logging
from app.core.metrics import (
    metrics_token_authorized,
    preview_proxy_active_websockets,
    preview_proxy_requests_total,
    preview_proxy_upstream_errors_total,
)
from app.db.session import async_session_maker, engine
from app.models import (
    PreviewSession,
    User,
    Workspace,
)
from app.services.preview_capability import (
    InvalidPreviewCapabilityError,
    capability_from_host,
    decode_preview_capability,
    proxy_host_label,
)
from app.services.sandbox import (
    RuntimePreviewLink,
    SandboxRuntime,
    SandboxRuntimeError,
    get_sandbox_runtime,
)
from app.services.sandbox.availability import PROVIDERS, check_runtime

HTTP_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]
HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}
REQUEST_HEADERS_TO_STRIP = HOP_BY_HOP_HEADERS | {
    "accept-encoding",
    "host",
    # The proxy sets its own; forwarding the client's too would let it poison the host an
    # upstream app builds absolute URLs from (it would see "evil.example, <real host>").
    "x-forwarded-host",
    "x-daytona-preview-token",
    "x-daytona-skip-preview-warning",
    # OpenSandbox's execd token: the proxy adds the sandbox's own; a visitor's never passes.
    "x-execd-access-token",
}
WEBSOCKET_HEADERS_TO_STRIP = REQUEST_HEADERS_TO_STRIP | {
    "origin",
    "sec-websocket-accept",
    "sec-websocket-extensions",
    "sec-websocket-key",
    "sec-websocket-protocol",
    "sec-websocket-version",
}


@dataclass(frozen=True)
class PreviewProxyTarget:
    preview_session: PreviewSession
    workspace: Workspace


class PreviewUpstreamUnavailableError(Exception):
    """The sandbox's preview endpoint could not be reached (connect/read failure) -- typically
    a sandbox still waking from auto-stop."""


class PreviewProxyResolver:
    def __init__(
        self,
        settings: Settings,
        session_factory: Callable[[], Any] = async_session_maker,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory

    async def resolve(self, host: str) -> PreviewProxyTarget:
        capability_value = capability_from_host(
            host,
            base_url=self.settings.preview_proxy_base_url,
        )
        capability = decode_preview_capability(
            capability_value,
            secret_key=self.settings.auth_secret_key,
        )
        async with self.session_factory() as session:
            preview = await session.get(PreviewSession, capability.preview_session_id)
            if (
                preview is None
                or preview.status != "active"
                or preview.port != capability.port
            ):
                raise InvalidPreviewCapabilityError("Preview session is unavailable")
            workspace = await session.get(Workspace, preview.workspace_id)
            if (
                workspace is None
                or workspace.owner_id is None
                or not workspace.sandbox_id
            ):
                raise InvalidPreviewCapabilityError("Preview workspace is unavailable")
            owner = await session.get(User, workspace.owner_id)
            if owner is None or not owner.is_active:
                raise InvalidPreviewCapabilityError("Preview owner is unavailable")
            session.expunge(preview)
            session.expunge(workspace)
        return PreviewProxyTarget(preview_session=preview, workspace=workspace)


def create_preview_proxy_app(
    *,
    settings: Settings | None = None,
    resolver: PreviewProxyResolver | None = None,
    runtime: SandboxRuntime | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> FastAPI:
    proxy_settings = settings or get_settings()
    proxy_runtime = runtime or get_sandbox_runtime()
    proxy_resolver = resolver or PreviewProxyResolver(proxy_settings)
    owns_http_client = http_client is None
    # Without an injected resolver the app resolves through the shared engine, so it owns it.
    owns_engine = resolver is None
    # Its own drain flag, not the API's `lifecycle` singleton: the proxy is a separate process,
    # and a shared flag would let one proxy app's shutdown mark every app in the process draining.
    proxy_lifecycle = AppLifecycle()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.http_client = http_client or httpx.AsyncClient(
            follow_redirects=False,
            timeout=None,
        )
        # SIGTERM flips `/ready` to 503 and keeps serving for the drain delay so the load
        # balancer moves away; uvicorn then closes open WebSockets (1012, clients reconnect
        # through another replica) and waits out in-flight HTTP streams.
        restore_sigterm = install_sigterm_drain(
            asyncio.get_running_loop(),
            proxy_settings.shutdown_drain_delay_seconds,
            state=proxy_lifecycle,
        )
        yield
        proxy_lifecycle.begin_drain()
        try:
            if owns_http_client:
                await app.state.http_client.aclose()
            await proxy_runtime.close()
            if owns_engine:
                await engine.dispose()
        finally:
            restore_sigterm()

    configure_logging()
    app = FastAPI(
        title=f"{proxy_settings.app_name} Preview Proxy",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = proxy_settings
    app.state.resolver = proxy_resolver
    app.state.runtime = proxy_runtime
    app.state.lifecycle = proxy_lifecycle
    if http_client is not None:
        app.state.http_client = http_client

    # Probes and metrics answer only on a host that is *not* a preview host (the bare proxy
    # hostname, or the pod IP a load balancer probes). Every preview host routes every path to
    # the previewed app, so its own `/health` or `/metrics` is never shadowed.
    async def check_database() -> str:
        try:
            async with proxy_resolver.session_factory() as session:
                await session.execute(text("SELECT 1"))
        except Exception:
            return "error"
        return "ok"

    async def live(_request: Request) -> Response:
        return JSONResponse({"status": "ok"})

    async def ready(_request: Request) -> Response:
        if proxy_lifecycle.draining:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "draining", "database": "skipped"},
            )
        database = await check_database()
        if database != "ok":
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "not_ready", "database": database},
            )
        return JSONResponse({"status": "ready", "database": database})

    def unauthorized() -> Response:
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": "Not authenticated"},
            headers={"WWW-Authenticate": "Bearer"},
        )

    def scrape_authorized(request: Request) -> bool:
        return metrics_token_authorized(
            request.headers.get("authorization", ""), proxy_settings.metrics_token
        )

    async def health(request: Request) -> Response:
        # Token-gated like /metrics: each call is a live Daytona API request, and the bare
        # proxy host is reachable from the internet. /live and /ready stay open for the LB.
        if not scrape_authorized(request):
            return unauthorized()
        database = await check_database()
        provider = proxy_settings.sandbox_runtime_default
        # Only the default provider is probed.
        skipped = {"configured": None, "status": "skipped", "reason": None}
        runtimes = {name: dict(skipped) for name in PROVIDERS}
        found = await check_runtime(proxy_runtime, provider)
        runtimes[provider] = {
            "configured": found.configured,
            "status": found.status,
            "reason": found.reason,
        }
        sandbox = runtimes[provider]["status"]
        healthy = database == "ok" and sandbox in {"ok", "skipped"}
        return JSONResponse(
            status_code=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "ok" if healthy else "degraded",
                "database": database,
                provider: sandbox,
                "runtimes": runtimes,
            },
        )

    async def metrics(request: Request) -> Response:
        if not scrape_authorized(request):
            return unauthorized()
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    probes = {"live": live, "ready": ready, "health": health, "metrics": metrics}

    async def proxy_http(request: Request, path: str = "") -> Response:
        try:
            check_preview_path(path)
        except UnsafePreviewPathError:
            raise HTTPException(status_code=400, detail="Invalid preview path") from None
        original_host = request.headers.get("host", "")
        try:
            # A host that is not a single label under the proxy suffix is the bare proxy
            # host (or the pod IP): it answers the probes, never a preview.
            proxy_host_label(original_host, base_url=proxy_settings.preview_proxy_base_url)
        except InvalidPreviewCapabilityError:
            probe = probes.get(path) if request.method in ("GET", "HEAD") else None
            if probe is None:
                raise HTTPException(status_code=404, detail="Preview not found") from None
            return await probe(request)
        preview_proxy_requests_total.labels(protocol="http").inc()

        query = request.url.query

        # Every preview host is a capability (Plan 10 A7 removed preview aliases): `resolve()`
        # -- crypto signature + expiry, then Postgres -- is the only thing that decides whether
        # a host reaches a sandbox. Any other label shape fails it as an unknown capability.
        target = await _resolve_target(proxy_resolver, original_host)
        upstream_workspace = target.workspace
        upstream_port = target.preview_session.port

        request_body = await request.body()
        try:
            preview_link, upstream_response = await _send_http_request(
                client=request.app.state.http_client,
                runtime=proxy_runtime,
                workspace=upstream_workspace,
                port=upstream_port,
                request=request,
                path=path,
                body=request_body,
                query=query,
                original_host=original_host,
            )
        except (SandboxRuntimeError, PreviewUpstreamUnavailableError):
            preview_proxy_upstream_errors_total.labels(protocol="http").inc()
            return _preview_unavailable(request)

        response = StreamingResponse(
            _response_body(upstream_response),
            status_code=upstream_response.status_code,
            background=BackgroundTask(upstream_response.aclose),
        )
        response.raw_headers = _response_headers(
            upstream_response,
            preview_link=preview_link,
            proxy_origin=_proxy_origin(proxy_settings, original_host),
        )
        return response

    app.add_api_route("/", proxy_http, methods=HTTP_METHODS)
    app.add_api_route("/{path:path}", proxy_http, methods=HTTP_METHODS)

    async def proxy_websocket(websocket: WebSocket, path: str = "") -> None:
        try:
            check_preview_path(path)
        except UnsafePreviewPathError:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
        original_host = websocket.headers.get("host", "")
        try:
            proxy_host_label(original_host, base_url=proxy_settings.preview_proxy_base_url)
        except InvalidPreviewCapabilityError:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
        preview_proxy_requests_total.labels(protocol="websocket").inc()

        try:
            target = await proxy_resolver.resolve(original_host)
        except InvalidPreviewCapabilityError:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
        upstream_workspace = target.workspace
        upstream_port = target.preview_session.port

        try:
            upstream = await _connect_websocket(
                runtime=proxy_runtime,
                workspace=upstream_workspace,
                port=upstream_port,
                websocket=websocket,
                path=path,
                original_host=original_host,
            )
        except Exception:
            preview_proxy_upstream_errors_total.labels(protocol="websocket").inc()
            await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
            return

        await websocket.accept(subprotocol=upstream.subprotocol)
        preview_proxy_active_websockets.inc()
        try:
            browser_to_upstream = asyncio.create_task(
                _browser_to_upstream(websocket, upstream)
            )
            upstream_to_browser = asyncio.create_task(
                _upstream_to_browser(websocket, upstream)
            )
            done, pending = await asyncio.wait(
                {browser_to_upstream, upstream_to_browser},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                task.result()
        except Exception:
            pass
        finally:
            preview_proxy_active_websockets.dec()
            await upstream.close()
            try:
                await websocket.close()
            except RuntimeError:
                pass

    app.add_api_websocket_route("/", proxy_websocket)
    app.add_api_websocket_route("/{path:path}", proxy_websocket)
    return app


async def _resolve_target(
    resolver: PreviewProxyResolver,
    host: str,
) -> PreviewProxyTarget:
    try:
        return await resolver.resolve(host)
    except InvalidPreviewCapabilityError:
        raise HTTPException(status_code=404, detail="Preview not found") from None


def _is_navigation(request: Request) -> bool:
    if request.method not in ("GET", "HEAD"):
        return False
    if request.headers.get("sec-fetch-mode", "").lower() == "navigate":
        return True
    return "text/html" in request.headers.get("accept", "").lower()


def _preview_unavailable(request: Request) -> Response:
    return _unavailable(request, "Preview is unavailable")


# Served in place of a 503 to a navigation: the iframe (or tab) cannot see a status code, so a
# bare JSON body would strand it on an error. The page reloads itself with backoff (2s doubling
# to 30s, reset after a quiet minute) until the sandbox answers.
_WAKING_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Waking preview…</title>
<noscript><meta http-equiv="refresh" content="5"></noscript>
<style>
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
background:#f7f7f4;color:#26251e;font:14px/1.5 Inter,system-ui,sans-serif;text-align:center}
p{margin:0}p+p{color:#6b6a63;margin-top:4px}
</style>
</head>
<body>
<main><p>Waking preview…</p><p>The sandbox is starting. This page retries on its own.</p></main>
<script>
(function () {
  var key = "enigma-preview-waking", attempt = 0;
  try {
    var last = JSON.parse(sessionStorage.getItem(key) || "null");
    if (last && Date.now() - last.at < 60000) attempt = last.attempt + 1;
    sessionStorage.setItem(key, JSON.stringify({ attempt: attempt, at: Date.now() }));
  } catch (error) {}
  setTimeout(function () { location.reload(); }, Math.min(2000 * Math.pow(2, attempt), 30000));
})();
</script>
</body>
</html>
"""


def _unavailable(request: Request, detail: str) -> Response:
    headers = {"Retry-After": str(RETRY_AFTER_SECONDS), "Cache-Control": "no-store"}
    if _is_navigation(request):
        return HTMLResponse(
            _WAKING_PAGE, status_code=status.HTTP_503_SERVICE_UNAVAILABLE, headers=headers
        )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": detail},
        headers=headers,
    )


async def _send_http_request(
    *,
    client: httpx.AsyncClient,
    runtime: SandboxRuntime,
    workspace: Workspace,
    port: int,
    request: Request,
    path: str,
    body: bytes,
    query: str,
    original_host: str,
) -> tuple[RuntimePreviewLink, httpx.Response]:
    preview_link = await runtime.preview_link(workspace, port)
    response = await _send_http_attempt(
        client,
        preview_link,
        request=request,
        path=path,
        body=body,
        query=query,
        original_host=original_host,
    )
    # A retry only helps when there is a provider token to renew (Daytona's expires).
    # OpenSandbox previews carry none (their execd token never expires), so a 401/403 is the
    # app's own answer: replaying it would send the app's request (a POST /login, say) twice.
    if response.status_code not in {401, 403} or not preview_link.token:
        return preview_link, response

    await response.aclose()
    preview_link = await runtime.preview_link(workspace, port)
    response = await _send_http_attempt(
        client,
        preview_link,
        request=request,
        path=path,
        body=body,
        query=query,
        original_host=original_host,
    )
    return preview_link, response


def _sandbox_token_headers(preview_link: RuntimePreviewLink) -> dict[str, str]:
    """The provider's preview-auth headers. Daytona's preview edge wants its token (and the
    warning-page skip); OpenSandbox's execd port proxy wants the sandbox's access token
    (``preview_link.headers``); a provider dialled directly on the sandbox network returns
    neither, and the user's app then sees no provider header at all."""
    headers = dict(preview_link.headers)
    if preview_link.token:
        headers["X-Daytona-Preview-Token"] = preview_link.token
        headers["X-Daytona-Skip-Preview-Warning"] = "true"
    return headers


async def _send_http_attempt(
    client: httpx.AsyncClient,
    preview_link: RuntimePreviewLink,
    *,
    request: Request,
    path: str,
    body: bytes,
    query: str,
    original_host: str,
) -> httpx.Response:
    headers = _forward_headers(request.headers, REQUEST_HEADERS_TO_STRIP)
    headers["Accept-Encoding"] = "identity"
    headers.update(_sandbox_token_headers(preview_link))
    headers["X-Forwarded-Host"] = original_host
    upstream_request = client.build_request(
        request.method,
        _upstream_url(preview_link.url, path, query),
        headers=headers,
        content=body,
    )
    try:
        return await client.send(upstream_request, stream=True)
    except httpx.HTTPError as error:
        raise PreviewUpstreamUnavailableError from error


async def _connect_websocket(
    *,
    runtime: SandboxRuntime,
    workspace: Workspace,
    port: int,
    websocket: WebSocket,
    path: str,
    original_host: str,
):
    last_error: Exception | None = None
    for _attempt in range(2):
        preview_link = await runtime.preview_link(workspace, port)
        headers = _forward_headers(websocket.headers, WEBSOCKET_HEADERS_TO_STRIP)
        headers.update(_sandbox_token_headers(preview_link))
        headers["X-Forwarded-Host"] = original_host
        try:
            return await ws_connect(
                _upstream_url(
                    preview_link.url,
                    path,
                    websocket.url.query,
                    websocket=True,
                ),
                origin=websocket.headers.get("origin"),
                subprotocols=websocket.scope.get("subprotocols") or None,
                additional_headers=headers,
                proxy=None,
            )
        except Exception as error:
            last_error = error
    assert last_error is not None
    raise last_error


def _forward_headers(headers, blocked: set[str]) -> dict[str, str]:
    return {
        key: value
        for key, value in headers.items()
        if key.lower() not in blocked
    }


class UnsafePreviewPathError(ValueError):
    """A request path that would climb out of the preview's own prefix."""


def check_preview_path(path: str) -> None:
    """Refuse dot segments, however encoded, and backslashes.

    OpenSandbox serves a preview at ``http://<host>:<execd>/proxy/<port>``: the sandbox's execd
    control API shares that origin, and the proxy sends execd's access token with every
    request. A path climbing out of ``/proxy/<port>`` would reach that API, so a preview
    visitor could run commands in the sandbox. Browsers resolve dot segments before sending,
    so a real page never needs them.
    """
    decoded = path
    for _ in range(3):  # catch double encoding (%252e -> %2e -> .)
        unquoted = unquote(decoded)
        if unquoted == decoded:
            break
        decoded = unquoted
    if "\\" in decoded or any(
        segment in (".", "..") for segment in decoded.split("/")
    ):
        raise UnsafePreviewPathError("dot segments are not allowed in a preview path")


def _upstream_url(
    base_url: str,
    path: str,
    query: str,
    *,
    websocket: bool = False,
) -> str:
    check_preview_path(path)
    parsed = urlsplit(base_url)
    scheme = parsed.scheme
    if websocket:
        scheme = "wss" if scheme == "https" else "ws"
    request_path = f"/{path}" if path else "/"
    base_path = parsed.path.rstrip("/")
    url = urlunsplit((scheme, parsed.netloc, f"{base_path}{request_path}", query, ""))
    if base_path and not httpx.URL(url).path.startswith(f"{base_path}/"):
        raise UnsafePreviewPathError("the preview path left its prefix")
    return url


def _response_headers(
    response: httpx.Response,
    *,
    preview_link: RuntimePreviewLink,
    proxy_origin: str,
) -> list[tuple[bytes, bytes]]:
    headers: list[tuple[bytes, bytes]] = []
    upstream = urlsplit(preview_link.url)
    upstream_origin = f"{upstream.scheme}://{upstream.netloc}"
    for key, value in response.headers.multi_items():
        lower_key = key.lower()
        if lower_key in HOP_BY_HOP_HEADERS:
            continue
        if lower_key == "location" and value.startswith(upstream_origin):
            value = f"{proxy_origin}{value[len(upstream_origin):]}"
        headers.append((key.encode("latin-1"), value.encode("latin-1")))
    return headers


async def _response_body(response: httpx.Response) -> AsyncIterator[bytes]:
    if response.is_stream_consumed:
        yield response.content
        return
    async for chunk in response.aiter_raw():
        yield chunk


def _proxy_origin(settings: Settings, host: str) -> str:
    return f"{urlsplit(settings.preview_proxy_base_url).scheme}://{host}"


async def _browser_to_upstream(websocket: WebSocket, upstream) -> None:
    while True:
        message = await websocket.receive()
        if message["type"] == "websocket.disconnect":
            return
        if message.get("bytes") is not None:
            await upstream.send(message["bytes"])
        elif message.get("text") is not None:
            await upstream.send(message["text"])


async def _upstream_to_browser(websocket: WebSocket, upstream) -> None:
    async for message in upstream:
        if isinstance(message, bytes):
            await websocket.send_bytes(message)
        else:
            await websocket.send_text(message)


app = create_preview_proxy_app()
