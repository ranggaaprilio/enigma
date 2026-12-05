# ruff: noqa: F811  (db_session is an imported pytest fixture)
"""Plan 12 C2: a run asks another role by leaving a request, and its turn ends.

The request is a stored row (``agent_requests``); nothing acts on it yet (C3). Who may ask is the
profile (``request_targets``), the row (``allow_requests``), a conversation to answer into, and a
routed target. ``ROUTED_ROLES`` is empty in C2, so these tests route ``devops`` themselves.
"""

from __future__ import annotations

import asyncio
import tempfile
from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api import auth as auth_module
from app.db.session import get_db_session
from app.main import app
from app.models import AgentRequest, AgentRun, AgentSession, AuditLog
from app.services import agent_requests
from app.services import agents as agents_service_module
from app.services.agent_providers import MockAgentProvider, ProviderEvent
from app.services.agent_roles import BASE_TOOL_NAMES, agent_role
from app.services.agent_tools import REQUEST_OPEN_MESSAGE, WorkspaceToolError
from app.services.agents import AgentRuntime, AgentService
from app.services.runtime import InMemoryEventBus
from tests.run_fixtures import db_session, hold_runs, inline_settings, seed  # noqa: F401
from tests.test_agent_editing_tools import make_tools
from tests.test_verification_api import override_get_current_user


@pytest.fixture
def routed(monkeypatch):
    monkeypatch.setattr(agent_requests, "ROUTED_ROLES", frozenset({"devops"}))


class _Hints:
    def __init__(self) -> None:
        self.published: list[tuple] = []

    async def publish(self, user_id, payload) -> None:
        self.published.append((user_id, payload))


async def _asking_run(
    session,
    *,
    role="developer",
    allow_requests=True,
    in_session=True,
    status="executing",
    owner=None,
):
    user, workspace = owner or await seed(session)
    session_id = None
    if in_session:
        agent_session = AgentSession(workspace_id=workspace.id, user_id=user.id)
        session.add(agent_session)
        await session.flush()
        session_id = agent_session.id
    run = AgentRun(
        workspace_id=workspace.id,
        user_id=user.id,
        session_id=session_id,
        prompt="add a session cache",
        status=status,
        provider="mock",
        model="mock-agent",
        role=role,
        allow_requests=allow_requests,
    )
    session.add(run)
    await session.commit()
    return user, workspace, run


def _service(session, session_maker, **settings):
    return AgentService(
        session,
        session_maker,
        inline_settings(**settings),
        runtime=AgentRuntime(bus=InMemoryEventBus()),
    )


async def _count(session, workspace_id) -> int:
    return await session.scalar(
        select(func.count())
        .select_from(AgentRequest)
        .where(AgentRequest.workspace_id == workspace_id)
    )


# --- who may ask ------------------------------------------------------------------------------


def test_the_routed_roles_are_the_orchestrators_routes():
    from app.services import agent_orchestration

    assert agent_requests.ROUTED_ROLES == frozenset(agent_orchestration.ROUTES)


def test_only_the_developer_profile_can_ask():
    assert agent_role("developer").request_targets == ("devops", "qa", "architect")
    assert "request_help" in agent_role("developer").tools
    for name in ("devops", "qa", "reviewer", "architect"):
        assert agent_role(name).request_targets == ()
        assert "request_help" not in agent_role(name).tools


@pytest.mark.parametrize(
    ("role", "allow_requests", "in_session", "expected"),
    [
        ("developer", True, True, True),
        ("developer", False, True, False),  # Spec Kit phase run, fix run
        ("developer", True, False, False),  # no conversation to answer into
        ("devops", True, True, False),
        ("qa", True, True, False),
        ("reviewer", True, True, False),
    ],
)
async def test_who_is_offered_the_tool(
    db_session, routed, role, allow_requests, in_session, expected
):
    session, _ = db_session
    _, _, run = await _asking_run(
        session, role=role, allow_requests=allow_requests, in_session=in_session
    )

    assert agent_requests.may_ask(run) is expected


