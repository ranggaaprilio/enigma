import type {
  AgentEventResponse,
  AgentFloorResponse,
  AgentFloorRun,
  AgentRequestResponse,
  VerificationRunStatus,
} from "../../lib/api";

/**
 * Plan 12 C6: the floor as plain data, derived from the floor endpoint and the active run's
 * stream. No drawing here, so every state is tested without a canvas.
 */

export type RoleStationId = "developer" | "devops" | "qa" | "reviewer" | "architect";
export type StationId = "orchestrator" | RoleStationId;
export type StationState = "idle" | "working" | "waiting";

export type Station = {
  id: StationId;
  label: string;
  state: StationState;
  /** One line under the name: the last tool call, who it waits for, how its last run ended. */
  detail: string;
  /** The role's newest run, opened by clicking the station. */
  runId: string | null;
  /** The orchestrator only: the verification it is driving. */
  verificationId: string | null;
  /** Artifacts as short labels ("9 probes", "test passed"); never their content. */
  markers: string[];
};

export type FloorLinkKind = "ask" | "route" | "result" | "answer" | "review" | "fix";

export type FloorLink = {
  id: string;
  kind: FloorLinkKind;
  from: StationId;
  to: StationId;
  /** Text an agent wrote (a request's need), cut short: render it as text. */
  label: string;
  /** Something is travelling along this line now. */
  active: boolean;
  requestId: string | null;
};

export type FloorModel = { stations: Station[]; links: FloorLink[] };

const ROLE_STATIONS: { id: RoleStationId; label: string }[] = [
  { id: "developer", label: "Developer" },
  { id: "devops", label: "DevOps" },
  { id: "qa", label: "QA" },
  { id: "reviewer", label: "Reviewer" },
  { id: "architect", label: "Architect" },
];

const ACTIVE_RUN = new Set<AgentFloorRun["status"]>(["thinking", "executing"]);
const OPEN_REQUEST = new Set<AgentRequestResponse["status"]>(["pending", "running"]);
const ACTIVE_VERIFICATION = new Set<VerificationRunStatus>([
  "planning",
  "testing",
  "fixing",
  "observing",
  "reviewing",
]);

const LABEL_MAX = 60;
const TOOL_MAX = 40;

/** An agent's text for display: control and format characters (bidi overrides, zero-width
 * characters) are removed, so it cannot reorder or hide what a person reads. */
export function plain(text: string): string {
  return text.replace(/[^\P{C}\n\t]/gu, "");
}

/** Cuts by code point, so a surrogate pair is never split. */
export function cut(text: string, max: number): string {
  const points = Array.from(text);
  return points.length > max ? `${points.slice(0, max).join("")}…` : text;
}

function isRoleStation(role: string): role is RoleStationId {
  return ROLE_STATIONS.some((item) => item.id === role);
}

/** The tool of the newest tool call in a run's events, for the working station. */
export function lastToolCall(events: AgentEventResponse[]): string | null {
  for (let index = events.length - 1; index >= 0; index -= 1) {
    const event = events[index];
    if (event.event_type !== "tool_call") continue;
    const tool = event.metadata?.tool;
    return cut(plain(typeof tool === "string" && tool ? tool : event.content), TOOL_MAX);
  }
  return null;
}

/** The newest evidence of each kind, as "kind status". */
function evidenceMarkers(floor: AgentFloorResponse): Map<string, string> {
  const markers = new Map<string, string>();
  for (const evidence of floor.verification?.evidence ?? []) {
    markers.set(evidence.kind, `${evidence.kind} ${evidence.status}`);
  }
  return markers;
}

