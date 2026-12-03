"""API probes for the Verifiable Agent Loop (Plan 11 B6).

A probe is one HTTP request plus its expectation. Enigma sends it, not the agent, so the
answer is evidence of how the running service behaves: for a backend there is no page to
look at. Probes travel the same route as page observation (``runtime.preview_link`` and the
link's own headers).

Security: on OpenSandbox the preview URL is ``http://<host>:<execd>/proxy/<port>``, the same
origin as the sandbox's execd control API, and the link's headers carry execd's access
token. Three rules keep a probe inside ``/proxy/<port>``:

1. the probe path is **appended** to the link's own path, never joined (joining an absolute
   path would replace ``/proxy/<port>``);
2. every path passes ``check_preview_path`` again at execution, because a stored row is not
   proof that the schema saw it;
3. redirects are never followed: a tenant app answering ``307`` would otherwise have Enigma
   replay the request, token included, somewhere of its choosing.

Evidence never holds a request header or body. The values of the link's headers and of a
probe's own ``authorization``/``cookie`` headers are masked out of response excerpts.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CustomCommand, Workspace
from app.services.preview_capability import UnsafePreviewPathError, check_preview_path
from app.services.sandbox import SandboxRuntime, SandboxRuntimeError

logger = structlog.get_logger(__name__)

PROBE_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
MAX_PROBES = 20
MAX_PATH_CHARS = 2_000
MAX_BODY_BYTES = 16 * 1024
MAX_HEADERS = 20
MAX_HEADER_VALUE_CHARS = 4_096
PROBE_TIMEOUT_SECONDS = 10.0
RESPONSE_READ_CAP = 1024 * 1024
EXCERPT_CHARS = 2_048
MASK = "***"

# Set by the client or the transport; a probe that names them could desync the request.
REFUSED_HEADERS = frozenset(
    {
        "host",
        "content-length",
        "transfer-encoding",
        "connection",
        "upgrade",
        "te",
        "trailer",
        # Enigma asks for an uncompressed answer, so the read cap bounds what is held.
        "accept-encoding",
    }
)
# Their values are secrets: masked wherever a response echoes them.
SECRET_HEADERS = frozenset({"authorization", "cookie", "proxy-authorization"})

_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]+$")
_UNSAFE_TEXT_RE = re.compile(r"[\x00-\x20\x7f]")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")

NOT_SUPPORTED = "API probes are not supported on this runtime's private preview"


class InvalidProbeError(ValueError):
    """A probe that must not be sent; ``str(error)`` is safe to show."""


@dataclass(frozen=True)
class Probe:
    method: str
    path: str
    expect_status: int
    body: Any = None
    headers: dict[str, str] | None = None
    expect_json_contains: Any = None


def _json_bytes(value: Any) -> int:
    return len(json.dumps(value).encode())


def validate_probe(probe: Probe) -> None:
    """Refuse a probe that breaks a limit or could leave the preview's own prefix."""
    if probe.method not in PROBE_METHODS:
        raise InvalidProbeError(f"method must be one of {', '.join(PROBE_METHODS)}")
    path = probe.path
    if not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
        raise InvalidProbeError("path must start with a single '/' (no absolute URLs)")
    if len(path) > MAX_PATH_CHARS:
        raise InvalidProbeError(f"path is longer than {MAX_PATH_CHARS} characters")
    if "#" in path or _UNSAFE_TEXT_RE.search(path):
        raise InvalidProbeError("path must not contain '#', spaces or control characters")
    try:
        check_preview_path(path.partition("?")[0])
    except UnsafePreviewPathError as error:
        raise InvalidProbeError(str(error)) from None
    if not isinstance(probe.expect_status, int) or not 100 <= probe.expect_status <= 599:
        raise InvalidProbeError("expect_status must be an HTTP status code")
    if probe.body is not None:
        size = (
            len(probe.body.encode()) if isinstance(probe.body, str) else _json_bytes(probe.body)
        )
        if size > MAX_BODY_BYTES:
            raise InvalidProbeError(f"body is larger than {MAX_BODY_BYTES} bytes")
    if (
        probe.expect_json_contains is not None
        and _json_bytes(probe.expect_json_contains) > MAX_BODY_BYTES
    ):
        raise InvalidProbeError(f"expect_json_contains is larger than {MAX_BODY_BYTES} bytes")
    headers = probe.headers or {}
    if len(headers) > MAX_HEADERS:
        raise InvalidProbeError(f"at most {MAX_HEADERS} headers")
    for name, value in headers.items():
        if not isinstance(name, str) or not _HEADER_NAME_RE.match(name):
            raise InvalidProbeError("a header name is not valid")
        if name.lower() in REFUSED_HEADERS:
            raise InvalidProbeError(f"the {name} header cannot be set by a probe")
        if (
            not isinstance(value, str)
            or len(value) > MAX_HEADER_VALUE_CHARS
            or _CONTROL_RE.search(value)
        ):
            raise InvalidProbeError(f"the value of the {name} header is not valid")