async def test_nobody_is_offered_the_tool_while_nothing_is_routed(db_session, monkeypatch):
    monkeypatch.setattr(agent_requests, "ROUTED_ROLES", frozenset())
    session, _ = db_session
    _, workspace, run = await _asking_run(session)

    assert agent_requests.may_ask(run) is False
    with pytest.raises(agent_requests.AgentRequestError):
        await agent_requests.create_request(
            session, inline_settings(), run_id=run.id, to_role="devops", need="Redis"
        )
    assert await _count(session, workspace.id) == 0


# --- the record -------------------------------------------------------------------------------


async def test_a_request_is_stored_audited_and_hinted(db_session, routed):
    session, _ = db_session
    user, workspace, run = await _asking_run(session)
    hints = _Hints()

    request = await agent_requests.create_request(
        session,
        inline_settings(),
        run_id=run.id,
        to_role="devops",
        need="  Redis on 6379 for the session cache  ",
        runtime=hints,
    )

    stored = await session.get(AgentRequest, request.id)
    assert stored.workspace_id == workspace.id
    assert stored.session_id == run.session_id
    assert stored.from_run_id == run.id
    assert (stored.from_role, stored.to_role) == ("developer", "devops")
    assert stored.need == "Redis on 6379 for the session cache"
    assert stored.status == "pending"
    assert stored.result is None
    assert stored.handler_run_id is None and stored.answer_run_id is None
    assert stored.created_at is not None
    assert stored.resolved_at is None and stored.answered_at is None

    [audit] = (
        await session.scalars(
            select(AuditLog).where(
                AuditLog.action == "agent_request_created", AuditLog.target_id == str(request.id)
            )
        )
    ).all()
    assert audit.user_id == user.id
    assert audit.log_metadata == {
        "from_run_id": str(run.id),
        "from_role": "developer",
        "to_role": "devops",
    }
    assert "Redis" not in str(audit.log_metadata)

    assert hints.published == [
        (
            user.id,
            {
                "hint": "agent_request",
                "workspace_id": str(workspace.id),
                "session_id": str(run.session_id),
                "request_id": str(request.id),
                "status": "pending",
            },
        )
    ]


@pytest.mark.parametrize(
    ("to_role", "need", "message"),
    [
        ("qa", "check the cache", "no 'qa' role to ask"),
        ("root", "anything", "no 'root' role to ask"),
        ("devops", "   ", "Say what you need"),
        ("devops", "x" * 2001, "at most 2000 characters"),
    ],
)
async def test_a_malformed_request_is_refused(db_session, routed, to_role, need, message):
    session, _ = db_session
    _, workspace, run = await _asking_run(session)

    with pytest.raises(agent_requests.AgentRequestError, match=message):
        await agent_requests.create_request(
            session, inline_settings(), run_id=run.id, to_role=to_role, need=need
        )
    assert await _count(session, workspace.id) == 0


@pytest.mark.parametrize(
    "overrides",
    [
        {"allow_requests": False},
        {"in_session": False},
        {"role": "devops"},
        {"status": "completed"},
    ],
)
async def test_a_run_that_may_not_ask_is_refused(db_session, routed, overrides):
    session, _ = db_session
    _, workspace, run = await _asking_run(session, **overrides)

    with pytest.raises(agent_requests.AgentRequestError, match="cannot ask"):
        await agent_requests.create_request(
            session, inline_settings(), run_id=run.id, to_role="devops", need="Redis"
        )
    assert await _count(session, workspace.id) == 0


async def test_a_second_request_while_one_is_open_is_refused(db_session, routed):
    session, _ = db_session
    _, workspace, run = await _asking_run(session)
    settings = inline_settings()
    await agent_requests.create_request(
        session, settings, run_id=run.id, to_role="devops", need="Redis", runtime=_Hints()
    )

    with pytest.raises(agent_requests.AgentRequestError, match="already open"):
        await agent_requests.create_request(
            session, settings, run_id=run.id, to_role="devops", need="PostgreSQL"
        )
    assert await _count(session, workspace.id) == 1


