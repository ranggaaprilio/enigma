# Enigma — Floor-First Workspace UX (Plan 14, Track E)

> **For agentic workers:** Every step below is one PR and can be executed cold: read its context brief, do its tasks with TDD (red → green → refactor), run its verification, meet its exit criteria. Tick the `- [x]` boxes as they land. This track is **frontend only**. If a step seems to need a backend change, stop and raise it: the plan assumes none.

**Goal:** A person who opens a workspace lands on the Floor and can do the whole loop from there: start work, watch the roles, read the evidence, decide the gate. Spec Kit and the agent chat are one thing called *Work*. The sidebar has four workspace entries instead of eleven. Every Enigma-specific term explains itself.

**Why:** today one change is spread over four pages (Spec, Agent, Verify, Floor); "Agent" and "Spec" are two doors to the same intent; the Floor shows the most but is the fifth menu item and read-only; terms such as *probes*, *setup proof* and *gate* are explained nowhere; there is no tooltip component, only `title=` attributes (37 of them), which keyboard and touch users never see.

## Decisions (agreed with the user, 2026-12-06)

| Decision | Choice | Why |
|---|---|---|
| Workspace landing page | The **Floor**, three columns: Work list · canvas + composer · detail panel | Everything about one piece of work is visible without changing page |
| Spec Kit + Agent chat | **One composer, two modes**: *Quick* (a conversation) and *Planned* (a Spec Kit workflow); one Work list | The intent is the same; the mode is a choice made while typing, not a menu |
| Sidebar (workspace) | **Floor · Code · Preview · Workspace settings** | Four entries; the rest are tabs inside them |
| Code | Files, Repository and Terminal become tabs of one page | They are the same job: step in by hand |
| Workspace settings | Overview's metadata and options, Commands, env vars and Audit become tabs of one page | Set once, read rarely |
| Verify | **Not a menu.** Evidence is shown in the work it judges; gates waiting for a person are a strip above the Floor | A gate without its work has no context |
| Preview | Keeps its own page **and** gets a tab in the detail panel | See the result without leaving the Floor |
| Audience | **Developers** | Short tooltips, only for Enigma's own terms; git and test vocabulary is not explained |
| Language | **English only** | No i18n system |
| Empty workspace | A **short guided tour**, skippable, replayable, keyboard-operable, with a real empty state behind it | The user's choice; the empty state is the fallback for people who close tours |
| Small screens | Desktop first; under 1024 px the side columns become tabs | Everything stays usable, nothing is optimised for phones |
| Delivery | **Staged, one PR per step**; the app works after every step | Reviewable, reversible |

## Baseline

Verified in the code on 2026-12-06:

- Workspace child routes are declared once in `frontend/src/App.tsx` (lines 51–61): index (`overview`), `repository`, `files`, `commands`, `spec`, `agents`, `verify`, `floor`, `terminal`, `preview`, `audit`. `DashboardView` in `routes/DashboardRoute.tsx` (line 340) switches on the view id.
- The sidebar is `components/AppSidebar.tsx` `workspaceNav()`: groups *Loop* (Overview, Spec, Agent, Verify, Floor, Repository), *Tools* (Files, Terminal, Preview, Commands), *Record* (Audit). The top group also has a platform-wide "Settings" (`/settings`).
- `routes/DashboardRoute.tsx` is 1 596 lines and holds the overview, the workspace settings, the repository panel and the audit panel inline.
- Deep links that other code builds, all with `relative="path"`:
  - `ReviewQueue.tsx`: `/spec?workflow=` and `/verify?run=`
  - `AgentRunLink.tsx`: `../agents?run=` (default `agentsPath`)
  - `FloorPanel/FloorCanvas.tsx`: `../agents?run=`, `../verify?run=`
  - `AgentTab/TurnVerification.tsx`, `AgentTab/RunView.tsx`, `VerificationPanel.tsx`: `../verify`, `../agents`
  - `SpecPanel/PhaseRequests.tsx`: `../floor?session=`
- The Floor is one conversation (`GET /agent/floor?session_id=`); a station is a **link** that leaves the page. Only a Spec Kit `implement` run has a conversation (`spec_phases.session_id`); the other phases and setup runs have none (AGENTS.md gotchas 49, 51).
- `FloorPanel` is lazy-loaded (React Flow is its own chunk, ~92 kB gzip).
- `components/ui/` has `ConfirmModal`, `Spinner`, `StatusPill`, `TextArea`, `TextInput`. There is no tooltip, popover or tabs component.
- The active sidebar item is white text on `primary` `#f54e00`: a contrast ratio of about 3.5:1, below the 4.5:1 that WCAG 1.4.3 asks of 14 px text.
- The lists the Work column needs already exist: `listAgentSessions`, the Spec Kit workflow list, `GET …/agent/runs?role=devops`.

## Invariants (run after every step)

```bash
cd frontend && pnpm lint && pnpm test && pnpm build
```

