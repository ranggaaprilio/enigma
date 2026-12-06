import asyncio
import threading
from collections.abc import Coroutine, Sequence
from concurrent.futures import Future
from typing import Any, Literal
from uuid import uuid4

from openhands.sdk.conversation.state import ConversationExecutionStatus
from openhands.sdk.tool import (
    Action,
    Observation,
    ToolAnnotations,
    ToolDefinition,
    ToolExecutor,
    register_tool,
)
from pydantic import BaseModel, Field

from app.services.agent_tools import CommandProposal, WorkspaceTools
from app.services.verification.probes import MAX_PROBES, Probe


class OpenHandsToolStoppedError(Exception):
    pass


class DaytonaToolBridge:
    def __init__(
        self,
        tools: WorkspaceTools,
        loop: asyncio.AbstractEventLoop,
        stop_event: asyncio.Event,
    ) -> None:
        self.tools = tools
        self.loop = loop
        self.stop_event = stop_event
        self._futures: set[Future[Any]] = set()
        self._futures_lock = threading.Lock()

    def execute(self, coroutine: Coroutine[Any, Any, Any]) -> Any:
        if self.stop_event.is_set():
            coroutine.close()
            raise OpenHandsToolStoppedError("Agent run was stopped")
        future = asyncio.run_coroutine_threadsafe(coroutine, self.loop)
        with self._futures_lock:
            self._futures.add(future)
        try:
            result = future.result()
        except BaseException:
            future.cancel()
            raise
        finally:
            with self._futures_lock:
                self._futures.discard(future)
        if self.stop_event.is_set():
            raise OpenHandsToolStoppedError("Agent run was stopped")
        return result

    def interrupt(self) -> None:
        with self._futures_lock:
            futures = list(self._futures)
        for future in futures:
            future.cancel()


_BRIDGES: dict[str, DaytonaToolBridge] = {}
_BRIDGES_LOCK = threading.Lock()


def register_daytona_bridge(bridge: DaytonaToolBridge) -> str:
    bridge_id = uuid4().hex
    with _BRIDGES_LOCK:
        _BRIDGES[bridge_id] = bridge
    return bridge_id


def unregister_daytona_bridge(bridge_id: str) -> None:
    with _BRIDGES_LOCK:
        _BRIDGES.pop(bridge_id, None)


def get_daytona_bridge(bridge_id: str) -> DaytonaToolBridge:
    with _BRIDGES_LOCK:
        bridge = _BRIDGES.get(bridge_id)
    if bridge is None:
        raise RuntimeError("Daytona tool bridge is no longer available")
    return bridge


class ListFilesAction(Action):
    path: str | None = Field(default=None, description="Relative directory to inspect.")
    limit: int = Field(default=200, ge=1, le=200)


class ReadFileAction(Action):
    path: str = Field(description="Relative path of the text file to read.")
    max_chars: int = Field(default=20_000, ge=1, le=100_000)


class WriteFileAction(Action):
    path: str = Field(description="Relative path of the file to create or replace.")
    content: str = Field(description="Complete UTF-8 content for the file.")


class RunCommandAction(Action):
    command: str = Field(
        description="A single safe command without shell control operators.",
        min_length=1,
        max_length=10_000,
    )


class ApplyPatchAction(Action):
    path: str = Field(description="Relative path of the file to edit.")
    patch: str = Field(
        description=(
            "One or more SEARCH/REPLACE blocks to apply to the file. Each block "
            "has the exact form:\n"
            "<<<<<<< SEARCH\n"
            "<exact existing text to find>\n"
            "=======\n"
            "<replacement text>\n"
            ">>>>>>> REPLACE\n"
            "The SEARCH text must match the current file content exactly and "
            "uniquely; otherwise the edit is rejected with no changes made."
        ),
        min_length=1,
        max_length=200_000,
    )


class SearchCodeAction(Action):
    query: str = Field(
        description="Regular-expression pattern to search for (ripgrep syntax).",
        min_length=1,
        max_length=1000,
    )
    path_glob: str | None = Field(
        default=None,
        description="Optional glob to scope the search, e.g. '*.py'.",
    )
    max_results: int = Field(default=200, ge=1, le=1000)