async def test_a_failed_audit_does_not_undo_a_recorded_request(db_session, routed, monkeypatch):
    session, _ = db_session
    _, workspace, run = await _asking_run(session)
    hints = _Hints()

    async def _broken(self, **kwargs):
        raise RuntimeError("audit store is down")

    monkeypatch.setattr(agent_requests.AuditLogService, "record", _broken)

    request = await agent_requests.create_request(
        session, inline_settings(), run_id=run.id, to_role="devops", need="Redis", runtime=hints
    )

    assert request.status == "pending"
    assert await _count(session, workspace.id) == 1
    assert [payload["request_id"] for _, payload in hints.published] == [str(request.id)]


async def test_losing_the_race_for_the_open_request_reads_as_a_refusal(
    db_session, routed, monkeypatch
):
    session, _ = db_session
    _, workspace, run = await _asking_run(session)
    settings = inline_settings()
    await agent_requests.create_request(
        session, settings, run_id=run.id, to_role="devops", need="Redis", runtime=_Hints()
    )
    # The pre-check saw no open request; the index is what refuses the second one.
    monkeypatch.setattr(agent_requests, "OPEN_AGENT_REQUEST_STATUSES", ())

    with pytest.raises(agent_requests.AgentRequestError, match="already open"):
        await agent_requests.create_request(
            session, settings, run_id=run.id, to_role="devops", need="PostgreSQL"
        )
    assert await _count(session, workspace.id) == 1


async def test_the_database_holds_one_open_request_per_workspace(db_session, routed):
    session, _ = db_session
    _, workspace, run = await _asking_run(session)

    def _row(status):
        return AgentRequest(
            workspace_id=workspace.id,
            session_id=run.session_id,
            from_run_id=run.id,
            from_role="developer",
            to_role="devops",
            need="Redis",
            status=status,
        )

    session.add_all([_row("pending"), _row("fulfilled"), _row("failed")])
    await session.flush()
    with pytest.raises(IntegrityError, match="uq_agent_requests_one_open_per_workspace"):
        async with session.begin_nested():
            session.add(_row("running"))
            await session.flush()


async def test_a_conversation_has_a_request_budget(db_session, routed):
    session, _ = db_session
    _, workspace, run = await _asking_run(session)
    settings = inline_settings(agent_requests_per_session=2)
    session.add_all(
        AgentRequest(
            workspace_id=workspace.id,
            session_id=run.session_id,
            from_run_id=run.id,
            from_role="developer",
            to_role="devops",
            need=f"need {index}",
            status="fulfilled",
        )
        for index in range(2)
    )
    await session.commit()

    with pytest.raises(agent_requests.AgentRequestError, match="used its 2 requests"):
        await agent_requests.create_request(
            session, settings, run_id=run.id, to_role="devops", need="one more"
        )
    assert await _count(session, workspace.id) == 2


def test_the_default_budget_is_five_requests_per_conversation():
    assert inline_settings().agent_requests_per_session == 5


# --- the tool ---------------------------------------------------------------------------------


def _tools_for(role_name: str, requester=None):
    tools, runtime = make_tools()
    tools.allowed_tools = frozenset(agent_role(role_name).tools)
    tools.help_requester = requester
    return tools, runtime


async def _recorded(role: str, need: str) -> str:
    return f"Request recorded for the {role} role."


def test_the_tool_is_listed_only_for_a_run_that_may_ask():
    # Imported here: importing the OpenHands SDK runs load_dotenv() (AGENTS.md gotcha 14).
    from app.services.openhands_provider import agent_tool_specs

    asking, _ = _tools_for("developer", _recorded)
    silent, _ = _tools_for("developer")
    setup, _ = _tools_for("devops", _recorded)
    setup.command_registrar = lambda proposal: asyncio.sleep(0, "ok")

    assert [spec.name for spec in agent_tool_specs(asking, "b")] == [
        *BASE_TOOL_NAMES,
        "request_help",
    ]
    assert [spec.name for spec in agent_tool_specs(silent, "b")] == list(BASE_TOOL_NAMES)
    assert "request_help" not in [spec.name for spec in agent_tool_specs(setup, "b")]


