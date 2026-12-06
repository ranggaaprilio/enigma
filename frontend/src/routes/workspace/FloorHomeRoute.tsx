import { lazy, Suspense, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router";
import { Network, PanelRightClose, Plus } from "lucide-react";

import { AuthContext } from "../../auth/context";
import { usePermissions } from "../../auth/permissions";
import { RunView } from "../../components/AgentTab/RunView";
import { SessionThread } from "../../components/AgentTab/SessionThread";
import type { Station } from "../../components/FloorPanel/floorModel";
import { PreviewPanel } from "../../components/PreviewPanel";
import { PhaseStepper } from "../../components/SpecPanel/PhaseStepper";
import { isPhaseName } from "../../components/SpecPanel/phases";
import { useWorkflow } from "../../components/SpecPanel/useWorkflow";
import { WorkflowActivity } from "../../components/SpecPanel/WorkflowActivity";
import { FLOOR_TOUR } from "../../components/Tour/floorTour";
import { HelpMenu } from "../../components/Tour/HelpMenu";
import { Tour } from "../../components/Tour/Tour";
import { markTourSeen, tourSeen } from "../../components/Tour/tourStorage";
import { InfoTip } from "../../components/ui/InfoTip";
import { Tabs } from "../../components/ui/Tabs";
import { VerificationPanel } from "../../components/VerificationPanel";
import { GettingStarted } from "../../components/Work/GettingStarted";
import { NewWorkComposer } from "../../components/Work/NewWorkComposer";
import { ReviewStrip } from "../../components/Work/ReviewStrip";
import { plannedFloor, runFloor } from "../../components/Work/staticFloor";
import { useWorkGates } from "../../components/Work/useWorkGates";
import { useWorkItems } from "../../components/Work/useWorkItems";
import { WorkList } from "../../components/Work/WorkList";
import { useActiveWorktree } from "../../lib/activeWorktree";
import {
  createAgentSession,
  createAgentSessionTurn,
  createSpecWorkflow,
  getAgentRun,
  getAgentSession,
  getVerificationRun,
  type AgentRunResponse,
  type AgentSessionResponse,
  type SpecPhaseName,
  type SpecWorkflowCreatePayload,
  type SpecWorkflowResponse,
  type VerificationRunResponse,
  type WorkspaceResponse,
} from "../../lib/api";
import { useMediaQuery } from "../../lib/useMediaQuery";
import { applyGates, sameRef, type Gate, type WorkRef } from "../../lib/workGates";
import type { WorkItem } from "../../lib/workItems";
import { RUN_ID_PATTERN, type PreviewStatusSnapshot } from "./context";

// React Flow is only needed for the canvas: its own chunk, loaded behind a skeleton.
const FloorPanel = lazy(() =>
  import("../../components/FloorPanel").then((module) => ({ default: module.FloorPanel })),
);

/** Three columns from here up; below it the page's columns are tabs. */
const WIDE_QUERY = "(min-width: 1280px)";
/** Whether the Floor column is open, remembered per browser (Plan 14 E4: the page leads with the
 * work's activity; the drawing is a side panel). */
const FLOOR_OPEN_KEY = "enigma.floor-open";

function readFloorOpen(): boolean {
  try {
    return window.localStorage.getItem(FLOOR_OPEN_KEY) !== "0";
  } catch {
    return true;
  }
}

/** What the page shows: a work item, a run on its own (a link to a run with no work item), or
 * nothing yet. */
type Selection =
  | { kind: "quick"; id: string; session: AgentSessionResponse }
  | { kind: "planned"; id: string; workflow: SpecWorkflowResponse }
  | { kind: "setup"; id: string; run: AgentRunResponse }
  | { kind: "run"; id: string; run: AgentRunResponse | null }
  | { kind: "none" };

/** Every selection parameter, cleared: a new selection never inherits the last one's. */
const CLEAR = {
  session: null,
  workflow: null,
  phase: null,
  run: null,
  verification: null,
  compose: null,
} as const;

type Changes = Record<string, string | null>;

function idParam(value: string | null): string | null {
  return value && RUN_ID_PATTERN.test(value) ? value : null;
}

function paramsFor(item: WorkRef): Changes {
  if (item.kind === "quick") return { ...CLEAR, session: item.id };
  if (item.kind === "planned") return { ...CLEAR, workflow: item.id };
  return { ...CLEAR, run: item.id };
}

type DetailTab = "activity" | "evidence";

/** A conversation the list has not loaded (a link to an older one) until its thread reads it. */
function placeholderSession(id: string, workspaceId: string): AgentSessionResponse {
  return {
    id,
    workspace_id: workspaceId,
    user_id: "",
    title: null,
    status: "active",
    created_at: "",
    updated_at: "",
  };
}

function ownerOf(workflows: SpecWorkflowResponse[], sessionId: string) {
  return workflows.find((workflow) => workflow.phases.some((phase) => phase.session_id === sessionId));
}

/**
 * Plan 14 E3/E4: the workspace's own page. Every piece of work on the left, the selected work's
 * activity (its thread, or its phases and the selected phase) in the middle, and its Floor on the
 * right, a panel that can be closed to a narrow rail. The page state is
 * in the URL: `?session=` (a quick conversation), `?workflow=` and `?phase=` (a planned one),
 * `?run=` (a run in the detail panel; alone it is a setup run, or any run a link names),
 * `?verification=` (the orchestrator's) and `?compose=1` (the New work box).
 */
export function FloorHomeView({
  workspace,
  onPreviewStatusChange,
}: {
  workspace: WorkspaceResponse;
  onPreviewStatusChange: (snapshot: PreviewStatusSnapshot) => void;
}) {
  const [searchParams, setSearchParams] = useSearchParams();
  const work = useWorkItems(workspace.id);
  const { sessionsApi } = work;
  const { can } = usePermissions();
  const canDrive = can("agent.run");
  const gatesApi = useWorkGates({
    workspaceId: workspace.id,
    canDrive,
    workflows: work.workflows,
    recentRuns: work.recentRuns,
  });
  const { gates } = gatesApi;
  // Plan 14 E5: *Needs you* also comes from the gates waiting for this person.
  const items = useMemo(() => applyGates(work.items, gates), [work.items, gates]);
  const [linked, setLinked] = useState<AgentSessionResponse | null>(null);
  const [aloneRun, setAloneRun] = useState<AgentRunResponse | null>(null);
  const wide = useMediaQuery(WIDE_QUERY);
  const [activeWorktree] = useActiveWorktree(workspace.id);
  const detailRef = useRef<HTMLDivElement | null>(null);
  const [floorOpen, setFloorOpenState] = useState(readFloorOpen);
  const setFloorOpen = (open: boolean) => {
    setFloorOpenState(open);
    try {
      window.localStorage.setItem(FLOOR_OPEN_KEY, open ? "1" : "0");
    } catch {
      // private mode: the choice lasts for this page only
    }
  };
  const [focusComposer, setFocusComposer] = useState(false);
  // Plan 14 E6: the tour, once per person per browser, on a workspace with no work yet.
  const userId = useContext(AuthContext)?.user?.id ?? null;
  const [tourOpen, setTourOpen] = useState(false);
  /** A conversation whose first turn was refused: the retry reuses it. */
  const pendingSession = useRef<AgentSessionResponse | null>(null);

  const sessionParam = idParam(searchParams.get("session"));
  const workflowParam = idParam(searchParams.get("workflow"));
  const runId = idParam(searchParams.get("run"));
  /** The verification run shown in the Evidence tab (Plan 14 E5). */
  const evidenceRunId = idParam(searchParams.get("verification"));
  /** The same run as a selected station: a run station wins. */
  const verificationId = runId ? null : evidenceRunId;
  const compose = searchParams.get("compose") === "1";
  const phaseParam = searchParams.get("phase");
  const runAlone = runId !== null && !sessionParam && !workflowParam;

  /** Changes the page state; selecting something also brings the detail panel forward. */
  const navigate = useCallback(
    (
      changes: Changes,
      options: { showDetail?: boolean; replace?: boolean; tab?: DetailTab } = {},
    ) => {
      setSearchParams(
        (current) => {
          const next = new URLSearchParams(current);
          for (const [key, value] of Object.entries(changes)) {
            if (value === null) next.delete(key);
            else next.set(key, value);
          }
          if (options.showDetail) {
            next.set("pane", "detail");
            next.set("detail", options.tab ?? "activity");
          }
          return next;
        },
        options.replace ? { replace: true } : undefined,
      );
    },
    [setSearchParams],
  );

  // Nothing named: the newest work is selected, and written down, so new activity elsewhere
  // never moves the page.
  useEffect(() => {
    if (!work.loaded || compose || sessionParam || workflowParam || runId || evidenceRunId) return;
    const first = items[0];
    if (first) navigate(paramsFor(first), { replace: true });
  }, [work.loaded, compose, sessionParam, workflowParam, runId, evidenceRunId, items, navigate]);

  // A link to a verification run alone (`verify?run=` before E5, the review queue): the page
  // finds the work it judges from the run's links. A run started by hand has none and is shown
  // on its own in the Evidence tab.
  const evidenceAlone = evidenceRunId !== null && !sessionParam && !workflowParam && !runId;
  const workflowsRef = useRef(work.workflows);
  workflowsRef.current = work.workflows;
  const knownRunsRef = useRef(gatesApi.verificationRuns);
  knownRunsRef.current = gatesApi.verificationRuns;
  useEffect(() => {
    if (!evidenceAlone || !evidenceRunId || !work.loaded || !canDrive) return;
    let cancelled = false;
    const resolve = async (): Promise<Changes | null> => {
      const run =
        knownRunsRef.current.find((entry) => entry.id === evidenceRunId) ??
        (await getVerificationRun(workspace.id, evidenceRunId));
      if (run.spec_workflow_id) return { workflow: run.spec_workflow_id, phase: "implement" };
      if (run.setup_agent_run_id) return { run: run.setup_agent_run_id };
      if (!run.source_agent_run_id) return null;
      const source = await getAgentRun(workspace.id, run.source_agent_run_id);
      if (!source.session_id) return { run: source.id };
      const owner = ownerOf(workflowsRef.current, source.session_id);
      return owner ? { workflow: owner.id, phase: "implement" } : { session: source.session_id };
    };
    resolve()
      .then((changes) => {
        if (!cancelled && changes) {
          navigate(changes, { replace: true, showDetail: true, tab: "evidence" });
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [evidenceAlone, evidenceRunId, work.loaded, canDrive, workspace.id, navigate]);

  // A link to a run alone (`agents?run=` before E4): a run of a conversation opens that
  // conversation, or its workflow when it is an implement phase's; any other run is shown alone.
  const knownSetup = runAlone && items.some((item) => item.kind === "setup" && item.id === runId);
  useEffect(() => {
    if (!runAlone || !runId || knownSetup || !work.loaded) return;
    let cancelled = false;
    getAgentRun(workspace.id, runId)
      .then((run) => {
        if (cancelled) return;
        if (run.session_id) {
          const owner = ownerOf(workflowsRef.current, run.session_id);
          navigate(owner ? { workflow: owner.id, phase: "implement" } : { session: run.session_id }, {
            replace: true,
          });
          return;
        }
        setAloneRun(run);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [runAlone, runId, knownSetup, work.loaded, workspace.id, navigate]);

  const selection = useMemo<Selection>(() => {
    if (workflowParam) {
      const item = items.find((entry) => entry.kind === "planned" && entry.id === workflowParam);
      return item?.kind === "planned" ? { kind: "planned", id: item.id, workflow: item.workflow } : { kind: "none" };
    }
    if (sessionParam) {
      // An implement phase's conversation (an old floor link) is its workflow.
      const owner = ownerOf(work.workflows, sessionParam);
      if (owner) return { kind: "planned", id: owner.id, workflow: owner };
      const session =
        sessionsApi.sessions.find((item) => item.id === sessionParam) ??
        (linked?.id === sessionParam ? linked : placeholderSession(sessionParam, workspace.id));
      return { kind: "quick", id: sessionParam, session };
    }
    if (runAlone && runId) {
      const item = items.find((entry) => entry.kind === "setup" && entry.id === runId);
      if (item?.kind === "setup") return { kind: "setup", id: item.id, run: item.run };
      return { kind: "run", id: runId, run: aloneRun?.id === runId ? aloneRun : null };
    }
    return { kind: "none" };
  }, [workflowParam, sessionParam, runAlone, runId, items, work.workflows, sessionsApi.sessions, linked, aloneRun, workspace.id]);

  const showPhase = useCallback(
    (phase: SpecPhaseName) => navigate({ phase, run: null, verification: null }, { showDetail: true }),
    [navigate],
  );
  const workflowApi = useWorkflow({
    workspaceId: workspace.id,
    workflow: selection.kind === "planned" ? selection.workflow : null,
    onUpdated: work.upsertWorkflow,
    onShowPhase: showPhase,
  });
  const workflow = selection.kind === "planned" ? workflowApi.workflow : null;
  const selectedPhase: SpecPhaseName | null = workflow
    ? isPhaseName(phaseParam)
      ? phaseParam
      : workflow.current_phase
    : null;

  const selectItem = useCallback(
    (item: WorkItem) => navigate(paramsFor(item), { showDetail: true }),
    [navigate],
  );
  const selectStation = useCallback(
    (station: Station) =>
      station.runId
        ? navigate({ run: station.runId, verification: null }, { showDetail: true })
        : // The orchestrator's verification run: its evidence (Plan 14 E5).
          navigate(
            { run: null, verification: station.verificationId },
            { showDetail: true, tab: "evidence" },
          ),
    [navigate],
  );
  /** A gate on the review strip: its work item, on the tab where it is decided. */
  const openGate = useCallback(
    (gate: Gate) => {
      const { item, ref } = gate;
      if (item.type === "verification_run") {
        navigate(
          { ...(ref ? paramsFor(ref) : CLEAR), verification: item.id },
          { showDetail: true, tab: "evidence" },
        );
        return;
      }
      if (!ref) return;
      navigate(
        { ...paramsFor(ref), phase: item.type === "spec_phase" ? item.phase : null },
        { showDetail: true },
      );
    },
    [navigate],
  );
  const selectEvidence = useCallback(
    (id: string) => navigate({ verification: id }, { replace: true }),
    [navigate],
  );
  const gateChanged = useCallback(() => {
    void gatesApi.reload();
    void work.reload();
  }, [gatesApi, work]);
  const openRun = useCallback(
    (id: string) => navigate({ run: id, verification: null }, { showDetail: true }),
    [navigate],
  );
  const showSelection = useCallback(
    () => navigate({ run: null, verification: null }),
    [navigate],
  );
  const newWork = useCallback(() => {
    navigate({ ...CLEAR, compose: "1" }, { showDetail: true });
    setFocusComposer(true);
  }, [navigate]);

  const startQuick = useCallback(
    async (prompt: string) => {
      const session = pendingSession.current ?? (await createAgentSession(workspace.id));
      pendingSession.current = session;
      sessionsApi.prepend(session);
      await createAgentSessionTurn(workspace.id, session.id, {
        prompt,
        worktree_id: activeWorktree?.id ?? null,
      });
      pendingSession.current = null;
      navigate({ ...CLEAR, session: session.id }, { showDetail: true });
      void work.reload();
    },
    [workspace.id, sessionsApi, activeWorktree?.id, navigate, work],
  );
  const startPlanned = useCallback(
    async (payload: SpecWorkflowCreatePayload) => {
      const created = await createSpecWorkflow(workspace.id, payload);
      work.upsertWorkflow(created);
      navigate({ ...CLEAR, workflow: created.id }, { showDetail: true });
    },
    [workspace.id, work, navigate],
  );

  const deleteSession = useCallback(
    async (id: string) => {
      const left = await sessionsApi.remove(id);
      if (left && selection.kind === "quick" && id === selection.id) navigate({ ...CLEAR });
    },
    [sessionsApi, selection, navigate],
  );
  const handleSessionUpdated = useCallback(
    (updated: AgentSessionResponse) => {
      sessionsApi.update(updated);
      setLinked(updated);
    },
    [sessionsApi],
  );

  const noWork = work.loaded && items.length === 0;
  useEffect(() => {
    if (noWork && !tourSeen(userId)) setTourOpen(true);
  }, [noWork, userId]);
  const closeTour = useCallback(() => {
    markTourSeen(userId);
    setTourOpen(false);
  }, [userId]);

  const showComposer =
    compose ||
    (work.loaded && items.length === 0 && selection.kind === "none" && !runId && !evidenceRunId);

  // "New work" puts the cursor in the box.
  useEffect(() => {
    if (!focusComposer || !showComposer) return;
    const frame = window.requestAnimationFrame(() => {
      detailRef.current
        ?.querySelector<HTMLTextAreaElement>('[data-testid="new-work-composer"] textarea')
        ?.focus();
      setFocusComposer(false);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [focusComposer, showComposer]);

  const selectedItemId =
    selection.kind === "quick" || selection.kind === "planned" || selection.kind === "setup"
      ? selection.id
      : null;

  const workColumn = (
    <section
      aria-labelledby="floor-work-heading"
      data-tour="work"
      className="flex h-full min-h-0 flex-col overflow-hidden rounded-md border border-line bg-panel"
    >
      <div className="flex shrink-0 flex-wrap items-center gap-1 border-b border-line px-4 py-3">
        <h2 id="floor-work-heading" className="flex items-center gap-1 text-base font-semibold text-ink">
          Work <InfoTip term="Work" />
        </h2>
        <HelpMenu onTour={() => setTourOpen(true)} />
      </div>
      <div className="min-h-0 flex-1">
        <WorkList
          items={items}
          selectedId={selectedItemId}
          loading={!work.loaded || sessionsApi.loading}
          error={work.error}
          hasMore={sessionsApi.hasMore}
          onSelect={selectItem}
          onNew={newWork}
          onLoadMore={sessionsApi.loadMore}
          onRename={(id, title) => void sessionsApi.rename(id, title)}
          onDelete={(id) => void deleteSession(id)}
        />
      </div>
    </section>
  );

  const stepper =
    workflow && selectedPhase ? (
      <PhaseStepper
        workflow={workflow}
        qaBeforeImplement={workspace.qa_before_implement ?? false}
        selected={selectedPhase}
        onSelect={showPhase}
        framed={false}
      />
    ) : null;

  const floor = (
    <div>
      <Suspense fallback={<FloorSkeleton />}>
        {work.loaded || selection.kind !== "none" ? (
          <FloorCanvasFor
            key={selection.kind === "none" ? "none" : `${selection.kind}:${selection.id}`}
            workspace={workspace}
            selection={selection}
            workflow={workflow}
            hasWork={items.length > 0}
            runId={runId}
            verificationId={verificationId}
            onSelectStation={selectStation}
            onOpenRun={openRun}
          />
        ) : (
          <FloorSkeleton />
        )}
      </Suspense>
    </div>
  );

  // What the detail panel's Activity tab shows, most specific first.
  const detailRunId = runId ?? (selection.kind === "setup" ? selection.id : null);
  const backLabel = selection.kind === "planned" ? "Back to the phase" : "Back to the conversation";
  const canGoBack = runId !== null && (selection.kind === "quick" || selection.kind === "planned");
  let header: ReactNode = null;
  let activity: ReactNode;
  // A thread and a run scroll inside themselves (their composer or header stays put); the
  // rest scrolls as one.
  let scrolls = true;
  if (showComposer) {
    activity = (
      <>
        {noWork && (
          <GettingStarted workspaceId={workspace.id} onStartWork={() => setFocusComposer(true)} />
        )}
        <div data-tour="composer">
          <NewWorkComposer
            workspaceId={workspace.id}
            worktreeBranch={activeWorktree?.branch ?? null}
            disabled={!can("agent.run")}
            onQuick={startQuick}
            onPlanned={startPlanned}
          />
        </div>
      </>
    );
  } else if (detailRunId) {
    if (canGoBack) header = <DetailHeader onBack={showSelection} backLabel={backLabel} />;
    scrolls = false;
    activity = (
      <RunView
        key={detailRunId}
        workspaceId={workspace.id}
        runId={detailRunId}
        onFinished={() => void work.reload()}
      />
    );
  } else if (workflow && selectedPhase) {
    activity = (
      <WorkflowActivity
        workspaceId={workspace.id}
        qaBeforeImplement={workspace.qa_before_implement ?? false}
        api={workflowApi}
        phase={selectedPhase}
      />
    );
  } else if (selection.kind === "quick") {
    scrolls = false;
    activity = (
      <SessionThread
        key={selection.id}
        workspaceId={workspace.id}
        session={selection.session}
        worktreeId={activeWorktree?.id ?? null}
        worktreeBranch={activeWorktree?.branch ?? null}
        onSessionUpdated={handleSessionUpdated}
      />
    );
  } else {
    activity = (
      <div className="flex flex-col items-center gap-3 px-6 py-12 text-center">
        <p className="max-w-xs text-sm text-muted">
          {work.loaded ? "Select a piece of work, or start one." : "Loading the work…"}
        </p>
        {work.loaded && (
          <button
            type="button"
            onClick={newWork}
            className="inline-flex items-center gap-1.5 rounded-md bg-primary px-4 py-2 text-sm font-semibold text-white transition hover:bg-primary-active"
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            New work
          </button>
        )}
      </div>
    );
  }

  // The verification runs of the selected work waiting for this person: the Evidence tab says
  // how many in its name, never by a bare dot.
  const waiting =
    selection.kind === "quick" || selection.kind === "planned" || selection.kind === "setup"
      ? gates.filter(
          (gate) =>
            gate.item.type === "verification_run" && sameRef(gate.ref, selection.kind, selection.id),
        ).length
      : 0;

  const detail = (
    <div ref={detailRef} className="h-full min-h-0">
      <section
        aria-label="Detail"
        data-tour="detail"
        className="flex h-full min-h-0 flex-col overflow-hidden rounded-md border border-line bg-white"
      >
        <div className="min-h-0 flex-1 overflow-y-auto px-3 pt-2">
          <Tabs
            label="Detail"
            param="detail"
            items={[
              {
                id: "activity",
                label: "Activity",
                content: (
                  <div className="flex h-[calc(100vh-17rem)] min-h-[440px] flex-col overflow-hidden rounded-md border border-line">
                    {stepper && <div className="shrink-0 border-b border-line">{stepper}</div>}
                    {header}
                    {scrolls ? <div className="min-h-0 flex-1 overflow-y-auto">{activity}</div> : activity}
                  </div>
                ),
              },
              {
                id: "evidence",
                label: waiting > 0 ? `Evidence, ${waiting} waiting` : "Evidence",
                content: (
                  <div className="rounded-md border border-line">
                    <WorkEvidence
                      key={selection.kind === "none" ? "none" : `${selection.kind}:${selection.id}`}
                      workspace={workspace}
                      selection={selection}
                      runId={evidenceRunId}
                      refreshKey={gatesApi.version}
                      onSelect={selectEvidence}
                      onGateChanged={gateChanged}
                    />
                  </div>
                ),
              },
              {
                id: "preview",
                label: "Preview",
                content: (
                  <PreviewPanel workspace={workspace} onStatusChange={onPreviewStatusChange} compact />
                ),
              },
            ]}
          />
        </div>
      </section>
    </div>
  );

  // The selected work's activity is the page's main column; its phases head the Activity panel.
  const main = detail;
  const strip = (
    <>
      <ReviewStrip gates={gates} onOpen={openGate} />
      {tourOpen && <Tour steps={FLOOR_TOUR} onClose={closeTour} />}
    </>
  );

  if (!wide) {
    return (
      <div data-testid="floor-home" data-tour="page" data-layout="tabs">
        {strip}
        <Tabs
          label="Workspace"
          param="pane"
          items={[
            {
              id: "detail",
              label: "Detail",
              content: <div className="h-[calc(100vh-14rem)] min-h-[520px]">{main}</div>,
              keepMounted: true,
            },
            { id: "work", label: "Work", content: <div className="h-[60vh]">{workColumn}</div>, keepMounted: true },
            { id: "floor", label: "Floor", content: <div data-tour="floor">{floor}</div>, keepMounted: true },
          ]}
        />
      </div>
    );
  }

  return (
    <div data-testid="floor-home" data-tour="page" data-layout="columns">
    {strip}
    <div
      className={`grid h-[calc(100vh-10.5rem)] min-h-[600px] gap-4 ${
        floorOpen ? "grid-cols-[256px_minmax(0,1fr)_380px]" : "grid-cols-[256px_minmax(0,1fr)_44px]"
      }`}
    >
      {workColumn}
      {main}
      {floorOpen ? (
        <div id="floor-column" data-tour="floor" className="flex min-h-0 flex-col gap-2">
          <div className="flex shrink-0 justify-end">
            <button
              type="button"
              onClick={() => setFloorOpen(false)}
              aria-expanded="true"
              aria-controls="floor-column"
              className="inline-flex items-center gap-1.5 rounded-md border border-line bg-white px-2 py-1 text-xs font-medium text-body transition hover:bg-panel focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
            >
              <PanelRightClose className="h-3.5 w-3.5" aria-hidden="true" />
              Hide floor
            </button>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto">{floor}</div>
        </div>
      ) : (
        <button
          type="button"
          onClick={() => setFloorOpen(true)}
          aria-expanded="false"
          aria-label="Show floor"
          title="Show floor"
          data-tour="floor"
          className="flex h-full flex-col items-center gap-2 rounded-md border border-line bg-panel py-3 text-xs font-medium text-body transition hover:bg-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
        >
          <Network className="h-4 w-4" aria-hidden="true" />
          <span className="[writing-mode:vertical-rl]">Floor</span>
        </button>
      )}
    </div>
    </div>
  );
}

/** Plan 14 E5: the Evidence tab, the verification runs of the selected work. A conversation's
 * runs are its turns'; a planned item's are its workflow's; a setup item's is its proof. With
 * nothing selected (a run started by hand, or a link to one) every run of the workspace is
 * listed, the named one selected. */
function WorkEvidence({
  workspace,
  selection,
  runId,
  refreshKey,
  onSelect,
  onGateChanged,
}: {
  workspace: WorkspaceResponse;
  selection: Selection;
  runId: string | null;
  refreshKey: number;
  onSelect: (id: string) => void;
  onGateChanged: () => void;
}) {
  const sessionId = selection.kind === "quick" ? selection.id : null;
  const [turnIds, setTurnIds] = useState<Set<string> | null>(null);
  useEffect(() => {
    if (!sessionId) return;
    let cancelled = false;
    getAgentSession(workspace.id, sessionId)
      .then((session) => {
        if (!cancelled) setTurnIds(new Set(session.turns.map((turn) => turn.id)));
      })
      .catch(() => {
        if (!cancelled) setTurnIds(new Set());
      });
    return () => {
      cancelled = true;
    };
    // `refreshKey`: a new turn may have been verified since.
  }, [workspace.id, sessionId, refreshKey]);

  let belongs: ((run: VerificationRunResponse) => boolean) | undefined;
  if (selection.kind === "quick") {
    const ids = turnIds;
    belongs = (run) => ids !== null && run.source_agent_run_id !== null && ids.has(run.source_agent_run_id);
  } else if (selection.kind === "planned") {
    belongs = (run) => run.spec_workflow_id === selection.id;
  } else if (selection.kind === "setup" || selection.kind === "run") {
    belongs = (run) => run.setup_agent_run_id === selection.id || run.source_agent_run_id === selection.id;
  }

  if (selection.kind === "quick" && turnIds === null) {
    return <p className="p-4 text-sm text-muted">Loading the evidence…</p>;
  }
  return (
    <VerificationPanel
      workspace={workspace}
      initialRunId={runId}
      specWorkflowId={selection.kind === "planned" ? selection.id : undefined}
      belongs={belongs}
      onSelect={onSelect}
      onGateChanged={() => onGateChanged()}
      refreshKey={refreshKey}
    />
  );
}

/** The canvas for the selection: a conversation's floor, or a drawn one (a workflow before
 * implement, a setup run, a run alone). */
function FloorCanvasFor({
  workspace,
  selection,
  workflow,
  hasWork,
  runId,
  verificationId,
  onSelectStation,
  onOpenRun,
}: {
  workspace: WorkspaceResponse;
  selection: Selection;
  workflow: SpecWorkflowResponse | null;
  hasWork: boolean;
  runId: string | null;
  verificationId: string | null;
  onSelectStation: (station: Station) => void;
  onOpenRun: (runId: string) => void;
}) {
  const common = {
    workspaceId: workspace.id,
    selectedRunId: runId,
    selectedVerificationId: verificationId,
    onSelectStation,
    onOpenRun,
  };
  if (selection.kind === "quick") {
    return <FloorPanel {...common} sessionId={selection.id} emptyState={null} />;
  }
  if (selection.kind === "planned" && workflow) {
    const implementSession = workflow.phases.find((phase) => phase.phase === "implement")?.session_id;
    if (implementSession) return <FloorPanel {...common} sessionId={implementSession} emptyState={null} />;
    return (
      <FloorPanel
        {...common}
        sessionId={null}
        fixedFloor={plannedFloor(workflow)}
        note="Roles join when implement starts."
        emptyState={null}
      />
    );
  }
  if (selection.kind === "setup" || selection.kind === "run") {
    return (
      <FloorPanel
        {...common}
        sessionId={null}
        fixedFloor={selection.run ? runFloor(selection.run) : null}
        emptyState={<p className="mt-2 text-sm text-muted">Loading the run…</p>}
      />
    );
  }
  return (
    <FloorPanel
      {...common}
      sessionId={null}
      emptyState={
        hasWork ? (
          <p className="mt-2 text-sm text-body">Start new work in the detail panel; its roles show up here.</p>
        ) : (
          <p className="mt-2 text-sm text-body">
            No work yet. The steps to get started are in the detail panel; once work starts, its
            roles and requests show up here.
          </p>
        )
      }
    />
  );
}

function FloorSkeleton() {
  return (
    <div
      role="status"
      className="h-[380px] animate-pulse rounded-md border border-line bg-panel motion-reduce:animate-none"
    >
      <span className="sr-only">Loading the floor…</span>
    </div>
  );
}

function DetailHeader({ onBack, backLabel }: { onBack: () => void; backLabel: string }) {
  return (
    <div className="flex shrink-0 items-center gap-2 border-b border-line bg-panel px-4 py-2 text-sm">
      <button
        type="button"
        onClick={onBack}
        className="text-body underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
      >
        {backLabel}
      </button>
    </div>
  );
}