class GitStatusAction(Action):
    pass


class GitDiffAction(Action):
    path: str | None = Field(
        default=None,
        description="Optional relative path to diff a single file.",
    )
    base: str | None = Field(
        default=None,
        description=(
            "Optional commit id: diff the working tree against that commit instead of "
            "showing only uncommitted changes."
        ),
        max_length=40,
    )


class RegisterCommandAction(Action):
    """Plan 11 B4: record how to run part of this project (a setup run only)."""

    name: str = Field(description="Short name, e.g. 'install', 'app', 'postgres'.", max_length=160)
    command: str = Field(
        description="The shell command, run from the app root (or cwd).", max_length=4000
    )
    role: Literal["install", "migrate", "seed", "dev", "test", "custom"] = Field(
        description=(
            "install/migrate/seed/test: steps (command_kind 'task'). dev: the app itself, "
            "exactly one (command_kind 'service'). custom + command_kind 'service': a support "
            "service such as PostgreSQL."
        )
    )
    # Not ``kind``: that name is the OpenHands SDK's own Action discriminator.
    command_kind: Literal["task", "service"] = Field(
        description="'service' for a long-running process (with its port), else 'task'."
    )
    cwd: str | None = Field(default=None, description="Relative directory to run it in.")
    port: int | None = Field(
        default=None,
        ge=1,
        le=65535,
        description="The port a service listens on (required for a service).",
    )
    health_path: str | None = Field(
        default=None, description="A service's readiness path, e.g. '/health'."
    )


class RequestHelpAction(Action):
    """Plan 12 C2: ask another role for something outside this run's job. The turn ends."""

    role: str = Field(
        description="The role to ask: 'devops', 'qa' or 'architect'.", max_length=16
    )
    need: str = Field(
        description=(
            "What you need and why, in plain words, e.g. 'Redis on 6379 for the session "
            "cache'. One need per request."
        ),
        max_length=2000,
    )


class ProposedProbe(BaseModel):
    """One API probe: an HTTP request Enigma sends to the running app, and what it must answer."""

    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = Field(description="HTTP method.")
    path: str = Field(
        description="Path on the app, starting with '/', with any query string.", max_length=2000
    )
    expect_status: int = Field(ge=100, le=599, description="The status the app must answer.")
    body: dict[str, Any] | None = Field(
        default=None, description="Optional JSON object sent as the request body."
    )
    headers: dict[str, str] | None = Field(
        default=None, description="Optional request headers the app needs."
    )
    expect_json_contains: dict[str, Any] | None = Field(
        default=None,
        description="Optional JSON object the response body must contain (a subset match).",
    )


class ReportFindingAction(Action):
    """Plan 12 C5: one problem in the change under review (the reviewer role only)."""

    severity: Literal["blocking", "advisory"] = Field(
        description=(
            "'blocking': a defect that makes the change wrong (a crash, a wrong result, lost "
            "data, a security hole, asked-for behaviour that is missing). 'advisory': "
            "anything else worth a person's attention."
        )
    )
    file: str = Field(description="Path of the file, relative to the repository.", max_length=300)
    line: int | None = Field(default=None, ge=1, description="Line number, when there is one.")
    summary: str = Field(
        description="What is wrong and when it breaks, in one or two sentences.",
        min_length=1,
        max_length=500,
    )


class RecordDecisionAction(Action):
    """Plan 12 C7: the architect's one answer to the question it was asked."""

    # Not ``kind``: that is the SDK's own Action discriminator (as for register_command).
    decision_kind: Literal["clarification", "plan_change"] = Field(
        description=(
            "'clarification': the plan does not settle the question; this is the decision. "
            "'plan_change': any answer would contradict the approved plan; this is the change "
            "a person would have to make."
        )
    )
    # Loose caps here: a schema refusal makes the model retry until the SDK calls the run
    # stuck (found live). services/decision_log.py cuts to the stored lengths instead.
    title: str = Field(
        description="A short title, one line (longer is cut at 200 characters).",
        min_length=1,
        max_length=20_000,
    )
    decision: str = Field(
        description=(
            "The decision (or the proposed change), concrete enough to act on. Keep it under "
            "2000 characters: longer text is cut."
        ),
        min_length=1,
        max_length=20_000,
    )
    rationale: str = Field(
        description=(
            "Why: what in the plan, the spec or the code leads to it. Under 2000 characters; "
            "longer text is cut."
        ),
        min_length=1,
        max_length=20_000,
    )


