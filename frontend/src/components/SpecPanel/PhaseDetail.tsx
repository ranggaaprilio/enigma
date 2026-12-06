import { useEffect, useId, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  AlertCircle,
  CheckCircle2,
  CircleDot,
  Loader2,
  Lock,
  Play,
  RotateCcw,
  ShieldCheck,
  Square,
} from "lucide-react";

import {
  ApiError,
  getAnalyzeQuestions,
  getSpecArtifact,
  listSpecArtifacts,
  listVerificationRuns,
  verifySpecImplement,
  type OpenQuestion,
  type SpecArtifactItem,
  type SpecPhaseResponse,
  type SpecWorkflowResponse,
} from "../../lib/api";
import { useAgentRunStream } from "../../lib/useAgentRunStream";
import { ToolCard, pairToolEvents } from "../AgentTab/ToolCard";
import { VerificationRunView } from "../VerificationPanel";
import { ConfirmModal } from "../ui/ConfirmModal";
import { SeverityBadge, SpecStatusBadge } from "./badges";
import { PhaseRequests, formatPhaseTotals } from "./PhaseRequests";
import { MULTI_ARTIFACT_PHASES, PHASE_LABELS } from "./phases";

export function PhaseDetail({
  workspaceId,
  workflow,
  phase,
  busy,
  canRun,
  implementUnlocked,
  implementLockReason,
  onRun,
  onApprove,
  onStop,
  onRequestChanges,
  onSubmitAnswers,
  onWorkflowChanged,
}: {
  workspaceId: string;
  workflow: SpecWorkflowResponse;
  phase: SpecPhaseResponse;
  busy: boolean;
  canRun: boolean;
  implementUnlocked: boolean;
  implementLockReason: string;
  onRun: () => void;
  onApprove: () => void;
  onStop: () => void;
  onRequestChanges: (notes: string) => void;
  onSubmitAnswers: (answers: { id: string; answer: string }[]) => void;
  onWorkflowChanged?: () => void;
}) {
  const [linkedRunFound, setLinkedRunFound] = useState(false);
  const [artifact, setArtifact] = useState<string | null>(null);
  const [artifactError, setArtifactError] = useState<string | null>(null);
  const [items, setItems] = useState<SpecArtifactItem[]>([]);
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [questions, setQuestions] = useState<OpenQuestion[]>([]);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [notesOpen, setNotesOpen] = useState(false);
  const [notes, setNotes] = useState("");
  const [confirmImplement, setConfirmImplement] = useState(false);
  const lockReasonId = useId();

  const hasArtifact = phase.status === "awaiting_review" || phase.status === "approved" || phase.status === "completed" || phase.status === "changes_requested";
  const isMultiArtifact = MULTI_ARTIFACT_PHASES.has(phase.phase);
  const isAnalyzeReview = phase.phase === "analyze" && phase.status === "awaiting_review";

  // For multi-artifact phases (plan), load the file list and default the selection to the first.
  useEffect(() => {
    setItems([]);
    setSelectedPath(null);
    if (!hasArtifact || !isMultiArtifact) return;
    let cancelled = false;
    listSpecArtifacts(workspaceId, workflow.id, phase.phase)
      .then((response) => {
        if (cancelled) return;
        setItems(response.items);
        setSelectedPath(response.items[0]?.path ?? null);
      })
      .catch(() => {
        // Fall back to the primary artifact (selectedPath stays null).
      });
    return () => {
      cancelled = true;
    };
  }, [workspaceId, workflow.id, phase.phase, phase.status, phase.attempt, hasArtifact, isMultiArtifact]);

  // Load the selected file's content (or the single primary artifact when no selection exists).
  useEffect(() => {
    setArtifact(null);
    setArtifactError(null);
    if (!hasArtifact) return;
    if (isMultiArtifact && selectedPath === null && items.length > 0) return; // awaiting selection
    let cancelled = false;
    getSpecArtifact(workspaceId, workflow.id, phase.phase, selectedPath ?? undefined)
      .then((response) => {
        if (!cancelled) setArtifact(response.content);
      })
      .catch((error) => {
        if (!cancelled)
          setArtifactError(error instanceof ApiError ? error.message : "Failed to load artifact");
      });
    return () => {
      cancelled = true;
    };
  }, [
    workspaceId,
    workflow.id,
    phase.phase,
    phase.status,
    phase.attempt,
    hasArtifact,
    isMultiArtifact,
    selectedPath,
    items.length,
  ]);

  // Load structured open questions whenever analyze halts for answers.
  useEffect(() => {
    setQuestions([]);
    setAnswers({});
    if (!isAnalyzeReview) return;
    let cancelled = false;
    getAnalyzeQuestions(workspaceId, workflow.id)
      .then((response) => {
        if (!cancelled) setQuestions(response.items);
      })
      .catch(() => {
        // No structured questions available; the analysis.md report still renders.
      });
    return () => {
      cancelled = true;
    };
  }, [workspaceId, workflow.id, phase.phase, phase.status, phase.attempt, isAnalyzeReview]);

  const isImplement = phase.phase === "implement";
  // implement is approved through its verification evidence, not directly.
  const evidenceGated = isImplement && (Boolean(workflow.verification) || linkedRunFound);
  const runDisabled = busy || !canRun || (isImplement && !implementUnlocked);
  const answeredCount = questions.filter((q) => (answers[q.id] ?? "").trim().length > 0).length;
  const totals = formatPhaseTotals(phase.tokens_used, phase.estimated_cost);

  return (
    <div className="rounded-md border border-line bg-white p-5 shadow-soft">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <h3 className="text-base font-semibold text-ink">{PHASE_LABELS[phase.phase]}</h3>
          <SpecStatusBadge status={phase.status} />
          {phase.attempt > 1 && (
            <span className="text-xs text-muted">attempt {phase.attempt}</span>
          )}
          {totals && <span className="text-xs text-muted">{totals}</span>}
        </div>
        <div className="flex items-center gap-2">
          {phase.status === "running" && (
            <button
              type="button"
              onClick={onStop}
              disabled={busy}
              className="inline-flex items-center gap-1.5 rounded-md border border-line px-3 py-1.5 text-sm font-semibold text-body transition hover:bg-panel disabled:opacity-50"
            >
              <Square className="h-4 w-4" /> Stop
            </button>
          )}
          {phase.status === "awaiting_review" && (
            <>
              {!evidenceGated && (
              <button
                type="button"
                onClick={onApprove}
                disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-md bg-signal px-3 py-1.5 text-sm font-semibold text-white transition hover:opacity-90 disabled:opacity-50"
              >
                <CheckCircle2 className="h-4 w-4" /> Approve
              </button>
              )}
              <button
                type="button"
                onClick={() => setNotesOpen((open) => !open)}
                disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-md border border-line px-3 py-1.5 text-sm font-semibold text-body transition hover:bg-panel disabled:opacity-50"
              >
                <RotateCcw className="h-4 w-4" /> Request changes
              </button>
            </>
          )}
          {phase.status !== "awaiting_review" && phase.status !== "running" && (
            <button
              type="button"
              onClick={() => (isImplement ? setConfirmImplement(true) : onRun())}
              disabled={runDisabled}
              aria-describedby={isImplement && !implementUnlocked ? lockReasonId : undefined}
              className="inline-flex items-center gap-1.5 rounded-md bg-ink px-3 py-1.5 text-sm font-semibold text-white transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {isImplement && !implementUnlocked ? (
                <Lock className="h-4 w-4" />
              ) : busy ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Play className="h-4 w-4" />
              )}
              {phase.status === "pending" ? "Run" : "Re-run"}
            </button>
          )}
        </div>
      </div>

      {/* A disabled button gets no focus or hover, so why implement is locked is text. */}
      {isImplement &&
        !implementUnlocked &&
        phase.status !== "awaiting_review" &&
        phase.status !== "running" && (
          <p id={lockReasonId} className="mt-2 flex items-center gap-1.5 text-xs text-muted">
            <Lock className="h-3.5 w-3.5" aria-hidden="true" />
            {implementLockReason}
          </p>
        )}

      {phase.review_notes && phase.status === "changes_requested" && (
        <p className="mt-3 rounded-md border border-warn/30 bg-[#fffbf0] p-3 text-sm text-warn">
          Requested changes: {phase.review_notes}
        </p>
      )}

      {isImplement && (phase.status === "awaiting_review" || phase.status === "approved") && (
        <ImplementVerification
          workspaceId={workspaceId}
          workflowId={workflow.id}
          canRerun={phase.status === "awaiting_review"}
          onLinkedRun={setLinkedRunFound}
          onGateChanged={onWorkflowChanged}
        />
      )}

      {notesOpen && phase.status === "awaiting_review" && (
        <div className="mt-3 flex flex-col gap-2">
          <textarea
            className="min-h-[80px] w-full rounded-md border border-line bg-white px-3 py-2 text-sm outline-none transition focus:border-ink"
            placeholder="What should change?"
            value={notes}
            onChange={(event) => setNotes(event.target.value)}
          />
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => {
                setNotesOpen(false);
                setNotes("");
              }}
              className="rounded-md border border-line px-3 py-1.5 text-sm text-body transition hover:bg-panel"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={!notes.trim() || busy}
              onClick={() => {
                onRequestChanges(notes.trim());
                setNotesOpen(false);
                setNotes("");
              }}
              className="rounded-md bg-primary px-3 py-1.5 text-sm font-semibold text-white transition hover:bg-primary-active disabled:opacity-50"
            >
              Submit & re-run
            </button>
          </div>
        </div>
      )}

      {isAnalyzeReview && questions.length > 0 && (
        <div className="mt-4 rounded-md border border-warn/30 bg-[#fffbf0] p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h4 className="text-sm font-semibold text-ink">Open questions ({questions.length})</h4>
            <span className="text-xs text-muted">
              Answers edit spec/plan/tasks, then re-analyze. Advisory — never blocks implement.
            </span>
          </div>
          <div className="mt-3 flex flex-col gap-3">
            {questions.map((question) => (
              <div key={question.id} className="rounded-md border border-line bg-white p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-xs text-muted">{question.id}</span>
                  {question.severity && <SeverityBadge severity={question.severity} />}
                  {question.category && (
                    <span className="rounded-full bg-panel px-2 py-0.5 text-xs text-body">
                      {question.category}
                    </span>
                  )}
                  {question.location && (
                    <span className="font-mono text-xs text-muted">{question.location}</span>
                  )}
                </div>
                {question.summary && <p className="mt-2 text-sm text-ink">{question.summary}</p>}
                {question.recommendation && (
                  <p className="mt-1 text-xs text-muted">
                    Recommendation: {question.recommendation}
                  </p>
                )}
                <textarea
                  className="mt-2 min-h-[64px] w-full rounded-md border border-line bg-white px-3 py-2 text-sm outline-none transition focus:border-ink"
                  placeholder="Your answer…"
                  value={answers[question.id] ?? ""}
                  onChange={(event) =>
                    setAnswers((prev) => ({ ...prev, [question.id]: event.target.value }))
                  }
                />
              </div>
            ))}
          </div>
          <div className="mt-3 flex justify-end">
            <button
              type="button"
              disabled={busy || answeredCount === 0}
              onClick={() =>
                onSubmitAnswers(
                  questions
                    .filter((question) => (answers[question.id] ?? "").trim().length > 0)
                    .map((question) => ({
                      id: question.id,
                      answer: (answers[question.id] ?? "").trim(),
                    })),
                )
              }
              className="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-sm font-semibold text-white transition hover:bg-primary-active disabled:opacity-50"
            >
              {busy ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <RotateCcw className="h-4 w-4" />
              )}
              Submit {answeredCount > 0 ? `${answeredCount} ` : ""}
              answer{answeredCount === 1 ? "" : "s"} & re-analyze
            </button>
          </div>
        </div>
      )}

      <div className="mt-4">
        {phase.status === "running" && phase.agent_run_id ? (
          <PhaseStream workspaceId={workspaceId} runId={phase.agent_run_id} />
        ) : phase.status === "error" ? (
          <p className="rounded-md border border-danger/30 bg-[#fff5f2] p-3 text-sm text-danger">
            This phase ended with an error. Re-run it to try again.
          </p>
        ) : (
          <>
            {items.length > 1 && (
              <div className="mb-3 flex flex-wrap gap-1.5">
                {items.map((item) => (
                  <button
                    key={item.path}
                    type="button"
                    onClick={() => setSelectedPath(item.path)}
                    className={`rounded-md border px-2.5 py-1 font-mono text-xs transition ${
                      selectedPath === item.path
                        ? "border-ink bg-ink text-white"
                        : "border-line bg-white text-body hover:bg-panel"
                    }`}
                  >
                    {item.name}
                  </button>
                ))}
              </div>
            )}
            {artifactError ? (
              <p className="rounded-md border border-danger/30 bg-[#fff5f2] p-3 text-sm text-danger">
                {artifactError}
              </p>
            ) : hasArtifact && artifact !== null ? (
              artifact.trim() ? (
                <ArtifactMarkdown content={artifact} />
              ) : (
                <p className="text-sm text-muted">The artifact file is empty.</p>
              )
            ) : hasArtifact ? (
              <p className="text-sm text-muted">Loading artifact…</p>
            ) : (
              <p className="text-sm text-muted">
                This phase has not produced an artifact yet. Run it to generate one.
              </p>
            )}
          </>
        )}
      </div>

      {phase.session_id && (
        <PhaseRequests
          key={phase.session_id}
          workspaceId={workspaceId}
          sessionId={phase.session_id}
          refreshKey={`${phase.agent_run_id ?? ""}:${phase.status}`}
          live={phase.status === "running"}
        />
      )}

      {confirmImplement && (
        <ConfirmModal
          title="Approve & run implementation"
          body="The implementation phase will run the agent against the feature worktree and commit code to the feature branch. Proceed?"
          confirmLabel="Run implementation"
          onCancel={() => setConfirmImplement(false)}
          onConfirm={() => {
            setConfirmImplement(false);
            onRun();
          }}
        />
      )}
    </div>
  );
}