function requestLinks(request: AgentRequestResponse): FloorLink[] {
  const asker = request.from_role;
  const handler = request.to_role;
  if (!isRoleStation(asker) || !isRoleStation(handler)) return [];
  const link = (kind: FloorLinkKind, from: StationId, to: StationId, label: string, active: boolean) => ({
    id: `${request.id}:${kind}`,
    kind,
    from,
    to,
    label,
    active,
    requestId: request.id,
  });
  const need = plain(request.need);
  const settled = !OPEN_REQUEST.has(request.status);
  // One label per request (two would sit on top of each other): once settled it leads with
  // how the request ended.
  const label = cut(settled ? `${request.status}: ${need}` : need, LABEL_MAX);
  const links = [link("ask", asker, "orchestrator", label, request.status === "pending")];
  if (request.status === "pending") return links;
  // A request refused before any handler started (budget, caps) never reached the handler.
  const handled = request.status === "running" || request.handler_run_id !== null;
  if (handled) links.push(link("route", "orchestrator", handler, "", request.status === "running"));
  if (!settled) return links;
  // The answer is on its way until Enigma has delivered it.
  const travelling = request.answered_at === null;
  if (handled) links.push(link("result", handler, "orchestrator", "", travelling));
  links.push(link("answer", "orchestrator", asker, "", travelling));
  return links;
}

function verificationLinks(status: VerificationRunStatus | undefined): FloorLink[] {
  const to = status === "reviewing" ? "reviewer" : status === "fixing" ? "developer" : null;
  if (!to) return [];
  const kind = status === "reviewing" ? "review" : "fix";
  return [
    { id: `verification:${kind}`, kind, from: "orchestrator", to, label: kind, active: true, requestId: null },
  ];
}

export function buildFloor(floor: AgentFloorResponse, lastTool: string | null): FloorModel {
  const newest = floor.requests[0];
  const open = floor.requests.find((request) => OPEN_REQUEST.has(request.status));
  const verification = floor.verification;
  const evidence = evidenceMarkers(floor);

  const roles = ROLE_STATIONS.map(({ id, label }): Station => {
    // Runs arrive oldest first.
    const run = [...floor.runs].reverse().find((item) => item.role === id);
    const markers: string[] = [];
    if (id === "qa" && floor.probes_count > 0) markers.push(`${floor.probes_count} probes`);
    if (id === "reviewer" && evidence.has("review")) markers.push(evidence.get("review")!);
    if (id === "developer" && evidence.has("fix")) markers.push(evidence.get("fix")!);
    const base = { id, label, runId: run?.id ?? null, verificationId: null, markers };
    if (run && ACTIVE_RUN.has(run.status)) {
      return { ...base, state: "working", detail: lastTool ? `Last tool: ${lastTool}` : "Working" };
    }
    if (open && open.from_role === id) {
      return { ...base, state: "waiting", detail: `Waiting for ${open.to_role}` };
    }
    return { ...base, state: "idle", detail: run ? `Last run: ${run.status}` : "No run yet" };
  });

  const orchestrator: Station = {
    id: "orchestrator",
    label: "Orchestrator",
    state: "idle",
    detail: "Nothing to route",
    runId: null,
    verificationId: verification?.id ?? null,
    markers: [...evidence].filter(([kind]) => kind !== "review" && kind !== "fix").map(([, text]) => text),
  };
  if (open) {
    orchestrator.state = "working";
    orchestrator.detail = `Routing to ${open.to_role}`;
  } else if (verification && ACTIVE_VERIFICATION.has(verification.status)) {
    orchestrator.state = "working";
    orchestrator.detail = `Verification: ${verification.status}`;
  } else if (verification?.status === "review") {
    orchestrator.state = "waiting";
    orchestrator.detail = "Waiting for a person's review";
  }

  return {
    stations: [orchestrator, ...roles],
    links: [...(newest ? requestLinks(newest) : []), ...verificationLinks(verification?.status)],
  };
}

/** What is moving, in words: "QA is working. Developer: waiting for qa." */
export function floorSummary(model: FloorModel): string {
  const moving = model.stations.filter((station) => station.state !== "idle");
  if (moving.length === 0) return "Nobody is working.";
  return moving
    .map((station) =>
      station.state === "working"
        ? `${station.label} is working.`
        : `${station.label}: ${station.detail.charAt(0).toLowerCase()}${station.detail.slice(1)}.`,
    )
    .join(" ");
}