class ProposeProbesAction(Action):
    """Plan 12 C4a: the checks the running app must pass (the QA role only)."""

    probes: list[ProposedProbe] = Field(
        description=(
            "Every probe, in the order to send them. Cover what must fail (bad input, a "
            "missing resource) as well as what must work."
        ),
        min_length=1,
        max_length=MAX_PROBES,
    )


class DaytonaToolObservation(Observation):
    path: str | None = None
    exit_code: int | None = None
    stdout: str | None = None
    stderr: str | None = None
    truncated: bool = False
    diff: str | None = None
    matches: list[dict[str, Any]] | None = None
    branch: str | None = None
    is_clean: bool | None = None
    files: list[dict[str, str]] | None = None


class DaytonaToolExecutor(ToolExecutor[Action, DaytonaToolObservation]):
    def __init__(self, bridge_id: str, operation: str) -> None:
        self.bridge_id = bridge_id
        self.operation = operation

    def __call__(
        self,
        action: Action,
        conversation: Any | None = None,
    ) -> DaytonaToolObservation:
        bridge = get_daytona_bridge(self.bridge_id)
        try:
            if self.operation == "list_files":
                assert isinstance(action, ListFilesAction)
                files = bridge.execute(bridge.tools.list_files(action.path, action.limit))
                content = "\n".join(files) if files else "Workspace has no visible files."
                return DaytonaToolObservation.from_text(text=content)
            if self.operation == "read_file":
                assert isinstance(action, ReadFileAction)
                content = bridge.execute(bridge.tools.read_file(action.path, action.max_chars))
                return DaytonaToolObservation.from_text(
                    text=content,
                    path=action.path,
                )
            if self.operation == "write_file":
                assert isinstance(action, WriteFileAction)
                path = bridge.execute(bridge.tools.write_file(action.path, action.content))
                return DaytonaToolObservation.from_text(
                    text=f"Wrote file: {path}",
                    path=path,
                )
            if self.operation == "run_command":
                assert isinstance(action, RunCommandAction)
                result = bridge.execute(bridge.tools.run_command(action.command))
                sections = []
                if result.stdout:
                    sections.append(result.stdout)
                if result.stderr:
                    sections.append(f"stderr:\n{result.stderr}")
                sections.append(f"exit_code: {result.exit_code}")
                if result.truncated:
                    sections.append("output_truncated: true")
                return DaytonaToolObservation.from_text(
                    text="\n".join(sections),
                    exit_code=result.exit_code,
                    stdout=result.stdout,
                    stderr=result.stderr,
                    truncated=result.truncated,
                    is_error=result.exit_code != 0,
                )
            if self.operation == "apply_patch":
                assert isinstance(action, ApplyPatchAction)
                result = bridge.execute(bridge.tools.apply_patch(action.path, action.patch))
                return DaytonaToolObservation.from_text(
                    text=(
                        f"Applied {result.blocks_applied} block(s) to {result.path}\n\n"
                        f"{result.diff}"
                    ),
                    path=result.path,
                    diff=result.diff,
                )
            if self.operation == "search_code":
                assert isinstance(action, SearchCodeAction)
                result = bridge.execute(
                    bridge.tools.search_code(
                        action.query, action.path_glob, action.max_results
                    )
                )
                matches = [
                    {"path": m.path, "line_number": m.line_number, "text": m.text}
                    for m in result.matches
                ]
                text = (
                    "\n".join(f"{m['path']}:{m['line_number']}: {m['text']}" for m in matches)
                    or "No matches found."
                )
                return DaytonaToolObservation.from_text(
                    text=text,
                    matches=matches,
                    truncated=result.truncated,
                )
            if self.operation == "git_status":
                assert isinstance(action, GitStatusAction)
                result = bridge.execute(bridge.tools.git_status())
                files = [{"path": f.path, "status": f.status} for f in result.files]
                if result.is_clean:
                    body = "working tree clean"
                else:
                    body = "\n".join(f"{f['status']} {f['path']}" for f in files)
                text = f"On branch {result.branch or '(detached)'}\n{body}"
                return DaytonaToolObservation.from_text(
                    text=text,
                    branch=result.branch,
                    is_clean=result.is_clean,
                    files=files,
                )
            if self.operation == "git_diff":
                assert isinstance(action, GitDiffAction)
                diff = bridge.execute(bridge.tools.git_diff(action.path, action.base))
                return DaytonaToolObservation.from_text(
                    text=diff or "No changes.",
                    path=action.path,
                    diff=diff,
                )
            if self.operation == "register_command":
                assert isinstance(action, RegisterCommandAction)
                text = bridge.execute(
                    bridge.tools.register_command(
                        CommandProposal(
                            name=action.name,
                            command=action.command,
                            role=action.role,
                            kind=action.command_kind,
                            cwd=action.cwd,
                            port=action.port,
                            health_path=action.health_path,
                        )
                    )
                )
                return DaytonaToolObservation.from_text(text=text)
            if self.operation == "request_help":
                assert isinstance(action, RequestHelpAction)
                text = bridge.execute(bridge.tools.request_help(action.role, action.need))
                # The request is recorded: end the conversation as *finished*, so the run
                # completes (only a completed run reaches the hand-over) instead of being
                # stopped. The SDK finishes only on its own FinishTool or a text reply, and
                # ``pause()`` would deadlock here (the step holds the state lock) and yields
                # ``paused``; a tool may set the state while the step holds that lock. Other
                # tool calls of the same batch still run: WorkspaceTools refuses them.
                if conversation is not None:
                    conversation.state.execution_status = ConversationExecutionStatus.FINISHED
                return DaytonaToolObservation.from_text(text=text)
            if self.operation == "propose_probes":
                assert isinstance(action, ProposeProbesAction)
                text = bridge.execute(
                    bridge.tools.propose_probes(
                        tuple(
                            Probe(
                                method=probe.method,
                                path=probe.path,
                                expect_status=probe.expect_status,
                                body=probe.body,
                                headers=probe.headers,
                                expect_json_contains=probe.expect_json_contains,
                            )
                            for probe in action.probes
                        )
                    )
                )
                return DaytonaToolObservation.from_text(text=text)
            if self.operation == "record_decision":
                assert isinstance(action, RecordDecisionAction)
                text = bridge.execute(
                    bridge.tools.record_decision(
                        action.decision_kind, action.title, action.decision, action.rationale
                    )
                )
                return DaytonaToolObservation.from_text(text=text)
            if self.operation == "report_finding":
                assert isinstance(action, ReportFindingAction)
                text = bridge.execute(
                    bridge.tools.report_finding(
                        action.severity, action.file, action.line, action.summary
                    )
                )
                return DaytonaToolObservation.from_text(text=text)
            raise RuntimeError(f"Unsupported Daytona tool operation: {self.operation}")
        except Exception as error:
            return DaytonaToolObservation.from_text(text=str(error), is_error=True)

    def interrupt(self) -> None:
        get_daytona_bridge(self.bridge_id).interrupt()


