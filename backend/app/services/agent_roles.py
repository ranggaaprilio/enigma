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

Track C step C1 adds roles here and nowhere else.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from app.core.config import Settings

AGENT_ROLE_NAMES = ("developer", "devops")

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


@dataclass(frozen=True)
class AgentRole:
    name: str
    # True: run_command executes the raw string in the sandbox shell (see the module docstring).
    raw_shell: bool
    # Prepended to the prompt when the run executes; never stored on the row.
    preamble: str | None
    command_timeout: Callable[[Settings], int]
    # Plan 11 B4: offered the register_command tool (proposals are disabled until B5/a person).
    registers_commands: bool = False


_ROLES: dict[str, AgentRole] = {
    "developer": AgentRole(
        name="developer",
        raw_shell=False,
        preamble=None,
        command_timeout=lambda settings: settings.agent_command_timeout_seconds,
    ),
    "devops": AgentRole(
        name="devops",
        raw_shell=True,
        preamble=SETUP_PREAMBLE,
        command_timeout=lambda settings: settings.agent_setup_command_timeout_seconds,
        registers_commands=True,
    ),
}


def agent_role(name: str) -> AgentRole:
    try:
        return _ROLES[name]
    except KeyError:
        raise ValueError(f"Unknown agent role '{name}'") from None