function PhaseStream({ workspaceId, runId }: { workspaceId: string; runId: string }) {
  // Reuse the shared agent-run stream: backend event replay, ping filtering, terminal-status
  // detection, and backoff reconnection all live in the hook.
  const { events, connectionState } = useAgentRunStream(workspaceId, runId);

  const paired = pairToolEvents(events);
  const outputText = events
    .filter((event) => event.event_type === "output_text")
    .map((event) => event.content)
    .join("");

  return (
    <div className="flex flex-col gap-3" data-testid="spec-phase-stream">
      <div className="flex items-center gap-2 text-sm text-primary">
        <CircleDot className="h-4 w-4 animate-pulse" />
        Agent is working on this phase…
      </div>
      {connectionState === "reconnecting" && (
        <p className="flex items-center gap-1.5 text-xs text-muted">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          Reconnecting to live stream…
        </p>
      )}
      {connectionState === "disconnected" && (
        <p className="flex items-center gap-1.5 text-xs text-danger">
          <AlertCircle className="h-3.5 w-3.5" />
          Live stream disconnected. The agent may still be running — reload the
          page to reconnect.
        </p>
      )}
      {outputText && (
        <div className="whitespace-pre-wrap text-sm leading-6 text-body">{outputText}</div>
      )}
      <div className="space-y-2">
        {paired.map((pe) => (
          <ToolCard
            key={pe.toolCallId ?? `${pe.call?.id ?? ""}-${pe.result?.id ?? ""}`}
            event={pe}
          />
        ))}
      </div>
    </div>
  );
}