def probes_to_rows(probes: tuple[Probe, ...]) -> list[dict]:
    return [
        {
            "method": probe.method,
            "path": probe.path,
            "expect_status": probe.expect_status,
            "body": probe.body,
            "headers": probe.headers,
            "expect_json_contains": probe.expect_json_contains,
        }
        for probe in probes
    ]


def probes_from_rows(rows: list[dict] | None) -> tuple[Probe, ...]:
    """Stored probes, capped; not validated here (``run_probes`` validates each one)."""
    return tuple(
        Probe(
            method=row.get("method", ""),
            path=row.get("path", ""),
            expect_status=row.get("expect_status", 0),
            body=row.get("body"),
            headers=row.get("headers") if isinstance(row.get("headers"), dict) else None,
            expect_json_contains=row.get("expect_json_contains"),
        )
        for row in (rows or [])[:MAX_PROBES]
        if isinstance(row, dict)
    )


def probe_url(base_url: str, path: str) -> str:
    """``base_url`` with the probe path appended to its own path (never ``URL.join``)."""
    parsed = urlsplit(base_url)
    base_path = parsed.path.rstrip("/")
    request_path, _, query = path.partition("?")
    url = urlunsplit((parsed.scheme, parsed.netloc, f"{base_path}{request_path}", query, ""))
    built = httpx.URL(url)
    if built.host != (parsed.hostname or "") or (
        base_path and not built.path.startswith(f"{base_path}/")
    ):
        raise InvalidProbeError("the probe path left the preview's prefix")
    return url


def json_contains(actual: Any, expected: Any) -> bool:
    """``expected`` is inside ``actual``: a recursive subset for objects, equality otherwise."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and json_contains(actual[key], value)
            for key, value in expected.items()
        )
    if isinstance(expected, bool) or isinstance(actual, bool):
        return type(actual) is type(expected) and actual == expected
    if isinstance(expected, int | float) and isinstance(actual, int | float):
        return actual == expected  # JSON has one number type: 1 and 1.0 are the same
    return type(actual) is type(expected) and actual == expected


async def dev_command_port(session: AsyncSession, workspace: Workspace) -> int | None:
    """The port of the workspace's enabled ``role="dev"`` command (the app), if it has one."""
    return await session.scalar(
        select(CustomCommand.port)
        .where(
            CustomCommand.workspace_id == workspace.id,
            CustomCommand.role == "dev",
            CustomCommand.enabled.is_(True),
            CustomCommand.port.is_not(None),
        )
        .order_by(CustomCommand.sort_order, CustomCommand.created_at)
        .limit(1)
    )


def not_probed(port: int | None, reason: str) -> tuple[str, dict]:
    """The evidence for probes that could not run at all (never a failed run)."""
    return "observation_failed", {"port": port, "error": reason, "probes": []}


