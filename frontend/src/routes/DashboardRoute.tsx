import { type FormEvent, lazy, Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { Outlet, useOutletContext, useParams, useSearchParams } from "react-router";

import { useAuth, WorkspaceRoleContext } from "../auth/context";
import { AgentTab } from "../components/AgentTab";
import { DiffView } from "../components/AgentTab/DiffView";
import { DashboardShell } from "../components/DashboardShell";
import { CustomCommandsPanel } from "../components/CustomCommandsPanel";
import { EnvVarEditor } from "../components/EnvVarEditor";
import { FileManagementPanel } from "../components/FileManagementPanel";
import { PreviewPanel } from "../components/PreviewPanel";
import { SetupEnvironmentAction } from "../components/SetupEnvironmentAction";
import { SpecPanel } from "../components/SpecPanel";
import { TerminalPanel } from "../components/TerminalPanel";
import { VerificationPanel } from "../components/VerificationPanel";
import { AppRootSetting } from "../components/workspace/AppRootSetting";
import { AutoVerifySetting } from "../components/workspace/AutoVerifySetting";
import { QaGateSetting } from "../components/workspace/QaGateSetting";
import { ReviewGateSetting } from "../components/workspace/ReviewGateSetting";
import { WorktreesPanel } from "../components/WorktreesPanel";
import { ConfirmModal } from "../components/ui/ConfirmModal";
import { Spinner } from "../components/ui/Spinner";
import { TextInput } from "../components/ui/TextInput";
import { BudgetConfig } from "../components/usage/BudgetConfig";
import { CreateWorkspaceWizard } from "../components/workspace/CreateWorkspaceWizard";
import { ProviderAuthSelector } from "../components/workspace/ProviderAuthSelector";
import { useActiveWorktree } from "../lib/activeWorktree";
import {
  PROVIDER_HELP,
  authTypeLabel,
  providerLabel,
  resolveProvider,
} from "../lib/gitProviders";
import { useRepositoryCredential } from "../lib/useRepositoryCredential";
import { RUNTIMES, runtimeLabel } from "../lib/runtime";
import {
  ApiError,
  cloneRepository,
  commitRepository,
  commitWorktree,
  connectRepository,
  createWorkspace,
  discardRepositoryChanges,
  fetchRepository,
  getCommitDetail,
  getRepositoryDiff,
  getRepositoryLog,
  getRepositoryStatus,
  getHealth,
  getWorkspace,
  listAuditLogs,
  listWorkspaceEnvVars,
  listWorkspaces,
  pullRepository,
  pullWorktree,
  pushRepository,
  pushWorktree,
  getWorkspaceStatus,
  reprovisionWorkspace,
  setupWorkspaceEnvironment,
  updateWorkspace,
  type AuditLogResponse,
  type GitCommitResponse,
  type GitProviderChoice,
  type HealthResponse,
  type RepositoryAuthType,
  type RepositoryCommitDetailResponse,
  type RepositoryCredentialResponse,
  type RepositoryStatusResponse,
  type WorkspaceEnvVarResponse,
  type WorkspaceResponse,
  type WorkspaceStatus,
} from "../lib/api";

type HealthState =
  | { status: "loading" }
  | { status: "ready"; data: HealthResponse }
  | { status: "error"; message: string };

type WorkspaceState =
  | { status: "loading" }
  | { status: "ready"; workspace: WorkspaceResponse | null; envVars: WorkspaceEnvVarResponse[] }
  | { status: "error"; message: string };

type DashboardViewId =
  | "overview"
  | "repository"
  | "files"
  | "commands"
  | "terminal"
  | "preview"
  | "spec"
  | "agent"
  | "verify"
  | "floor"
  | "audit";
type PreviewStatusSnapshot = {
  /** Count of currently-running services (Epic 11); a single legacy dev server counts as 1. */
  running: number;
  total: number;
};

type DashboardOutletContext = {
  health: HealthState;
  workspaceState: WorkspaceState;
  workspaceStatus: WorkspaceStatus | "none" | "loading";
  onWorkspaceCreated: (workspace: WorkspaceResponse) => Promise<void>;
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
  onEnvVarsChanged: (envVars: WorkspaceEnvVarResponse[]) => void;
  onPreviewStatusChange: (snapshot: PreviewStatusSnapshot) => void;
};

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

/** The verification panel, opened on `?run=<id>` when a link (the Agent tab's chip) names one. */
// `?run=` comes from a link anyone can craft; only a run id may reach the API paths.
const RUN_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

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
        onWorkspaceChanged={onWorkspaceChanged}
        onEnvVarsChanged={onEnvVarsChanged}
      />
    );
  }

  const workspace = workspaceState.workspace;

  if (view === "repository") {
    return <RepositoryView workspace={workspace} onWorkspaceChanged={onWorkspaceChanged} />;
  }

  if (view === "files") {
    return <FileManagementPanel workspace={workspace} />;
  }

  if (view === "commands") {
    return <CustomCommandsPanel workspace={workspace} />;
  }

  if (view === "terminal") {
    return <TerminalPanel workspace={workspace} />;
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

  if (view === "verify") {
    return <VerifyView workspace={workspace} />;
  }

  return <AuditLogPanel workspace={workspace} />;
}

