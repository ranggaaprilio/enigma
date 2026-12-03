"""Plan 11 B3: setup runs (``role="devops"``) prepare the environment; developer runs do not change.

A setup run executes the raw command string in the sandbox shell (the unrestricted branch), so the
sandbox floor and the egress policy are its only boundary. The first-word refusal kept for it is
advisory: a fast, clear error, not a control. A developer run's policy is exactly what it was.
"""

from __future__ import annotations

import asyncio

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.api import agents as agents_module
from app.api import audit_support
from app.main import app
from app.models import AgentRun
from app.services import agents as agents_service_module
from app.services.agent_providers import MockAgentProvider
from app.services.agent_roles import SETUP_ADVISORY_REFUSED, agent_role
from app.services.agent_tools import DANGEROUS_COMMANDS, DANGEROUS_TOKENS, DangerousCommandError
from app.services.agents import AgentRuntime, AgentService, SetupRunRefusedError
from app.services.runtime import InMemoryEventBus
from tests.run_fixtures import db_session, hold_runs, inline_settings, seed  # noqa: F401
from tests.test_agent_editing_tools import make_tools
from tests.test_agents import agent_context, login  # noqa: F401

# --- the per-role choices --------------------------------------------------------------------


def test_developer_is_todays_policy():
    settings = inline_settings()
    role = agent_role("developer")

    assert role.raw_shell is False
    assert role.preamble is None
    assert role.command_timeout(settings) == settings.agent_command_timeout_seconds


def test_devops_runs_raw_commands_with_the_setup_timeout_and_instructions():
    settings = inline_settings()
    role = agent_role("devops")

    assert role.raw_shell is True
    assert settings.agent_setup_command_timeout_seconds == 600
    assert role.command_timeout(settings) == 600
    preamble = role.preamble or ""
    for rule in ("mise", "user space", "sudo", "apt", "Docker", "127.0.0.1", "mise.toml"):
        assert rule in preamble
    assert "needs the image" in preamble


def test_an_unknown_role_is_refused():
    with pytest.raises(ValueError):
        agent_role("root")


# --- the command policy ----------------------------------------------------------------------


async def test_a_setup_run_passes_the_raw_command_string_to_the_shell():
    tools, runtime = make_tools()
    tools.setup_mode = True

    await tools.run_command("curl -fsSL https://mise.run | sh && ~/.local/bin/mise install")

    assert runtime.exec_calls[0]["command"] == (
        "curl -fsSL https://mise.run | sh && ~/.local/bin/mise install"
    )


@pytest.mark.parametrize(
    "command",
    [f"{program} x" for program in sorted(SETUP_ADVISORY_REFUSED)] + ["/usr/bin/sudo apt update"],
)
async def test_a_setup_run_refuses_the_advisory_first_words(command):
    tools, runtime = make_tools()
    tools.setup_mode = True

    with pytest.raises(DangerousCommandError):
        await tools.run_command(command)
    assert runtime.exec_calls == []


async def test_a_setup_run_refuses_an_empty_command():
    tools, runtime = make_tools()
    tools.setup_mode = True

    with pytest.raises(DangerousCommandError):
        await tools.run_command("   ")
    assert runtime.exec_calls == []


def test_the_advisory_list_is_what_the_plan_names():
    assert SETUP_ADVISORY_REFUSED == frozenset(
        {"sudo", "su", "docker", "docker-compose", "mount", "mkfs", "dd", "git"}
    )


@pytest.mark.parametrize("program", sorted(DANGEROUS_COMMANDS))
async def test_a_developer_run_still_refuses_every_denied_program(program):
    tools, runtime = make_tools()

    with pytest.raises(DangerousCommandError):
        await tools.run_command(f"{program} something")
    assert runtime.exec_calls == []


@pytest.mark.parametrize("token", sorted(DANGEROUS_TOKENS))
async def test_a_developer_run_still_refuses_every_shell_operator(token):
    tools, runtime = make_tools()

    with pytest.raises(DangerousCommandError):
        await tools.run_command(f"ls {token} pwd")
    assert runtime.exec_calls == []


# --- create_run and the run task -------------------------------------------------------------


def _service(session, session_maker, **settings):
    return AgentService(
        session,
        session_maker,
        inline_settings(**settings),
        runtime=AgentRuntime(bus=InMemoryEventBus()),
    )


class _OpenHandsNamed(MockAgentProvider):
    # Plan 11 B4: a setup run needs the OpenHands provider; the mock stands in under its name.
    provider_name = "openhands"


async def test_the_role_is_stamped_on_the_row(db_session, monkeypatch):  # noqa: F811
    hold_runs(monkeypatch)

    async def _provider(_session, _settings):
        return _OpenHandsNamed()

    monkeypatch.setattr(agents_service_module, "provider_for_run", _provider)
    session, session_maker = db_session
    user, workspace = await seed(session)
    service = _service(session, session_maker)

    developer = await service.create_run(workspace.id, user.id, "hello")
    stored = await session.get(AgentRun, developer.id)
    await session.refresh(stored)
    assert stored.role == "developer"
    # One active run per workspace: end it before the next.
    stored.status = "completed"
    await session.commit()

    setup = await service.create_run(workspace.id, user.id, "prepare", role="devops")
    stored = await session.get(AgentRun, setup.id)
    await session.refresh(stored)
    assert stored.role == "devops"