class ListFilesTool(ToolDefinition[ListFilesAction, DaytonaToolObservation]):
    name = "list_files"

    @classmethod
    def create(
        cls,
        conv_state: Any,
        bridge_id: str,
    ) -> Sequence["ListFilesTool"]:
        del conv_state
        return [
            cls(
                description="List files in the Daytona workspace using relative paths.",
                action_type=ListFilesAction,
                observation_type=DaytonaToolObservation,
                annotations=ToolAnnotations(
                    title="list_files",
                    readOnlyHint=True,
                    destructiveHint=False,
                    idempotentHint=True,
                    openWorldHint=False,
                ),
                executor=DaytonaToolExecutor(bridge_id, "list_files"),
            )
        ]


class ReadFileTool(ToolDefinition[ReadFileAction, DaytonaToolObservation]):
    name = "read_file"

    @classmethod
    def create(
        cls,
        conv_state: Any,
        bridge_id: str,
    ) -> Sequence["ReadFileTool"]:
        del conv_state
        return [
            cls(
                description="Read a UTF-8 text file from the Daytona workspace.",
                action_type=ReadFileAction,
                observation_type=DaytonaToolObservation,
                annotations=ToolAnnotations(
                    title="read_file",
                    readOnlyHint=True,
                    destructiveHint=False,
                    idempotentHint=True,
                    openWorldHint=False,
                ),
                executor=DaytonaToolExecutor(bridge_id, "read_file"),
            )
        ]


