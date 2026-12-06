import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { Link, Outlet, useOutletContext, useParams, useSearchParams } from "react-router";

import { useAuth, WorkspaceRoleContext } from "../auth/context";
import { AgentTab } from "../components/AgentTab";
import { DashboardShell } from "../components/DashboardShell";
import { PreviewPanel } from "../components/PreviewPanel";
import { SpecPanel } from "../components/SpecPanel";
import { VerificationPanel } from "../components/VerificationPanel";
import { Spinner } from "../components/ui/Spinner";
import { CreateWorkspaceWizard } from "../components/workspace/CreateWorkspaceWizard";
import { RUNTIMES, runtimeLabel } from "../lib/runtime";
import {
  createWorkspace,
  getHealth,
  getWorkspace,
  listWorkspaceEnvVars,
  listWorkspaces,
  getWorkspaceStatus,
  type WorkspaceEnvVarResponse,
  type WorkspaceResponse,
  type WorkspaceStatus,
} from "../lib/api";
import { CodeView } from "./workspace/CodeRoute";
import {
  RUN_ID_PATTERN,
  type DashboardOutletContext,
  type DashboardViewId,
  type HealthState,
  type PreviewStatusSnapshot,
  type WorkspaceState,
} from "./workspace/context";
import { ErrorState, LoadingState } from "./workspace/states";
import { EnvironmentCard, WorkspaceSummary } from "./workspace/WorkspaceGeneral";
import { WorkspaceSettingsView } from "./workspace/WorkspaceSettingsRoute";

export function DashboardRoute() {
  const { user, logout } = useAuth();
  const { workspaceId, projectId, teamId } = useParams<{
    workspaceId?: string;
    projectId?: string;
    teamId?: string;
  }>();
  const [health, setHealth] = useState<HealthState>({ status: "loading" });
  const [workspaceState, setWorkspaceState] = useState<WorkspaceState>({ status: "loading" });
  const [previewStatus, setPreviewStatus] = useState<PreviewStatusSnapshot>({
    running: 0,
    total: 0,
  });

  useEffect(() => {
    const controller = new AbortController();

    getHealth(controller.signal)
      .then((data) => setHealth({ status: "ready", data }))
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === "AbortError") {
          return;
        }
        setHealth({
          status: "error",
          message: error instanceof Error ? error.message : "Unable to reach backend",
        });
      });

    return () => controller.abort();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    loadWorkspaceData(controller.signal);
    return () => controller.abort();
  }, [workspaceId]);

  async function loadWorkspaceData(signal?: AbortSignal) {
    setWorkspaceState({ status: "loading" });
    try {
      let workspace: WorkspaceResponse | null = null;
      if (workspaceId) {
        workspace = await getWorkspace(workspaceId, signal);
      } else {
        const workspaces = await listWorkspaces(signal);
        workspace = workspaces[0] ?? null;
      }
      const envVars = workspace ? await listWorkspaceEnvVars(workspace.id, signal) : [];
      setWorkspaceState({ status: "ready", workspace, envVars });
    } catch (error: unknown) {
      if (error instanceof DOMException && error.name === "AbortError") {
        return;
      }
      setWorkspaceState({
        status: "error",
        message: error instanceof Error ? error.message : "Unable to load workspace",
      });
    }
  }

  const shellStatus = useMemo(() => {
    if (health.status === "loading") {
      return { label: "Checking API", tone: "loading" as const };
    }

    if (health.status === "error") {
      return { label: "API offline", tone: "error" as const };
    }

    return health.data.status === "ok"
      ? { label: "API connected", tone: "ok" as const }
      : { label: "API degraded", tone: "degraded" as const };
  }, [health]);

  const workspace =
    workspaceState.status === "ready" ? workspaceState.workspace : null;
  const workspaceStatus =
    workspaceState.status === "loading" ? "loading" : workspace?.status ?? "none";

  // The provider's actionable detail (e.g. a process killed for lack of memory). Read once per
  // workspace, never polled: a poll would count as activity and keep a sandbox awake.
  // Not while provisioning: GET /status also stores the provider's status on the row.
  const [statusDetail, setStatusDetail] = useState<string | null>(null);
  const workspaceKey = workspace && workspace.status !== "creating" ? workspace.id : null;
  useEffect(() => {
    setStatusDetail(null);
    if (!workspaceKey) return;
    const controller = new AbortController();
    getWorkspaceStatus(workspaceKey, controller.signal)
      .then((checked) => setStatusDetail(checked.status_detail ?? null))
      .catch(() => undefined);
    return () => controller.abort();
  }, [workspaceKey]);
  const previewStatusLabel =
    previewStatus.total === 0
      ? "inactive"
      : `${previewStatus.running}/${previewStatus.total} running`;

  const handlePreviewStatusChange = useCallback((snapshot: PreviewStatusSnapshot) => {
    setPreviewStatus(snapshot);
  }, []);

  async function loadWorkspaceAfterCreate(created: WorkspaceResponse) {
    const envVars = await listWorkspaceEnvVars(created.id);
    setWorkspaceState({ status: "ready", workspace: created, envVars });
  }

  function handleWorkspaceChanged(nextWorkspace: WorkspaceResponse) {
    setWorkspaceState((current) =>
      current.status === "ready"
        ? { ...current, workspace: nextWorkspace }
        : current,
    );
  }

  function handleEnvVarsChanged(envVars: WorkspaceEnvVarResponse[]) {
    setWorkspaceState((current) =>
      current.status === "ready" ? { ...current, envVars } : current,
    );
  }

  const basePath = !workspaceId
    ? "/"
    : projectId && teamId
      ? `/projects/${projectId}/teams/${teamId}/workspaces/${workspaceId}`
      : `/workspaces/${workspaceId}`;

  return (
    // Everything below gates its actions on the caller's role in this workspace.
    <WorkspaceRoleContext.Provider value={workspace?.viewer_role ?? null}>
      <DashboardShell
        healthLabel={shellStatus.label}
        healthTone={shellStatus.tone}
        workspace={workspace}
        workspaceStatus={workspaceStatus}
        workspaceStatusDetail={statusDetail}
        previewStatusLabel={previewStatusLabel}
        user={user}
        onLogout={logout}
        basePath={basePath}
        projectId={projectId}
        teamId={teamId}
      >
        <Outlet
          context={{
            health,
            workspaceState,
            workspaceStatus,
            onWorkspaceCreated: loadWorkspaceAfterCreate,
            onWorkspaceChanged: handleWorkspaceChanged,
            onEnvVarsChanged: handleEnvVarsChanged,
            onPreviewStatusChange: handlePreviewStatusChange,
          } satisfies DashboardOutletContext}
        />
      </DashboardShell>
    </WorkspaceRoleContext.Provider>
  );
}


