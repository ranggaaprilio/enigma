"""Per-role choices for agent runs (Plan 11 B3): prompt preamble, command policy, timeout.

``agent_runs.role`` names the role; ``developer`` is every run that existed before B3. A
**setup run** is a run with ``role="devops"``: it prepares the environment, so it must install
runtimes and dependencies and run shell pipelines, which the developer policy forbids.

**In setup mode the sandbox floor and the egress policy are the only boundary.** The command is
the raw string run by the sandbox shell (validating argv cannot work: re-quoting turns operators
into literals, and paths in the program name are rejected). ``SETUP_ADVISORY_REFUSED`` is a
best-effort, first-word refusal for a fast, clear error; it is advisory, never a control
(``true && sudo x`` passes it). On OpenSandbox the floor (non-root, CapEff 0, NoNewPrivs 1) makes
``sudo``/``apt`` fail and there is no Docker daemon. On Daytona the image's ``daytona`` user has
passwordless ``sudo``, so there the "no sudo" instruction is a convention and Daytona's own
isolation is the boundary.

Plan 12 C1 adds ``qa`` and ``reviewer``: each profile now also names the role's **tool set**
(the only tools the run is offered, and the only ones its executor accepts), whether a completed
run is verified (``auto_verify``, the developer only), whether only Enigma may start it
(``system_only``) and whether it is useless without tools (``requires_tools``). C7 gives
``architect`` its profile: it reads the plan and the code and answers one question with
``record_decision``. A role's permissions come from its profile and nowhere else.

**The tool set is what a role is offered, not what it can do to the sandbox.** Nothing may rely
on "qa (or the reviewer, or the architect) cannot change code" until these are closed:

- ``qa`` has ``run_command`` under the *standard* policy, which checks the first word against a
  denylist and refuses shell operators. Everything else passes: ``cp``, ``sed -i`` or an
  interpreter writes files; ``env git ...`` runs git; an interpreter reaches the public
  network; a test suite runs the repository's own code. With ``AGENT_COMMAND_DENY_DANGEROUS``
  off (and no allowlist) it is the raw shell. So qa can do what a developer run's commands can.
- ``reviewer`` and ``architect`` have no ``run_command``, but ``git_status`` / ``git_diff``
  run ``git`` in a repository whose ``.git/config`` an earlier run could have written
  (``core.fsmonitor``, ``diff.external``), and ``read_file`` resolves paths lexically, so a
  symlink in the repository is followed. Repository content alone cannot set the former; the
  latter it can.

A step that needs the code unchanged after a qa, reviewer or architect run must check the diff
itself.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from app.core.config import Settings

# Every value ``agent_runs.role`` accepts (``ck_agent_runs_role``). A name is not a profile.
AGENT_ROLE_NAMES = ("developer", "devops", "qa", "reviewer", "architect")

# The workspace tools, in the order a run is offered them.
BASE_TOOL_NAMES = (
    "list_files",
    "read_file",
    "write_file",
    "run_command",
    "apply_patch",
    "search_code",
    "git_status",
    "git_diff",
)
REGISTER_COMMAND = "register_command"
# Plan 12 C2: leave a request for another role; the turn ends.
REQUEST_HELP = "request_help"
# Plan 12 C4a: the QA role writes the API probes a conversation's work is verified with.
PROPOSE_PROBES = "propose_probes"
# Plan 12 C5: the reviewer role reports what is wrong with a change under verification.
REPORT_FINDING = "report_finding"
# Plan 12 C7: the architect role answers a question with one written decision.
RECORD_DECISION = "record_decision"
ALL_TOOL_NAMES = (
    *BASE_TOOL_NAMES,
    REGISTER_COMMAND,
    REQUEST_HELP,
    PROPOSE_PROBES,
    REPORT_FINDING,
    RECORD_DECISION,
)

# Advisory first words for a setup run (see the module docstring): never a boundary.
SETUP_ADVISORY_REFUSED = frozenset(
    {"sudo", "su", "docker", "docker-compose", "mount", "mkfs", "dd", "git"}
)

SETUP_PREAMBLE = """You are preparing this repository's development environment (a setup run).

- Inspect the repository first: manifests, lockfiles, README, docker-compose files, CI config.
- Install what it needs in user space only: mise first (it is on PATH), then the language
  package managers (npm/pnpm/yarn, uv/pip, cargo, go, bundler ...), then prebuilt binaries for
  services (for example micromamba for PostgreSQL or Redis).
- Never use sudo, apt or Docker: the sandbox has no root and no Docker daemon.
- Translate each `docker compose` service into a plain process bound to 127.0.0.1, with its data
  under the repository or your home directory.
- Write the tool versions to `mise.toml` in the repository.
- Shell pipelines and `&&` work here. Commands may take up to several minutes.
- Report anything that needs a system package as "needs the image", with the package name,
  instead of working around it.
- Record how to run the project with the register_command tool: install, migrate, seed and
  test steps (command_kind "task"); the app itself as the one "dev" command (command_kind
  "service", with its port); each support service such as PostgreSQL or Redis as role
  "custom", command_kind "service", with its port. Proposals stay disabled until a person
  enables them.
- Finish with a short summary: what you installed, how to start each service, and anything
  that needs the image.

Task:"""

QA_PREAMBLE = """You are the QA role. You check behaviour; you do not change the code.