class WriteFileTool(ToolDefinition[WriteFileAction, DaytonaToolObservation]):
    name = "write_file"

    @classmethod
    def create(
        cls,
        conv_state: Any,
        bridge_id: str,
    ) -> Sequence["WriteFileTool"]:
        del conv_state
        return [
            cls(
                description=(
                    "Create or replace a UTF-8 file in the Daytona workspace. "
                    "Paths must be relative to the workspace."
                ),
                action_type=WriteFileAction,
                observation_type=DaytonaToolObservation,
                annotations=ToolAnnotations(
                    title="write_file",
                    readOnlyHint=False,
                    destructiveHint=True,
                    idempotentHint=True,
                    openWorldHint=False,
                ),
                executor=DaytonaToolExecutor(bridge_id, "write_file"),
            )
        ]


class RunCommandTool(ToolDefinition[RunCommandAction, DaytonaToolObservation]):
    name = "run_command"

    @classmethod
    def create(
        cls,
        conv_state: Any,
        bridge_id: str,
    ) -> Sequence["RunCommandTool"]:
        del conv_state
        return [
            cls(
                description=(
                    "Run one command in the Daytona workspace. Shell operators and "
                    "commands blocked by Enigma policy are rejected."
                ),
                action_type=RunCommandAction,
                observation_type=DaytonaToolObservation,
                annotations=ToolAnnotations(
                    title="run_command",
                    readOnlyHint=False,
                    destructiveHint=True,
                    idempotentHint=False,
                    openWorldHint=False,
                ),
                executor=DaytonaToolExecutor(bridge_id, "run_command"),
            )
        ]


class ApplyPatchTool(ToolDefinition[ApplyPatchAction, DaytonaToolObservation]):
    name = "apply_patch"

    @classmethod
    def create(
        cls,
        conv_state: Any,
        bridge_id: str,
    ) -> Sequence["ApplyPatchTool"]:
        del conv_state
        return [
            cls(
                description=(
                    "Edit a file in place by applying SEARCH/REPLACE blocks. "
                    "Prefer this over write_file for targeted edits: it avoids "
                    "rewriting the whole file and fails loudly (no overwrite) "
                    "when the search context does not match exactly."
                ),
                action_type=ApplyPatchAction,
                observation_type=DaytonaToolObservation,
                annotations=ToolAnnotations(
                    title="apply_patch",
                    readOnlyHint=False,
                    destructiveHint=True,
                    idempotentHint=False,
                    openWorldHint=False,
                ),
                executor=DaytonaToolExecutor(bridge_id, "apply_patch"),
            )
        ]


class SearchCodeTool(ToolDefinition[SearchCodeAction, DaytonaToolObservation]):
    name = "search_code"

    @classmethod
    def create(
        cls,
        conv_state: Any,
        bridge_id: str,
    ) -> Sequence["SearchCodeTool"]:
        del conv_state
        return [
            cls(
                description=(
                    "Search file contents in the workspace with a ripgrep-style "
                    "regex. Use this to locate symbols or text before editing."
                ),
                action_type=SearchCodeAction,
                observation_type=DaytonaToolObservation,
                annotations=ToolAnnotations(
                    title="search_code",
                    readOnlyHint=True,
                    destructiveHint=False,
                    idempotentHint=True,
                    openWorldHint=False,
                ),
                executor=DaytonaToolExecutor(bridge_id, "search_code"),
            )
        ]