function VerifyView({ workspace }: { workspace: WorkspaceResponse }) {
  const [searchParams] = useSearchParams();
  const requested = searchParams.get("run");
  const runId = requested && RUN_ID_PATTERN.test(requested) ? requested : null;
  return (
    <VerificationPanel
      key={`${workspace.id}:${runId ?? ""}`}
      workspace={workspace}
      initialRunId={runId}
    />
  );
}

// React Flow is only needed here: its own chunk, loaded when the Floor view opens.
const FloorPanel = lazy(() =>
  import("../components/FloorPanel").then((module) => ({ default: module.FloorPanel })),
);

/** Plan 12 C6: the floor of one conversation, `?session=<id>` or the newest one. */
function FloorView({ workspace }: { workspace: WorkspaceResponse }) {
  const [searchParams, setSearchParams] = useSearchParams();
  const requested = searchParams.get("session");
  const sessionId = requested && RUN_ID_PATTERN.test(requested) ? requested : null;
  return (
    <Suspense fallback={<Spinner />}>
      <FloorPanel
        key={workspace.id}
        workspaceId={workspace.id}
        sessionId={sessionId}
        onSelectSession={(next) => setSearchParams({ session: next })}
      />
    </Suspense>
  );
}

/** The Agent tab, opened on `?run=<id>` when a link names a run (a setup run has no session). */
function AgentView({ workspace }: { workspace: WorkspaceResponse }) {
  const [searchParams] = useSearchParams();
  const requested = searchParams.get("run");
  const runId = requested && RUN_ID_PATTERN.test(requested) ? requested : null;
  return (
    <AgentTab
      key={`${workspace.id}:${runId ?? ""}`}
      workspaceId={workspace.id}
      initialRunId={runId}
    />
  );
}

/** The Spec Kit panel, opened on `?workflow=<id>` when a link (the review queue) names one. */
function SpecView({ workspace }: { workspace: WorkspaceResponse }) {
  const [searchParams] = useSearchParams();
  const requested = searchParams.get("workflow");
  const workflowId = requested && RUN_ID_PATTERN.test(requested) ? requested : null;
  return (
    <SpecPanel
      key={`${workspace.id}:${workflowId ?? ""}`}
      workspace={workspace}
      initialWorkflowId={workflowId}
    />
  );
}

export function DashboardView({ view }: { view: DashboardViewId }) {
  const {
    health,
    workspaceState,
    workspaceStatus,
    onWorkspaceCreated,
    onWorkspaceChanged,
    onEnvVarsChanged,
    onPreviewStatusChange,
  } = useOutletContext<DashboardOutletContext>();

  if (
    view === "overview" ||
    workspaceState.status !== "ready" ||
    !workspaceState.workspace
  ) {
    return (
      <DashboardOverview
        health={health}
        workspaceState={workspaceState}
        workspaceStatus={workspaceStatus}
        onWorkspaceCreated={onWorkspaceCreated}
      />
    );
  }

  const workspace = workspaceState.workspace;

  if (view === "code") {
    return <CodeView workspace={workspace} onWorkspaceChanged={onWorkspaceChanged} />;
  }

  if (view === "settings") {
    return (
      <WorkspaceSettingsView
        workspace={workspace}
        envVars={workspaceState.envVars}
        onWorkspaceChanged={onWorkspaceChanged}
        onEnvVarsChanged={onEnvVarsChanged}
      />
    );
  }

  if (view === "preview") {
    return (
      <PreviewPanel
        workspace={workspace}
        onStatusChange={onPreviewStatusChange}
      />
    );
  }

  if (view === "spec") {
    return <SpecView workspace={workspace} />;
  }

  if (view === "agent") {
    return <AgentView workspace={workspace} />;
  }

  if (view === "floor") {
    return <FloorView workspace={workspace} />;
  }

  return <VerifyView workspace={workspace} />;
}