function ArtifactMarkdown({ content }: { content: string }) {
  return (
    <div className="max-h-[560px] overflow-auto rounded-lg border border-line bg-panel p-4 text-sm leading-6 text-ink">
      <Markdown
        remarkPlugins={[remarkGfm]}
        components={{
          h1: (props) => <h1 className="mb-3 mt-4 text-xl font-semibold first:mt-0" {...props} />,
          h2: (props) => <h2 className="mb-2 mt-4 text-lg font-semibold first:mt-0" {...props} />,
          h3: (props) => <h3 className="mb-2 mt-3 text-base font-semibold" {...props} />,
          p: (props) => <p className="mb-3" {...props} />,
          ul: (props) => <ul className="mb-3 list-disc pl-5" {...props} />,
          ol: (props) => <ol className="mb-3 list-decimal pl-5" {...props} />,
          li: (props) => <li className="mb-1" {...props} />,
          a: (props) => <a className="text-primary underline" {...props} />,
          code: (props) => (
            <code className="rounded bg-white px-1.5 py-0.5 font-mono text-xs" {...props} />
          ),
          pre: (props) => (
            <pre
              className="mb-3 overflow-x-auto rounded-md border border-line bg-white p-3 font-mono text-xs"
              {...props}
            />
          ),
          table: (props) => (
            <table className="mb-3 w-full border-collapse text-left text-xs" {...props} />
          ),
          th: (props) => <th className="border border-line px-2 py-1 font-semibold" {...props} />,
          td: (props) => <td className="border border-line px-2 py-1" {...props} />,
        }}
      >
        {content}
      </Markdown>
    </div>
  );
}

