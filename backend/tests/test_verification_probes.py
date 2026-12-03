"""API probes (Plan 11 B6): one HTTP request plus its expectation, run by Enigma.

The executor is exercised with an ``httpx`` mock transport and a tiny fake runtime: no
sandbox, no database.
"""

from __future__ import annotations

import json

import httpx
import pytest
from pydantic import ValidationError

from app.schemas.specs import SpecVerificationCriteria
from app.schemas.verification import (
    AgentRunVerifyRequest,
    ProbeSpec,
    VerificationRunCreateRequest,
)
from app.services.sandbox.base import RuntimePreviewLink, SandboxRuntimeError
from app.services.verification.orchestrator import (
    PlanCriteria,
    criteria_from_row,
    criteria_to_row,
)
from app.services.verification.probes import (
    EXCERPT_CHARS,
    InvalidProbeError,
    Probe,
    json_contains,
    probe_url,
    run_probes,
    validate_probe,
)

EXECD = "http://10.0.0.5:44772/proxy/8000"
TOKEN = "execd-secret-token"


class LinkRuntime:
    def __init__(self, link: RuntimePreviewLink | Exception) -> None:
        self.link = link
        self.exposed: list[int] = []

    async def expose_port(self, workspace, port) -> None:
        self.exposed.append(port)

    async def preview_link(self, workspace, port):
        if isinstance(self.link, Exception):
            raise self.link
        return self.link


def _runtime() -> LinkRuntime:
    return LinkRuntime(
        RuntimePreviewLink(url=EXECD, token="", headers={"X-EXECD-ACCESS-TOKEN": TOKEN})
    )


async def _run(probes, handler, runtime=None):
    return await run_probes(
        object(),
        8000,
        tuple(probes),
        runtime=runtime or _runtime(),
        transport=httpx.MockTransport(handler),
    )


# --- schema limits ---------------------------------------------------------------------


def _spec(**overrides) -> dict:
    return {"method": "GET", "path": "/users", "expect_status": 200, **overrides}


@pytest.mark.parametrize(
    "overrides",
    [
        {"method": "HEAD"},
        {"method": "get"},
        {"path": "users"},
        {"path": "http://evil.example/users"},
        {"path": "//evil.example/users"},
        {"path": "/a/../b"},
        {"path": "/a/./b"},
        {"path": "/a/%2e%2e/b"},
        {"path": "/a/%252e%252e/b"},
        {"path": "/a\\b"},
        {"path": "/a#frag"},
        {"path": "/a b"},
        {"path": "/" + "a" * 2_001},
        {"expect_status": 99},
        {"expect_status": 600},
        {"body": "x" * (16 * 1024 + 1)},
        {"body": {"k": "x" * (16 * 1024)}},
        {"expect_json_contains": {"k": "x" * (16 * 1024)}},
        {"headers": {"Host": "evil.example"}},
        {"headers": {"Content-Length": "3"}},
        {"headers": {"Accept-Encoding": "gzip"}},
        {"headers": {"bad name": "x"}},
        {"headers": {"X-A": "line\r\nX-B: 1"}},
        {"headers": {f"X-{i}": "v" for i in range(21)}},
    ],
)
def test_probe_spec_refuses(overrides) -> None:
    with pytest.raises(ValidationError):
        ProbeSpec(**_spec(**overrides))


def test_probe_spec_accepts_a_query_and_a_json_body() -> None:
    spec = ProbeSpec(
        **_spec(method="POST", path="/users?dry=1", body={"name": "a"}, expect_status=201)
    )
    probe = spec.to_probe()
    assert probe == Probe(method="POST", path="/users?dry=1", expect_status=201, body={"name": "a"})


def test_every_request_schema_takes_at_most_twenty_probes() -> None:
    twenty = [_spec() for _ in range(20)]
    VerificationRunCreateRequest(plan_ref="p", test_command="t", probes=twenty)
    AgentRunVerifyRequest(probes=twenty)
    SpecVerificationCriteria(test_command="t", probes=twenty)
    for build in (
        lambda p: VerificationRunCreateRequest(plan_ref="p", test_command="t", probes=p),
        lambda p: AgentRunVerifyRequest(probes=p),
        lambda p: SpecVerificationCriteria(test_command="t", probes=p),
    ):
        with pytest.raises(ValidationError):
            build([*twenty, _spec()])