async def test_a_setup_run_is_refused_while_the_allowlist_is_on(db_session, monkeypatch):  # noqa: F811
    hold_runs(monkeypatch)
    session, session_maker = db_session
    user, workspace = await seed(session)
    service = _service(
        session,
        session_maker,
        agent_command_allowlist_enabled=True,
        agent_command_allowlist=["pytest"],
    )

    with pytest.raises(SetupRunRefusedError, match="allowlist"):
        await service.create_run(workspace.id, user.id, "prepare", role="devops")
    count = await session.scalar(
        select(func.count()).select_from(AgentRun).where(AgentRun.workspace_id == workspace.id)
    )
    assert count == 0
    # A developer run is unaffected by the refusal.
    await service.create_run(workspace.id, user.id, "hello")


def test_setup_runs_are_on_by_default():
    assert inline_settings().agent_setup_runs_enabled is True


async def test_an_operator_can_turn_setup_runs_off(db_session, monkeypatch):  # noqa: F811
    hold_runs(monkeypatch)
    session, session_maker = db_session
    user, workspace = await seed(session)
    service = _service(session, session_maker, agent_setup_runs_enabled=False)

    with pytest.raises(SetupRunRefusedError, match="AGENT_SETUP_RUNS_ENABLED"):
        await service.create_run(workspace.id, user.id, "prepare", role="devops")
    count = await session.scalar(
        select(func.count()).select_from(AgentRun).where(AgentRun.workspace_id == workspace.id)
    )
    assert count == 0
    # Developer runs are not affected by the switch.
    await service.create_run(workspace.id, user.id, "hello")


class _Recording(MockAgentProvider):
    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.tools: list = []

    async def stream_response(self, prompt, tools, stop_event):
        self.prompts.append(prompt)
        self.tools.append(tools)
        async for event in super().stream_response(prompt, tools, stop_event):
            yield event


@pytest.mark.parametrize("role", ["developer", "devops"])
async def test_the_run_task_reads_its_role_from_the_row(db_session, monkeypatch, role):  # noqa: F811
    session, session_maker = db_session
    user, workspace = await seed(session)
    run = AgentRun(
        workspace_id=workspace.id,
        user_id=user.id,
        prompt="set things up",
        status="thinking",
        provider="mock",
        model="mock-agent",
        role=role,
    )
    session.add(run)
    await session.commit()
    provider = _Recording()

    async def _provider(_session, _settings):
        return provider

    monkeypatch.setattr(agents_service_module, "provider_for_run", _provider)
    # Plan 11 B5: a completed devops run starts its setup proof; not what this test checks.
    monkeypatch.setattr(AgentService, "_start_setup_proof", _no_proof)
    service = _service(session, session_maker)

    await service._execute_run(run.id, asyncio.Event())

    [prompt] = provider.prompts
    [tools] = provider.tools
    if role == "devops":
        assert prompt.startswith(agent_role("devops").preamble or "")
        assert prompt.endswith("set things up")
        assert tools.setup_mode is True
        assert tools.command_timeout_seconds == 600
    else:
        assert prompt == "set things up"
        assert tools.setup_mode is False
        assert tools.command_timeout_seconds == inline_settings().agent_command_timeout_seconds


# --- the route -------------------------------------------------------------------------------


class _Audit:
    def __init__(self) -> None:
        self.records: list[dict] = []

    async def record(self, **values) -> None:
        self.records.append(values)


async def test_the_setup_route_starts_a_devops_run_and_audits_it(agent_context):  # noqa: F811
    _user, workspace, service = agent_context
    audit = _Audit()
    app.dependency_overrides[audit_support.get_audit_log_service] = lambda: audit

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await login(client)
        response = await client.post(f"/workspaces/{workspace.id}/agent/setup-runs", json={})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["role"] == "devops"
    assert body["prompt"] == "Prepare this repository's development environment."
    assert service.created_roles == ["devops"]
    [record] = audit.records
    assert record["action"] == "agent_setup_run_started"
    assert record["target_id"] == service.last_run_id


async def test_the_setup_route_says_why_it_was_refused(agent_context):  # noqa: F811
    _user, workspace, service = agent_context
    service.refuse_setup = True
    app.dependency_overrides[audit_support.get_audit_log_service] = lambda: _Audit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await login(client)
        response = await client.post(
            f"/workspaces/{workspace.id}/agent/setup-runs", json={"prompt": "Install Postgres"}
        )

    assert response.status_code == 409
    assert "allowlist" in response.json()["detail"]


async def test_the_setup_route_is_rate_limited_like_agent_runs():
    route = next(
        r for r in agents_module.router.routes if getattr(r, "path", "").endswith("/setup-runs")
    )
    calls = {d.call for d in route.dependant.dependencies}
    assert agents_module.enforce_agent_run_rate_limit in calls


async def _no_proof(self, run_id) -> None:
    return None