- No backend change, no new dependency (React Flow stays the only drawing library; no component kit).
- `frontend/design.md` holds: cream canvas, hairlines only, `primary` used sparingly, weight 400 display, 8 px CTA radius.
- **No old URL breaks.** Every route removed from the sidebar keeps answering: it redirects to its new place and carries its query (`?run=`, `?workflow=`, `?session=`). The UUID guard (`RUN_ID_PATTERN`) stays on every id read from a URL.
- Agent-written text (`need`, `result`, findings, excerpts, tool names) stays a text node, through `plain()` / `cut()`.
- Permissions are the server's: the UI may hide an action, it never decides one.
- Accessibility floor, checked in every step that adds UI:
  - every action reachable and operable by keyboard, with a visible focus ring (`focus-visible:ring-2 ring-primary`);
  - no information by colour alone (status = icon + text);
  - text contrast ≥ 4.5:1, UI component contrast ≥ 3:1;
  - pointer targets ≥ 24 × 24 px (WCAG 2.2 2.5.8);
  - motion only without `prefers-reduced-motion`;
  - one `<h1>` per page, landmarks (`nav`, `main`, `aside`) labelled.

## Step map

| Step | What lands | Depends on |
|---|---|---|
| E1 | `Tooltip`, `InfoTip`, the glossary, a11y fixes in the shell | — |
| E2 | Four-entry sidebar; *Code* and *Workspace settings* pages; redirects | E1 |
| E3 | The Floor as the landing page: three columns, stations select instead of navigating | E2 |
| E4 | *Work*: one list, one composer with Quick / Planned | E3 |
| E5 | Verify folded in: evidence in the detail panel, the review strip | E4 |
| E6 | The guided tour and the empty state | E5 |

---

## E1 — Tooltips, the glossary and the shell's accessibility

**Context:** the smallest step and the one every later step uses. Nothing moves yet.

**Tasks**