async def test_tools_without_a_requester_refuse_request_help():
    tools, _ = _tools_for("developer")

    with pytest.raises(WorkspaceToolError, match="request_help is not available"):
        await tools.request_help("devops", "Redis")
    assert tools.request_open is False


async def test_a_role_without_the_tool_cannot_ask_even_with_a_requester():
    tools, _ = _tools_for("devops", _recorded)

    with pytest.raises(WorkspaceToolError, match="request_help is not available"):
        await tools.request_help("devops", "Redis")


async def test_after_a_request_every_tool_call_is_refused():
    tools, runtime = _tools_for("developer", _recorded)

    assert await tools.request_help("devops", "Redis") == "Request recorded for the devops role."

    assert tools.request_open is True
    for call in (
        tools.list_files(),
        tools.read_file("README.md"),
        tools.write_file("a.py", "x = 1\n"),
        tools.run_command("pytest"),
        tools.git_status(),
        tools.request_help("devops", "PostgreSQL"),
    ):
        with pytest.raises(WorkspaceToolError) as refused:
            await call
        assert str(refused.value) == REQUEST_OPEN_MESSAGE
    assert runtime.fake_fs.uploads == []
    assert runtime.exec_calls == []


async def test_a_refused_request_leaves_the_run_free_to_work():
    async def _refuse(role: str, need: str) -> str:
        raise WorkspaceToolError("There is no 'qa' role to ask.")

    tools, _ = _tools_for("developer", _refuse)

    with pytest.raises(WorkspaceToolError, match="no 'qa' role"):
        await tools.request_help("qa", "check it")
    assert tools.request_open is False
    # Nothing is refused: the guard every tool starts with lets the next call through.
    tools._require_tool("write_file")


# --- ending the turn --------------------------------------------------------------------------


def _scripted_llm(*tool_calls):
    from openhands.sdk.llm import Message, MessageToolCall, TextContent
    from openhands.sdk.testing import TestLLM

    return TestLLM.from_messages(
        [
            Message(
                role="assistant",
                content=[TextContent(text="")],
                tool_calls=[
                    MessageToolCall(
                        id=str(index), name=name, arguments=arguments, origin="completion"
                    )
                    for index, (name, arguments) in enumerate(tool_calls)
                ],
            ),
            # Reached only if the request did not end the conversation.
            Message(role="assistant", content=[TextContent(text="I kept going.")]),
        ]
    )


async def _run_conversation(tools, llm) -> tuple[str, list[str]]:
    """Drive a real OpenHands conversation over ``tools`` with a scripted LLM."""
    from openhands.sdk import Agent, Conversation

    from app.services.openhands_provider import agent_tool_specs
    from app.services.openhands_tools import (
        DaytonaToolBridge,
        register_daytona_bridge,
        unregister_daytona_bridge,
    )

    bridge_id = register_daytona_bridge(
        DaytonaToolBridge(tools, asyncio.get_running_loop(), asyncio.Event())
    )
    observations: list[str] = []

    def on_event(event) -> None:
        observation = getattr(event, "observation", None)
        if observation is not None:
            observations.append(observation.text)

    def work() -> str:
        with tempfile.TemporaryDirectory(prefix="enigma-test-") as workspace:
            conversation = Conversation(
                agent=Agent(
                    llm=llm, tools=agent_tool_specs(tools, bridge_id), include_default_tools=[]
                ),
                workspace=workspace,
                callbacks=[on_event],
                max_iteration_per_run=5,
                visualizer=None,
            )
            try:
                conversation.send_message("Add a session cache.")
                conversation.run()
                return str(conversation.state.execution_status.value)
            finally:
                conversation.close()

    try:
        return await asyncio.to_thread(work), observations
    finally:
        unregister_daytona_bridge(bridge_id)


