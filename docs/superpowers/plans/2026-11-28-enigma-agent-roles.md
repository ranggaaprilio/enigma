# Enigma — Agent Roles: Ask, Route, Answer (Plan 12, Track C)

> **For agentic workers:** Every step below is one PR and can be executed cold: read its context brief, do its tasks with TDD (red → green → refactor), run its verification, meet its exit criteria. Tick the `- [x]` boxes as they land. This track **starts after Track B steps B5 and B6 are merged** (`2026-11-28-enigma-loop-additions.md`); it reuses what they built and must not redefine it. The cross-track dependency map and the owner of every shared file, column and constant is spec §14.

> **If Track D steps D1 and D2 are merged** (`2026-11-28-enigma-single-team.md`, Plan 13 — recommended before this track): Enigma has one execution mode. Ignore every task here that mentions queue mode, a job deferring with `Retry`, awaiting inside a job, the reaper, `worker_job_timeout_seconds` or a redelivered job; keep its inline half (a `run_registry` task, conditional status writes, and the startup sweep in `services/reconciliation.py` covering the new state).

**Goal:** Each bot has one clear job. A bot that needs something outside its job asks; the orchestrator routes the request to the role that owns it; the answer comes back into the asker's conversation. A human can watch all of it.

**Spec:** `docs/superpowers/specs/2026-11-26-enigma-verifiable-agent-loop-design.md` §13.

**The example that defines the track:** the developer bot is writing a feature and finds it needs Redis. It does not install Redis (it cannot). It calls `request_help(role="devops", need="Redis on 6379 for the session cache")` and its turn ends. The orchestrator starts a devops run. The devops bot installs Redis and registers its command; Enigma proves Redis listens. The orchestrator then continues the developer's conversation with "Redis is running on 127.0.0.1:6379".

## Decisions (agreed with the user, 2026-11-28)

| Decision | Choice | Why |
|---|---|---|
| Orchestrator | **Code** (a state machine), shown in the UI as the orchestrator bot | A request names its target role, so routing is deterministic, cheap and cannot skip a gate |
| Concurrency | Roles run **in turn**; one active run per workspace stays | One workspace is one sandbox and one checkout; a hand-off does not need parallel runs |
| Communication | Stored **requests and answers**, never free chat | Everything a bot said to another is visible at the human gate |
| Environment changes asked for mid-task | **Additive** ones are enabled automatically once proven and shown as evidence at the final gate; a change that replaces an enabled command waits for a human | A human gate on every dependency would stall the loop |
| Install permission | Only the devops role | That is the point of asking |
| Architect's context | The **stored artifacts** (constitution, spec, plan, tasks, the decision log, the code), never a remembered conversation | Spec Kit phase runs have no session to resume, and an answer that lives only in a chat cannot be checked by a human |
| Changing an approved plan | Never decided between bots; it goes to the human through the existing Spec Kit *Request changes* | The plan was approved at a human gate |
| View | **2D** first, drawn from data that already streams | No new library; 3D can replace the drawing later with the same data |

## Baseline

Verified in the code on 2026-11-28:

