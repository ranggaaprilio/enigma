import { type FormEvent, type KeyboardEvent, useEffect, useId, useState } from "react";
import { ArrowUp, ClipboardList, Loader2, MessageSquare } from "lucide-react";

import { ApiError, type SpecWorkflowCreatePayload } from "../../lib/api";
import { useRetryCountdown } from "../../lib/useRetryCountdown";
import { InfoTip } from "../ui/InfoTip";

export type WorkMode = "quick" | "planned";

const modeKey = (workspaceId: string) => `enigma.work-mode:${workspaceId}`;

function readMode(workspaceId: string): WorkMode {
  try {
    return window.localStorage.getItem(modeKey(workspaceId)) === "planned" ? "planned" : "quick";
  } catch {
    return "quick";
  }
}

const field =
  "w-full rounded-md border border-line bg-white px-3 py-2 text-sm text-ink outline-none transition focus:border-ink";
const label = "block text-xs font-semibold text-ink/70";

/**
 * Plan 14 E4: the one box both kinds of work start from. *Quick* starts a conversation and its
 * first turn; *Planned* starts a Spec Kit workflow (feature name, description and, under
 * Advanced, how implement is verified). The mode is remembered per workspace. What the server
 * refuses is shown as it says it.
 */
export function NewWorkComposer({
  workspaceId,
  worktreeBranch,
  disabled = false,
  onQuick,
  onPlanned,
}: {
  workspaceId: string;
  worktreeBranch: string | null;
  /** No permission to start work: the box explains it instead of failing on submit. */
  disabled?: boolean;
  onQuick: (prompt: string) => Promise<void>;
  onPlanned: (payload: SpecWorkflowCreatePayload) => Promise<void>;
}) {
  const [mode, setMode] = useState<WorkMode>(() => readMode(workspaceId));
  const [prompt, setPrompt] = useState("");
  const [featureName, setFeatureName] = useState("");
  const [testCommand, setTestCommand] = useState("");
  const [maxIterations, setMaxIterations] = useState("2");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { waiting: retryWaiting, notice: retryNotice, arm: armRetry } = useRetryCountdown();
  const id = useId();

  useEffect(() => setMode(readMode(workspaceId)), [workspaceId]);

  function chooseMode(next: WorkMode) {
    setMode(next);
    setError(null);
    try {
      window.localStorage.setItem(modeKey(workspaceId), next);
    } catch {
      // Private mode: the choice lasts for this page only.
    }
  }

  const description = prompt.trim();
  const ready =
    !disabled &&
    !submitting &&
    !retryWaiting &&
    description.length > 0 &&
    (mode === "quick" || featureName.trim().length > 0);

  async function submit(event?: FormEvent) {
    event?.preventDefault();
    if (!ready) return;
    setSubmitting(true);
    setError(null);
    try {
      if (mode === "quick") {
        await onQuick(description);
      } else {
        const command = testCommand.trim();
        await onPlanned({
          feature_name: featureName.trim(),
          description,
          // Optional: without it the workspace's `test` command (if any) verifies implement.
          ...(command
            ? { verification: { test_command: command, max_iterations: Number(maxIterations) || 2 } }
            : {}),
        });
        setFeatureName("");
        setTestCommand("");
      }
      setPrompt("");
    } catch (err) {
      if (!armRetry(err)) {
        setError(err instanceof ApiError || err instanceof Error ? err.message : "Failed to start the work");
      }
    } finally {
      setSubmitting(false);
    }
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (mode === "quick" && event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void submit();
    }
  }

  const shownError = retryNotice ?? error;
  const modeButton = (value: WorkMode, text: string, Icon: typeof MessageSquare) => (
    <label
      className={`flex min-h-[32px] cursor-pointer items-center gap-1.5 rounded-md px-3 text-sm font-medium transition has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-primary ${
        mode === value ? "bg-ink text-white" : "text-body hover:bg-white"
      }`}
    >
      <input
        type="radio"
        name={`${id}-mode`}
        value={value}
        checked={mode === value}
        onChange={() => chooseMode(value)}
        className="sr-only"
      />
      <Icon className="h-4 w-4" aria-hidden="true" />
      {text}
    </label>
  );

  return (
    <form
      onSubmit={(event) => void submit(event)}
      aria-labelledby={`${id}-heading`}
      className="flex flex-col gap-3 p-4"
      data-testid="new-work-composer"
    >
      <h3 id={`${id}-heading`} className="text-base font-semibold text-ink">
        New work
      </h3>

      <fieldset className="flex flex-wrap items-center gap-2">
        <legend className="sr-only">Kind of work</legend>
        <div className="flex items-center gap-1 rounded-lg border border-line bg-panel p-1">
          {modeButton("quick", "Quick", MessageSquare)}
          <InfoTip term="Quick" />
          {modeButton("planned", "Planned", ClipboardList)}
          <InfoTip term="Planned" />
        </div>
      </fieldset>

      {mode === "planned" && (
        <div>
          <label htmlFor={`${id}-feature`} className={label}>
            Feature name
          </label>
          <input
            id={`${id}-feature`}
            className={`mt-1 ${field}`}
            placeholder="e.g. Add SSO login"
            value={featureName}
            onChange={(event) => setFeatureName(event.target.value)}
            disabled={disabled}
          />
        </div>
      )}

      <div>
        <label htmlFor={`${id}-prompt`} className={label}>
          {mode === "quick" ? "What should the agent do?" : "Describe what you want built"}
        </label>
        <textarea
          id={`${id}-prompt`}
          className={`mt-1 min-h-[96px] resize-y ${field}`}
          placeholder={
            disabled
              ? "You have read-only access to this workspace."
              : mode === "quick"
                ? "Fix the failing login test…"
                : "Users sign in with the company's SSO…"
          }
          value={prompt}
          onChange={(event) => setPrompt(event.target.value)}
          onKeyDown={handleKeyDown}
          disabled={disabled}
        />
      </div>

      {mode === "planned" && (
        <details className="rounded-md border border-line bg-white px-3 py-2">
          <summary className="cursor-pointer text-sm font-medium text-body">Advanced</summary>
          <div className="mt-2 flex gap-2">
            <div className="flex-1">
              <label htmlFor={`${id}-test`} className={label}>
                Verification test command (optional)
              </label>
              <input
                id={`${id}-test`}
                className={`mt-1 font-mono ${field}`}
                placeholder="pytest -q"
                value={testCommand}
                onChange={(event) => setTestCommand(event.target.value)}
                disabled={disabled}
              />
            </div>
            <div className="w-28">
              <label htmlFor={`${id}-attempts`} className={label}>
                Max attempts
              </label>
              <input
                id={`${id}-attempts`}
                className={`mt-1 ${field}`}
                type="number"
                min={1}
                max={20}
                value={maxIterations}
                onChange={(event) => setMaxIterations(event.target.value)}
                disabled={disabled}
              />
            </div>
          </div>
        </details>
      )}

      {shownError && (
        <p role="alert" className="text-sm text-danger">
          {shownError}
        </p>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs text-muted">
          {mode === "quick" ? (
            <>
              Target: <span className="font-medium text-body">{worktreeBranch ?? "base branch"}</span> · Enter to
              send
            </>
          ) : (
            "You approve each phase before any code is written."
          )}
        </span>
        <button
          type="submit"
          disabled={!ready}
          className="inline-flex min-h-[32px] items-center gap-1.5 rounded-md bg-primary px-3 text-sm font-medium text-white transition hover:bg-primary-active focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-1 disabled:cursor-not-allowed disabled:bg-primary/45"
        >
          {submitting ? (
            <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
          ) : (
            <ArrowUp className="h-4 w-4" aria-hidden="true" />
          )}
          {mode === "quick" ? "Start" : "Start planned work"}
        </button>
      </div>
    </form>
  );
}