def test_criteria_round_trip_and_rows_without_probes_load_empty() -> None:
    probe = Probe(
        method="POST",
        path="/users",
        expect_status=201,
        body={"name": "a"},
        headers={"X-A": "1"},
        expect_json_contains={"name": "a"},
    )
    criteria = PlanCriteria(test_command="pytest", probes=(probe,))
    row = json.loads(json.dumps(criteria_to_row(criteria)))
    assert criteria_from_row(row, PlanCriteria(test_command="")) == criteria
    old = criteria_from_row({"test_command": "pytest"}, PlanCriteria(test_command=""))
    assert old.probes == ()


# --- security rule 1: the path is appended, never joined --------------------------------


def test_probe_url_appends_to_the_preview_prefix() -> None:
    assert probe_url(EXECD, "/users?x=1") == f"{EXECD}/users?x=1"
    assert probe_url(EXECD + "/", "/") == f"{EXECD}/"
    assert probe_url("https://8000-abc.example", "/users") == "https://8000-abc.example/users"


async def test_a_probe_never_lands_outside_the_preview_prefix() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    await _run([Probe(method="POST", path="/command", expect_status=200)], handler)
    assert seen[0].url.path == "/proxy/8000/command"
    assert seen[0].headers["X-EXECD-ACCESS-TOKEN"] == TOKEN


# --- security rule 2: the path guard runs again at execution ----------------------------