- `agent_runs` has `session_id` and `worktree_id`; a run ends `completed | error | stopped` (`TERMINAL_RUN_STATUSES`, `services/agents.py:60`); active is `thinking | executing` (`services/capacity.py:18`). **There is no paused or waiting run status**, so "the developer waits" means its run *ends* and a later run continues the same session.
- A new run continues a conversation by passing `session_id` to `AgentService.create_run` (Plan 9's fix agent does exactly this).
- The finaliser calls `_auto_verify` for every `completed` run (`services/agents.py:1244`).
- The pattern "start an agent run, wait for it without blocking, act on its result" exists in `services/verification/fixer.py` (`start` / `status` / `stop`) and `orchestrator.py` (`Step.WAIT`); in queue mode the job defers with `Retry` and never awaits the agent run (AGENTS.md gotcha 27).
- Spec Kit phases are fixed by `SPEC_PHASES` (`models/speckit.py:25`) and `PHASE_ORDER` (`services/speckit.py:74`); `implement` is hard-gated on `plan` and `tasks`.
- **A Spec Kit phase run has no session:** `services/speckit.py:425` calls `create_run(workspace_id, user_id, prompt, working_dir=working_dir)` — no `session_id`, no `worktree_id`. So there is no architect conversation to resume, and an `implement` run cannot be "continued" the way C3 continues a developer session until C8 changes that.
- The plan phase writes its design artifacts beside the spec: `research.md`, `data-model.md`, `contracts/`, `quickstart.md` (`services/speckit.py:231`).
- `verification_runs` has **no approver column**: approval is a status change plus an audit entry (`orchestrator.py` ~505–518). `_step_fix` treats `agent_run_id IS NOT NULL` as "the fix was already started" (~290), and `end` stops the agent only when the previous status was `fixing` (~463).
- `_after_completed` will run only for a `completed` run (`agents.py:1243`); startup reconciliation and the reaper write `error` straight to the row and never call the finaliser (`services/reconciliation.py` ~93–108).
- The agent stream is per run and closes when the run ends (`api/agents.py` ~326–421).
- Only the OpenHands provider gives an agent tools; `mock` emits one `list_files` and `openai` is text only (`services/agent_providers.py`).
- `auto_verify_agent_run` excludes only fix runs and Spec Kit phase runs (`services/verification/agent_link.py` ~71–85, 171–177).
- Spec Kit: `criteria_for_workflow` uses `workflow.verification` only when it has a `test_command` (`spec_link.py:51–52`); the implement gate is `PREREQUISITES` / `_assert_prerequisites` over phase rows (`speckit.py:88`, `1302`); phase finalisers are keyed by phase id.
- Verification run statuses are fixed by a CHECK: `planning|testing|fixing|observing|review|approved|rejected|error`; evidence kinds by another. A new value in either is a CHECK widening and needs a `# contract:` comment line in its migration (`tests/test_migration_safety.py`).

Provided by Track B — **confirm each exists before starting; if a name differs, use the real one and fix this plan in the same PR**:

- `agent_runs.role` with `developer | devops`, and `services/agent_roles.py` holding one profile per role (B3).
- `register_command`, disabled attributed proposals, `custom_commands.proposed_by_agent_run_id` (B4).
- `start_setup_verification`, `verification_runs.kind`, `verification_runs.setup_agent_run_id`, the setup proof, and the `_after_completed(run)` dispatch in the finaliser (B5).
- `role` on `AgentRunResponse` (B3); support services registered as `role="custom"`, `kind="service"` (B4); proposals replaced by role **and name**, and supersede limited to human-started setup runs (B5).
- `PlanCriteria.probes` and the probe executor (B6).

## Invariants (run after every step)

```bash
cd backend && uv run ruff check . && uv run pytest
cd frontend && pnpm lint && pnpm test && pnpm build
```

- All invariants of Plan 11 apply (sandbox boundary, both execution modes, conditional status writes, persist before publish, no module-level in-flight state, pinned settings in tests, no output in PR bodies).
- One active run per workspace is never relaxed in this track.
- Every agent run goes through `AgentService.create_run`, so budget, caps, the draining refusal and the run guard apply to every role.
- A role's permissions come only from its profile in `services/agent_roles.py`. No `if role == …` anywhere else. The one per-run switch is `agent_runs.allow_requests` (C2), which can only *withhold* a tool the profile grants.
- Tests cannot drive tool calls through the `mock` provider (it has no tools). Every orchestration seam takes an injectable factory, as `AgentFixer` does, and is tested against a fake; tool behaviour is tested at the executor.
- Each step updates `AGENTS.md`.

## Step map

| Step | Adds | Depends on | Model tier |
|---|---|---|---|
| C1 | Role profiles for `qa` and `reviewer` | B3, B4 | default |
| C2 | Requests: the `request_help` tool and its record | C1 | strongest |
| C3 | Orchestrator routing and resume (developer → devops → developer) | C2, B4, B5 | strongest |
| C4a | QA role, by request | C3, B6 | strongest |
| C4b | QA gate before Spec Kit `implement` | C4a | strongest |
| C5 | Reviewer role: findings as evidence before the human gate | C1, B5, B6, B7 | strongest |
| C6 | 2D floor view | C3, B3 (shows C4a, C5, C7 when present) | default |
| C7 | Architect role: consultation and the decision log | C3 | strongest |
| C8 | Requests from the Spec Kit `implement` run | C3 (makes C7 useful where it matters most) | strongest |

C1 → C2 → C3 is serial. C4a, C5, C7 and C8 do not depend on each other; C5 does not need C2–C3 (the reviewer is started by the verification loop, not by a request). C6 can start once C3 is merged. **Shared files, so rebase and do not merge blindly:** C4a and C7 each add a line to `request_help`'s allowed targets (C2) and the routing table (C3); C3 and C5 both extend `services/reconciliation.py` and `services/reaper.py`; C2, C4a, C5 and C7 each add a tool to `services/openhands_tools.py`; C4b and C8 both change `services/speckit.py` (`_assert_prerequisites` vs the phase finaliser).

Rollback: revert the PR. Migrations are additive.

---

## C1 — Role profiles for `qa` and `reviewer`

**Context.** B3 created `agent_runs.role` (`developer`, `devops`) and `services/agent_roles.py`. This step adds the `qa` and `reviewer` profiles. Nothing starts them yet.

- [x] Migration: widen the `agent_runs.role` CHECK (`ck_agent_runs_role`, named by B3) **once, for the whole track**, to `developer|devops|qa|reviewer|architect` (`# contract:` marker; widening only). `architect` gets its value here and its profile in C7, so C7 needs no migration of its own; until C7, `create_run` refuses it.
- [x] Profiles in `services/agent_roles.py`: each is a prompt preamble, a command policy and a tool set.
  - `qa`: read-only file tools, `run_command` under the **standard** policy, plus `propose_probes` (C4a). No write, no patch.
  - `reviewer`: read-only file tools, git status and git diff, plus `report_finding` (C5). No write, no patch, no `run_command`.
- [x] Enforce the tool set where the tool list is built per run (B4's plumbing in `services/openhands_provider.py`): a tool not in the profile is not offered. Test each role's exact tool list; test that `qa` and `reviewer` cannot write a file.
- [x] Profile flag `auto_verify` (true for `developer` only). `verifiable_agent_run` in `services/verification/agent_link.py` refuses a run whose profile has it off. Without this, B2's default would start a verification for every QA, reviewer or architect run, and that verification would make the developer's continuation skip as `workspace_busy`.
- [x] These roles need tools, so `create_run` refuses them on a provider that has none (`mock`, `openai`), as B4 does for `devops`. A reviewer that "completes" with no tools would read as a clean review.
- [x] `create_run` refuses `qa`/`reviewer`/`architect` from the public agent-run endpoint (they are started by the system only), and refuses any role that has no profile.

**Verify.** Invariants.

**Exit.** Four roles exist with distinct, tested permissions (the fifth, `architect`, has its column value reserved); behaviour of `developer` and `devops` runs is unchanged.

**Done (2026-12-04), `0050_agent_run_roles`.** Notes for the later steps: (1) the tool set is a `tools` tuple on the profile, enforced where the list is built **and** in `WorkspaceTools` (`allowed_tools`); a new tool (C2, C4a, C5, C7) is added to `ALL_TOOL_NAMES` and to the profiles that get it. (2) `propose_probes` and `report_finding` are **not** in the `qa`/`reviewer` tool sets yet: the tools do not exist until C4a and C5. (3) `qa` has no git tools (the plan names read-only file tools and `run_command` only). (4) **The tool set is not a sandbox boundary** (security review): `qa`'s `run_command` can do what a developer's can (write files through `cp`/an interpreter, run git through `env`, reach the public network, run repository code; raw shell when `AGENT_COMMAND_DENY_DANGEROUS` is off), and the `reviewer`'s git tools run `git` under a `.git/config` an earlier run could have written, while `read_file` follows a repository symlink and `search_code`'s `path_glob` can re-include `.git`. C4a and C5 must not branch on "read-only": check the diff after the run, and C5 should call git with `-c core.fsmonitor=false` and `--no-ext-diff --no-textconv`. None of this is fixed in C1 (the tools are the developer's, unchanged). (5) The system starts a `system_only` role with `create_run(..., started_by_system=True)`; C3 and C5 are the first callers. (6) The profile flag `auto_verify` also gates the **manual** verify trigger, so a `devops` run can no longer be verified by hand (it has its setup proof). (7) The three `role ==` checks outside the profile (`_after_completed`, `setup_proof`, `agent_link`) now read the profile.

## C2 — Requests: `request_help` and its record

**Context.** A bot asks for something outside its job by leaving a request. This step stores requests and lets the developer create one; nothing acts on them yet (C3).

- [x] Migration: table `agent_requests` — `id`, `workspace_id`, `session_id` (the asker's conversation), `from_run_id`, `from_role`, `to_role`, `need` (text, ≤ 2 000 chars), `status` (`pending|running|fulfilled|refused|failed`), `result` (text, ≤ 4 000 chars), `handler_run_id` (nullable), `answer_run_id` (nullable: the run that delivered the answer to the asker; C3 needs it to deliver exactly once), `created_at`, `resolved_at`, `answered_at`. Same migration: `agent_runs.allow_requests` (bool, `server_default` false). Indexed on `(workspace_id, status)` and `session_id`. Partial unique index: at most one `pending|running` request per workspace (roles run in turn).
- [x] Tool `request_help(role, need)` in the `developer` profile only. The allowed targets are a list in the developer's profile, starting with `devops`; C4a adds `qa`, C7 adds `architect`. A target with no router (C3) is refused. It records the request through a narrow callback (the same shape B4 used for `register_command`: a fresh session per call, never one held for the run).
- [x] **Ending the turn.** The run must end `completed`, because only a completed run reaches `_after_completed`; setting `stop_event` yields `stopped` and would skip it. Find how the OpenHands SDK lets a tool finish the conversation normally and use that; write which mechanism in the PR. Whatever it is, also make every later tool call in that run answer "a request is open; end your turn", so an agent that keeps going cannot act while it is supposed to wait. Test that the run ends `completed`.
- [x] Limits: 5 requests per session (`AGENT_REQUESTS_PER_SESSION`), refused beyond that with a message the agent can read. A second request while one is open is refused.
- [x] Who may ask is decided **when the run is created**, not when tools are built: a Spec Kit phase run and a verification fix run are linked to their phase or verification only *after* `create_run` returns, so nothing at tool-build time can tell them apart. `create_run(..., allow_requests=False)` stamps `agent_runs.allow_requests`; the public agent-run endpoint passes `True` for a `developer` run; Spec Kit (until C8) and the fixer leave it false. The tool is offered only when the profile has it **and** the row allows it. `devops`/`qa`/`reviewer`/`architect` profiles do not have it (no chains in this track). Test each.
- [x] `GET /workspaces/{id}/agent/requests?session_id=` (workspace access rules). Audit `agent_request_created`.
- [x] Live updates: a request changes state *after* the asker's run has ended, and the agent stream is per run and closes with it, so it cannot carry these. After each committed change publish a hint on the `notifications:` topic (persist before publish); the list endpoint is the source of truth and clients refetch from it.

**Verify.** Invariants.

**Exit.** A developer run can leave one well-formed, capped request; it is stored, listed and audited.

**Done (2026-12-04), `0051_agent_requests`.** Notes for C3: (1) **Ending the turn** — the tool executor sets `conversation.state.execution_status = FINISHED` after the request is stored (SDK 1.28.0: only `FinishTool` or a text reply finish a conversation; `pause()` from a tool deadlocks on the state lock and gives `paused`). Verified against a real `Conversation` with the SDK's `TestLLM`; other calls of the same tool batch still execute and are refused by `WorkspaceTools.request_open`. (2) **No run is offered the tool yet:** a target must be in `services/agent_requests.py` `ROUTED_ROLES`, which is empty. **C3's first task is to add `devops` there**, together with the router; C4a adds `qa`, C7 `architect`. Until then a request could not be handled and would hold the workspace's one open slot. (3) **A run needs a session to ask** (`may_ask`): the answer is delivered into `session_id`, and a run from `POST /agent/runs` without a conversation has none. (4) `allow_requests=True` is passed by `POST /agent/runs` and by `append_turn` (a person's turn); C3's answer run must pass it too. (5) The hint frame on `notifications:` carries a `hint` key and the dashboard shell ignores such frames: C3 calls `publish_request_hint` after every committed status change, C6 listens for it. (6) `agent_requests.session_id` is `SET NULL` on session delete, as C3's stop rule expects. (7) **Nothing closes an open request yet** (review): a request stays `pending` when its asker is stopped or errors after the insert, when a restart sweeps the run, when the session is deleted, or when the handler fails, and the one-open index then refuses every later request in the workspace. C3 must end such requests as `failed` (when the asker or handler run ends, and in the startup sweep in `reconciliation.py`); routing `devops` without that makes the index a way to block a workspace. (8) **`need` is untrusted text that would steer a raw-shell run** (security review): a developer run has no raw shell, a `devops` run has one, and a prompt injection in the repository can write any `need`. Before C3 starts a handler from it: re-check that the asker's creator can still drive the workspace (`resolve_workspace_role` + `can_drive`, as B1 does) and audit the start as that user; pass `need` as fenced data (a fence longer than any backtick run in it, as `build_probe_fix_prompt` does), never joined into the preamble; treat `result` the same way when it goes back into the asker's prompt; keep the handler's `allow_requests` false; and decide whether a person approves the request before the handler starts (the reviewer recommends it; the plan's Decisions section is where that is settled). (9) The acting user is only reachable through `from_run_id`, which is `SET NULL`: store it on the row if C3 needs it after the run is gone. (10) `_after_completed` must test for a pending request **before** auto-verify (gotcha 39's order), or auto-verify runs on half-done work and its fix run takes the workspace's one active slot from the handler. (11) After the insert commits, `create_request` never fails: a failed audit write is logged and the request stands.

## C3 — Orchestrator routing and resume

**Context.** The orchestrator is code. When a developer run ends with a pending request, it starts the role that owns the need, waits without blocking, and continues the developer's conversation with the answer. This step delivers the Redis example end to end.

- [x] `services/agent_orchestration.py`: `advance(request_id)` does one step from the row, every transition a conditional UPDATE (same discipline as `VerificationOrchestrator.advance`):
  - `pending` → start the handler run (`create_run` with `role=to_role`, a prompt built from `need`, the asker's `worktree_id`, **no `session_id`** — the handler is found through the request row, not the asker's conversation — and the asker run's `user_id`, since `agent_runs.user_id` is not null and `create_run` checks drive access) → `running`, `handler_run_id` set.
  - `running`, handler still active → wait.
  - `running`, handler `completed` → for `devops`: find its setup proof by `verification_runs.setup_agent_run_id` (B5) and wait for it, then apply the **approval rule** below → `fulfilled` or `refused`, with `result` written. **No proof exists** (B5's start was refused, or the run registered nothing) → `failed` ("the devops run proposed nothing to prove"); never wait for a run that will not come.
  - handler `error`/`stopped` → `failed`. `create_run` refused for a reason that will not change — budget, caps, the command allowlist being on (B3's 409), a provider without tools (B4), lost drive access — → `failed`, with the reason as `result`. Refused because the app is **draining** or the workspace is briefly busy → defer and try again, as the fixer does with `FixDeferredError`.
  - request terminal and `answer_run_id` is null → start a new `developer` run in `session_id` (same worktree, the asker's `user_id`, `allow_requests=True`) whose prompt is the answer, and record it as `answer_run_id` with a conditional UPDATE. This is what makes delivery exactly-once: a replayed `advance` sees the id and does nothing. If *this* `create_run` is deferred, retry; if it is refused for good (budget), the answer cannot be delivered by a run: leave `answer_run_id` null, set `answered_at`, and send a notification to the user with the answer. "The developer always hears back" holds whenever a run can still be started, and the human hears back otherwise.
  - `pending` whose asker run is terminal but not `completed` (stopped by a human, errored, reaped) → `failed`, no answer run. This sweep matters: the finaliser never ran for that asker, and C2's one-open-request-per-workspace index would otherwise block the workspace for good.
- [x] Driving it: inline, a `run_registry` task; in queue mode, a job that defers with `Retry` between steps. Never await an agent run inside a job. Startup reconciliation (`services/reconciliation.py`) and the reaper (`services/reaper.py`) get a requests pass: `running` with a dead handler → `failed` then answered; and the `pending` sweep above. C5 extends the same two files; keep each pass a separate function.
- [x] Finaliser: add one branch to `_after_completed(run)` (B5), keeping the order **role → pending request → auto-verify**. A developer run that ended with a pending request is *not finished work*: it must not be auto-verified. The run that continues the session afterwards is verified normally.
- [x] **Approval rule** for a devops run started by a request (B5's human gate still applies to a setup run a human started):
  - A setup run started by a request never supersedes, and is never superseded by, a human-started one (B5 keys its supersede rule on human-started runs). If a human-started setup run is still waiting at `review` — the first environment is not approved yet — the request's run waits at `review` too: the first environment gate stays a human's.
  - Proof passed and every proposal is **additive** — its role is `install`, `migrate`, `seed` or `custom` (a support service), and no enabled command has the same role and name. A proposal with role `dev` or `test` is never additive: those mean "the app" and "the suite". → proposals are enabled automatically and the setup run becomes `approved`. `verification_runs` has no approver column (see Baseline), so add `verification_runs.auto_approved_reason` (nullable text, set to `additive` here) in this step's migration and audit it as `verification_run_auto_approved`; the UI shows "auto-approved: additive" from that column. The evidence is linked from the requesting session so the final gate shows it.
  - Proof passed but a proposal replaces an enabled command → the setup run waits at `review` for a human; the request stays `running` until they decide.
  - Proof failed → proposals stay disabled, request `refused`, the failing evidence summarised in `result` (never raw output beyond the 8 KiB tail already stored as evidence).
- [x] Stop: stopping the handler run ends the request `failed` and the developer is answered with that. There is no "stop a session" operation; deleting the session (`delete_session`; the request's FK is `SET NULL`) ends its open request `failed` with no answer run.
- [x] Tests: each transition; replayed `advance` is harmless; the three approval outcomes; no auto-verify on a run with a pending request; queue-mode deferral; reconciliation of an orphaned `running` request.

**Verify.** Invariants; live E2E on a local OpenSandbox workspace: a developer prompt that needs Redis → request → devops run → proof shows Redis listening → auto-enabled → developer continues and its code connects.

**Exit.** The Redis example works with no human action between the ask and the answer, and every hand-off is a stored, visible row.

**Done (2026-12-04), `0052_verification_auto_approved`.** What differs from the tasks above, and notes for the later steps:
(1) **Queue mode and the reaper are gone** (Plan 13): the driver is a `run_registry` task only, and `reconcile_agent_requests` (startup) is the one recovery pass. It does not mark requests itself: it drives every open or unanswered request again and `advance` ends what cannot continue.
(2) **No person approves a request before its handler starts** (decided with the user, 2026-12-04, against the C2 security review's recommendation): the plan's Decisions stand. `need` reaches the handler only as fenced data, `create_run` re-checks the author's drive access, the handler cannot ask in turn, and `AGENT_SETUP_RUNS_ENABLED=false` turns the route off (requests end `failed`).
(3) **Auto-approval is narrower than "additive" above**, on purpose: only when the request's author is the workspace **owner** (decided with the user: only the owner may enable commands), only `role="custom"` services with a port (security review: an agent-written `install` becomes the lifecycle install command and runs with the workspace's secrets; `migrate`/`seed` are held back with it), and never on a port an enabled command uses. Everything else waits at `review` for a person.
(4) **The orchestrator starts the handler's proof**, not the finaliser: the finaliser skips a `devops` run that handles an open request. "No proof exists" therefore means "start it"; a workspace busy with another verification is retried, not failed.
(5) **`result` is status lines from the evidence, never output** (security review): the 8 KiB tail stays on the proof's evidence.
(6) **A proof that cannot be approved is rejected** (`reject_setup_verification`, services stopped) when its request is refused, so it does not linger in the review queue.
(7) **`delete_session` also stops the handler run** of the request it ends.
(8) **`ROUTES` is the routing table** (`{"devops": settle_devops}`); C4a and C7 add a role by adding a settle function there, the role to `ROUTED_ROLES`, and the target to the asker's `request_targets`.
(9) **Not done here:** an expiry for a request that waits for a person (it holds the workspace's one open request until someone decides); re-running the approval rule inside the approval's own transaction; intent-before-start for the handler and answer runs (a crash between `create_run` and the UPDATE that records the id can start a second one after the restart); the clean slate still stops whatever listens on a proposed port before anyone approves. The request and its proof are linked through `handler_run_id` → `verification_runs.setup_agent_run_id`; showing that link is C6.
(10) **Live E2E passed** on a local OpenSandbox workspace: developer prompt needing Redis → request → devops run (about one minute) → proof showed Redis listening → auto-approved → the developer was continued and `cache_check.py` printed `+PONG`. No human action between the ask and the answer.
(11) **An auto-approved command never launches with the workspace env** (push security review, 2026-12-04): `_launch` withholds it from a command whose proof carries `auto_approved_reason`, so agent-written text nobody approved never sees a secret; and a port on an existing service row (the built-in app service) counts as taken in the additive check.

## C4a — QA role, by request

**Context.** Track B lets a run carry API probes, but whoever writes the code could also write an easy exam. The QA role writes the probes separately. This step covers ordinary developer sessions; the Spec Kit gate is C4b.

- [x] Tool `propose_probes(probes)` in the `qa` profile: validates with B6's probe schema and limits and stores them on the asker's session — new nullable JSON column `agent_sessions.proposed_criteria` (`{"probes": [...]}`), written through a narrow callback. One call per QA run; a QA run that ends without it ends the request `failed`.
- [x] Add `qa` to `request_help`'s allowed targets (C2) and to the routing table (C3). The handler prompt points at the code and, when the session's worktree belongs to a Spec Kit workflow, at its spec artifacts. The answer the developer receives lists the probes.
- [x] Using them: where criteria for an agent run are derived (`agent_link`, the function B6 already taught to fill `observe_port`), merge the session's `proposed_criteria.probes` into the criteria. A verify request that names its own probes in the body wins over the session's.
- [x] Frozen: no tool lets a `developer` or fix run write `proposed_criteria`; assert it in a test. A later QA request in the same session replaces the list (and is visible as a new request row).
- [x] The human sees who wrote the probes: the evidence card (B7) labels probes that came from a QA run, with a link to the request.
- [x] Tests: schema reuse; routing; merge and precedence; the frozen rule; a QA run without `propose_probes`.

**Verify.** Invariants; live: a backend task where QA's probes catch a handler the developer's own tests missed.

**Exit.** In an ordinary session, behavioural criteria can come from a role that did not write the code, and the human sees that at the gate.

**Done** (2026-12-04, `feat/roles-c4a-qa`; AGENTS.md gotcha 46). Notes for the next steps:

1. `ROUTES` is now `dict[str, Route]` with `Route(settle, prompt)`; the prompt builder is async `(session, request, asker)`. C7 adds an entry, the role to `ROUTED_ROLES` and to `request_targets`.
2. The stored shape is `{"probes", "request_id", "agent_run_id", "role"}`, wider than the plan's `{"probes": [...]}`: the evidence needs to say who wrote the probes, and `settle_qa` needs to know which run did.
3. Who may write is decided inside `record_proposed_probes` from the rows (active run, profile has the tool, handler of an open request to its own role), not by the caller. C4b's callback for a workflow must keep that shape: a second writer function for `spec_workflows.qa_probes`, never a flag on this one.
4. The evidence links to the **QA run**, not to a request page: there is no request UI until C6. `detail.probes_source` keeps the request id for it.
5. Added beyond the plan, from review: the answer warns when the workspace has no test command (the probes would never be sent) and when the QA run changed files; notes are placed before the probe list and described paths are bounded, so the result's 4 000-character cut cannot hide a note.
6. Not done here: probes-only criteria (a workspace without a test command), an expiry for the list, and listing QA runs in the Agent tab.
7. Live: the scenario in gotcha 46 (QA's probes caught two cases the developer's test missed; fixed by the loop's fix run; 9 of 9).

## C4b — QA gate before Spec Kit `implement`

**Context.** For a Spec Kit workflow the right moment for QA is *before* code exists: after `tasks` is approved, QA proposes probes from the spec, plan and tasks, and a human approves them. This cannot reuse C4a's storage or routing: phase runs have no session, `criteria_for_workflow` ignores `workflow.verification` unless it carries a `test_command`, and the implement gate is a check over phase rows (see Baseline). **Do not add a phase to `SPEC_PHASES`**: a new phase touches a CHECK, `PHASE_ORDER`, the UI and every workflow in flight. This is a gate on the workflow.

- [x] Migration: `workspaces.qa_before_implement` (bool, default false); `spec_workflows.qa_probes` (JSON, nullable), `spec_workflows.qa_status` (`none|running|proposed|approved`, default `none`; a new CHECK → `# contract:` marker), `spec_workflows.qa_agent_run_id` (nullable FK).
- [x] Driver: with the option on, approving `tasks` starts one `qa` run in the feature worktree (through `create_run`, `allow_requests=False`), `qa_status = running`. Register its completion the way phase finalisers are registered in `run_registry`, keyed so it cannot collide with a phase id. `propose_probes` writes `spec_workflows.qa_probes` for this run (the callback is built from what the run is attached to: a session in C4a, a workflow here) → `proposed`. A failed or empty QA run returns to `none` with the reason shown; the human may retry or switch the option off.
- [x] Endpoints under `/workspaces/{id}/spec/workflows/{wid}/qa`: `POST …/approve` (owner; → `approved`), `POST …/retry`. The human may edit the list before approving (same schema validation).
- [x] Gate: `_assert_prerequisites("implement")` also requires `qa_status == "approved"` **when the workspace option is on**; with it off nothing changes. A workflow already past `tasks` when the option is switched on is not blocked retroactively (treat `none` as satisfied if `implement` has ever started).
- [x] Criteria: `criteria_for_workflow` merges approved `qa_probes` into whichever criteria it resolves (the workflow's own `verification`, or the derived test command), and returns none only when there is neither a test command nor probes.
- [x] Re-planning: *Request changes* on `plan` or `tasks` resets `qa_status` to `none` and clears `qa_probes`, so stale probes never gate a changed plan.
- [x] Frontend (`components/SpecPanel/`): a QA card between `tasks` and `implement` showing status, the probes, edit, approve, retry. `SpecPanel/index.tsx` is also edited by Track A step A2 (removing comments) — rebase.
- [x] Tests: option on/off; the gate; retroactive rule; merge into both criteria sources; reset on re-plan; failed QA run; queue mode.

**Verify.** Invariants; live: a Spec Kit workflow with the option on stops before `implement` until the probes are approved, and its verification evidence shows those probes.

**Exit.** With the option on, a Spec Kit change is tested against criteria a human approved before any code was written; with it off, Spec Kit is exactly as before.

**Done** (2026-12-04, `feat/roles-c4b-spec-qa-gate`, `0054_spec_qa_gate`; AGENTS.md gotcha 47). What differs from the tasks above, and notes for the later steps:

1. **Replace, not merge:** approved QA probes take the place of the workflow's own `verification.probes` (one author per list); the test command and the rest of the criteria are kept.
2. **Probes-only criteria** exist on the Spec Kit path only: `PlanCriteria(test_command="")`, and the test step then records no evidence (there is no "skipped" status). The API schemas still require a test command.
3. Added beyond the tasks: `spec_workflows.qa_note` (why a run left nothing, and the changed-files note); a proposed gate in the review queue (`spec_qa`); a workspace Settings toggle; startup reconciliation of a `running` gate; approval is refused while the QA run is still active (it first stopped the run; changed after the commit review, so the changed-files note is there before a person can approve).
4. From review: retry is refused from `approved` once implement has started; a `none` gate with a note is not waved through by the retroactive rule (a failed QA start after a re-plan used to let implement run without probes); the approval names the QA run whose list was shown (409 on a newer list); the card shows each probe's body, header names and JSON expectation; a QA run that changed files is reported on the card; only the owner may flip the option (a team lead reaches the same `PATCH`); every pre-implement phase re-run resets the gate, not only plan and tasks.
5. The writer is `record_workflow_probes`, picked by `record_for_run` from the rows (C4a note 3). C8, which lets phase runs ask, must keep phase runs away from both writers.
6. The plan's "queue mode" test was not written: the mode was removed in Plan 13.
7. Not done: an expiry for a gate waiting on a person; a refusal when probes-only criteria have no port to send them to (one `observation_failed` evidence says so).
8. Proven live (2026-12-05, OpenSandbox, `deepseek-v4.1-flash`): a blank workspace with a test and a dev command and the option on, a stdlib users API as the feature. Approving `tasks` started the QA run; it proposed 20 probes in about four minutes; `implement` answered 409 while QA ran and while the probes waited; after approval implement ran, and a retry of QA then answered 409. Verification: the test passed, and the probes evidence showed 20 of 20 passed with `probes_source` role `qa` and the QA run's id; the run reached `review`.

## C5 — Reviewer role: findings before the human gate

**Context.** After self-test passes and before a human looks, a read-only reviewer reads the diff. Its findings are evidence, so the human reviews code that has already been read once. Opt-in per workspace, because it costs a run on every verification.

- [x] Migration: `workspaces.review_before_gate` (bool, default false); `verification_runs.reviewer_run_id` (nullable FK `agent_runs`); evidence kind `review` and verification run status `reviewing` added (two CHECK widenings, `# contract:` marker). The reviewer run gets its **own column**: `_step_fix` reads `agent_run_id IS NOT NULL` as "the fix was already started", so storing the reviewer there would make a blocking finding skip its fix. A new status is needed because the loop must *wait for an agent run* here, and waiting needs a state it can resume from. Update everything that enumerates statuses or evidence kinds — grep for each existing value rather than trusting this list: `VERIFICATION_RUN_STATUSES` and `VERIFICATION_EVIDENCE_KINDS` (`models/verification.py`); the status and evidence-kind `Literal`s in `schemas/verification.py` (~7–8; a response with an unknown value fails validation); `ACTIVE_STATUSES` and the `advance` dispatch (`orchestrator.py` ~50, ~188–207); `VerificationOrchestrator.end`, which today stops the agent only when the previous status was `fixing` (~463) — generalise it to stop `reviewer_run_id` when the previous status was `reviewing`; the reaper and startup reconciliation; and the frontend copies in `lib/api.ts` (~2793), `VerificationPanel.tsx` (~24, ~564), `AgentTab/useRunVerifications.ts` (~10) and `AgentTab/TurnVerification.tsx` (~13).
- [x] Orchestrator: with the option on, `observing` → `reviewing` (starts one `reviewer` run on the verified worktree, through a `Reviewer` seam shaped like `Fixer`) → on completion `review`. A refusal to start (budget, caps) is recorded as `review` evidence with status `error` and the run goes to the gate; it never stays active.
- [x] Tool `report_finding(severity, file, line, summary)` in the `reviewer` profile; `severity` ∈ `blocking | advisory`; capped (30). Each is stored in one `review` evidence row's `detail.findings`.
- [x] A `blocking` finding with iterations left sends the run to `fixing` (clear `agent_run_id` on that transition so `_step_fix` starts a new fix), with the findings in the fix prompt (the prompt builder in `fixer.py` that B6 extended for failing probes); otherwise the run reaches the gate with the findings shown. The reviewer runs again after a fix, within the same `max_iterations` budget — never an unbounded loop.
- [x] Findings appear in the PR body as a count by severity only (`services/spec_pull_request.py` rule: no raw text from evidence).
- [x] Tests: transitions with the option on and off; stop while `reviewing`; reaper/reconciliation; blocking → fix → re-review within budget; frontend evidence card.

**Verify.** Invariants; live: a change with an obvious defect the tests do not cover is sent back by the reviewer and fixed before the gate.

**Exit.** With the option on, no change reaches a human unreviewed; with it off, the loop is exactly as before.

**Done** (2026-12-05, `feat/roles-c5-reviewer`, `0055_reviewer_gate`; AGENTS.md gotcha 48). What differs from the tasks above, and notes for the later steps:

1. `services/reaper.py` no longer exists (Plan 13): only startup reconciliation was extended, through `ACTIVE_STATUSES`.
2. `reviewer_run_id` is cleared when a round is settled (the evidence keeps the run id), so the transition to `fixing` has nothing of the reviewer's to clear; `agent_run_id` is already NULL there.
3. Added beyond the tasks: `git_diff` takes a `base` commit id and Enigma gives the reviewer the base commit and the changed file names, because Spec Kit's `implement` commits before it is verified and a plain diff is then empty; the git tools run with `-c core.fsmonitor=false` (diff also `--no-ext-diff --no-textconv`), the C1 note; `detail.changed_files` when the reviewer run changed files; a workspace Settings toggle.
4. From review: a finding's `file` is fenced in the fix prompt like its summary; invisible Unicode (format, tag, bidi characters) is refused or removed; a fix refused for a review goes straight to the gate instead of observing and reviewing unchanged code again.
5. The option is the manager's (owner or team lead), not owner-only.
6. Not done: a deadline for a reviewer run; a retry when the workspace is busy (the review is skipped with a reason); a separate cap on review rounds (they share `max_iterations`). C6 should show a reviewer run: it has no session and is opened by link (`?run=`).
7. Proven live (2026-12-05, OpenSandbox, `deepseek-v4.1-flash`): an app whose `POST /users` crashed on a missing name (the README asks for 422) with a unit test for the happy path only, and a developer turn asked for an unrelated endpoint. Auto-verify: tests passed, the reviewer reported one blocking finding (the missing 422) and two advisory ones; a fix run; tests passed again and the second reviewer run reported two more blocking findings (one of them doubtful); no iteration was left, so the run reached `review` with them shown. About five minutes, no human action. The second round shows the cost of sharing the budget: a reviewer that keeps finding something uses every iteration.

## C6 — 2D floor view

**Context.** The user wants to *see* the bots work. Everything to draw already exists as data: runs with their role and status, agent events (tool calls, file changes), requests and their answers (C2–C3), evidence. This step is a new drawing of that data and adds no backend state.

- [x] One read endpoint, `GET /workspaces/{id}/agent/floor?session_id=`: the session's runs (role, status, started/ended), its requests with their handler and answer runs (handler runs have no session; they are reached through `agent_requests.handler_run_id`), and the latest verification run's status with its reviewer run if any. One query per kind. `role` comes from `AgentRunResponse` (B3); add the TypeScript field in `lib/api.ts` if B7 has not.
- [x] View `Floor` in the workspace's **Loop** group (`components/AppSidebar.tsx`, the grouping Track A step A9 introduces; if A9 has not landed, add the entry to the flat list and let A9 group it). Route in `src/App.tsx`, panel in `src/components/FloorPanel/`.
- [x] Drawing: inline SVG and Tailwind only — no canvas or 3D library, no component kit, icons from `lucide-react`. One station per role (orchestrator, developer, devops, QA, reviewer, architect — a station appears only if its role's step has landed); a station shows idle / working / waiting and what it is doing now (last tool call, from the event stream). A request is a line from asker to orchestrator to handler, labelled with `need`; an answer travels back. Artifacts (plan, probes, evidence, findings) are small markers that move along the loop. Clicking a station opens that run; clicking a request opens its text.
- [x] Live updates, two sources: the **active run's** tool calls from its own agent stream (`getAgentStreamUrl`), opened for whichever run is active and reopened when the active run changes; and **everything between runs** (request transitions, a handler starting, an answer delivered) from refetching the floor endpoint when the notifications stream (`getNotificationStreamUrl`, C2's hint) says something changed, with a slow poll as the fallback. The per-run stream closes when its run ends, so it alone would freeze the floor exactly when a hand-off happens. Backfill-then-tail: refetch on every reconnect.
- [x] `frontend/design.md`: warm canvas, hairlines, one `primary`, the five pastel timeline colours for the five agent roles (developer, devops, QA, reviewer, architect); the orchestrator station is neutral, because it is code. Respect `prefers-reduced-motion`: no travelling animation, state changes only. Every station and request is reachable by keyboard and has a text label; the view must make sense with motion off.
- [x] Tests: renders each station state from fixture data; a request draws its three hops; reduced motion; reconnect refetch.

**Verify.** Invariants; run the C3 Redis example and watch it on the floor at desktop and mobile widths.

**Exit.** A person watching the floor can tell which bot is working, who asked whom for what, and where the work is in the loop — without reading a log.

**Done** (2026-12-05, `feat/roles-c6-floor`, no migration; AGENTS.md gotcha 49). What differs from the tasks above, and notes for the later steps:

1. **The drawing uses React Flow (`@xyflow/react` 13.0.3, MIT), not inline SVG.** The user's decision, against the task's "no canvas or 3D library". It is the only drawing library, only `FloorPanel/FloorCanvas.tsx` imports it, and it is lazy-loaded: its chunk is about 92 kB gzip and the main bundle grows by about 0.5 kB. The canvas is read-only. Its attribution stays visible.
2. The verification part of the endpoint is returned only to a caller with drive rights (every verification route requires them); a team viewer sees runs and requests. Besides the tasks, the endpoint returns the verification's evidence as `{kind, status, agent_run_id}` markers and a count of the QA probes, never content. A reviewer run of a settled round is found through the `review` evidence, because `reviewer_run_id` is cleared then (C5 note 2).
3. Markers sit on their station (QA: probe count; orchestrator: test and observation; reviewer: review; developer: fix); they do not travel. There is no plan marker: it is the architect's (C7).
4. Only the newest request is drawn as lines (ask → route → result → answer, so four hops with the handler's result drawn separately); every request is in a list under the canvas, which is the keyboard path to its text. The last tool call is shown for the active run only.
5. Hints had no consumer in the frontend: the shell's bell now passes them on as a window event (`lib/agentRequestHint.ts`) and also fires it on every stream open, which is the reconnect refetch.
6. From review: overlapping reads apply only the newest one; a deleted conversation stops the retries; a request refused before a handler started draws no line to the handler; control and format characters are removed from an agent's text before it is drawn.
7. Not on the floor: setup runs and Spec Kit phase runs (no session). **C7:** add the architect station in `floorModel.ts` `ROLE_STATIONS`, its placement in `flowElements.ts`, its accent (gold, `bg-timeline-done`) and icon in `FloorCanvas.tsx`; a run with a role that has no station is not drawn today.
8. Proven live (2026-12-05, OpenSandbox, `deepseek-v4.1-flash`): the C3 Redis example. The floor showed the developer waiting, the orchestrator routing, DevOps working with its last tool call and a dot travelling to it; after about two minutes the request was `fulfilled` and the developer continued. Checked at 1280 px and at 390 px with reduced motion (no animation, no horizontal scroll).

## C7 — Architect role: consultation and the decision log

**Context.** The developer hits a question the plan does not settle ("the plan says an in-memory cache, but there are two instances — Redis or memory?"). It should ask the architect, not guess. The architect has no memory of writing the plan: Spec Kit phase runs have no session (see Baseline). Its context is what is stored — the spec artifacts, the decision log, the code — which is also what a human can read. Every answer is written down so the next consultation, and every other role, sees the same decisions.

- [x] Profile `architect` in `services/agent_roles.py` (the column value exists since C1): read-only file tools, search, git status and git diff, plus `record_decision` (below). No write, no patch, no `run_command`.
- [x] Add `architect` to `request_help`'s allowed targets (C2) and to the routing table (C3). The handler prompt is built from `need` plus **pointers, not copies**: the paths of the feature's spec directory (`spec.md`, `plan.md`, `tasks.md`, `research.md`, `data-model.md`, `contracts/`), `.specify/memory/constitution.md` if present, and the decision log. Resolve the spec directory from the session's worktree → its `SpecWorkflow` (the workflow already knows its feature directory); confirm the exact field in `models/speckit.py` and use it, do not rebuild the path by hand.
- [x] Tool `record_decision(kind, title, decision, rationale)` — the architect's only way to answer:
  - `kind="clarification"`: the plan does not settle this; here is the decision. The backend appends an entry (date, title, decision, rationale, the asking run's id) to `<spec dir>/decisions.md` in the worktree through the sandbox file API — a fixed path, so the architect still cannot write anywhere else. The request ends `fulfilled` with the decision as `result`.
  - `kind="plan_change"`: answering would contradict the approved plan. Nothing is written to the plan or the log. The request ends `refused` with the proposal as `result`; the developer is told not to work around it; a notification goes to the workspace's users (existing `NotificationService`) saying the plan needs a human decision. The human acts through the existing Spec Kit *Request changes* on the `plan` phase. **Two bots never change an approved plan.**
  - Exactly one `record_decision` per architect run; a run that ends without one ends the request `failed`.
- [x] `decisions.md` is an ordinary file in the feature worktree: it is committed with the rest when the PR is opened (`open_pull_request` commits the worktree's uncommitted changes), and linked from the PR body with the other artifacts (`services/spec_pull_request.py`; link only, no content).
- [x] Outside Spec Kit (an ordinary session with no workflow) there is no spec directory: the architect gets the code and the question only, `clarification` is stored on the request row and no file is written, `plan_change` cannot occur (there is no approved plan). State this limit in the tool's description so the developer knows what it is asking.
- [x] Other roles read the log: add the `decisions.md` pointer to the developer's, QA's and reviewer's prompts when the file exists (one helper, used by all three).
- [x] Tests: the architect's exact tool list; it cannot write a file or run a command; `clarification` appends one well-formed entry and fulfils the request; `plan_change` writes nothing, refuses, notifies; no-workflow session; a run without `record_decision` fails the request; the PR body links the log without its content.

**Verify.** Invariants; live: in a Spec Kit feature worktree, a developer question the plan does not settle → architect answers → entry in `decisions.md` → developer continues accordingly; then a question that contradicts the plan → refused, human notified.

**Exit.** The developer can consult the architect; every answer is a written decision other roles read; an approved plan can only be changed by a human.

**Done** (2026-12-06, `feat/roles-c7-architect`, migration `0056_agent_request_decision`; AGENTS.md gotcha 50). What differs from the tasks above, and notes for the later steps:

1. The decision is stored on the request (`agent_requests.decision`, JSONB: kind, title, decision, rationale, `agent_run_id`), in every case; the file is the Spec Kit copy. The tool's argument is `decision_kind`: `kind` is the SDK's own Action discriminator.
2. `plan_change` is accepted only when the workflow's `plan` phase is `approved`; otherwise the tool refuses with a sentence telling the architect to use `clarification`. The notification goes to the workspace owner and the asker's author (deduplicated), not every member: only the owner can act on the plan. The asker's answer uses a per-route closing (`Route.refused_closing`): do not work around it, a person decides the plan.
3. The entry is written from the tool call, before the request row commits (known limit: a failed commit leaves an entry and a retry adds a second). From review: the log is probed with shell builtins first (a symlink on the path, a non-regular file or more than 256 KiB is refused; only a missing file starts a new log, so a failed read never truncates it); decision and rationale sit in fences no text can close; the newest workflow wins when two share a worktree path. The pointer for the other roles uses the same probe, never a download.
4. The spec-dir lookup moved from the orchestrator's `_spec_dir` to `decision_log.workflow_for_checkout`; QA's prompt uses it too.
5. Found live: the tool schema's 2 000-character cap made the model retry a long decision until the SDK ended the run `stuck` (the request then failed, correctly). The schema now only bounds the input loosely; Enigma cuts the stored texts and marks the cut with "…".
6. Not done: a replayed settle step can send the plan-change notification twice; no new floor marker (the architect station only, gold).
7. Proven live (2026-12-05/06, OpenSandbox, `deepseek-v4.1-flash`): a Spec Kit "Users API" workflow run to `tasks` approved, then developer turns in the feature worktree. A question the plan does not settle (trim names?) reached the architect, which recorded a clarification grounded in the spec; one well-formed entry landed in `specs/001-users-api/decisions.md`, the request was fulfilled and the continued developer read the log through the pointer and followed it (about two minutes). A hard requirement that contradicts the plan (users must survive a restart) was answered with `plan_change`: nothing written, the request `refused`, the owner notified once, and the continued developer changed no code (about ninety seconds). A softer version ("should we switch to SQLite?") was answered as a clarification ("no, the plan requires memory"), which is right: answering it does not contradict the plan.

## C8 — Requests from the Spec Kit `implement` run

**Context.** Until now only ordinary developer sessions can ask for help. The Spec Kit `implement` run — where a missing dependency or an unsettled design question is most likely — cannot, for two reasons found in the code: it has no session to continue (`speckit.py:425`), and its phase finaliser (`_finalize_phase_inner`) treats the run's completion as the phase's completion and starts verification. A run that stopped to wait for an answer is not a finished phase.

- [x] `implement` runs in a session: `run_phase` passes a `session_id` (created for the phase), the feature worktree's `worktree_id` and `allow_requests=True` to `create_run`. Check what passing `worktree_id` changes compared with today's `working_dir`-only call (branch targeting, file-change tracking) and keep the phase's behaviour identical; say what you found in the PR. Other phases stay as they are.
- [x] That flag is the whole switch: C2 offers `request_help` to a `developer` run whose row allows it. Only `implement` passes it; the other phases write artifacts and have nothing to ask for.
- [x] Phase finaliser: when the phase's run completes **with a pending request**, the phase stays `running` and is not finalised; no verification starts. When C3 continues the session, the phase's `agent_run_id` moves to the continuation run (conditional UPDATE, under the same phase-row lock the approval takes). Finalisers are keyed by phase id, so the registration survives; it must now wait on the phase's *current* run. Only a completion with no pending request finalises the phase.
- [x] Token and cost totals for the phase include every run of the session, not just the last.
- [x] Failure paths: a request that ends `failed`/`refused` still continues the developer (C3), so the phase always reaches a real completion or error. Stopping the phase stops the open request and its handler run. Startup reconciliation: a phase left `running` whose session has an orphaned request is ended `error` like any interrupted phase.
- [x] The two gates of gotcha 28 are untouched: evidence still gates the workflow, `approve_phase("implement")` is still refused when criteria exist, and stale evidence is still superseded when implement re-runs.
- [x] Tests: implement asks devops (Redis) and finishes after the answer, verification starts once and only at the end; implement asks architect (C7, if landed); stop mid-request; restart mid-request; totals across the session's runs; ~~queue mode~~ (obsolete: queue mode was removed in Plan 13, gotcha 19).

**Verify.** Invariants; live: a Spec Kit workflow whose implement needs Redis completes with one verification run and the request visible in the workflow.

**Exit.** The Redis and architect examples work inside a Spec Kit workflow, and a workflow never completes or verifies on a run that was only waiting for an answer.

**Done** (2026-12-06, `feat/roles-c8-implement-requests`, migration `0057_spec_phase_session`; AGENTS.md gotcha 51). What differs from the tasks above, and notes for later:

1. `worktree_id`: Spec Kit's `git worktree add` writes no `workspace_worktrees` row, so the id is the row matched by `worktree_path`, else `None` as before. It only labels the run's checkout: tools, git status and file changes follow `working_dir`, so the phase behaves as before; `app_runner._changed_since` now counts an implement run for the feature worktree instead of the base clone.
2. Added beyond the tasks (approved at Gate 1): a phase Stop route and button (`POST /spec/workflows/{id}/phases/{phase}/stop`), and phase conversations are read-only (a person's turn, rename/archive and delete answer 409), because archiving or deleting the session would end the request and fail the owner's phase from a team member's hand.
3. Totals are the **current attempt's**: its conversation runs plus the handler runs of its requests. Earlier attempts are not added.
4. A finaliser writes only while it owns the phase (`_finaliser_owns`); a stop marks the phase `error` under the phase-row lock first, so a finaliser about to move to a continuation run sees it and exits.
5. Found live and fixed in this PR: the devops prompt now asks for user-wide tools (`mise use -g`), because the setup proof starts a support service from the main checkout, not the feature worktree; NUL bytes are stripped from agent events before they are stored (a tool output with one ended a devops run `error`, a pre-existing bug, separate `fix:` commit); `register_command` refuses a service with no port to wait on (declared, or inferred from the text, the proof's own rule), so the agent retries at once instead of the proof failing minutes later (separate `fix:` commit).
6. Not done: QA probes asked for by an implement run are stored on the phase session and not read by `criteria_for_workflow`; the Stop button is shown to anyone who can open the panel (the route answers only the owner).
7. Proven live (2026-12-06, OpenSandbox, `deepseek-v4.1-flash`): a Spec Kit "Visit counter" workflow whose description requires a real Redis, run to `tasks` approved, then implement. The implement run asked devops for Redis (about two minutes in); the devops run registered it with its port, the proof showed it listening, Enigma approved it (additive) and the request was `fulfilled`; the phase moved to the continuation run, which wrote the code; exactly one verification run started, at the end, its test passed against the real Redis and it reached `review` (about eleven minutes after implement started, no human action). Earlier runs proved the failure paths: a `refused` and a `failed` request still continued the developer, and the phase still verified once at its real end.

---

## Not in this track (named so nobody adds them by accident)

- **Parallel runs.** Relaxing "one active run per workspace" to "one per worktree" needs per-worktree dev services and ports, a test database per bot, and bigger sandboxes. It is a separate plan, after this track.
- **Free-form bot-to-bot chat.** Requests and answers are the whole protocol here.
- **An LLM orchestrator.** Only worth it when the orchestrator must split a large goal into its own plan.
- **Chains** (a handler asking another role). Capped at depth 1 in C2.
- **3D view.** Same data as C6; a later replacement of the drawing.
- **Refactor and design roles.** No loop stage needs them yet.

## Exit criteria for the track

- The Redis example runs end to end with no human action between ask and answer.
- Each role (developer, devops, QA, reviewer, architect) has a tested, distinct permission set defined in one module.
- A developer can consult the architect; the answer is a written decision, and an approved plan changes only through a human.
- Requests work from ordinary sessions and from the Spec Kit `implement` run.
- Every hand-off between roles is a stored row a human can read at the gate.
- QA-authored probes and reviewer findings appear as evidence; both are opt-in and the loop is unchanged when they are off.
- The floor view shows all of it live.
