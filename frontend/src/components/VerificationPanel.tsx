import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { Check, Eye, FlaskConical, Loader2, Play, Square, Wrench, X } from "lucide-react";

import {
  approveVerificationRun,
  createVerificationRun,
  getVerificationRun,
  getVerificationScreenshot,
  listVerificationRuns,
  rejectVerificationRun,
  stopVerificationRun,
  type VerificationEvidenceResponse,
  type VerificationRunCreatePayload,
  type VerificationRunDetailResponse,
  type VerificationRunResponse,
  type VerificationRunStatus,
  type WorkspaceResponse,
} from "../lib/api";

import { usePermissions } from "../auth/permissions";
import { AgentRunLink } from "./AgentRunLink";
import { InfoTip } from "./ui/InfoTip";
import { ProbeEditor, probesFromDrafts, type ProbeDraft } from "./verification/ProbeEditor";
import {
  ProbeEvidence,
  parseProbeResults,
  parseProbeSource,
} from "./verification/ProbeEvidence";
import {
  ReviewFindings,
  parseReviewFindings,
  reviewerRunId,
} from "./verification/ReviewFindings";

/** Runs in these statuses are still moving; the panel polls the selected one. */
const ACTIVE_STATUSES: ReadonlySet<VerificationRunStatus> = new Set([
  "planning",
  "testing",
  "fixing",
  "observing",
  "reviewing",
]);
const POLL_MS = 3_000;

/** What a human can do to a run from its detail header. */
type GateAction = "approve" | "reject" | "stop";
const GATE_CALLS = {
  approve: approveVerificationRun,
  reject: rejectVerificationRun,
  stop: stopVerificationRun,
} as const;

/** The runs the API returns at most per read. */
const RUNS_LIMIT = 100;

/** Human Evidence View: the verification runs of one piece of work (Plan 14 E5: the Floor's
 * Evidence tab), the evidence each collected, its human gate, and a run started by hand. */