@pytest.mark.parametrize(
    "path", ["/../command", "/%2e%2e/command", "/%252e%252e/command", "/a\\..\\b", "//x/y"]
)
async def test_an_unsafe_path_from_a_stored_row_is_never_sent(path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("an unsafe probe must not be sent")

    with pytest.raises(InvalidProbeError):
        validate_probe(Probe(method="GET", path=path, expect_status=200))
    status, detail = await _run([Probe(method="GET", path=path, expect_status=200)], handler)
    assert status == "observation_failed"  # nothing an agent could fix
    assert detail["probes"][0]["passed"] is False
    assert detail["probes"][0]["status"] is None
    assert "error" in detail["probes"][0]


# --- security rule 3: redirects are never followed --------------------------------------


async def test_a_redirect_is_the_probe_result_and_is_not_followed() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(307, headers={"location": "/command"})

    status, detail = await _run(
        [Probe(method="POST", path="/users", expect_status=201, body={"a": 1})], handler
    )
    assert calls == ["/proxy/8000/users"]
    assert status == "failed"
    assert detail["probes"][0]["status"] == 307


# --- outcomes ----------------------------------------------------------------------------


async def test_probes_run_in_order_and_share_the_service_state() -> None:
    users: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            users.append(json.loads(request.content))
            return httpx.Response(201, json={"id": 1, **users[-1]})
        if request.url.path.endswith("/users/1") and users:
            return httpx.Response(200, json={"id": 1, "name": "ada", "tags": ["x"]})
        return httpx.Response(404, json={"detail": "not found"})

    status, detail = await _run(
        [
            Probe(method="POST", path="/users", expect_status=201, body={"name": "ada"}),
            Probe(
                method="GET",
                path="/users/1",
                expect_status=200,
                expect_json_contains={"name": "ada"},
            ),
            Probe(method="GET", path="/users/2", expect_status=404),
        ],
        handler,
    )
    assert status == "passed"
    assert (detail["passed"], detail["total"], detail["port"]) == (3, 3, 8000)
    assert [p["passed"] for p in detail["probes"]] == [True, True, True]
    assert set(detail["probes"][1]) == {
        "method", "path", "expect_status", "status", "passed", "response_excerpt",
    }


async def test_a_wrong_status_fails_the_row() -> None:
    status, detail = await _run(
        [Probe(method="GET", path="/users", expect_status=200)],
        lambda request: httpx.Response(500, text="boom"),
    )
    assert status == "failed"
    assert detail["probes"][0] == {
        "method": "GET",
        "path": "/users",
        "expect_status": 200,
        "status": 500,
        "passed": False,
        "response_excerpt": "boom",
    }


async def test_a_json_mismatch_and_a_non_json_body_fail() -> None:
    probe = Probe(
        method="GET", path="/u", expect_status=200, expect_json_contains={"name": "ada"}
    )
    status, detail = await _run([probe], lambda r: httpx.Response(200, json={"name": "bob"}))
    assert status == "failed"
    assert "does not contain" in detail["probes"][0]["error"]
    status, detail = await _run([probe], lambda r: httpx.Response(200, text="<html>"))
    assert status == "failed"
    assert "not JSON" in detail["probes"][0]["error"]


def test_json_contains_is_a_recursive_subset_for_objects_only() -> None:
    assert json_contains({"a": {"b": 1, "c": 2}, "d": [1, 2]}, {"a": {"b": 1}, "d": [1, 2]})
    assert not json_contains({"a": {"b": 1}}, {"a": {"b": 2}})
    assert not json_contains({"d": [1, 2, 3]}, {"d": [1, 2]})
    assert not json_contains({"a": 1}, {"missing": 1})
    assert not json_contains([1], {"a": 1})
    assert not json_contains({"a": True}, {"a": 1})
    assert json_contains({"a": 1}, {"a": 1.0})


async def test_an_unreachable_service_is_observation_failed_and_stops_early() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        raise httpx.ConnectError("connection refused to 10.0.0.5:44772")

    status, detail = await _run(
        [Probe(method="GET", path=f"/{i}", expect_status=200) for i in range(3)], handler
    )
    assert status == "observation_failed"
    assert len(calls) == 1
    assert [p["passed"] for p in detail["probes"]] == [False, False, False]
    assert "10.0.0.5" not in json.dumps(detail)


async def test_a_timeout_on_one_probe_fails_it_but_the_rest_still_run() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/slow"):
            raise httpx.ReadTimeout("timed out")
        return httpx.Response(200, json={})

    status, detail = await _run(
        [
            Probe(method="GET", path="/slow", expect_status=200),
            Probe(method="GET", path="/ok", expect_status=200),
        ],
        handler,
    )
    assert status == "failed"
    assert detail["probes"][0]["error"] == "the request timed out"
    assert detail["probes"][1]["passed"] is True


async def test_a_preview_link_failure_is_observation_failed() -> None:
    status, detail = await _run(
        [Probe(method="GET", path="/", expect_status=200)],
        lambda r: httpx.Response(200),
        runtime=LinkRuntime(SandboxRuntimeError("sandbox abc at /home/x is gone")),
    )
    assert status == "observation_failed"
    assert detail["probes"] == []
    assert "/home/x" not in json.dumps(detail)


async def test_a_token_only_preview_is_not_probed() -> None:
    """Daytona: the link's token is never sent, so a private preview cannot be probed."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("must not probe a preview that needs a token we do not send")

    status, detail = await _run(
        [Probe(method="GET", path="/", expect_status=200)],
        handler,
        runtime=LinkRuntime(RuntimePreviewLink(url="https://8000-x.example", token="tok")),
    )
    assert status == "observation_failed"
    assert "not supported" in detail["error"]


# --- redaction ---------------------------------------------------------------------------


async def test_request_headers_and_secrets_never_reach_the_evidence() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        # An app that echoes what it was sent (a debug endpoint).
        return httpx.Response(200, json={k: v for k, v in request.headers.items()})

    status, detail = await _run(
        [
            Probe(
                method="POST",
                path="/echo",
                expect_status=200,
                body={"password": "body-secret"},
                headers={
                    "Authorization": "Bearer user-api-key",
                    "Cookie": "sid=cookie-value",
                    "x-execd-access-token": "spoofed",
                },
            )
        ],
        handler,
    )
    assert status == "passed"
    # The link's own header wins over a probe header of the same name.
    assert seen[0].headers["x-execd-access-token"] == TOKEN
    assert seen[0].headers["authorization"] == "Bearer user-api-key"
    stored = json.dumps(detail)
    for secret in (TOKEN, "user-api-key", "cookie-value", "body-secret", "spoofed"):
        assert secret not in stored
    assert "headers" not in detail["probes"][0]
    assert "body" not in detail["probes"][0]


async def test_the_response_excerpt_is_capped() -> None:
    status, detail = await _run(
        [Probe(method="GET", path="/big", expect_status=200)],
        lambda r: httpx.Response(200, text="a" * 50_000),
    )
    assert status == "passed"
    assert len(detail["probes"][0]["response_excerpt"]) == EXCERPT_CHARS


async def test_an_invalid_stored_probe_never_starts_a_fix_even_beside_a_real_answer() -> None:
    status, detail = await _run(
        [
            Probe(method="GET", path="/ok", expect_status=200),
            Probe(method="TRACE", path="/ok", expect_status=200),
        ],
        lambda r: httpx.Response(200),
    )
    assert status == "observation_failed"
    assert detail["probes"][0]["passed"] is True


async def test_a_response_over_the_read_cap_is_not_called_non_json() -> None:
    big = json.dumps({"name": "ada", "pad": "x" * (1024 * 1024)})
    status, detail = await _run(
        [Probe(method="GET", path="/big", expect_status=200, expect_json_contains={"name": "ada"})],
        lambda r: httpx.Response(200, text=big),
    )
    assert status == "failed"
    assert detail["probes"][0]["error"] == "the response is too large to compare"


# --- hostile answers (the tenant app is untrusted) ----------------------------------------


@pytest.mark.parametrize("charset", ["rot13", "base64", "hex", "bogus"])
async def test_a_hostile_charset_cannot_crash_the_probes(charset) -> None:
    status, detail = await _run(
        [Probe(method="GET", path="/", expect_status=200)],
        lambda r: httpx.Response(
            200, content=b"hello", headers={"content-type": f"text/plain; charset={charset}"}
        ),
    )
    assert status == "passed"
    assert detail["probes"][0]["response_excerpt"] == "hello"


async def test_a_compressed_answer_is_never_decompressed() -> None:
    import gzip

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            content=gzip.compress(b"A" * 5_000_000),
            headers={"content-encoding": "gzip"},
        )

    status, detail = await _run(
        [
            Probe(method="GET", path="/a", expect_status=200),
            Probe(method="GET", path="/b", expect_status=200, expect_json_contains={"a": 1}),
        ],
        handler,
    )
    assert seen[0].headers["accept-encoding"] == "identity"
    assert status == "failed"
    assert detail["probes"][0] == {
        "method": "GET", "path": "/a", "expect_status": 200, "status": 200, "passed": True,
        "response_excerpt": "",
    }
    assert detail["probes"][1]["error"] == "the response is too large to compare"


async def test_an_answer_that_trickles_is_cut_off_by_the_probe_deadline(monkeypatch) -> None:
    import asyncio

    from app.services.verification import probes as probes_module

    monkeypatch.setattr(probes_module, "PROBE_TIMEOUT_SECONDS", 0.05)

    class Trickle(httpx.AsyncByteStream):
        async def __aiter__(self):
            while True:  # one byte, forever: each read is quick, the whole never ends
                await asyncio.sleep(0.01)
                yield b"x"

    class Transport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            return httpx.Response(200, stream=Trickle())

    status, detail = await run_probes(
        object(),
        8000,
        (Probe(method="GET", path="/slow", expect_status=200),),
        runtime=_runtime(),
        transport=Transport(),
    )
    assert status == "observation_failed"
    assert detail["probes"][0]["error"] == "the request timed out"


def test_malformed_stored_rows_load_without_crashing() -> None:
    from app.services.verification.probes import _secrets, probes_from_rows

    probes = probes_from_rows(
        ["nonsense", {"method": "GET", "path": "/", "expect_status": 200, "headers": "x"}]
    )
    assert len(probes) == 1 and probes[0].headers is None
    assert _secrets({}, "", probes) == []


def test_spec_workflow_response_never_returns_probe_header_values() -> None:
    from app.schemas.specs import SpecWorkflowResponse

    value = SpecWorkflowResponse._hide_probe_headers(
        {
            "test_command": "pytest",
            "probes": [
                {"method": "GET", "path": "/", "expect_status": 200,
                 "headers": {"Authorization": "Bearer key"}},
                {"method": "GET", "path": "/x", "expect_status": 200, "headers": None},
            ],
        }
    )
    assert value["probes"][0]["headers"] == {"Authorization": "***"}
    assert value["probes"][1]["headers"] is None