- [x] `components/ui/Tooltip.tsx`: wraps one focusable child. Shows on hover (after ~300 ms) **and** on keyboard focus; hides on blur, pointer leave and `Escape`; the bubble itself can be hovered (WCAG 1.4.13: dismissible, hoverable, persistent). `role="tooltip"`, linked with `aria-describedby`. Hairline border, no shadow. Text only, never interactive content. *As built:* the bubble is portalled to `body` with fixed coordinates measured from the trigger (above, or below when there is no room; clamped to the viewport), so an `overflow: hidden` ancestor never clips it; it stays in the DOM while closed (`hidden`), so the description resolves at any time; `describe={false}` hides it from assistive technology when it repeats the trigger's `aria-label`.
- [x] `components/ui/InfoTip.tsx`: a 24 × 24 px "?" button (`aria-label="What is <term>?"`) that shows a glossary entry in a `Tooltip`. A click or tap pins it open; a click outside, a second click or `Escape` closes it.
- [x] `lib/glossary.ts`: one record, term → one sentence, the single source for every explanation, with the twenty entries listed. `InfoTip`'s `term` is typed `keyof typeof GLOSSARY`, so an unknown term **does not compile** (stronger than a test); `glossary.test.ts` holds every entry to one sentence of at most 160 characters.
- [x] Replace `title=` where it carries an explanation. *As built:* icon buttons, chips and links get a `Tooltip` (`describe={false}` when it repeats the name). Where the element sits inside another button (the command row's "service" badge and hotkey, the run row's cost), a nested focusable is not allowed, so the explanation is `sr-only` text. **A disabled button gets no focus or hover**, so a reason that lived in its `title` became visible text: the rate-limit notices were already on the page (the `title` is just dropped), the implement lock reason is now a line under the phase header that the Run button points at with `aria-describedby`, and "no permission to run commands" is a line in the command's detail. Kept on purpose: iframe titles, truncation hints (`title` = the full text), the probe path input's `title` (it is the browser's constraint-validation message) and the usage chart's bar titles (the chart's accessible summary is its `aria-label`).
- [x] `InfoTip` where a term appears **without** an explanation: *Proposed command* (command detail), *Setup proof* (beside "Approve environment"), *Setup run* (beside "Set up environment"), *Floor* and *Request* (Floor panel), *Request* (Spec Kit phase requests), *QA gate* (the QA probes card), *Worktree* (the Branches heading). *Changed from the plan:* the four settings cards (`AutoVerifySetting`, `QaGateSetting`, `ReviewGateSetting`, `AppRootSetting`) already explain themselves in a visible paragraph, so an `InfoTip` there would only repeat it. Terms for UI that does not exist yet (*Work*, *Quick*, *Planned*, *Station*, *Orchestrator*, …) get theirs in E3–E6.
- [x] Shell: `SkipLink` is the first focusable element of `AppShell` and `DashboardShell`; `#content` (the content column, or the workspace `<main>`) takes focus; `<nav aria-label="Main">`; the breadcrumb is `<nav aria-label="Breadcrumb">` with `aria-current="page"`. Active sidebar item: `bg-ink text-white` (~15:1) with a `primary` bar on the left; the "no LLM configured" dot has its text in `sr-only`.

**Verification (done 2026-12-06):** `Tooltip.test.tsx` (focus shows, blur and `Escape` hide, description while closed, hover delay, hovering the bubble keeps it, leaving early never opens, `describe={false}`, an existing `aria-describedby` is kept, `InfoTip` pinning) and the glossary test; the five tests that asserted a `title` now assert the visible text or the accessible description. Full suite 459 passed, 1 skipped; `tsc -b`, `eslint` (0 errors, the 15 warnings predate this step) and `vite build` pass. In a browser (headless Edge over CDP, 1440 × 900, against the dev stack): the first Tab lands on "Skip to content" and Enter moves focus to `#content`; the active item computes to white on `rgb(38, 37, 30)` with the bar; the real `InfoTip` opens below the trigger at the top-right corner and inside the viewport, above it mid-page, only after the hover delay, and closes on `Escape` and on leaving. **Not done:** an automated axe pass (axe is not a dependency, and the track adds none) and a screen-reader pass by hand.

**Exit:** no explanatory `title=` is left; every `InfoTip` names a glossary term (enforced by the type); the shell has a skip link, labelled landmarks and an active item that passes 4.5:1. **Noted for later, not in this step:** white text on `primary` is ~3.5:1 everywhere it is used for 14 px text (primary buttons such as "Approve", "View all projects"), the same failure the sidebar had; fixing it changes the brand's CTA look, so it is a design decision for the user.

---

## E2 — Four entries: Floor, Code, Preview, Workspace settings

**Context:** move pages, change nothing inside them. Spec, Agent and Verify stay reachable from a temporary *Work* group until E4 and E5 remove them.

**Tasks**

- [x] `components/ui/Tabs.tsx`: the WAI-ARIA tabs pattern (`tablist` / `tab` / `tabpanel`, arrow keys, `Home` / `End`, roving `tabindex`), the selected tab in the URL (`?tab=`).
- [x] `routes/workspace/CodeRoute.tsx` at `code`: tabs **Files · Repository · Terminal**. The terminal keeps its PTY when another tab is shown (render hidden, do not unmount).
- [x] `routes/workspace/WorkspaceSettingsRoute.tsx` at `settings`: tabs **General** (metadata, runtime, the four option cards) · **Environment** (env vars, "Set up environment") · **Commands** · **Audit**. Move `WorkspaceSettings`, `WorkspaceOverview`'s content, `RepositoryPanel` and `AuditLogPanel` out of `DashboardRoute.tsx` into their own files as they move; no behaviour change.
- [x] Redirects that keep the query: `repository` → `code?tab=repository`, `files` → `code?tab=files`, `terminal` → `code?tab=terminal`, `commands` → `settings?tab=commands`, `audit` → `settings?tab=audit`.
- [x] `AppSidebar.workspaceNav`: one group, **Floor · Code · Preview · Workspace settings**, plus the temporary group *Work* (Spec, Agent, Verify). The sidebar label is "Workspace settings" because the top group already has a platform "Settings".
- [x] The index route still renders the overview in this step; the sidebar's *Floor* points at `floor`.

**Verification:** route tests for each redirect with a query; `Tabs` keyboard tests; `App.test.tsx` updated for the new nav; by hand, a terminal session survives a tab switch.

**Exit:** the sidebar shows four entries plus the temporary group; every old URL lands on the right tab.

**As built (2026-12-06)**

- `DashboardRoute.tsx` went from 1 596 to 469 lines. The moved code is verbatim; only imports changed. New files under `routes/workspace/`: `context.ts` (the outlet context types, `DashboardViewId`, `RUN_ID_PATTERN`), `states.tsx` (`LoadingState`, `ErrorState`, shared by the pages), `RepositoryPanel.tsx`, `AuditLogPanel.tsx`, `WorkspaceGeneral.tsx` (`WorkspaceSummary`, `EnvironmentCard`, `WorkspaceGeneralSettings`, `WorkspaceEnvironmentSettings`, the budget), `CodeRoute.tsx`, `WorkspaceSettingsRoute.tsx`, `LegacyTabRedirect.tsx`.
- `Tabs` renders a panel once it has been selected and, with `keepMounted`, keeps it (hidden) after that; only the terminal uses it. Selecting a tab replaces the history entry (`?tab=` is not a navigation of its own), so *Back* leaves the page rather than stepping through tabs.
- A redirect sets `tab` and keeps every other query parameter; a stale `tab` in the old URL is overwritten.
- **The *Work* group also holds *Overview*** (not in the task list): the index still renders the overview until E3, and without the entry it was reachable only through the breadcrumb.
- The overview keeps the summary, "Set up environment" and the foundation checks; its editors (metadata, the option cards, budget, env vars) moved to Workspace settings, and a line links there. The summary is shown in both places until E3 removes the overview.
- Copy that named an old location now names the new one: "Code › Repository" (create wizard, repository URL hint), "Workspace settings › Commands" (Preview's empty state), "the Commands tab" (auto-verify hint).
- Tests: 6 for `Tabs` (roles, arrow keys with wrap, `Home`/`End`, the URL, a kept panel); in `App.test.tsx` one per redirect (query kept, the right tab selected), the sidebar order and groups, and the terminal keeping its socket across a tab switch (no new socket, none closed). 470 passed, 1 skipped; lint 0 errors (the 15 warnings are on `main` too); build passes.
- In a browser (headless Edge, 1440 and 390 px, a stopped workspace with no sandbox): every old URL lands on its tab with the query kept, arrow keys and `End` move the selection and the URL, the tab list fits at 390 px. **The terminal's survival was not checked by hand:** without a sandbox the terminal shows "Workspace directory is not ready" and opens no session; the App test covers it.

---

## E3 — The Floor is the landing page

**Context:** the index route becomes the Floor. The three columns appear, with what already exists inside them: the conversation list on the left, the canvas in the middle, a detail panel on the right that shows what a station used to link to.

**Layout**

```
+-----------+----------------------------+-----------------+
| Work      |  Needs your review (strip) |  Detail         |
| (list)    +----------------------------+  tabs:          |
|           |  FLOOR canvas              |  Activity       |
|           |                            |  Evidence       |
| + New     +----------------------------+  Preview        |
|           |  Composer                  |                 |
+-----------+----------------------------+-----------------+
   260 px            flexible                  420 px
```

Under 1024 px: one column; *Work*, *Floor* and *Detail* are tabs of the page (`Tabs` from E2), the composer stays at the bottom.

**Tasks**

- [x] `routes/workspace/FloorHomeRoute.tsx` on the index route. `floor` redirects to it (keeping `?session=`). The page state lives in the URL: `?session=<uuid>` (E4 adds `?workflow=`), `?run=<uuid>` for the run shown in the detail panel.
- [x] `FloorCanvas`: a station becomes a **button** that selects (`aria-pressed`), not a link that leaves. Selecting sets `?run=` to the role's newest run; the orchestrator selects the verification. Each station keeps an "Open full page" link in the detail panel's header.
- [x] Detail panel, tab **Activity**: the selected run through the existing `RunView` / `SessionThread`; with nothing selected, the conversation's thread. Tab **Preview**: `PreviewPanel` in a compact mode with "Open in Preview".
- [x] The request list under the canvas stays (it is the keyboard and screen-reader path for the lines); it gets a heading and an `InfoTip` (*Request*).
- [x] Station tooltips from the glossary (*Orchestrator*: "Code, not a model: it routes requests and runs verification").
- [x] A text summary of the Floor for assistive technology: an `aria-live="polite"` line that says what changed ("QA is working", "Developer is waiting for DevOps"), throttled so it never interrupts.
- [x] Left column: `SessionList` as it is, under the heading "Work"; "New" focuses the composer. Composer: the existing `PromptComposer`, starting or continuing the selected conversation.
- [x] `agents?run=` still opens the Agent page in this step (it moves in E4).

**Verification:** `FloorPanel.test.tsx` updated (stations found by `getByLabelText`, gotcha 49); a test that selecting a station sets `?run=` and renders the run in the detail panel; a test for the one-column layout under 1024 px; by hand in a browser at 1440, 1024 and 390 px, with reduced motion on at the narrow width.

**Exit:** opening a workspace shows the Floor; a person can start a turn, watch a station work and read its run without leaving the page. The main bundle does not grow by more than the page shell (React Flow stays its own chunk, loaded behind a skeleton).

**As built (2026-12-06)**

- **Three columns from 1280 px, not 1024:** the app sidebar takes 240 px, so at 1024 the canvas would have had about 300 px. Columns are 240 px / flexible / 400 px. Below 1280 px the page is the tabs **Floor · Work · Detail** (`Tabs` with `param="pane"`, all kept mounted, the Floor first); selecting a station or a request's run brings the Detail tab forward (`?pane=detail`).
- **The composer is in the detail panel**, inside `SessionThread` on the Activity tab, not under the canvas: the thread and its composer are one component, and splitting them would have changed the Agent page too. "New session" (Work list or the Activity empty state) creates the conversation, selects it and focuses the composer.
- **The orchestrator selects with `?verification=<uuid>`**, not `?run=`: the detail panel shows a summary card (status, reviewer run) and links Verify for the evidence (E5 brings the evidence in). `?run=` shows `RunView` with a header: "Back to the conversation" and "Open full page" (`agents?run=` / `verify?run=`). Ids are checked with `RUN_ID_PATTERN`.
- **The canvas picks its layout from its own width** (`NARROW_BELOW_PX = 760`, a `ResizeObserver` on the section), not the viewport: in the middle column at 1440 px the wide layout was drawn at half size.
- The conversation picker moved out of `FloorPanel` into the Work column; `FloorPanel` now takes `sessionId`, the selection and `onSelectStation` / `onOpenRun`. A request's row has "Show the {role} run" and "Show the answer's run" buttons. `floorSummary` (in `floorModel.ts`) feeds an `aria-live="polite"` line, skipped on first render and throttled to one announcement per 5 s.
- **The overview is gone for a ready workspace.** The index renders the Floor; `DashboardOverview` remains only for not-ready states (loading, error, create) with the foundation checks. The Floor's empty state says how to start and carries the `EnvironmentCard` ("Set up environment"). The sidebar's temporary *Work* group lost *Overview*; *Floor* points at the workspace base path (`end`).
- **Links that work at any depth:** `lib/workspacePath.ts` (`WorkspacePathContext`, `useWorkspaceHref`) builds workspace links from the base path, because a `../agents` link breaks once a page is the index route. `AgentRunLink`, `RunView`, `TurnVerification`, `PhaseRequests` (the floor link is now `?session=` on the workspace page) and the compact `PreviewPanel` use it; outside a workspace it falls back to the old relative form.
- Extracted for reuse, no behaviour change: `AgentTab/useSessions.ts` (list, paging, create, rename, delete; the Agent page uses it too) and `lib/useMediaQuery.ts`. `PreviewPanel compact` hides the device toggles and links "Open in Preview".
- The glossary gained Developer, DevOps, QA, Reviewer and Architect; every station is wrapped in a glossary `Tooltip`. A station with nothing to select is `aria-disabled`, not a pressed toggle.
- The *Needs your review* strip in the layout sketch stays in E5.
- Tests: `FloorHomeRoute.test.tsx` (5: columns, tabs under 1280 px, a station sets `?run=` and shows the run with its full-page link and Back, a deep link, the empty state with "New session" focusing the composer); `FloorPanel.test.tsx` rewritten for buttons, `aria-pressed`, tooltips, request buttons and the live line; `floorSummary` tests; `App.test.tsx` for the sidebar and the `floor` redirect keeping `?session=`. 485 passed, 1 skipped; lint 0 errors (15 warnings, as on `main`); build passes. The main bundle grew 204.49 → 207.05 kB gzip (the page shell); React Flow stays its own chunk.
- In a browser (headless Edge, seeded rows deleted afterwards): the `floor?session=` redirect, three columns at 1440 px with a readable canvas, station selection updating the URL and the detail panel, a request's run opening there, the Preview tab, tabs at 1024 and 390 px with no horizontal overflow, no `animateMotion` under reduced motion. A tooltip did not open on a scripted `.focus()` in headless Edge but does on a real `Tab` key.

---

## E4 — Work: one list, one composer, two modes

**Context:** Spec Kit and the agent chat merge. The services, routes and gates of Spec Kit do not change; only where a person meets them does.

**Model (frontend only):** a *work item* is `{kind: "quick", session}`, `{kind: "planned", workflow}` or `{kind: "setup", run}`, built in `lib/workItems.ts` from the three lists that exist (`listAgentSessions`, the workflow list, `agent/runs?role=devops`), sorted by last activity. A phase session (`spec_phases.session_id`) is shown **under its workflow**, never as a separate quick item.

**Tasks**

- [x] `lib/workItems.ts` + tests: merge, sort, the phase-session rule, status per item (`working`, `needs you`, `done`, `error`) as icon + text.
- [x] Work list: one row per item with a kind icon (chat bubble / clipboard / wrench) and a status; filter chips *All · Needs you · Active*; search stays (`SearchResults`).
- [x] Composer: a two-option segmented control (`radiogroup`), **Quick** and **Planned**, each with an `InfoTip`:
  - *Quick* — "The agent starts now. Best for a small, clear change."
  - *Planned* — "Spec Kit: the agent writes a spec, a plan and tasks; you approve each before any code is written."
  - Planned reveals the feature name and, under "Advanced", the test command and max iterations (today's `CreateWorkflowForm`). The mode is remembered per workspace in `localStorage`.
- [x] A selected **planned** item:
  - a phase stepper above the canvas (`constitution → … → implement`, each step icon + label + status, the current one `aria-current="step"`); the QA gate, when on, is a marked point between *tasks* and *implement* with an `InfoTip`;
  - the detail panel's **Activity** tab shows the selected phase: its artifact, its open questions, Approve / Request changes / Stop (the existing `PhaseDetail`, `QaGateCard`, `PhaseRequests`, `PullRequestBar`, moved, not rewritten);
  - the canvas shows the implement conversation's floor once it exists; before that the developer station reflects the running phase's run and the other stations are idle, with one line: "Roles join when implement starts."
- [x] A selected **setup** item: `RunView` in the detail panel, its proof linked.
- [x] Redirects: `spec` → index with `?workflow=`; `agents` → index with `?run=` (the page resolves the run's session or shows it alone); the temporary sidebar entries *Spec* and *Agent* go. `ReviewQueue.gatePath`, `AgentRunLink`, `PhaseRequests`, `TurnVerification`, `RunView` and `VerificationPanel` build the new URLs directly.
- [x] `SpecPanel/index.tsx` (1 180 lines) is split along its existing functions as they move; `AgentTab/index.tsx` goes when nothing imports it.

**Verification:** `workItems` unit tests; composer tests for both modes (a Quick submit calls the session API, a Planned submit creates a workflow); the existing `SpecPanel.test.tsx` and `AgentTab.test.tsx` cases ported to the new location, none deleted without a replacement; redirect tests; by hand, one Quick and one Planned work item end to end against a live sandbox.

**Exit:** there is no Spec or Agent menu; both kinds of work start from one box and live in one list; every Spec Kit gate still works and is still refused by the server exactly as before.

**As built (2026-12-06)**

- **The composer lives in the detail panel** (`Work/NewWorkComposer.tsx`), opened by *New work* (`?compose=1`) and shown by itself when the workspace has no work. Mode is two native radios in a `fieldset` (legend "Kind of work"), not a custom `radiogroup`: the same semantics with keyboard behaviour for free. Quick creates the conversation (`createAgentSession`, reused on a retry) and its first turn; Planned creates the workflow (`pending`; phases are still run by hand, as on the Spec page).
- **No search was added:** the list never had one. `SearchResults` is the view of a `search_code` tool result inside `ToolCard`, and it stays there.
- **A fifth status, *Idle*:** a conversation without runs, or a workflow at `pending`, is neither working nor done. *Needs you* comes from the workflow (a phase at `awaiting_review`, proposed QA probes) until E5 feeds it from the review queue.
- **URL model of the page:** `?session=` (quick), `?workflow=` + `?phase=` (planned), `?run=` (a run in the detail panel; on its own it selects a setup run, or is resolved with `getAgentRun` to its conversation, or to the workflow whose implement session it belongs to), `?verification=`, `?compose=1`. The newest item is written to the URL on load (replace), so new activity elsewhere never moves the page.
- **A run has no "Open full page" any more** (there is no Agent page); a verification run still links Verify. `RunView`'s header says "Back to the phase" or "Back to the conversation".
- **The stepper** (`SpecPanel/PhaseStepper.tsx`, `<nav aria-label="Phases">`) is one button per phase with `aria-pressed` (shown in the detail panel) and `aria-current="step"` (the workflow's current phase); its accessible name carries the status ("Plan, waiting for review"). With the QA gate visible, a QA marker with an `InfoTip` sits before implement.
- **SpecPanel split:** `phases.ts`, `badges.tsx`, `PullRequestBar.tsx`, `PhaseDetail.tsx` were moved verbatim; `useWorkflow.ts` holds the actions and polling (the shown workflow is the newer of the list's copy and its own, by `updated_at`); `WorkflowActivity.tsx` is the detail panel's view. `SpecPanel/index.tsx`, `AgentTab/index.tsx`, `SessionList.tsx` and `RunHistory.tsx` are deleted. `PhaseRequests` lost its "Watch on the floor" link (the phase is on the floor now).
- **Before implement, a planned item has a fixed floor** (`Work/staticFloor.ts`; `FloorPanel` takes `fixedFloor`, which is never fetched or polled) with the note "Roles join when implement starts."
- **Tests replaced, not dropped:** `SpecPanel.test.tsx` → `WorkflowActivity.test.tsx` (the gates, questions, QA card, PR bar, stop), with creation in `NewWorkComposer.test.tsx` and the review-queue deep link in `FloorHomeRoute.test.tsx`; `SessionList`/`RunHistory`/`AgentTab` tests → `WorkList.test.tsx` and `FloorHomeRoute.test.tsx`. The AgentTab "no workspace" case went with the page (the Floor only renders inside a workspace). New: `workItems.test.ts` (6), `WorkList.test.tsx` (8), `NewWorkComposer.test.tsx` (8), `FloorHomeRoute.test.tsx` (12), `App.test.tsx` redirects for `spec?workflow=` and `agents?run=`. 485 passed, 1 skipped; lint 0 errors (15 warnings, as on `main`); tsc and build pass. The main bundle grew 207.05 → 209.93 kB gzip; React Flow stays its own chunk.
- *Verify* stays in the sidebar until E5.
- **The work's activity leads the page; the Floor is a side panel** (the user's call after the live check): from 1280 px the columns are *Work* (256 px, so the filter chips *All · Needs you · Active* stay on one line) · the selected work's **Activity / Preview** (flexible) · the **Floor** (380 px), which *Hide floor* closes to a 44 px rail (*Show floor*, `aria-expanded`), remembered per browser (`localStorage` `enigma.floor-open`, open by default). A planned item's phase stepper heads the Activity panel (`PhaseStepper framed={false}`), not the canvas. Under 1280 px the tabs are **Detail · Work · Floor**, the detail first. Tests: the tab order, a station on the Floor tab (`?pane=floor`), closing and reopening the Floor, and opening with it closed.
- **By hand, live (2026-12-06, OpenSandbox, `deepseek-v4.1-flash`, a visible Edge window):** a blank workspace. *Quick*: the composer started a conversation, the developer station showed the tool calls, the item went Working → Done and took its title from the prompt. *Planned* ("Greeting CLI", test command `python3 -m unittest -v`): every phase run and approved from the stepper and the detail panel, constitution → tasks in about 20 minutes; implement asked for confirmation, the canvas switched to the implement conversation's floor, its verification passed and reached `review` with no phase Approve (the evidence is the gate); approving the run completed the workflow (Done in the list), and *Open pull request* showed the server's refusal (no repository credential, 409, before any push). `agents?run=<implement run>` opened the workflow at implement; `spec?workflow=` landed on `?workflow=`. Found and fixed on the way: the two glossary marks sat outside the mode control and wrapped (each is now next to its option); a long conversation title ran under the status badge (`min-w-0` on the title button); between phases the developer station said "No run yet" (`plannedFloor` now shows how the latest phase's run ended); after *Approve* the next step was hidden (the next phase is now shown, with its Run button). Seen but not changed: the orchestrator station stays idle for a Spec Kit-linked verification (the floor endpoint finds verification runs through `source_agent_run_id`, a backend matter for E5); the workflow badge stays "Awaiting Review" after an approval until the next phase runs (that is the server's status; the list's *Needs you* is right, the next step is the person's). 489 passed, 1 skipped; build 209.98 kB gzip.

---

## E5 — Verify folds into the work

**Context:** the last separate page. A verification run is evidence about a piece of work, so it is shown there; what waits for a person is shown first.

**Tasks**

- [x] Detail panel, tab **Evidence**: the selected work item's verification runs (newest first) with the existing evidence cards (`ProbeEvidence`, `ReviewFindings`, test output tail, screenshot) and the gate buttons Approve / Reject / Stop. The tab shows a count badge with text ("Evidence, 1 waiting"), not a bare dot.
- [x] **Needs your review** strip above the canvas: this workspace's entries of `GET /dashboard/review-queue` (verification runs in `review`, phases at `awaiting_review`, proposed QA probes). Each selects its work item and opens the right tab. Empty: the strip is not rendered. It is a labelled `region`; a new entry is announced politely.
- [x] The Work list's *Needs you* status comes from the same data.
- [x] Manual verification (today's form in a `<details>`): an action "Verify…" in the Evidence tab's header, opening the form with `ProbeEditor` in the panel.
- [x] Setup proofs: under their setup item, the gate labelled "Approve environment" with an `InfoTip` (*Setup proof*).
- [x] A viewer (no `can_drive`) gets no verification data from the floor endpoint (gotcha 49): the Evidence tab says so in one sentence instead of showing an empty list.
- [x] Redirect `verify` → index with `?verification=<uuid>` (the page finds the work item from the run's links); the temporary sidebar group goes. `ReviewQueue.gatePath` and `FloorCanvas` build the new URL.

**Verification:** `VerificationPanel.test.tsx` cases ported; a test per gate kind that the strip entry opens the right item and tab; the viewer case; by hand, the C5 reviewer example and one setup proof, approved from the Floor.

**Exit:** the sidebar is Floor · Code · Preview · Workspace settings; a gate can be found, read and decided without leaving the Floor; the home page's review queue links land on the right work item.

---

**As built (2026-12-06)**

- **Gates are data** (`lib/workGates.ts`, unit-tested): each entry of `GET /dashboard/review-queue` for this workspace is matched to its work item — a phase or QA probes to the workflow, a verification run to `spec_workflow_id`, else the setup run named by the run's `setup_agent_run_id` (the queue has no setup link, so `useWorkGates` also reads `GET /verification/runs?limit=100`), else the conversation of its `source_agent_run_id` (from the recent developer runs `useWorkItems` already reads; an implement phase's conversation is its workflow). An entry whose work cannot be found keeps `ref: null` and opens by `?verification=`. `components/Work/useWorkGates.ts` polls both every 15 s; a viewer never asks for the runs.
- **Needs you is additive:** an item a gate waits on is *Needs you* unless it is working; a workflow still says *Needs you* from its own status too, because after an approval the next step (run the next phase) is the person's even though no gate lists it.
- **The strip** (`Work/ReviewStrip.tsx`) sits above the three columns (and above the tabs under 1280 px): a `section` labelled by its heading "Needs your review" (with the *Gate* glossary mark and "N waiting"), one button per gate (icon + label + title). A verification opens its item on the **Evidence** tab with `?verification=`; a phase opens its workflow at that phase on Activity; QA probes open the workflow. A persistent `aria-live="polite"` line announces only entries that arrive after the first read.
- **Evidence tab:** "Evidence" or "Evidence, N waiting" (the selected item's verification runs in `review`). It is `VerificationPanel`, now filtered (`belongs`: a conversation's turns via `GET /agent/sessions/{id}`, a workflow's runs by `spec_workflow_id` from the server, a setup run's proof), stacked for the panel's width, in step with `?verification=` both ways, re-read on every gate poll, and reporting a decided gate so the strip and the list refresh. With nothing selected (a hand-started run) every run is listed. The orchestrator station opens this tab.
- **Manual verification:** *Verify…* in the tab's header (`aria-expanded`) opens the old form with `ProbeEditor`; it says a run started by hand is not linked to the work (the create route takes no link).
- **Viewer:** the tab is `VerificationPanel`'s own sentence ("You need permission to run agents in this workspace to view verification runs."); no verification request is made.
- **Redirect:** `verify?run=<id>` → index `?verification=<id>&detail=evidence` (`VerifyRedirect`); the page reads the run (from the list, else `GET /verification/runs/{id}`) and replaces the URL with its work item. `ReviewQueue.gatePath` builds the new URL (and `&phase=` for a phase); `TurnVerification`'s chip and the setup `RunView` link to the Evidence tab. The temporary sidebar group and the `verify` view are gone; `VerificationPanel` lives only in the tab (and `VerificationRunView` in implement's phase detail).
- **Tests:** `workGates.test.ts` (3); `VerificationPanel.test.tsx` ported (the two layout cases replaced by: form only from *Verify…*, closed with no run either, the per-work filter plus the named run, the server filter and the gate callback); `FloorHomeRoute.test.tsx` +7 (no strip when nothing waits; a verification marks its conversation *Needs you* and opens it on "Evidence, 1 waiting"; a `?verification=` link resolves to its conversation; a setup proof opens its setup item with "Approve environment"; a phase and QA probes open their workflow; the viewer sentence with no verification request); `App.test.tsx` the `verify?run=` redirect and the four-entry sidebar. 504 passed, 1 skipped; lint 0 errors (15 warnings, as on `main`); main bundle 210.34 → 212.30 kB gzip.
- **Not yet done:** the by-hand check against a live sandbox (the C5 reviewer example and one setup proof, approved from the Floor).

---

## E6 — The tour and the empty state

**Context:** a workspace with no work and no commands. The tour is the user's choice; the empty state is what remains when it is closed.

**Tasks**

- [x] Empty state (always there, tour or not): the canvas area shows three numbered steps with their state — **1. Set up the environment** (`SetupEnvironmentAction`; done when an enabled command exists), **2. Start your first work** (focuses the composer), **3. Review the evidence** — and one sentence on what the Floor will show.
- [x] `components/Tour/`: a small, dependency-free tour of five steps (Work list, composer and its two modes, the stations, the detail panel, the review strip). Each step is a non-modal dialog (`role="dialog"`, labelled, focus moved in and returned), anchored to its target with a highlight outline, with **Back · Next · Skip** and "Step 2 of 5". `Escape` skips. No scroll-jacking, no motion under `prefers-reduced-motion`.
- [x] Shown once per user per browser (`localStorage`), only on a workspace with no work items; never blocks the page. A "?" button in the Floor's header replays it and links the glossary (a plain list rendered from `lib/glossary.ts`).

**Verification:** tour tests (keyboard path through all steps, `Escape`, focus return, the once-only rule, replay); empty-state tests for each of the three step states; by hand with a screen reader.

**Exit:** a new workspace explains itself; a person who skips the tour still sees what to do first.

**As built (2026-12-06)**

- **The empty state is in the detail panel, not the canvas:** since E4 the Floor is a side panel that can be closed, so *Get started* (`Work/GettingStarted.tsx`) sits above the New work box, which a workspace with no work shows by itself. Three numbered steps, each with its state as icon + text: **1. Set up the environment** — *Done* once an enabled command exists (`GET /commands`; a failed read counts as not done), else *Start here* with `SetupEnvironmentAction`; **2. Start your first work** — *Start here* after step 1, else *To do*; *Write it* puts the cursor in the box; **3. Review the evidence** — *Later*. One sentence says what the Floor will show. The canvas's own empty text points to the panel (the set-up button left the canvas, so there is one).
- **The tour** (`components/Tour/Tour.tsx`, `floorTour.ts`, `tourStorage.ts`): five steps — Work, New work and its two modes, the Floor, the detail panel, the review strip — each a non-modal `role="dialog"` labelled by its title and described by its text, rendered in a portal, placed under its target (above it in the lower part of the screen) with a `ring` outline on the target. A target is found by `data-tour` selectors, tried in order, first visible one; a target off screen (a closed Floor shows its rail, a hidden tab, no strip yet) leaves the step centred near the top. *Back · Next* (*Done* on the last) · *Skip tour*, "Step N of 5"; focus moves to the step's heading and returns to where it was when the tour ends (the "?" when replayed); Escape skips. No motion and no scrolling.
- **Once per person per browser:** `localStorage` `enigma.tour-seen:<user id>` (no user known: `enigma.tour-seen`), written when the tour ends however it ends; shown only while the workspace has no work items; private mode never shows it uninvited.
- **The "?" is in the Work column's header, not the Floor's:** the Floor's header goes when it is closed to a rail. *Help: tour and glossary* (`aria-expanded`) opens in place *Take the tour* and the glossary as a `<dl>` rendered from `lib/glossary.ts`; Escape closes it and returns focus to the "?".
- Three texts still sent people to Verify (the environment card, `SetupEnvironmentAction`'s comment, a proposed command's note); they now name the Floor.
- **Tests:** `FloorHomeRoute.test.tsx` +8: the three step states (no commands, only a disabled proposal, an enabled command, each also checking the set-up button), *Write it* focuses the box, no steps or tour once there is work, the keyboard path through all five steps with Back and focus on each heading, Escape skips and the tour is not shown again, the "?" replays the tour, lists the glossary and gets focus back. The page's other tests mark the tour seen in `beforeEach`. 512 passed, 1 skipped; lint 0 errors (15 warnings, as on `main`); main bundle 212.30 → 214.53 kB gzip.
- **Not yet done:** the by-hand pass with a screen reader, and the tour's placement checked in a real browser (jsdom has no layout).
- AGENTS.md: gotcha 52 records the track's layout (routes, the redirect rule, the URL state, the glossary as the only source of explanations, the empty state and the tour); the *Frontend* section names the four pages and `Tour/`.

---

## Not in this track (named so nobody adds them by accident)

- Any backend change: no new endpoint, no floor for a workflow, no session for the Spec Kit phases other than `implement`.
- Spec Kit phases as cards inside a chat thread (the user chose two modes, not one thread).
- i18n, an Indonesian UI, a component library, a second drawing library, a 3D floor.
- A phone-optimised review flow.
- Changes to who may decide a gate.

## Exit criteria for the track

- A workspace opens on the Floor; the sidebar has four workspace entries.
- Quick and Planned work start from one composer and live in one list.
- Every gate (verification run, Spec Kit phase, QA probes, setup proof) can be decided from the Floor.
- Every URL that worked before the track still lands on the right thing.
- Every term in `lib/glossary.ts` is explained where it first appears; no explanation lives in a `title=` attribute.
- The accessibility floor in *Invariants* holds on every page the track touched, checked by keyboard and with a screen reader.
- AGENTS.md records the new layout in one gotcha (routes, the redirect rule, the glossary as the single source of explanations) and the *Frontend* architecture section is updated.