export function VerificationPanel({
  workspace,
  initialRunId = null,
  specWorkflowId,
  belongs,
  onSelect,
  onGateChanged,
  refreshKey = 0,
}: {
  workspace: WorkspaceResponse;
  /** Select this run instead of the newest one; follows the URL when it changes. */
  initialRunId?: string | null;
  /** Ask the server for this workflow's runs only. */
  specWorkflowId?: string;
  /** The runs of the shown work; the selected run is listed whatever it is. */
  belongs?: (run: VerificationRunResponse) => boolean;
  /** A run was selected or started here (the page writes it to the URL). */
  onSelect?: (runId: string) => void;
  /** An approve, reject or stop landed. */
  onGateChanged?: (run: VerificationRunResponse) => void;
  /** Changes when the page re-read its gates: the list is read again. */
  refreshKey?: number;
}) {
  const { can } = usePermissions();
  const canDrive = can("agent.run");

  const [runs, setRuns] = useState<VerificationRunResponse[] | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(initialRunId);
  const [detail, setDetail] = useState<VerificationRunDetailResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [gateBusy, setGateBusy] = useState(false);
  const [formOpen, setFormOpen] = useState(false);
  const belongsRef = useRef(belongs);
  belongsRef.current = belongs;

  useEffect(() => {
    if (initialRunId) setSelectedId(initialRunId);
  }, [initialRunId]);

  const loadRuns = useCallback(async () => {
    const items = await listVerificationRuns(workspace.id, RUNS_LIMIT, specWorkflowId);
    // Merge rather than replace, so a run created while this request was in flight survives.
    setRuns((current) => {
      const fetched = new Set(items.map((r) => r.id));
      return [...(current ?? []).filter((r) => !fetched.has(r.id)), ...items];
    });
    const first = items.find((r) => belongsRef.current?.(r) ?? true);
    setSelectedId((current) => current ?? first?.id ?? null);
  }, [workspace.id, specWorkflowId]);

  useEffect(() => {
    if (!canDrive) return;
    loadRuns().catch((err: unknown) => {
      setRuns((current) => current ?? []);
      setError(messageOf(err, "Unable to load verification runs"));
    });
  }, [canDrive, loadRuns, refreshKey]);

  const selectedRef = useRef(selectedId);
  useEffect(() => {
    selectedRef.current = selectedId;
  }, [selectedId]);

  const loadDetail = useCallback(
    async (runId: string) => {
      const value = await getVerificationRun(workspace.id, runId);
      // Keep the list's status in step with the detail.
      setRuns((current) =>
        (current ?? []).map((r) =>
          r.id === value.id ? { ...r, status: value.status, updated_at: value.updated_at } : r,
        ),
      );
      // Ignore a response for a run that is no longer selected.
      if (selectedRef.current === value.id) setDetail(value);
    },
    [workspace.id],
  );

  useEffect(() => {
    if (!selectedId || detail?.id === selectedId) return;
    loadDetail(selectedId).catch((err: unknown) =>
      setError(messageOf(err, "Unable to load verification run")),
    );
  }, [selectedId, detail?.id, loadDetail]);

  // The loop runs server-side after the trigger returns: follow the selected run until it
  // parks at the gate or ends.
  const polledId = detail && ACTIVE_STATUSES.has(detail.status) ? detail.id : null;
  // Bumped when a refresh fails, so a transient error does not stop the polling for good.
  const [pollRetry, setPollRetry] = useState(0);
  useEffect(() => {
    if (!polledId) return;
    const timer = window.setTimeout(() => {
      loadDetail(polledId).catch((err: unknown) => {
        setError(messageOf(err, "Unable to refresh verification run"));
        setPollRetry((n) => n + 1);
      });
    }, POLL_MS);
    return () => window.clearTimeout(timer);
    // `detail` re-arms the timer after every refresh, even when nothing changed.
  }, [polledId, detail, pollRetry, loadDetail]);

  function select(runId: string) {
    setSelectedId(runId);
    onSelect?.(runId);
  }

  function handleCreated(created: VerificationRunDetailResponse) {
    setRuns((current) => [created, ...(current ?? []).filter((r) => r.id !== created.id)]);
    setDetail(created);
    select(created.id);
    // The new run's evidence is what matters now.
    setFormOpen(false);
  }

  async function handleCreateFailed(message: string) {
    setError(message);
    // The run may exist server-side (e.g. the request timed out mid-loop); show it if so.
    await loadRuns().catch(() => undefined);
  }

  // Only ever show (and gate) the run that is actually selected.
  const shownDetail = detail && detail.id === selectedId ? detail : null;

  async function handleGate(action: GateAction) {
    if (!shownDetail) return;
    const runId = shownDetail.id;
    setGateBusy(true);
    setError(null);
    try {
      const updated = await GATE_CALLS[action](workspace.id, runId);
      setRuns((current) => (current ?? []).map((r) => (r.id === updated.id ? updated : r)));
      setDetail((current) => (current && current.id === updated.id ? { ...current, ...updated } : current));
      onGateChanged?.(updated);
    } catch (err) {
      setError(messageOf(err, "Unable to update verification run"));
      // e.g. 409 "not awaiting review": show the run's real status instead of stale buttons.
      await loadDetail(runId).catch(() => undefined);
    } finally {
      setGateBusy(false);
    }
  }

  if (!canDrive) {
    return (
      <section className="rounded-md border border-line bg-white p-5 text-sm text-ink/60">
        You need permission to run agents in this workspace to view verification runs.
      </section>
    );
  }

  const shownRuns =
    runs === null ? null : runs.filter((r) => r.id === selectedId || (belongs?.(r) ?? true));
  const formId = `verify-form-${workspace.id}`;

  return (
    <section aria-labelledby={`${formId}-heading`} className="space-y-4 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id={`${formId}-heading`} className="flex items-center gap-1 text-base font-semibold text-ink">
          Verification runs <InfoTip term="Evidence" />
        </h3>
        <button
          type="button"
          aria-expanded={formOpen}
          aria-controls={formId}
          onClick={() => setFormOpen((open) => !open)}
          className="inline-flex min-h-[28px] items-center gap-1.5 rounded-md border border-line bg-white px-3 text-sm font-medium text-ink transition hover:bg-panel focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
        >
          <Play className="h-3.5 w-3.5" aria-hidden="true" />
          Verify…
        </button>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-md border border-danger/30 bg-[#fff5f2] p-3 text-sm text-danger"
        >
          {error}
        </div>
      )}

      {formOpen && (
        <div id={formId}>
          <p className="mb-2 text-xs text-muted">
            A run started by hand checks the workspace as it is; it is not linked to this work.
          </p>
          <TriggerForm
            workspaceId={workspace.id}
            onCreated={handleCreated}
            onError={(message) => (message ? void handleCreateFailed(message) : setError(null))}
          />
        </div>
      )}

      <RunList runs={shownRuns} selectedId={selectedId} onSelect={select} />

      {shownRuns !== null && shownRuns.length > 0 && (
        <div className="min-w-0 rounded-md border border-line bg-white">
          {!shownDetail ? (
            <div className="p-6 text-sm text-ink/60">
              {selectedId ? "Loading run…" : "Select a run to view its evidence."}
            </div>
          ) : (
            <RunDetail run={shownDetail} gateBusy={gateBusy} onGate={handleGate} />
          )}
        </div>
      )}
    </section>
  );
}