function DashboardOverview({
  health,
  workspaceState,
  workspaceStatus,
  onWorkspaceCreated,
}: {
  health: HealthState;
  workspaceState: WorkspaceState;
  workspaceStatus: WorkspaceStatus | "none" | "loading";
  onWorkspaceCreated: (workspace: WorkspaceResponse) => Promise<void>;
}) {
  const workspace =
    workspaceState.status === "ready" ? workspaceState.workspace : null;

  return (
    <>
      <section className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_320px]">
        <div className="rounded-md border border-line bg-white p-5 shadow-soft">
          <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
            <div>
              <p className="text-sm font-medium uppercase tracking-[0.16em] text-ink/55">
                Workspace
              </p>
              <h3 className="mt-1 text-2xl font-semibold">Project workspace</h3>
            </div>
            {workspace && (
              <span className="rounded-md border border-line bg-white px-3 py-2 text-sm capitalize text-ink/70">
                {workspace.status}
              </span>
            )}
          </div>

          {workspaceState.status === "loading" && (
            <LoadingState message="Loading workspace..." />
          )}
          {workspaceState.status === "error" && (
            <ErrorState message={workspaceState.message} />
          )}
          {workspaceState.status === "ready" && !workspaceState.workspace && (
            <CreateWorkspacePanel
              onCreated={(created) => void onWorkspaceCreated(created)}
            />
          )}
          {workspaceState.status === "ready" && workspaceState.workspace && (
            <div className="space-y-4">
              <WorkspaceSummary workspace={workspaceState.workspace} />
              <EnvironmentCard workspace={workspaceState.workspace} agentsPath="agents" />
            </div>
          )}
        </div>

        <FoundationChecks health={health} workspaceStatus={workspaceStatus} />
      </section>

      {/* Plan 14 E2: the editors live in Workspace settings; one place to change a setting. */}
      {workspaceState.status === "ready" && workspaceState.workspace && (
        <p className="mt-4 rounded-md border border-line bg-white p-4 text-sm text-body">
          Name, repository, options, budget, environment variables, commands and the audit log
          are in{" "}
          <Link to="settings" relative="path" className="font-semibold text-ink underline">
            Workspace settings
          </Link>
          .
        </p>
      )}
    </>
  );
}

function FoundationChecks({
  health,
  workspaceStatus,
}: {
  health: HealthState;
  workspaceStatus: WorkspaceStatus | "none" | "loading";
}) {
  return (
    <div className="rounded-md border border-line bg-white p-5 shadow-soft">
      <h3 className="text-base font-semibold">Foundation checks</h3>
      <ul className="mt-4 space-y-3 text-sm text-ink/72">
        <li className="flex items-center justify-between gap-3 border-b border-line pb-3">
          <span>Backend health</span>
          <span>{health.status === "ready" ? health.data.status : "pending"}</span>
        </li>
        <li className="flex items-center justify-between gap-3 border-b border-line pb-3">
          <span>Database</span>
          <span>{health.status === "ready" ? health.data.database : "pending"}</span>
        </li>
        <li className="flex items-center justify-between gap-3 border-b border-line pb-3">
          <span>Redis</span>
          <span>{health.status === "ready" ? health.data.redis : "pending"}</span>
        </li>
        {RUNTIMES.map((runtime) => (
          <li
            key={runtime}
            className="flex items-center justify-between gap-3 border-b border-line pb-3"
          >
            <span>{runtimeLabel(runtime)}</span>
            <span>
              {health.status === "ready"
                ? (health.data.runtimes?.[runtime]?.status ?? "unknown")
                : "pending"}
            </span>
          </li>
        ))}
        <li className="flex items-center justify-between gap-3">
          <span>Workspace</span>
          <span className="capitalize">{workspaceStatus}</span>
        </li>
      </ul>
    </div>
  );
}

function CreateWorkspacePanel({ onCreated }: { onCreated: (workspace: WorkspaceResponse) => void }) {
  const [open, setOpen] = useState(false);

  return (
    <div className="space-y-4">
      <div className="rounded-md border border-dashed border-line bg-white p-5 text-ink/72">
        No workspace has been created yet. Start from a template, begin blank, or connect an
        existing repository on GitHub, GitLab, Bitbucket, or any git host.
      </div>
      <button
        className="rounded-md bg-primary px-4 py-2 font-semibold text-white transition hover:bg-primary-active"
        type="button"
        onClick={() => setOpen(true)}
      >
        Create workspace
      </button>
      <CreateWorkspaceWizard
        open={open}
        onClose={() => setOpen(false)}
        createFn={createWorkspace}
        onCreated={(workspace) => {
          setOpen(false);
          onCreated(workspace);
        }}
      />
    </div>
  );
}
