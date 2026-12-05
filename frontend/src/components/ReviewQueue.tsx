import { useEffect, useState } from "react";
import { Link } from "react-router";
import { ArrowRight, Inbox } from "lucide-react";

import { ApiError, getReviewQueue, type ReviewQueueItem } from "../lib/api";

const SOURCE_LABEL: Record<NonNullable<ReviewQueueItem["source"]>, string> = {
  agent_run: "from an agent run",
  spec_workflow: "from Spec Kit",
  manual: "started by hand",
  setup: "of a setup run",
};

/** Where the gate is decided: the run on the Verify tab, the workflow on the Spec tab. */
function gatePath(item: ReviewQueueItem): string {
  const base = `/workspaces/${item.workspace_id}`;
  if (item.type === "spec_phase" || item.type === "spec_qa") {
    return `${base}/spec?workflow=${encodeURIComponent(item.spec_workflow_id ?? "")}`;
  }
  return `${base}/verify?run=${encodeURIComponent(item.id)}`;
}

function kindLabel(item: ReviewQueueItem): string {
  if (item.type === "spec_phase") return `Spec Kit · ${item.phase ?? "phase"}`;
  if (item.type === "spec_qa") return "Spec Kit · QA probes";
  return item.source ? `Verification ${SOURCE_LABEL[item.source]}` : "Verification";
}

/**
 * Plan 11 B8: the gates waiting for the caller's decision (verification runs in review, Spec
 * Kit phases awaiting review, QA probes proposed for a workflow), newest first. The server lists only gates the caller can decide.
 * `refreshKey` reloads it when the page's own Refresh is pressed.
 */
export function ReviewQueue({ refreshKey = 0 }: { refreshKey?: number }) {
  const [items, setItems] = useState<ReviewQueueItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    getReviewQueue(controller.signal)
      .then((response) => {
        setItems(response.items);
        setError(null);
      })
      .catch((caught: unknown) => {
        if (controller.signal.aborted) return;
        setError(caught instanceof ApiError ? caught.message : "Unable to load the review queue.");
      });
    return () => controller.abort();
  }, [refreshKey]);

  return (
    <section className="mb-8 rounded-xl border border-line bg-panel p-5">
      <div className="mb-4 flex items-center justify-between gap-3">
        <h2 className="flex items-center gap-2 text-base font-semibold text-ink">
          <Inbox className="h-4 w-4 text-primary" aria-hidden="true" />
          Waiting for you
        </h2>
        {items && items.length > 0 && (
          <span className="rounded-full bg-white px-3 py-1 text-sm font-semibold text-ink ring-1 ring-line">
            {items.length} waiting
          </span>
        )}
      </div>
      {error ? (
        <p className="text-sm text-danger">{error}</p>
      ) : items === null ? (
        <p className="text-sm text-muted">Loading…</p>
      ) : items.length === 0 ? (
        <p className="text-sm text-muted">Nothing is waiting for your decision.</p>
      ) : (
        <ul className="space-y-2">
          {items.map((item) => (
            <li key={`${item.type}:${item.id}`}>
              <Link
                to={gatePath(item)}
                className="group flex items-center justify-between gap-3 rounded-md border border-line bg-white px-4 py-3 transition hover:border-primary"
              >
                <span className="min-w-0">
                  <span className="block truncate font-medium text-ink group-hover:text-primary">
                    {item.title}
                  </span>
                  <span className="mt-0.5 block truncate text-xs text-muted">
                    {kindLabel(item)} · {item.workspace_name} ·{" "}
                    {new Date(item.updated_at).toLocaleString()}
                  </span>
                </span>
                <ArrowRight
                  className="h-4 w-4 shrink-0 text-muted group-hover:text-primary"
                  aria-hidden="true"
                />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