function TriggerForm({
  workspaceId,
  onCreated,
  onError,
}: {
  workspaceId: string;
  onCreated: (run: VerificationRunDetailResponse) => void;
  onError: (message: string | null) => void;
}) {
  const [planRef, setPlanRef] = useState("");
  const [testCommand, setTestCommand] = useState("");
  const [observePort, setObservePort] = useState("");
  const [cwd, setCwd] = useState("");
  const [timeout, setTimeoutValue] = useState("");
  const [maxIterations, setMaxIterations] = useState("1");
  const [probes, setProbes] = useState<ProbeDraft[]>([]);
  const [busy, setBusy] = useState(false);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const payload: VerificationRunCreatePayload = {
      plan_ref: planRef.trim(),
      test_command: testCommand.trim(),
      max_iterations: Number(maxIterations) || 1,
    };
    if (observePort.trim()) payload.observe_port = Number(observePort);
    if (cwd.trim()) payload.cwd = cwd.trim();
    if (timeout.trim()) payload.timeout = Number(timeout);
    if (probes.length > 0) payload.probes = probesFromDrafts(probes);

    setBusy(true);
    onError(null);
    try {
      onCreated(await createVerificationRun(workspaceId, payload));
    } catch (err) {
      onError(messageOf(err, "Unable to start verification run"));
    } finally {
      setBusy(false);
    }
  }

  const inputClass =
    "mt-1 w-full rounded-md border border-line bg-white px-3 py-2 text-sm focus:border-primary focus:outline-none";
  const labelClass = "block text-xs font-semibold text-ink/70";

  return (
    <form onSubmit={handleSubmit} className="space-y-3 rounded-md border border-line bg-panel p-4">
      <label className={labelClass}>
        Plan reference
        <input
          className={inputClass}
          value={planRef}
          onChange={(e) => setPlanRef(e.target.value)}
          placeholder="specs/001-feature/plan.md"
          required
        />
      </label>
      <label className={labelClass}>
        Test command
        <input
          className={`${inputClass} font-mono`}
          value={testCommand}
          onChange={(e) => setTestCommand(e.target.value)}
          placeholder="pytest -q"
          required
        />
      </label>
      <label className={labelClass}>
        Observe port (optional)
        <input
          className={inputClass}
          type="number"
          min={1}
          max={65535}
          value={observePort}
          onChange={(e) => setObservePort(e.target.value)}
        />
      </label>
      <ProbeEditor probes={probes} onChange={setProbes} />
      <details className="text-xs text-ink/70">
        <summary className="cursor-pointer font-semibold">Advanced</summary>
        <div className="mt-2 space-y-3">
          <label className={labelClass}>
            Working directory
            <input className={inputClass} value={cwd} onChange={(e) => setCwd(e.target.value)} />
          </label>
          <label className={labelClass}>
            Timeout (seconds)
            <input
              className={inputClass}
              type="number"
              min={1}
              max={86400}
              value={timeout}
              onChange={(e) => setTimeoutValue(e.target.value)}
            />
          </label>
          <label className={labelClass}>
            Max iterations
            <input
              className={inputClass}
              type="number"
              min={1}
              max={20}
              value={maxIterations}
              onChange={(e) => setMaxIterations(e.target.value)}
            />
          </label>
        </div>
      </details>
      <button
        type="submit"
        disabled={busy}
        className="flex w-full items-center justify-center gap-2 rounded-lg bg-primary px-3 py-2 text-sm font-semibold text-white transition hover:bg-primary-active disabled:cursor-not-allowed disabled:opacity-60"
      >
        {busy ? (
          <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
        ) : (
          <Play className="h-4 w-4" aria-hidden="true" />
        )}
        {busy ? "Starting…" : "Run verification"}
      </button>
    </form>
  );
}

