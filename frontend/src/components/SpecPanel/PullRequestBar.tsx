import { useState } from "react";
import { AlertCircle, GitPullRequest, Loader2 } from "lucide-react";

import { ApiError, openSpecPullRequest, type SpecPullRequest } from "../../lib/api";

export function PullRequestBar({
  workspaceId,
  workflowId,
  pullRequest,
  onOpened,
}: {
  workspaceId: string;
  workflowId: string;
  pullRequest: SpecPullRequest | null;
  onOpened: () => void;
}) {
  const [opened, setOpened] = useState<SpecPullRequest | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pr = pullRequest ?? opened;

  async function handleOpen() {
    setBusy(true);
    setError(null);
    try {
      setOpened(await openSpecPullRequest(workspaceId, workflowId));
      onOpened();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to open the pull request");
    } finally {
      setBusy(false);
    }
  }

  if (pr) {
    return (
      <a
        href={pr.url}
        target="_blank"
        rel="noreferrer"
        className="mt-4 inline-flex items-center gap-2 text-sm text-body underline-offset-2 hover:underline"
      >
        <GitPullRequest className="h-4 w-4" />
        PR #{pr.number} · {pr.state}
      </a>
    );
  }
  return (
    <div className="mt-4 flex flex-wrap items-center gap-3">
      <button
        type="button"
        onClick={() => void handleOpen()}
        disabled={busy}
        className="inline-flex items-center gap-2 rounded-lg bg-ink px-3 py-1.5 text-sm text-white transition hover:bg-ink/90 disabled:opacity-60"
      >
        {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <GitPullRequest className="h-4 w-4" />}
        Open pull request
      </button>
      <span className="text-xs text-muted">Commits the verified worktree and pushes its branch.</span>
      {error && (
        <span className="flex items-center gap-1 text-sm text-danger">
          <AlertCircle className="h-4 w-4" />
          {error}
        </span>
      )}
    </div>
  );
}