class GitStatusTool(ToolDefinition[GitStatusAction, DaytonaToolObservation]):
    name = "git_status"

    @classmethod
    def create(
        cls,
        conv_state: Any,
        bridge_id: str,
    ) -> Sequence["GitStatusTool"]:
        del conv_state
        return [
            cls(
                description="Show the git status (branch and changed files) of the workspace.",
                action_type=GitStatusAction,
                observation_type=DaytonaToolObservation,
                annotations=ToolAnnotations(
                    title="git_status",
                    readOnlyHint=True,
                    destructiveHint=False,
                    idempotentHint=True,
                    openWorldHint=False,
                ),
                executor=DaytonaToolExecutor(bridge_id, "git_status"),
            )
        ]


class GitDiffTool(ToolDefinition[GitDiffAction, DaytonaToolObservation]):
    name = "git_diff"

    @classmethod
    def create(
        cls,
        conv_state: Any,
        bridge_id: str,
    ) -> Sequence["GitDiffTool"]:
        del conv_state
        return [
            cls(
                description=(
                    "Show the git diff of unstaged changes in the workspace, "
                    "optionally scoped to a single relative path, or against a commit id "
                    "given as base."
                ),
                action_type=GitDiffAction,
                observation_type=DaytonaToolObservation,
                annotations=ToolAnnotations(
                    title="git_diff",
                    readOnlyHint=True,
                    destructiveHint=False,
                    idempotentHint=True,
                    openWorldHint=False,
                ),
                executor=DaytonaToolExecutor(bridge_id, "git_diff"),
            )
        ]


class RegisterCommandTool(ToolDefinition[RegisterCommandAction, DaytonaToolObservation]):
    """Offered only to a setup run (``role="devops"``); see services/agent_roles.py."""

    name = "register_command"

    @classmethod
    def create(
        cls,
        conv_state: Any,
        bridge_id: str,
    ) -> Sequence["RegisterCommandTool"]:
        del conv_state
        return [
            cls(
                description=(
                    "Record how to run this project in Enigma's command registry: install, "
                    "migrate, seed and test steps, the app (role 'dev', command_kind "
                    "'service', with its port) and support services (role 'custom', "
                    "command_kind 'service'). Proposals stay disabled until a person enables "
                    "them; registering the same role and name again updates it."
                ),
                action_type=RegisterCommandAction,
                observation_type=DaytonaToolObservation,
                annotations=ToolAnnotations(
                    title="register_command",
                    readOnlyHint=False,
                    destructiveHint=False,
                    idempotentHint=True,
                    openWorldHint=False,
                ),
                executor=DaytonaToolExecutor(bridge_id, "register_command"),
            )
        ]


class RequestHelpTool(ToolDefinition[RequestHelpAction, DaytonaToolObservation]):
    """Offered only to a run that may ask (services/agent_requests.py ``may_ask``)."""

    name = "request_help"

    @classmethod
    def create(
        cls,
        conv_state: Any,
        bridge_id: str,
    ) -> Sequence["RequestHelpTool"]:
        del conv_state
        return [
            cls(
                description=(
                    "Ask another role for something outside your job: a service or a system "
                    "dependency you cannot install (role 'devops'), independent checks of "
                    "the behaviour you built, as API probes Enigma runs against the app (role "
                    "'qa'), or a design question the plan does not settle (role 'architect': "
                    "it answers with a written decision; outside a Spec Kit feature there is no "
                    "plan, so it answers from the code only). The request is recorded and your "
                    "turn ends at once; you are continued later with the answer. Do not work "
                    "around the need yourself."
                ),
                action_type=RequestHelpAction,
                observation_type=DaytonaToolObservation,
                annotations=ToolAnnotations(
                    title="request_help",
                    readOnlyHint=False,
                    destructiveHint=False,
                    idempotentHint=False,
                    openWorldHint=False,
                ),
                executor=DaytonaToolExecutor(bridge_id, "request_help"),
            )
        ]