def _mask(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        text = text.replace(secret, MASK)
    return text


def _secrets(link_headers: dict[str, str], token: str, probes: tuple[Probe, ...]) -> list[str]:
    values = [*link_headers.values(), token]
    for probe in probes:
        for name, value in (probe.headers or {}).items():
            if isinstance(value, str) and str(name).lower() in SECRET_HEADERS:
                # The whole value, then its parts ("Bearer <key>", "a=1; b=2"); short parts
                # (a scheme word, a cookie name) are not secrets.
                values.append(value)
                values.extend(p for p in re.split(r"[\s;=,]+", value) if len(p) >= 8)
    # Longest first, so a secret that contains another is masked whole.
    return sorted({value for value in values if len(value) >= 6}, key=len, reverse=True)


async def _send(
    client: httpx.AsyncClient, probe: Probe, url: str, link_headers: dict[str, str]
) -> tuple[int, str, bool]:
    """Send one probe; ``(status, text, truncated)`` with at most ``RESPONSE_READ_CAP`` read."""
    taken = {name.lower() for name in link_headers}
    headers = {
        name: value for name, value in (probe.headers or {}).items() if name.lower() not in taken
    }
    headers.update(link_headers)
    headers["Accept-Encoding"] = "identity"
    kwargs: dict[str, Any] = {}
    if isinstance(probe.body, str):
        kwargs["content"] = probe.body.encode()
    elif probe.body is not None:
        kwargs["json"] = probe.body
    async with client.stream(probe.method, url, headers=headers, **kwargs) as response:
        chunks: list[bytes] = []
        size = 0
        encoding = response.headers.get("content-encoding", "identity").strip().lower()
        if encoding not in ("", "identity"):
            # Never decompress a tenant's answer: a small body can expand without bound.
            return response.status_code, "", True
        # Raw bytes, so the cap counts what came over the wire. The declared charset is
        # ignored: it is the tenant's, and not every codec name is a text encoding.
        if response.is_stream_consumed:  # already in memory (a non-streaming transport)
            chunks.append(response.content)
            size = len(response.content)
        else:
            async for chunk in response.aiter_raw():
                chunks.append(chunk)
                size += len(chunk)
                if size >= RESPONSE_READ_CAP:
                    break
        text = b"".join(chunks)[:RESPONSE_READ_CAP].decode("utf-8", "replace")
        return response.status_code, text, size >= RESPONSE_READ_CAP


async def run_probes(
    workspace: Workspace,
    port: int,
    probes: tuple[Probe, ...],
    *,
    runtime: SandboxRuntime,
    transport: httpx.BaseTransport | None = None,
) -> tuple[str, dict]:
    """Send ``probes`` in order; the evidence ``(status, detail)`` for one observation row.

    ``passed`` when every expectation holds, ``failed`` when any does not,
    ``observation_failed`` when the service could not be reached at all. Never raises for a
    sandbox or network failure.
    """
    try:
        await runtime.expose_port(workspace, port)
    except SandboxRuntimeError as error:
        logger.warning(
            "probe_expose_port_failed", port=port, error_type=type(error).__name__
        )
    try:
        link = await runtime.preview_link(workspace, port)
    except SandboxRuntimeError as error:
        logger.warning("probe_preview_link_failed", port=port, error_type=type(error).__name__)
        return not_probed(port, "the preview of the service is not available")
    if link.token and not link.headers:
        # Only ``link.headers`` are ever sent (never ``link.token``), so a preview that
        # needs the token would answer with its own login redirect, not the app.
        return not_probed(port, NOT_SUPPORTED)

    probes = probes[:MAX_PROBES]
    secrets = _secrets(link.headers, link.token, probes)
    results: list[dict] = []
    reached = False
    unreachable = False
    invalid = False
    async with httpx.AsyncClient(
        timeout=PROBE_TIMEOUT_SECONDS, transport=transport, follow_redirects=False
    ) as client:
        for probe in probes:
            result: dict = {
                "method": str(probe.method)[:16],
                "path": _mask(str(probe.path)[:MAX_PATH_CHARS], secrets),
                "expect_status": probe.expect_status,
                "status": None,
                "passed": False,
            }
            results.append(result)
            if unreachable:
                result["error"] = "not run: the service could not be reached"
                continue
            try:
                validate_probe(probe)
                url = probe_url(link.url, probe.path)
            except InvalidProbeError as error:
                result["error"] = f"invalid probe: {error}"
                invalid = True
                continue
            try:
                # httpx's timeout is per read; this bounds the whole probe, so an app that
                # trickles bytes cannot hold the run (and the workspace's one active slot).
                async with asyncio.timeout(PROBE_TIMEOUT_SECONDS):
                    status_code, text, truncated = await _send(
                        client, probe, url, link.headers
                    )
            except (httpx.TimeoutException, TimeoutError):
                result["error"] = "the request timed out"
                continue
            except httpx.ConnectError:
                result["error"] = "the service could not be reached"
                unreachable = True
                continue
            except httpx.HTTPError:
                result["error"] = "the request failed"
                continue
            reached = True
            result["status"] = status_code
            result["response_excerpt"] = _mask(text, secrets)[:EXCERPT_CHARS]
            passed = status_code == probe.expect_status
            if passed and probe.expect_json_contains is not None and truncated:
                passed = False
                result["error"] = "the response is too large to compare"
            elif passed and probe.expect_json_contains is not None:
                try:
                    actual = json.loads(text)
                except ValueError:
                    passed = False
                    result["error"] = "the response is not JSON"
                else:
                    passed = json_contains(actual, probe.expect_json_contains)
                    if not passed:
                        result["error"] = "the response JSON does not contain the expected values"
            result["passed"] = passed

    detail = {
        "port": port,
        "probes": results,
        "passed": sum(1 for result in results if result["passed"]),
        "total": len(results),
    }
    if all(result["passed"] for result in results):
        return "passed", detail
    if invalid:
        # Only a row that bypassed the schema holds one; no code change could make it pass,
        # so it must never start a fix.
        detail["error"] = "a stored probe is not valid"
        return "observation_failed", detail
    if not reached:
        detail["error"] = "the service did not answer any probe"
        return "observation_failed", detail
    return "failed", detail
