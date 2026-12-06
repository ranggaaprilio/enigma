/** Plan 14 E2: what the workspace layout (`DashboardRoute`) hands its pages, shared by the
 * page files under `routes/workspace/`. */
import type {
  HealthResponse,
  WorkspaceEnvVarResponse,
  WorkspaceResponse,
  WorkspaceStatus,
} from "../../lib/api";

export type HealthState =
  | { status: "loading" }
  | { status: "ready"; data: HealthResponse }
  | { status: "error"; message: string };

export type WorkspaceState =
  | { status: "loading" }
  | { status: "ready"; workspace: WorkspaceResponse | null; envVars: WorkspaceEnvVarResponse[] }
  | { status: "error"; message: string };

export type DashboardViewId =
  | "overview"
  | "code"
  | "settings"
  | "preview"
  | "spec"
  | "agent"
  | "verify"
  | "floor";
export type PreviewStatusSnapshot = {
  /** Count of currently-running services (Epic 11); a single legacy dev server counts as 1. */
  running: number;
  total: number;
};

export type DashboardOutletContext = {
  health: HealthState;
  workspaceState: WorkspaceState;
  workspaceStatus: WorkspaceStatus | "none" | "loading";
  onWorkspaceCreated: (workspace: WorkspaceResponse) => Promise<void>;
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
  onEnvVarsChanged: (envVars: WorkspaceEnvVarResponse[]) => void;
  onPreviewStatusChange: (snapshot: PreviewStatusSnapshot) => void;
};

/** The verification panel, opened on `?run=<id>` when a link (the Agent tab's chip) names one. */
// `?run=` comes from a link anyone can craft; only a run id may reach the API paths.
export const RUN_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