function WorkspaceBudget({ workspace }: { workspace: WorkspaceResponse }) {
  const { user } = useAuth();
  const canManage = user?.id === workspace.owner_id;
  return (
    <div className="mt-4">
      <BudgetConfig scope="workspace" scopeId={workspace.id} canManage={canManage} />
    </div>
  );
}

function DashboardOverview({
  health,
  workspaceState,
  workspaceStatus,
  onWorkspaceCreated,
  onWorkspaceChanged,
  onEnvVarsChanged,
}: {
  health: HealthState;
  workspaceState: WorkspaceState;
  workspaceStatus: WorkspaceStatus | "none" | "loading";
  onWorkspaceCreated: (workspace: WorkspaceResponse) => Promise<void>;
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
  onEnvVarsChanged: (envVars: WorkspaceEnvVarResponse[]) => void;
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
            <WorkspaceOverview workspace={workspaceState.workspace} />
          )}
        </div>

        <FoundationChecks health={health} workspaceStatus={workspaceStatus} />
      </section>

      {workspaceState.status === "ready" && workspaceState.workspace && (
        <>
          <WorkspaceSettings
            workspace={workspaceState.workspace}
            envVars={workspaceState.envVars}
            onWorkspaceChanged={onWorkspaceChanged}
            onEnvVarsChanged={onEnvVarsChanged}
          />
          <WorkspaceBudget workspace={workspaceState.workspace} />
        </>
      )}
    </>
  );
}