async def test_a_recorded_request_finishes_the_conversation():
    asked: list[tuple[str, str]] = []

    async def _record(role: str, need: str) -> str:
        asked.append((role, need))
        return "Request recorded."

    tools, runtime = _tools_for("developer", _record)
    llm = _scripted_llm(
        ("request_help", '{"role": "devops", "need": "Redis on 6379"}'),
        # The same batch: it still executes, so the tools must refuse it.
        ("write_file", '{"path": "cache.py", "content": "x = 1"}'),
    )

    status, observations = await _run_conversation(tools, llm)

    # "finished" is what the provider maps to a completed run; "paused" would be a stopped one.
    assert status == "finished"
    assert asked == [("devops", "Redis on 6379")]
    assert observations == ["Request recorded.", REQUEST_OPEN_MESSAGE]
    assert runtime.fake_fs.uploads == []
    # The second scripted reply was never asked for: the agent did not get another turn.
    assert llm.remaining_responses == 1


async def test_a_refused_request_does_not_finish_the_conversation():
    async def _refuse(role: str, need: str) -> str:
        raise WorkspaceToolError("This conversation has used its 5 requests.")

    tools, _ = _tools_for("developer", _refuse)
    llm = _scripted_llm(("request_help", '{"role": "devops", "need": "Redis"}'))

    status, observations = await _run_conversation(tools, llm)

    assert observations == ["This conversation has used its 5 requests."]
    # The agent read the refusal and went on to its own (scripted) final message.
    assert status == "finished"
    assert llm.remaining_responses == 0


# --- the run ----------------------------------------------------------------------------------


class _OpenHandsNamed(MockAgentProvider):
    provider_name = "openhands"


class _Asking(MockAgentProvider):
    """A provider whose agent asks for Redis and then tries to keep working."""

    def __init__(self) -> None:
        self.tools: list = []
        self.after: list[str] = []

    async def stream_response(self, prompt, tools, stop_event):
        self.tools.append(tools)
        yield ProviderEvent("status", "executing", {"status": "executing"})
        if tools.help_requester is not None:
            await tools.request_help("devops", "Redis on 6379 for the session cache")
            try:
                await tools.write_file("cache.py", "x = 1\n")
            except WorkspaceToolError as error:
                self.after.append(str(error))
        yield ProviderEvent("output_text", "done", {"tokens_used": 2})


@pytest.mark.parametrize("allow_requests", [True, False])
async def test_a_run_that_asks_ends_completed_with_one_pending_request(
    db_session, monkeypatch, routed, allow_requests
):
    session, session_maker = db_session
    _, workspace, run = await _asking_run(
        session, allow_requests=allow_requests, status="thinking"
    )
    provider = _Asking()

    async def _provider(_session, _settings):
        return provider

    monkeypatch.setattr(agents_service_module, "provider_for_run", _provider)
    verified, driven = [], []

    async def _auto_verify(self, run_id) -> None:
        verified.append(run_id)

    from app.services import agent_orchestration

    monkeypatch.setattr(AgentService, "_auto_verify", _auto_verify)
    monkeypatch.setattr(
        agent_orchestration,
        "start_request_driver",
        lambda request_id, _settings, _maker: driven.append(request_id),
    )
    service = _service(session, session_maker)

    await service._execute_run(run.id, asyncio.Event())

    await session.refresh(run)
    assert run.status == "completed"
    # Plan 12 C3: a run that asked is handed to the orchestrator and is not verified (it is
    # not finished work); a run that did not ask is verified as before.
    assert (len(driven), verified) == ((1, []) if allow_requests else (0, [run.id]))
    [tools] = provider.tools
    requests = (
        await session.scalars(
            select(AgentRequest).where(AgentRequest.workspace_id == workspace.id)
        )
    ).all()
    if allow_requests:
        assert provider.after == [REQUEST_OPEN_MESSAGE]
        [request] = requests
        assert request.from_run_id == run.id
        assert request.session_id == run.session_id
        assert (request.to_role, request.status) == ("devops", "pending")
        assert request.need == "Redis on 6379 for the session cache"
    else:
        assert tools.help_requester is None
        assert requests == []


