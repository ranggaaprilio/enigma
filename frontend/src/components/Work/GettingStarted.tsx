import { useEffect, useState, type ReactNode } from "react";
import { ArrowRight, Check, Circle, CircleDot } from "lucide-react";

import { listCustomCommands } from "../../lib/api";
import { SetupEnvironmentAction } from "../SetupEnvironmentAction";
import { InfoTip } from "../ui/InfoTip";

export type StepState = "done" | "now" | "todo" | "later";

const STATE_LABEL: Record<StepState, string> = {
  done: "Done",
  now: "Start here",
  todo: "To do",
  later: "Later",
};

const STATE_ICON = { done: Check, now: CircleDot, todo: Circle, later: Circle } as const;

/**
 * Plan 14 E6: what a workspace with no work shows, tour or not. Three numbered steps with their
 * state: the environment is set up once an enabled command exists; the first work is started
 * from the box below; the evidence comes after. Text, not colour, says each state.
 */
export function GettingStarted({
  workspaceId,
  onStartWork,
}: {
  workspaceId: string;
  /** Puts the cursor in the New work box. */
  onStartWork: () => void;
}) {
  // `null` while the commands are read; a failed read counts as "not set up yet".
  const [setUp, setSetUp] = useState<boolean | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    listCustomCommands(workspaceId, controller.signal)
      .then((commands) => setSetUp(commands.some((command) => command.enabled)))
      .catch(() => {
        if (!controller.signal.aborted) setSetUp(false);
      });
    return () => controller.abort();
  }, [workspaceId]);

  const known = setUp !== null;
  return (
    <section aria-labelledby="getting-started-heading" className="border-b border-line p-4">
      <h3 id="getting-started-heading" className="text-base font-semibold text-ink">
        Get started
      </h3>
      <ol className="mt-3 space-y-3">
        <Step number={1} title="Set up the environment" state={known ? (setUp ? "done" : "now") : null}>
          <p className="flex items-center gap-1">
            An agent installs what the repository needs and proposes its commands; you approve
            the proof. <InfoTip term="Setup proof" />
          </p>
          {setUp === false && (
            <div className="mt-2">
              <SetupEnvironmentAction workspaceId={workspaceId} />
            </div>
          )}
        </Step>
        <Step number={2} title="Start your first work" state={known ? (setUp ? "now" : "todo") : null}>
          <p>Describe a change below, as a quick conversation or a planned workflow.</p>
          <button
            type="button"
            onClick={onStartWork}
            className="mt-2 inline-flex min-h-[28px] items-center gap-1.5 rounded-md border border-line bg-white px-3 text-sm font-medium text-ink transition hover:bg-panel focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
          >
            Write it
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </Step>
        <Step number={3} title="Review the evidence" state="later">
          <p className="flex items-center gap-1">
            Enigma checks the work and asks you to approve what it found. <InfoTip term="Evidence" />
          </p>
        </Step>
      </ol>
      <p className="mt-3 text-sm text-muted">
        Once work starts, the Floor shows each role as it works, the requests they pass to each
        other, and the evidence Enigma records.
      </p>
    </section>
  );
}

function Step({
  number,
  title,
  state,
  children,
}: {
  number: number;
  title: string;
  /** `null` while unknown. */
  state: StepState | null;
  children: ReactNode;
}) {
  const Icon = state ? STATE_ICON[state] : Circle;
  const tone =
    state === "done" ? "border-signal text-signal" : state === "now" ? "border-primary text-primary" : "border-line text-muted";
  return (
    <li className="flex gap-3" data-testid={`step-${number}`}>
      <span
        aria-hidden="true"
        className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-xs font-semibold ${tone}`}
      >
        {number}
      </span>
      <div className="min-w-0 flex-1 text-sm text-body">
        <p className="flex flex-wrap items-center gap-x-2 font-semibold text-ink">
          <span>
            <span className="sr-only">Step {number}: </span>
            {title}
          </span>
          <span className="inline-flex items-center gap-1 text-xs font-medium text-body">
            <Icon className="h-3.5 w-3.5" aria-hidden="true" />
            {state ? STATE_LABEL[state] : "Checking…"}
          </span>
        </p>
        <div className="mt-1">{children}</div>
      </div>
    </li>
  );
}