/** The latest verification run of a workflow's `implement` phase, with its evidence and gate. */
function ImplementVerification({
  workspaceId,
  workflowId,
  canRerun,
  onLinkedRun,
  onGateChanged,
}: {
  workspaceId: string;
  workflowId: string;
  canRerun: boolean;
  onLinkedRun: (found: boolean) => void;
  onGateChanged?: () => void;
}) {
  // undefined: still looking; null: none yet.
  const [runId, setRunId] = useState<string | null | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);

  useEffect(() => {
    let cancelled = false;
    // Newest first, filtered server-side: never misses the run in a busy workspace.
    listVerificationRuns(workspaceId, 1, workflowId)
      .then((runs) => {
        if (cancelled) return;
        const latest = runs[0];
        setRunId(latest?.id ?? null);
        onLinkedRun(Boolean(latest));
      })
      .catch(() => {
        if (!cancelled) setRunId(null);
      });
    return () => {
      cancelled = true;
    };
  }, [workspaceId, workflowId, onLinkedRun]);

  async function handleRerun() {
    setStarting(true);
    setError(null);
    try {
      const run = await verifySpecImplement(workspaceId, workflowId);
      setRunId(run.id);
      onLinkedRun(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Unable to start verification");
    } finally {
      setStarting(false);
    }
  }

  return (
    <section className="mt-4 space-y-2">
      <div className="flex items-center justify-between gap-2">
        <h4 className="flex items-center gap-1.5 text-sm font-semibold text-ink">
          <ShieldCheck className="h-4 w-4 text-ink/60" aria-hidden="true" /> Verification
        </h4>
        {canRerun && (
          <button
            type="button"
            onClick={() => void handleRerun()}
            disabled={starting}
            className="inline-flex items-center gap-1.5 rounded-md border border-line px-3 py-1.5 text-sm font-semibold text-body transition hover:bg-panel disabled:opacity-50"
          >
            {starting ? <Loader2 className="h-4 w-4 animate-spin" /> : <RotateCcw className="h-4 w-4" />}
            Re-run verification
          </button>
        )}
      </div>
      {error && <p className="text-xs text-danger">{error}</p>}
      {runId === undefined ? (
        <p className="text-sm text-muted">Loading verification…</p>
      ) : runId === null ? (
        <p className="text-sm text-muted">No verification run for this implement yet.</p>
      ) : (
        <VerificationRunView
          key={runId}
          workspaceId={workspaceId}
          runId={runId}
          onGateChanged={() => onGateChanged?.()}
        />
      )}
    </section>
  );
}