function RunList({
  runs,
  selectedId,
  onSelect,
}: {
  runs: VerificationRunResponse[] | null;
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  if (runs === null) {
    return <div className="p-4 text-sm text-ink/60">Loading runs…</div>;
  }
  if (runs.length === 0) {
    return (
      <div className="rounded-md border border-dashed border-line bg-white p-4 text-sm text-ink/60">
        No verification runs yet.
      </div>
    );
  }
  return (
    <ul className="space-y-2">
      {runs.map((run) => (
        <li key={run.id}>
          <button
            type="button"
            onClick={() => onSelect(run.id)}
            aria-current={run.id === selectedId ? "true" : undefined}
            className={`w-full rounded-md border p-3 text-left transition ${
              run.id === selectedId ? "border-primary bg-white" : "border-line bg-white hover:bg-panel"
            }`}
          >
            <div className="flex items-start justify-between gap-2">
              <span className="truncate text-sm font-semibold" title={run.plan_ref}>
                {run.plan_ref}
              </span>
              <RunStatusPill status={run.status} />
            </div>
            <p className="mt-1 flex items-center gap-2 text-xs text-ink/55">
              {run.kind === "setup" && <SetupPill />}
              {formatTime(run.created_at)}
            </p>
          </button>
        </li>
      ))}
    </ul>
  );
}

function RunDetail({
  run,
  gateBusy,
  onGate,
}: {
  run: VerificationRunDetailResponse;
  gateBusy: boolean;
  onGate: (action: GateAction) => void;
}) {
  const isSetup = run.kind === "setup";
  return (
    <div>
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line p-4">
        <div className="min-w-0">
          <p className="truncate font-semibold">{run.plan_ref}</p>
          <p className="mt-1 flex flex-wrap items-center gap-2 text-xs text-ink/55">
            {isSetup && <SetupPill />}
            Updated {formatTime(run.updated_at)}
          </p>
          {run.auto_approved_reason && (
            <p className="mt-1 text-xs text-ink/70">
              Auto-approved: {run.auto_approved_reason}. An agent asked for this and it only adds
              to the environment, so Enigma enabled it once it was proven.
            </p>
          )}
          {run.status === "reviewing" && (
            <p className="mt-1 text-xs text-ink/70">
              The reviewer role is reading the change.{" "}
              {reviewerRunId(run.reviewer_run_id) && (
                <AgentRunLink runId={run.reviewer_run_id as string}>Open its run</AgentRunLink>
              )}
            </p>
          )}
          {isSetup && (
            <p className="mt-1 text-xs text-ink/70">
              Enigma ran the commands a setup run proposed. Approving enables them.{" "}
              {run.setup_agent_run_id && (
                <AgentRunLink runId={run.setup_agent_run_id}>Open setup run</AgentRunLink>
              )}
            </p>
          )}
        </div>
        <div className="flex items-center gap-2">
          <RunStatusPill status={run.status} />
          {ACTIVE_STATUSES.has(run.status) && (
            <button
              type="button"
              disabled={gateBusy}
              onClick={() => onGate("stop")}
              className="flex items-center gap-1.5 rounded-lg border border-line bg-white px-3 py-1.5 text-sm font-semibold text-ink transition hover:bg-panel disabled:opacity-60"
            >
              <Square className="h-4 w-4" aria-hidden="true" />
              Stop
            </button>
          )}
          {run.status === "review" && (
            <>
              <button
                type="button"
                disabled={gateBusy}
                onClick={() => onGate("approve")}
                className="flex items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-sm font-semibold text-white transition hover:bg-primary-active disabled:opacity-60"
              >
                <Check className="h-4 w-4" aria-hidden="true" />
                {isSetup ? "Approve environment" : "Approve"}
              </button>
              {isSetup && <InfoTip term="Setup proof" />}
              <button
                type="button"
                disabled={gateBusy}
                onClick={() => onGate("reject")}
                className="flex items-center gap-1.5 rounded-lg border border-line bg-white px-3 py-1.5 text-sm font-semibold text-ink transition hover:bg-panel disabled:opacity-60"
              >
                <X className="h-4 w-4" aria-hidden="true" />
                Reject
              </button>
            </>
          )}
        </div>
      </div>

      <section aria-label="Evidence" className="space-y-3 p-4">
        {run.evidence.length === 0 ? (
          <p className="text-sm text-ink/60">No evidence recorded for this run.</p>
        ) : (
          run.evidence.map((item) => <EvidenceCard key={item.id} run={run} evidence={item} />)
        )}
      </section>
    </div>
  );
}

function EvidenceCard({
  run,
  evidence,
}: {
  run: VerificationRunResponse;
  evidence: VerificationEvidenceResponse;
}) {
  const d = evidence.detail;
  const screenshotCaptured = d.screenshot_captured === true;
  const screenshotError = stringField(d, "screenshot_error");
  const Icon = evidence.kind === "test" ? FlaskConical : evidence.kind === "fix" ? Wrench : Eye;
  const url = stringField(d, "url");
  const errorText = stringField(d, "error");
  const output = stringField(d, "output");
  const agentStatus = stringField(d, "agent_status");
  // A row with a `probes` key is the API probes; one without is the page.
  const probes = evidence.kind === "observation" ? parseProbeResults(d.probes) : null;
  const probeSource = probes ? parseProbeSource(d.probes_source) : null;
  const isReview = evidence.kind === "review";
  const reviewRunId = isReview ? reviewerRunId(d.agent_run_id) : null;
  const title = probes
    ? "API probes"
    : evidence.kind === "setup"
      ? (stringField(d, "step") ?? "setup").replace(/_/g, " ")
      : evidence.kind;
  const name = evidence.kind === "setup" ? stringField(d, "name") : null;

  return (
    <article className="rounded-md border border-line p-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2 text-sm font-semibold">
          <Icon className="h-4 w-4 shrink-0 text-ink/55" aria-hidden="true" />
          <span className={probes ? undefined : "capitalize"}>{title}</span>
          {name && <span className="truncate font-normal text-ink/70">{name}</span>}
        </div>
        <EvidenceStatusPill status={evidence.status} />
      </div>
      <div className="mt-2 space-y-1 text-xs text-ink/75">
        {probes && typeof d.passed === "number" && typeof d.total === "number" && (
          <p>
            {d.passed} of {d.total} passed
          </p>
        )}
        {probeSource && (
          <p className="text-xs text-ink/70">
            Written by the {probeSource.label} role
            {probeSource.agentRunId && (
              <>
                {" · "}
                <AgentRunLink runId={probeSource.agentRunId}>its run</AgentRunLink>
              </>
            )}
          </p>
        )}
        {probes && probes.length > 0 && <ProbeEvidence probes={probes} />}
        {isReview && (
          <>
            <p className="text-ink/70">
              Read by the reviewer role before this gate
              {reviewRunId && (
                <>
                  {" · "}
                  <AgentRunLink runId={reviewRunId}>its run</AgentRunLink>
                </>
              )}
            </p>
            {evidence.status !== "error" && (
              <ReviewFindings findings={parseReviewFindings(d.findings)} />
            )}
            {typeof d.changed_files === "number" && d.changed_files > 0 && (
              <p className="text-danger">
                The reviewer run also changed {d.changed_files} files, which it was not asked
                to do. Check the diff.
              </p>
            )}
          </>
        )}
        {stringField(d, "app_note") && <p className="text-ink/55">{stringField(d, "app_note")}</p>}
        {stringField(d, "command") && (
          <code
            className="block truncate rounded-md bg-panel px-2 py-1"
            title={stringField(d, "command") ?? undefined}
          >
            {stringField(d, "command")}
          </code>
        )}
        {typeof d.exit_code === "number" && <p>Exit code {d.exit_code}</p>}
        {agentStatus && <AgentRunNote status={agentStatus} runId={reviewerRunId(d.agent_run_id)} />}
        {typeof d.timeout === "number" && <p>Timeout {d.timeout}s</p>}
        {stringField(d, "description") && <p>{stringField(d, "description")}</p>}
        {url &&
          (isHttpUrl(url) ? (
            <a href={url} target="_blank" rel="noreferrer" className="block truncate text-primary underline">
              {url}
            </a>
          ) : (
            <p className="truncate">{url}</p>
          ))}
        {screenshotCaptured ? (
          <EvidenceScreenshot
            workspaceId={run.workspace_id}
            runId={run.id}
            evidenceId={evidence.id}
            alt={stringField(d, "description") ?? "Screenshot of the running app"}
          />
        ) : (
          screenshotError && <p className="text-ink/55">Screenshot unavailable: {screenshotError}</p>
        )}
        {errorText && <p className="text-danger">{errorText}</p>}
        {output && (
          <details>
            <summary className="cursor-pointer font-semibold">
              {d.truncated === true ? "Output (tail)" : "Output"}
            </summary>
            <pre className="mt-1 max-h-72 overflow-auto whitespace-pre-wrap rounded-md bg-panel p-2 font-mono">
              {output}
            </pre>
          </details>
        )}
      </div>
    </article>
  );
}

/** The PNG the observation captured, fetched with the session cookie (the store is private). */
function EvidenceScreenshot({
  workspaceId,
  runId,
  evidenceId,
  alt,
}: {
  workspaceId: string;
  runId: string;
  evidenceId: string;
  alt: string;
}) {
  const [src, setSrc] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let objectUrl: string | null = null;
    let cancelled = false;
    getVerificationScreenshot(workspaceId, runId, evidenceId)
      .then((blob) => {
        if (cancelled) return;
        objectUrl = URL.createObjectURL(blob);
        setSrc(objectUrl);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [workspaceId, runId, evidenceId]);

  if (failed) return <p className="text-ink/55">Screenshot could not be loaded.</p>;
  if (!src) return <p className="text-ink/55">Loading screenshot…</p>;
  return (
    <a href={src} target="_blank" rel="noreferrer" className="block">
      <img src={src} alt={alt} className="mt-1 w-full rounded-md border border-line" />
    </a>
  );
}

/** The fix agent's outcome, linking to its run (Plan 14 E4: shown on the Floor page). */
function AgentRunNote({ status, runId }: { status: string; runId: string | null }) {
  const label = `Agent run ${status}`;
  if (!runId) return <p>{label}</p>;
  return (
    <p>
      {label} · <AgentRunLink runId={runId}>Open its run</AgentRunLink>
    </p>
  );
}

const RUN_TONE: Record<VerificationRunStatus, string> = {
  planning: "bg-line text-warn",
  testing: "bg-line text-warn",
  fixing: "bg-line text-warn",
  observing: "bg-line text-warn",
  reviewing: "bg-line text-warn",
  review: "bg-white text-primary ring-1 ring-primary/40",
  approved: "bg-line text-signal",
  rejected: "bg-[#fff5f2] text-danger",
  error: "bg-[#fff5f2] text-danger",
};

function RunStatusPill({ status }: { status: VerificationRunStatus }) {
  return (
    <span className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-semibold ${RUN_TONE[status]}`}>
      {status}
    </span>
  );
}

function SetupPill() {
  return (
    <span className="shrink-0 rounded-full bg-line px-2 py-0.5 text-xs font-semibold text-ink/70">
      Setup
    </span>
  );
}

function EvidenceStatusPill({ status }: { status: VerificationEvidenceResponse["status"] }) {
  const tone = status === "passed" ? "bg-line text-signal" : "bg-[#fff5f2] text-danger";
  return (
    <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${tone}`}>
      {status.replace("_", " ")}
    </span>
  );
}

function stringField(detail: Record<string, unknown>, key: string): string | null {
  const value = detail[key];
  return typeof value === "string" && value ? value : null;
}

/** Only render http(s) URLs as links, so a stored value can never become a `javascript:` href. */
function isHttpUrl(value: string): boolean {
  try {
    const { protocol } = new URL(value);
    return protocol === "http:" || protocol === "https:";
  } catch {
    return false;
  }
}

function formatTime(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function messageOf(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

/** One verification run with its evidence, kept fresh while it is in flight, and its human gate.
 * Used where a run belongs to something else (a Spec Kit `implement` phase). */
export function VerificationRunView({
  workspaceId,
  runId,
  onGateChanged,
}: {
  workspaceId: string;
  runId: string;
  /** Called after an approve/reject/stop lands, so the owner can refresh its own state. */
  onGateChanged?: (run: VerificationRunResponse) => void;
}) {
  const [run, setRun] = useState<VerificationRunDetailResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [gateBusy, setGateBusy] = useState(false);
  const [pollRetry, setPollRetry] = useState(0);

  const load = useCallback(async () => {
    setRun(await getVerificationRun(workspaceId, runId));
  }, [workspaceId, runId]);

  useEffect(() => {
    load().catch((err: unknown) => setError(messageOf(err, "Unable to load verification run")));
  }, [load]);

  const active = run !== null && ACTIVE_STATUSES.has(run.status);
  useEffect(() => {
    if (!active) return;
    const timer = window.setTimeout(() => {
      load().catch((err: unknown) => {
        setError(messageOf(err, "Unable to refresh verification run"));
        setPollRetry((n) => n + 1);
      });
    }, POLL_MS);
    return () => window.clearTimeout(timer);
  }, [active, run, pollRetry, load]);

  async function handleGate(action: GateAction) {
    setGateBusy(true);
    setError(null);
    try {
      const updated = await GATE_CALLS[action](workspaceId, runId);
      setRun((current) => (current ? { ...current, ...updated } : current));
      onGateChanged?.(updated);
    } catch (err) {
      setError(messageOf(err, "Unable to update verification run"));
      await load().catch(() => undefined);
    } finally {
      setGateBusy(false);
    }
  }

  return (
    <div className="rounded-md border border-line bg-white">
      {error && (
        <div role="alert" className="m-3 rounded-md border border-danger/30 bg-[#fff5f2] p-2 text-sm text-danger">
          {error}
        </div>
      )}
      {run ? (
        <RunDetail run={run} gateBusy={gateBusy} onGate={handleGate} />
      ) : (
        <div className="p-4 text-sm text-ink/60">Loading run…</div>
      )}
    </div>
  );
}
