import { useState } from "react";
import { Loader2, Wrench } from "lucide-react";

import { startSetupRun } from "../lib/api";
import { usePermissions } from "../auth/permissions";
import { AgentRunLink } from "./AgentRunLink";
import { InfoTip } from "./ui/InfoTip";

/** Starts a setup run: the agent installs what the repository needs and proposes the
 * workspace's commands. Enigma then proves them, and the owner approves the result in Verify. */
export function SetupEnvironmentAction({
  workspaceId,
  agentsPath,
}: {
  workspaceId: string;
  /** See {@link AgentRunLink}. */
  agentsPath?: string;
}) {
  const { can } = usePermissions();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [runId, setRunId] = useState<string | null>(null);

  if (!can("agent.run")) return null;

  async function handleStart() {
    setBusy(true);
    setError(null);
    try {
      const run = await startSetupRun(workspaceId);
      setRunId(run.id);
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : "Unable to start a setup run");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-1">
        <button
          type="button"
          disabled={busy}
          onClick={() => void handleStart()}
          className="flex items-center gap-2 rounded-lg border border-line bg-white px-3 py-2 text-sm font-semibold text-ink transition hover:bg-panel disabled:cursor-not-allowed disabled:opacity-60"
        >
          {busy ? (
            <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
          ) : (
            <Wrench className="h-4 w-4" aria-hidden="true" />
          )}
          Set up environment
        </button>
        <InfoTip term="Setup run" />
      </div>
      {runId && (
        <p className="text-sm text-ink/70">
          Setup run started. <AgentRunLink runId={runId} agentsPath={agentsPath}>View progress</AgentRunLink>
        </p>
      )}
      {error && (
        <p role="alert" className="text-sm text-danger">
          {error}
        </p>
      )}
    </div>
  );
}