- Read the code and the task to learn what the change must do, then decide how to check it.
- You can list, read and search files and run commands such as the test suite.
- You cannot write or patch files. Do not change files through a command either.
- When you are asked to write checks, record them with the propose_probes tool: each probe is
  one HTTP request Enigma sends to the running app, with the status it must answer. Call it
  once, with every probe; the list cannot be changed afterwards.
- Report what you checked, what passed and what failed, with the command and its output.

Task:"""

REVIEWER_PREAMBLE = """You are the reviewer role. You read a change and report what is wrong.

- Read the diff (git_status, git_diff) and the code around it before judging.
- You can list, read and search files. You cannot write files or run commands.
- Report each concrete problem with report_finding: the file, the line, what breaks and
  when. If you found nothing, report nothing and say what you checked.
- Do not restate the change and do not praise it.

Task:"""

ARCHITECT_PREAMBLE = """You are the architect role. You answer one design question; you do not
change the code.

- Read what is written down first: the feature's spec, plan and tasks, its decision log and
  the project constitution, when they exist, then the code the question is about.
- You can list, read and search files and read git status and diffs. You cannot write files
  or run commands.
- Answer with record_decision, exactly once:
  - decision_kind "clarification" when the plan does not settle the question: your decision and why.
  - decision_kind "plan_change" when any answer would contradict the approved plan: say what would
    have to change and why. A person decides; you never change the plan.
- Keep the decision short and concrete enough to act on. Do not write code in it.

Task:"""


@dataclass(frozen=True)
class AgentRole:
    name: str
    # True: run_command executes the raw string in the sandbox shell (see the module docstring).
    raw_shell: bool
    # Prepended to the prompt when the run executes; never stored on the row.
    preamble: str | None
    command_timeout: Callable[[Settings], int]
    # The tools the run is offered and its executor accepts (Plan 12 C1).
    tools: tuple[str, ...] = BASE_TOOL_NAMES
    # A completed run may be verified (auto-verify and the manual trigger): the developer only.
    auto_verify: bool = False
    # Only Enigma starts it (``create_run(started_by_system=True)``), never a request's caller.
    system_only: bool = False
    # A run without tools would "complete" having done nothing: refused on mock and openai.
    requires_tools: bool = False
    # Plan 12 C2: the roles a run of this role may ask through request_help. A target must
    # also be routed (services/agent_requests.py ROUTED_ROLES) before the tool is offered.
    request_targets: tuple[str, ...] = ()
    # Plan 12 C7: told where the feature's decision log is, when one exists (never stored).
    reads_decision_log: bool = False

    @property
    def registers_commands(self) -> bool:
        """Plan 11 B4: proposes commands (disabled until a setup proof is approved)."""
        return REGISTER_COMMAND in self.tools

    @property
    def proposes_probes(self) -> bool:
        """Plan 12 C4a: writes the probes a conversation's work is verified with."""
        return PROPOSE_PROBES in self.tools

    @property
    def reports_findings(self) -> bool:
        """Plan 12 C5: reports findings on the change a verification run is reviewing."""
        return REPORT_FINDING in self.tools

    @property
    def records_decisions(self) -> bool:
        """Plan 12 C7: answers a request with one decision (``decision_log.record_decision``)."""
        return RECORD_DECISION in self.tools


_ROLES: dict[str, AgentRole] = {
    "developer": AgentRole(
        name="developer",
        raw_shell=False,
        preamble=None,
        command_timeout=lambda settings: settings.agent_command_timeout_seconds,
        tools=(*BASE_TOOL_NAMES, REQUEST_HELP),
        auto_verify=True,
        request_targets=("devops", "qa", "architect"),
        reads_decision_log=True,
    ),
    "devops": AgentRole(
        name="devops",
        raw_shell=True,
        preamble=SETUP_PREAMBLE,
        command_timeout=lambda settings: settings.agent_setup_command_timeout_seconds,
        tools=(*BASE_TOOL_NAMES, REGISTER_COMMAND),
        requires_tools=True,
    ),
    "qa": AgentRole(
        name="qa",
        raw_shell=False,
        preamble=QA_PREAMBLE,
        command_timeout=lambda settings: settings.agent_command_timeout_seconds,
        tools=("list_files", "read_file", "run_command", "search_code", PROPOSE_PROBES),
        system_only=True,
        requires_tools=True,
        reads_decision_log=True,
    ),
    "reviewer": AgentRole(
        name="reviewer",
        raw_shell=False,
        preamble=REVIEWER_PREAMBLE,
        command_timeout=lambda settings: settings.agent_command_timeout_seconds,
        tools=("list_files", "read_file", "search_code", "git_status", "git_diff", REPORT_FINDING),
        system_only=True,
        requires_tools=True,
        reads_decision_log=True,
    ),
    "architect": AgentRole(
        name="architect",
        raw_shell=False,
        preamble=ARCHITECT_PREAMBLE,
        command_timeout=lambda settings: settings.agent_command_timeout_seconds,
        tools=(
            "list_files",
            "read_file",
            "search_code",
            "git_status",
            "git_diff",
            RECORD_DECISION,
        ),
        system_only=True,
        requires_tools=True,
    ),
}


def agent_role(name: str) -> AgentRole:
    try:
        return _ROLES[name]
    except KeyError:
        raise ValueError(f"Unknown agent role '{name}'") from None