function AuditLogPanel({ workspace }: { workspace: WorkspaceResponse }) {
  const [auditLogs, setAuditLogs] = useState<AuditLogResponse[]>([]);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setStatus("loading");
    listAuditLogs(workspace.id, controller.signal)
      .then((logs) => {
        setAuditLogs(Array.isArray(logs) ? logs : []);
        setStatus("ready");
      })
      .catch((unknownError: unknown) => {
        if (unknownError instanceof DOMException && unknownError.name === "AbortError") {
          return;
        }
        setError(unknownError instanceof Error ? unknownError.message : "Unable to load audit logs");
        setStatus("error");
      });
    return () => controller.abort();
  }, [workspace.id]);

  return (
    <section className="rounded-md border border-line bg-white p-5 shadow-soft">
      <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-sm font-medium uppercase tracking-[0.16em] text-ink/55">
            Workspace
          </p>
          <h3 className="mt-1 text-2xl font-semibold">Audit log</h3>
        </div>
      </div>

      {status === "loading" && <LoadingState message="Loading audit logs..." />}
      {status === "error" && <ErrorState message={error ?? "Unable to load audit logs"} />}
      {status === "ready" && auditLogs.length === 0 && (
        <div className="rounded-md border border-dashed border-line bg-white p-6 text-ink/72">
          No audit events yet.
        </div>
      )}
      {status === "ready" && auditLogs.length > 0 && (
        <div className="overflow-hidden rounded-md border border-line">
          <table className="min-w-full divide-y divide-line text-sm">
            <thead className="bg-panel text-left text-xs font-semibold uppercase tracking-[0.14em] text-muted">
              <tr>
                <th className="px-4 py-3">Time</th>
                <th className="px-4 py-3">Action</th>
                <th className="px-4 py-3">Target</th>
                <th className="px-4 py-3">Metadata</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line bg-white">
              {auditLogs.map((log) => (
                <tr key={log.id}>
                  <td className="whitespace-nowrap px-4 py-3 text-muted">
                    {formatDateTime(log.created_at)}
                  </td>
                  <td className="px-4 py-3 font-semibold text-ink">{log.action}</td>
                  <td className="px-4 py-3 text-body">
                    {log.target_type} {log.target_id}
                  </td>
                  <td className="max-w-md px-4 py-3 text-body">
                    {formatAuditMetadata(log.metadata)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function formatDateTime(value: string) {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value));
}

function formatAuditMetadata(metadata: Record<string, unknown>) {
  const entries = Object.entries(metadata);
  if (entries.length === 0) {
    return "None";
  }
  return entries
    .map(([key, value]) => `${key}: ${String(value)}`)
    .join(" | ");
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

function LoadingState({ message }: { message: string }) {
  return (
    <div className="rounded-md border border-dashed border-line bg-white p-6 text-ink/72">
      {message}
    </div>
  );
}

function ErrorState({ message }: { message: string }) {
  return (
    <div className="rounded-md border border-danger/30 bg-[#fff5f2] p-6 text-danger">
      {message}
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

function sourceLabel(workspace: WorkspaceResponse): string {
  if (workspace.source === "template") return "template";
  if (workspace.source === "blank") return "blank";
  return "repository";
}

function WorkspaceOverview({ workspace }: { workspace: WorkspaceResponse }) {
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-4">
        <Metric label="Status" value={workspace.status} />
        <Metric label="Branch" value={workspace.default_branch} />
        <Metric label="Source" value={sourceLabel(workspace)} />
        <Metric label="Slug" value={workspace.slug} />
      </div>

      <div className="rounded-md border border-line bg-white p-4">
        <p className="text-sm text-ink/60">{runtimeLabel(workspace.runtime)} runtime</p>
        <p className="mt-2 break-all font-mono text-sm">
          {workspace.sandbox_id ?? "Provisioning"} at {workspace.workspace_path}
        </p>
      </div>

      <div className="rounded-md border border-line bg-white p-4">
        <p className="text-sm font-semibold">Environment</p>
        <p className="mb-3 mt-1 text-sm text-ink/60">
          Let the agent install what the repository needs and propose its install, dev and test
          commands. Enigma then runs them, and the owner approves the result in Verify.
        </p>
        <SetupEnvironmentAction workspaceId={workspace.id} agentsPath="agents" />
      </div>
    </div>
  );
}

function WorkspaceSettings({
  workspace,
  envVars,
  onWorkspaceChanged,
  onEnvVarsChanged,
}: {
  workspace: WorkspaceResponse;
  envVars: WorkspaceEnvVarResponse[];
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
  onEnvVarsChanged: (envVars: WorkspaceEnvVarResponse[]) => void;
}) {
  return (
    <>
      <section className="mt-4 grid gap-4">
        <WorkspaceMetadataForm workspace={workspace} onWorkspaceChanged={onWorkspaceChanged} />
        <AutoVerifySetting workspace={workspace} onWorkspaceChanged={onWorkspaceChanged} />
        <QaGateSetting workspace={workspace} onWorkspaceChanged={onWorkspaceChanged} />
        <ReviewGateSetting workspace={workspace} onWorkspaceChanged={onWorkspaceChanged} />
        <AppRootSetting workspace={workspace} onWorkspaceChanged={onWorkspaceChanged} />
      </section>
      <EnvVarEditor
        workspace={workspace}
        envVars={envVars}
        onEnvVarsChanged={onEnvVarsChanged}
        onWorkspaceChanged={onWorkspaceChanged}
      />
    </>
  );
}

type RepositoryState =
  | { status: "loading" }
  | { status: "ready"; data: RepositoryStatusResponse }
  | { status: "error"; message: string };

function formatCommitTime(iso: string): string {
  const then = new Date(iso).getTime();
  const diffMs = Date.now() - then;
  if (Number.isNaN(diffMs)) return "";
  const seconds = Math.floor(diffMs / 1000);
  if (seconds < 60) return "just now";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days}d ago`;
  return new Date(iso).toLocaleDateString();
}

function RepositoryView({
  workspace,
  onWorkspaceChanged,
}: {
  workspace: WorkspaceResponse;
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
}) {
  // One credential fetch shared by both panels: the connection card shows it, the worktrees
  // panel uses it to decide whether provider-native pull requests are available.
  const { credential, refresh } = useRepositoryCredential(workspace.id, workspace.repo_url);
  return (
    <>
      <RepositoryPanel
        workspace={workspace}
        credential={credential}
        onCredentialChanged={() => void refresh()}
        onWorkspaceChanged={onWorkspaceChanged}
      />
      <WorktreesPanel workspace={workspace} credential={credential} />
    </>
  );
}

function RepositoryPanel({
  workspace,
  credential,
  onCredentialChanged,
  onWorkspaceChanged,
}: {
  workspace: WorkspaceResponse;
  credential: RepositoryCredentialResponse | null;
  onCredentialChanged: () => void;
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
}) {
  const [repoUrl, setRepoUrl] = useState(workspace.repo_url ?? "");
  const [token, setToken] = useState("");
  const [username, setUsername] = useState("");
  const [provider, setProvider] = useState<GitProviderChoice>("auto");
  const [authType, setAuthType] = useState<RepositoryAuthType>("personal_access_token");
  const [showConnectForm, setShowConnectForm] = useState(false);
  const [copyLabel, setCopyLabel] = useState("Copy");
  const [commitMessage, setCommitMessage] = useState("");
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [diff, setDiff] = useState("");
  const [repoState, setRepoState] = useState<RepositoryState>({ status: "loading" });
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  // The Changes view follows the worktree selected in the Worktrees panel. The selection is
  // broadcast via useActiveWorktree, so picking a branch there refreshes this panel live.
  // null => the base clone.
  const [active] = useActiveWorktree(workspace.id);
  const worktreeId = active?.id;
  // The right-hand panel toggles between the working-tree diff (Changes) and commit history.
  const [rightTab, setRightTab] = useState<"changes" | "history">("changes");
  const [history, setHistory] = useState<GitCommitResponse[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [selectedCommit, setSelectedCommit] = useState<string | null>(null);
  const [commitDetail, setCommitDetail] = useState<RepositoryCommitDetailResponse | null>(null);
  // A pending discard awaiting confirmation. `path === null` means discard every change.
  const [pendingDiscard, setPendingDiscard] = useState<{ path: string | null } | null>(null);

  useEffect(() => {
    setRepoUrl(workspace.repo_url ?? "");
  }, [workspace.repo_url]);

  const loadRepositoryStatus = useCallback(
    async (signal?: AbortSignal) => {
      setRepoState({ status: "loading" });
      try {
        const data = await getRepositoryStatus(workspace.id, worktreeId, signal);
        setRepoState({ status: "ready", data });
        setSelectedPath((currentPath) => {
          if (currentPath && data.files.some((file) => file.path === currentPath)) {
            return currentPath;
          }
          return data.files[0]?.path ?? null;
        });
      } catch (caughtError) {
        if (caughtError instanceof DOMException && caughtError.name === "AbortError") {
          return;
        }
        setRepoState({
          status: "error",
          message:
            caughtError instanceof ApiError ? caughtError.message : "Unable to load repository.",
        });
      }
    },
    [workspace.id, worktreeId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadRepositoryStatus(controller.signal);
    return () => controller.abort();
  }, [loadRepositoryStatus]);

  const statusData = repoState.status === "ready" ? repoState.data : null;
  const selectedFile =
    selectedPath && statusData
      ? statusData.files.find((file) => file.path === selectedPath) ?? null
      : null;

  useEffect(() => {
    if (!selectedPath) {
      setDiff("");
      return;
    }

    const controller = new AbortController();
    getRepositoryDiff(workspace.id, selectedPath, worktreeId, controller.signal)
      .then((response) => setDiff(response.diff))
      .catch((caughtError: unknown) => {
        if (caughtError instanceof DOMException && caughtError.name === "AbortError") {
          return;
        }
        setDiff("");
        setError(caughtError instanceof ApiError ? caughtError.message : "Unable to load diff.");
      });

    return () => controller.abort();
  }, [selectedPath, workspace.id, worktreeId]);

  const loadHistory = useCallback(
    async (signal?: AbortSignal) => {
      setHistoryLoading(true);
      setHistoryError(null);
      try {
        const response = await getRepositoryLog(workspace.id, worktreeId, 50, 0, signal);
        setHistory(response.commits);
        setSelectedCommit((current) => {
          if (current && response.commits.some((commit) => commit.hash === current)) {
            return current;
          }
          return response.commits[0]?.hash ?? null;
        });
        setHistoryLoading(false);
      } catch (caughtError) {
        if (caughtError instanceof DOMException && caughtError.name === "AbortError") return;
        setHistory([]);
        setHistoryError(
          caughtError instanceof ApiError ? caughtError.message : "Unable to load history.",
        );
        setHistoryLoading(false);
      }
    },
    [workspace.id, worktreeId],
  );

  // Load history lazily — only when the History tab is active — and reload when the branch changes.
  useEffect(() => {
    if (rightTab !== "history") return;
    const controller = new AbortController();
    void loadHistory(controller.signal);
    return () => controller.abort();
  }, [rightTab, loadHistory]);

  useEffect(() => {
    if (rightTab !== "history" || !selectedCommit) {
      setCommitDetail(null);
      return;
    }
    const controller = new AbortController();
    getCommitDetail(workspace.id, selectedCommit, worktreeId, controller.signal)
      .then(setCommitDetail)
      .catch((caughtError: unknown) => {
        if (caughtError instanceof DOMException && caughtError.name === "AbortError") return;
        setCommitDetail(null);
      });
    return () => controller.abort();
  }, [rightTab, selectedCommit, workspace.id, worktreeId]);

  async function runAction(actionName: string, action: () => Promise<string>) {
    setBusyAction(actionName);
    setError(null);
    setMessage(null);
    try {
      const nextMessage = await action();
      setMessage(nextMessage);
      await loadRepositoryStatus();
    } catch (caughtError) {
      setError(caughtError instanceof ApiError ? caughtError.message : "Repository action failed.");
    } finally {
      setBusyAction(null);
    }
  }

  const resolvedProvider = resolveProvider(repoUrl, provider);
  const providerHelp = PROVIDER_HELP[resolvedProvider];
  const connectFormVisible = credential === null || showConnectForm;

  async function handleConnect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!repoUrl.trim()) {
      setError("Enter a repository URL.");
      return;
    }
    if (authType === "personal_access_token") {
      if (!token.trim()) {
        setError(`Enter your ${providerHelp.tokenLabel.toLowerCase()}.`);
        return;
      }
      if (providerHelp.requiresUsername && !username.trim()) {
        setError("Enter your username.");
        return;
      }
    }
    await runAction("connect", async () => {
      const updated = await connectRepository(workspace.id, {
        repo_url: repoUrl,
        provider,
        auth_type: authType,
        ...(authType === "personal_access_token"
          ? { token, ...(username.trim() ? { username: username.trim() } : {}) }
          : {}),
      });
      onWorkspaceChanged(updated);
      onCredentialChanged();
      setToken("");
      setShowConnectForm(false);
      return authType === "ssh_key"
        ? "Deploy key ready. Add the public key on your git host, then clone."
        : "Repository credentials saved.";
    });
  }

  async function copyPublicKey() {
    if (!credential?.public_key) return;
    await navigator.clipboard?.writeText(credential.public_key);
    setCopyLabel("Copied");
    window.setTimeout(() => setCopyLabel("Copy"), 1200);
  }

  async function handleDiscard(path: string | null) {
    await runAction("discard", async () => {
      const response = await discardRepositoryChanges(workspace.id, path ?? undefined, worktreeId);
      if (path === null || path === selectedPath) setSelectedPath(null);
      return response.message;
    });
    setPendingDiscard(null);
  }

  async function handleCommit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!commitMessage.trim()) {
      setError("Enter a commit message.");
      return;
    }
    await runAction("commit", async () => {
      // Commit to whichever worktree the Changes view is showing, so what you see is
      // what you commit. With no worktree selected this targets the base clone.
      const response = active
        ? await commitWorktree(workspace.id, active.id, { message: commitMessage })
        : await commitRepository(workspace.id, { message: commitMessage });
      setCommitMessage("");
      return response.message;
    });
  }

  return (
    <section className="mt-4 grid gap-4 xl:grid-cols-[360px_minmax(0,1fr)]">
      <div className="rounded-md border border-line bg-white p-5 shadow-soft">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="text-sm font-medium uppercase tracking-[0.16em] text-ink/55">
              Repository
            </p>
            <h3 className="mt-1 text-base font-semibold">Connection</h3>
          </div>
          <span className="rounded-full bg-white px-3 py-1 text-sm font-semibold text-ink/65">
            {statusData?.cloned
              ? statusData.branch ?? "Detached"
              : workspace.repo_url
                ? "Not cloned"
                : "No remote"}
          </span>
        </div>

        {!workspace.repo_url && credential === null && (
          <div className="mt-4 rounded-md border border-dashed border-line bg-canvas p-4 text-sm text-body">
            <p className="font-semibold text-ink">Connect a remote</p>
            <p className="mt-1">
              This workspace was {workspace.source === "template" ? "created from a template" : "started blank"}.
              Add a remote below to push, pull, and open pull requests.
            </p>
          </div>
        )}

        {credential && (
          <div className="mt-4 rounded-md border border-line bg-canvas p-4 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded-full bg-line px-2 py-0.5 text-xs font-semibold text-ink">
                {providerLabel(credential.provider)}
              </span>
              <span className="text-body">{authTypeLabel(credential.auth_type)}</span>
              {credential.username && (
                <span className="font-mono text-xs text-muted">as {credential.username}</span>
              )}
              <button
                type="button"
                onClick={() => setShowConnectForm((value) => !value)}
                className="ml-auto text-xs font-medium text-primary hover:underline"
              >
                {showConnectForm ? "Cancel" : "Change credentials"}
              </button>
            </div>
            {credential.public_key && (
              <div className="mt-3">
                <p className="text-xs text-body">{PROVIDER_HELP[credential.provider].sshHelp}</p>
                <pre className="mt-2 max-h-32 overflow-auto whitespace-pre-wrap break-all rounded-md bg-white p-2 font-mono text-xs text-ink">
                  {credential.public_key}
                </pre>
                <button
                  type="button"
                  onClick={() => void copyPublicKey()}
                  className="mt-2 rounded-md border border-line bg-white px-3 py-1 text-xs font-semibold text-ink hover:bg-panel"
                >
                  {copyLabel}
                </button>
              </div>
            )}
          </div>
        )}

        {connectFormVisible && (
          <form className="mt-4 space-y-3" onSubmit={handleConnect}>
            <TextInput
              label="Repository URL"
              value={repoUrl}
              onChange={setRepoUrl}
              placeholder={providerHelp.urlPlaceholder}
              mono
            />
            <ProviderAuthSelector
              repoUrl={repoUrl}
              provider={provider}
              onProviderChange={setProvider}
              authType={authType}
              onAuthTypeChange={setAuthType}
              token={token}
              onTokenChange={setToken}
              username={username}
              onUsernameChange={setUsername}
              disabled={busyAction === "connect"}
            />
            <button
              className="inline-flex items-center gap-2 rounded-md bg-primary px-4 py-2 font-semibold text-white transition hover:bg-primary-active disabled:cursor-not-allowed disabled:bg-primary/45"
              type="submit"
              disabled={busyAction === "connect"}
              aria-busy={busyAction === "connect"}
            >
              {busyAction === "connect" && <Spinner className="h-4 w-4" />}
              {busyAction === "connect" ? "Saving..." : "Connect repository"}
            </button>
          </form>
        )}

        <div className="mt-5 grid grid-cols-2 gap-2">
          <RepoActionButton
            label="Clone"
            busy={busyAction === "clone"}
            disabled={busyAction !== null || statusData?.cloned === true || !workspace.repo_url}
            onClick={() =>
              void runAction("clone", async () => {
                const response = await cloneRepository(workspace.id);
                // Prepare the environment (toolchain + dependencies) from mise.toml.
                // Fire-and-forget — the Preview tab polls progress. The app itself is
                // started on demand from the Preview "Run App" button.
                void setupWorkspaceEnvironment(workspace.id).catch(() => undefined);
                return `${response.message} Preparing the environment…`;
              })
            }
          />
          <RepoActionButton
            label="Fetch"
            busy={busyAction === "fetch"}
            disabled={busyAction !== null || statusData?.cloned !== true}
            onClick={() =>
              void runAction("fetch", async () => {
                const response = await fetchRepository(workspace.id, worktreeId);
                return response.message;
              })
            }
          />
          <RepoActionButton
            label="Pull"
            busy={busyAction === "pull"}
            disabled={busyAction !== null || statusData?.cloned !== true}
            onClick={() =>
              void runAction("pull", async () => {
                // Pull the branch the Changes view is showing — a worktree when one is active,
                // otherwise the base clone.
                const response = active
                  ? await pullWorktree(workspace.id, active.id)
                  : await pullRepository(workspace.id);
                return response.message;
              })
            }
          />
          <RepoActionButton
            label="Push"
            busy={busyAction === "push"}
            disabled={busyAction !== null || statusData?.cloned !== true}
            onClick={() =>
              void runAction("push", async () => {
                const response = active
                  ? await pushWorktree(workspace.id, active.id)
                  : await pushRepository(workspace.id);
                return response.message;
              })
            }
          />
        </div>

        <form className="mt-5 space-y-3" onSubmit={handleCommit}>
          <TextInput label="Commit message" value={commitMessage} onChange={setCommitMessage} />
          <button
            className="inline-flex items-center gap-2 rounded-md bg-primary px-4 py-2 font-semibold text-white transition hover:bg-primary-active disabled:cursor-not-allowed disabled:bg-primary/45"
            type="submit"
            disabled={busyAction === "commit" || statusData?.cloned !== true}
            aria-busy={busyAction === "commit"}
          >
            {busyAction === "commit" && <Spinner className="h-4 w-4" />}
            {busyAction === "commit" ? "Committing..." : "Commit changes"}
          </button>
        </form>

        {message && (
          <div className="mt-4 rounded-md border border-signal/30 bg-[#f0faf5] px-3 py-2 text-sm text-signal">
            {message}
          </div>
        )}
        {error && (
          <div className="mt-4">
            <ErrorState message={error} />
          </div>
        )}
      </div>

      <div className="rounded-md border border-line bg-white p-5 shadow-soft">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="inline-flex rounded-md border border-line bg-panel p-0.5 text-sm font-medium">
                {(["changes", "history"] as const).map((tab) => (
                  <button
                    key={tab}
                    type="button"
                    className={`rounded px-3 py-1 capitalize transition ${
                      rightTab === tab
                        ? "bg-white text-ink shadow-soft"
                        : "text-ink/55 hover:text-ink"
                    }`}
                    onClick={() => setRightTab(tab)}
                  >
                    {tab}
                  </button>
                ))}
              </div>
              <span className="rounded-full bg-line px-2 py-0.5 font-mono text-xs text-ink/65">
                {active?.branch ?? statusData?.branch ?? workspace.default_branch}
                {!active && <span className="ml-1 font-sans text-ink/45">base</span>}
              </span>
            </div>
            <p className="mt-1 text-sm text-ink/60">
              {rightTab === "history"
                ? historyLoading
                  ? "Loading history"
                  : `${history.length} commit${history.length === 1 ? "" : "s"}`
                : repoState.status === "ready"
                  ? statusData?.is_clean
                    ? "Working tree clean"
                    : `${statusData?.files.length ?? 0} changed file${
                        statusData?.files.length === 1 ? "" : "s"
                      }`
                  : "Checking repository"}
            </p>
          </div>
          <button
            className="rounded-md border border-line bg-white px-3 py-2 text-sm font-medium transition hover:bg-panel"
            type="button"
            onClick={() =>
              void (rightTab === "history" ? loadHistory() : loadRepositoryStatus())
            }
          >
            Refresh
          </button>
        </div>

        {rightTab === "changes" && (
          <>
            {repoState.status === "loading" && (
              <div className="mt-4">
                <LoadingState message="Loading repository status..." />
              </div>
            )}
            {repoState.status === "error" && (
              <div className="mt-4">
                <ErrorState message={repoState.message} />
              </div>
            )}
            {repoState.status === "ready" && (
              <div className="mt-4 grid gap-4 lg:grid-cols-[280px_minmax(0,1fr)]">
                <div className="space-y-2">
                  {repoState.data.files.length === 0 && (
                    <div className="rounded-md border border-dashed border-line bg-white p-4 text-sm text-ink/65">
                      No changed files.
                    </div>
                  )}
                  {repoState.data.files.length > 0 && (
                    <div className="flex justify-end">
                      <button
                        type="button"
                        disabled={busyAction !== null}
                        onClick={() => setPendingDiscard({ path: null })}
                        className="text-xs font-medium text-danger/80 transition hover:text-danger disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        Discard all
                      </button>
                    </div>
                  )}
                  {repoState.data.files.map((file) => (
                    <div
                      key={`${file.status}-${file.path}`}
                      className={`flex items-center gap-1 rounded-md border pr-1 transition ${
                        file.path === selectedPath
                          ? "border-ink bg-white"
                          : "border-line bg-white hover:bg-panel"
                      }`}
                    >
                      <button
                        className="flex min-w-0 flex-1 items-center justify-between gap-3 px-3 py-2 text-left"
                        type="button"
                        onClick={() => setSelectedPath(file.path)}
                      >
                        <span className="min-w-0 truncate font-mono text-sm">{file.path}</span>
                        <span className="shrink-0 rounded bg-line px-2 py-1 font-mono text-xs">
                          {file.status}
                        </span>
                      </button>
                      <button
                        type="button"
                        aria-label={`Discard changes to ${file.path}`}
                        disabled={busyAction !== null}
                        onClick={() => setPendingDiscard({ path: file.path })}
                        className="shrink-0 rounded border border-line px-2 py-1 text-xs font-medium text-ink/70 transition hover:border-danger/40 hover:bg-danger/10 hover:text-danger disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        Discard
                      </button>
                    </div>
                  ))}
                </div>

                <div className="min-w-0 rounded-md border border-line bg-white">
                  <div className="border-b border-line px-3 py-2">
                    <p className="truncate font-mono text-sm font-semibold">
                      {selectedFile?.path ?? "No file selected"}
                    </p>
                  </div>
                  <div className="p-3">
                    {selectedPath && diff ? (
                      <DiffView diff={diff} />
                    ) : (
                      <p className="p-1 text-xs text-ink/60">
                        Select a changed file to view its diff.
                      </p>
                    )}
                  </div>
                </div>
              </div>
            )}
          </>
        )}

        {rightTab === "history" && (
          <>
            {historyLoading && (
              <div className="mt-4">
                <LoadingState message="Loading history..." />
              </div>
            )}
            {historyError && (
              <div className="mt-4">
                <ErrorState message={historyError} />
              </div>
            )}
            {!historyLoading && !historyError && (
              <div className="mt-4 grid gap-4 lg:grid-cols-[280px_minmax(0,1fr)]">
                <div className="max-h-[460px] space-y-2 overflow-auto">
                  {history.length === 0 && (
                    <div className="rounded-md border border-dashed border-line bg-white p-4 text-sm text-ink/65">
                      No commits on this branch yet.
                    </div>
                  )}
                  {history.map((commit) => (
                    <button
                      key={commit.hash}
                      type="button"
                      className={`flex w-full flex-col gap-1 rounded-md border px-3 py-2 text-left transition ${
                        commit.hash === selectedCommit
                          ? "border-ink bg-white"
                          : "border-line bg-white hover:bg-panel"
                      }`}
                      onClick={() => setSelectedCommit(commit.hash)}
                    >
                      <span className="truncate text-sm font-medium text-ink">
                        {commit.subject}
                      </span>
                      <span className="flex items-center gap-2 text-xs text-ink/55">
                        <span className="rounded bg-line px-1.5 py-0.5 font-mono">
                          {commit.short_hash}
                        </span>
                        <span className="min-w-0 truncate">{commit.author_name}</span>
                        <span className="shrink-0">{formatCommitTime(commit.date)}</span>
                      </span>
                    </button>
                  ))}
                </div>

                <div className="min-w-0 rounded-md border border-line bg-white">
                  <div className="border-b border-line px-3 py-2">
                    <p className="truncate font-mono text-sm font-semibold">
                      {commitDetail
                        ? `${commitDetail.short_hash} · ${commitDetail.subject}`
                        : "No commit selected"}
                    </p>
                    {commitDetail && (
                      <p className="mt-0.5 truncate text-xs text-ink/55">
                        {commitDetail.author_name} · {commitDetail.date}
                      </p>
                    )}
                  </div>
                  <div className="p-3">
                    {commitDetail ? (
                      <>
                        {commitDetail.body && (
                          <pre className="mb-3 whitespace-pre-wrap break-words font-mono text-xs text-ink/70">
                            {commitDetail.body}
                          </pre>
                        )}
                        <DiffView diff={commitDetail.diff} />
                      </>
                    ) : (
                      <p className="p-1 text-xs text-ink/60">
                        Select a commit to view its changes.
                      </p>
                    )}
                  </div>
                </div>
              </div>
            )}
          </>
        )}
      </div>

      {pendingDiscard && (
        <ConfirmModal
          title={pendingDiscard.path ? "Discard file changes?" : "Discard all changes?"}
          body={
            pendingDiscard.path
              ? `Uncommitted changes to "${pendingDiscard.path}" will be permanently lost.`
              : "All uncommitted changes on this branch will be permanently lost."
          }
          confirmLabel="Discard"
          busy={busyAction === "discard"}
          onCancel={() => setPendingDiscard(null)}
          onConfirm={() => void handleDiscard(pendingDiscard.path)}
        />
      )}
    </section>
  );
}

function RepoActionButton({
  label,
  disabled,
  busy = false,
  onClick,
}: {
  label: string;
  disabled: boolean;
  busy?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      className="inline-flex items-center justify-center gap-2 rounded-md border border-line bg-white px-3 py-2 text-sm font-semibold transition hover:bg-panel disabled:cursor-not-allowed disabled:opacity-50"
      type="button"
      disabled={disabled}
      aria-busy={busy}
      onClick={onClick}
    >
      {busy && <Spinner />}
      {label}
    </button>
  );
}

function WorkspaceMetadataForm({
  workspace,
  onWorkspaceChanged,
}: {
  workspace: WorkspaceResponse;
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
}) {
  const [name, setName] = useState(workspace.name);
  const [repoUrl, setRepoUrl] = useState(workspace.repo_url ?? "");
  const [defaultBranch, setDefaultBranch] = useState(workspace.default_branch);
  const [snapshot, setSnapshot] = useState(workspace.snapshot ?? "");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isChecking, setIsChecking] = useState(false);

  useEffect(() => {
    setName(workspace.name);
    setRepoUrl(workspace.repo_url ?? "");
    setDefaultBranch(workspace.default_branch);
    setSnapshot(workspace.snapshot ?? "");
  }, [workspace]);

  /**
   * Re-check the sandbox after a save so the page reflects reality instead of the status the
   * row was left with. A workspace with no sandbox (a create that failed at the runtime step)
   * cannot be recovered by a status read — there is nothing to query — so it is re-provisioned
   * instead. That is idempotent, and saving corrected settings is the moment the retry is
   * most likely to succeed.
   */
  async function refreshSandbox(saved: WorkspaceResponse) {
    setIsChecking(true);
    try {
      if (saved.status === "error" || !saved.sandbox_id) {
        const provisioned = await reprovisionWorkspace(saved.id);
        onWorkspaceChanged(provisioned);
        setMessage(`Workspace settings saved. Sandbox is ${provisioned.status}.`);
      } else {
        const checked = await getWorkspaceStatus(saved.id);
        onWorkspaceChanged({ ...saved, ...checked });
        setMessage(`Workspace settings saved. Sandbox is ${checked.status}.`);
      }
    } catch (caughtError) {
      setError(
        `Settings saved, but the sandbox is still unavailable: ${
          caughtError instanceof ApiError ? caughtError.message : "check failed"
        }`,
      );
    } finally {
      setIsChecking(false);
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setMessage(null);
    setIsSubmitting(true);

    let updated: WorkspaceResponse;
    try {
      // Blank/template workspaces have no remote; sending "" would be rejected, so omit it.
      updated = await updateWorkspace(workspace.id, {
        name,
        default_branch: defaultBranch,
        snapshot: snapshot.trim() || null,
        ...(repoUrl.trim() ? { repo_url: repoUrl.trim() } : {}),
      });
    } catch (caughtError) {
      setError(caughtError instanceof ApiError ? caughtError.message : "Unable to save workspace.");
      return;
    } finally {
      setIsSubmitting(false);
    }

    onWorkspaceChanged(updated);
    setMessage("Workspace settings saved.");
    await refreshSandbox(updated);
  }

  return (
    <form className="rounded-md border border-line bg-white p-5 shadow-soft" onSubmit={handleSubmit}>
      <h3 className="text-base font-semibold">Workspace settings</h3>
      <div className="mt-4 grid gap-4 md:grid-cols-2">
        <TextInput label="Workspace name" value={name} onChange={setName} />
        <TextInput label="Default branch" value={defaultBranch} onChange={setDefaultBranch} />
      </div>
      <div className="mt-4">
        <TextInput
          label="Repository URL (optional)"
          value={repoUrl}
          onChange={setRepoUrl}
          hint="Connecting credentials from the Repository tab also sets this."
        />
      </div>
      {/* A snapshot only means something on Daytona; OpenSandbox runs OPENSANDBOX_SANDBOX_IMAGE. */}
      {workspace.runtime === "daytona" && (
        <div className="mt-4">
          <TextInput
            label="Daytona snapshot"
            value={snapshot}
            onChange={setSnapshot}
          />
        </div>
      )}

      {message && (
        <div className="mt-4 rounded-md border border-signal/30 bg-[#f0faf5] px-3 py-2 text-sm text-signal">
          {message}
        </div>
      )}
      {error && (
        <div className="mt-4">
          <ErrorState message={error} />
        </div>
      )}

      <button
        className="mt-4 rounded-md bg-primary px-4 py-2 font-semibold text-white transition hover:bg-primary-active disabled:cursor-not-allowed disabled:bg-primary/45"
        type="submit"
        disabled={isSubmitting || isChecking}
      >
        {isSubmitting ? "Saving..." : isChecking ? "Checking sandbox..." : "Save settings"}
      </button>
    </form>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-md border border-line bg-white p-4">
      <p className="text-sm text-ink/60">{label}</p>
      <p className="mt-2 break-words text-xl font-semibold capitalize">{value}</p>
    </div>
  );
}