class ProposeProbesTool(ToolDefinition[ProposeProbesAction, DaytonaToolObservation]):
    """Offered only to a role that proposes probes (``qa``); see services/agent_roles.py."""

    name = "propose_probes"

    @classmethod
    def create(
        cls,
        conv_state: Any,
        bridge_id: str,
    ) -> Sequence["ProposeProbesTool"]:
        del conv_state
        return [
            cls(
                description=(
                    "Record the API probes that prove the behaviour you were asked to check. "
                    "Enigma sends each one to the running app when the work is verified and "
                    "compares the status (and, if given, the JSON the answer must contain). "
                    "Call it once with every probe: the list cannot be changed afterwards, "
                    "and the agent whose work is checked cannot change it either."
                ),
                action_type=ProposeProbesAction,
                observation_type=DaytonaToolObservation,
                annotations=ToolAnnotations(
                    title="propose_probes",
                    readOnlyHint=False,
                    destructiveHint=False,
                    idempotentHint=False,
                    openWorldHint=False,
                ),
                executor=DaytonaToolExecutor(bridge_id, "propose_probes"),
            )
        ]


class ReportFindingTool(ToolDefinition[ReportFindingAction, DaytonaToolObservation]):
    """Offered only to a role that reports findings (``reviewer``); see services/agent_roles.py."""

    name = "report_finding"

    @classmethod
    def create(
        cls,
        conv_state: Any,
        bridge_id: str,
    ) -> Sequence["ReportFindingTool"]:
        del conv_state
        return [
            cls(
                description=(
                    "Report one problem in the change you are reviewing. Call it once per "
                    "problem. A person sees every finding before approving the change, and a "
                    "blocking finding is sent back to be fixed first. A finding cannot be "
                    "changed or withdrawn."
                ),
                action_type=ReportFindingAction,
                observation_type=DaytonaToolObservation,
                annotations=ToolAnnotations(
                    title="report_finding",
                    readOnlyHint=False,
                    destructiveHint=False,
                    idempotentHint=False,
                    openWorldHint=False,
                ),
                executor=DaytonaToolExecutor(bridge_id, "report_finding"),
            )
        ]


RECORD_DECISION_DESCRIPTION = (
    "Answer the question you were asked with one written decision. Call it exactly once. "
    "decision_kind 'clarification': the plan does not settle it; in a Spec Kit feature the "
    "decision is appended to the feature's decisions.md, which every other role reads. "
    "decision_kind 'plan_change': any answer would contradict the approved plan; nothing is "
    "written and a person decides whether the plan changes. Outside a Spec Kit feature there is "
    "no plan and no decision log: only 'clarification' is accepted, and it goes back to the run "
    "that asked."
)


class RecordDecisionTool(ToolDefinition[RecordDecisionAction, DaytonaToolObservation]):
    """Offered only to a role that records decisions (``architect``); see agent_roles.py."""

    name = "record_decision"

    @classmethod
    def create(
        cls,
        conv_state: Any,
        bridge_id: str,
    ) -> Sequence["RecordDecisionTool"]:
        del conv_state
        return [
            cls(
                description=RECORD_DECISION_DESCRIPTION,
                action_type=RecordDecisionAction,
                observation_type=DaytonaToolObservation,
                annotations=ToolAnnotations(
                    title="record_decision",
                    readOnlyHint=False,
                    destructiveHint=False,
                    idempotentHint=False,
                    openWorldHint=False,
                ),
                executor=DaytonaToolExecutor(bridge_id, "record_decision"),
            )
        ]


register_tool(ListFilesTool.name, ListFilesTool)
register_tool(ReadFileTool.name, ReadFileTool)
register_tool(WriteFileTool.name, WriteFileTool)
register_tool(RunCommandTool.name, RunCommandTool)
register_tool(ApplyPatchTool.name, ApplyPatchTool)
register_tool(SearchCodeTool.name, SearchCodeTool)
register_tool(GitStatusTool.name, GitStatusTool)
register_tool(GitDiffTool.name, GitDiffTool)
register_tool(RegisterCommandTool.name, RegisterCommandTool)
register_tool(RequestHelpTool.name, RequestHelpTool)
register_tool(ProposeProbesTool.name, ProposeProbesTool)
register_tool(ReportFindingTool.name, ReportFindingTool)
register_tool(RecordDecisionTool.name, RecordDecisionTool)