async def test_create_run_stamps_whether_the_run_may_ask(db_session, monkeypatch):
    hold_runs(monkeypatch)
    session, session_maker = db_session
    user, workspace = await seed(session)
    service = _service(session, session_maker)

    quiet = await service.create_run(workspace.id, user.id, "hello")
    stored = await session.get(AgentRun, quiet.id)
    await session.refresh(stored)
    assert stored.allow_requests is False
    stored.status = "completed"
    await session.commit()

    asking = await service.create_run(workspace.id, user.id, "hello", allow_requests=True)
    stored = await session.get(AgentRun, asking.id)
    await session.refresh(stored)
    assert stored.allow_requests is True


async def test_a_turn_in_a_conversation_may_ask(db_session, monkeypatch):
    hold_runs(monkeypatch)
    session, session_maker = db_session
    user, workspace = await seed(session)
    agent_session = AgentSession(workspace_id=workspace.id, user_id=user.id)
    session.add(agent_session)
    await session.commit()
    service = _service(session, session_maker)

    run = await service.append_turn(workspace.id, agent_session.id, user.id, "add a cache")

    stored = await session.get(AgentRun, run.id)
    await session.refresh(stored)
    assert stored.allow_requests is True
    assert stored.session_id == agent_session.id


# --- the list ---------------------------------------------------------------------------------


@pytest.fixture
async def api(db_session):
    session, _ = db_session

    async def _session():
        yield session

    app.dependency_overrides[get_db_session] = _session
    yield session
    app.dependency_overrides.clear()


async def _get(workspace_id, **params):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.get(f"/workspaces/{workspace_id}/agent/requests", params=params)


async def test_the_list_returns_a_workspaces_requests_newest_first(api, routed):
    session = api
    user, workspace, run = await _asking_run(session)
    _, _, other_run = await _asking_run(session, owner=(user, workspace), status="completed")
    older = AgentRequest(
        workspace_id=workspace.id,
        session_id=other_run.session_id,
        from_run_id=other_run.id,
        from_role="developer",
        to_role="devops",
        need="PostgreSQL",
        status="fulfilled",
        result="PostgreSQL is running on 127.0.0.1:5432",
        # Explicit: now() is the transaction's start, and the test runs in one transaction.
        created_at=datetime.now(UTC) - timedelta(hours=1),
    )
    session.add(older)
    await session.commit()
    newer = await agent_requests.create_request(
        session, inline_settings(), run_id=run.id, to_role="devops", need="Redis", runtime=_Hints()
    )
    app.dependency_overrides[auth_module.get_current_user] = await override_get_current_user(
        user
    )

    everything = await _get(workspace.id)
    one_conversation = await _get(workspace.id, session_id=str(run.session_id))

    assert everything.status_code == 200, everything.text
    assert [row["id"] for row in everything.json()] == [str(newer.id), str(older.id)]
    assert everything.json()[1]["result"] == "PostgreSQL is running on 127.0.0.1:5432"
    [row] = one_conversation.json()
    assert row["id"] == str(newer.id)
    assert row["need"] == "Redis"
    assert row["status"] == "pending"
    assert row["from_role"] == "developer" and row["to_role"] == "devops"
    assert row["from_run_id"] == str(run.id)


async def test_the_list_is_hidden_from_someone_outside_the_workspace(api, routed):
    session = api
    _, workspace, run = await _asking_run(session)
    await agent_requests.create_request(
        session, inline_settings(), run_id=run.id, to_role="devops", need="Redis", runtime=_Hints()
    )
    stranger, _ = await seed(session)
    await session.commit()
    app.dependency_overrides[auth_module.get_current_user] = await override_get_current_user(
        stranger
    )

    response = await _get(workspace.id)

    assert response.status_code == 404
    assert "Redis" not in response.text
