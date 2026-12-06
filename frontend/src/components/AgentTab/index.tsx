import { useCallback, useEffect, useState } from "react";
import { Bot, MessageSquarePlus } from "lucide-react";

import { useActiveWorktree } from "../../lib/activeWorktree";
import { RunHistory } from "./RunHistory";
import { RunView } from "./RunView";
import { SessionList } from "./SessionList";
import { SessionThread } from "./SessionThread";
import { useSessions } from "./useSessions";

interface AgentTabProps {
  workspaceId: string | null;
  /** Open on this run (a setup run has no session, so a link names the run itself). */
  initialRunId?: string | null;
}

export function AgentTab({ workspaceId, initialRunId = null }: AgentTabProps) {
  const [activeWorktree] = useActiveWorktree(workspaceId ?? "");
  const {
    sessions,
    loading,
    error,
    hasMore,
    creating,
    loadMore,
    create,
    update: handleSessionUpdated,
    rename: handleRename,
    remove,
  } = useSessions(workspaceId);
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(null);
  // A run shown on its own, in place of the session thread.
  const [selectedRunId, setSelectedRunId] = useState<string | null>(initialRunId);
  // Bumped when the shown run finishes, so the setup-run list re-reads its status.
  const [runsVersion, setRunsVersion] = useState(0);
  const handleRunFinished = useCallback(() => setRunsVersion((n) => n + 1), []);

  // Open on the newest session once the list arrives (and after a workspace switch).
  useEffect(() => {
    setSelectedSessionId(null);
  }, [workspaceId]);
  useEffect(() => {
    setSelectedSessionId((current) => current ?? sessions[0]?.id ?? null);
  }, [sessions]);

  const handleNewSession = useCallback(async () => {
    const session = await create();
    if (!session) return;
    setSelectedSessionId(session.id);
    setSelectedRunId(null);
  }, [create]);

  const handleDelete = useCallback(
    async (sessionId: string) => {
      const next = await remove(sessionId);
      if (!next) return;
      setSelectedSessionId((current) => (current === sessionId ? next[0]?.id ?? null : current));
    },
    [remove],
  );

  if (!workspaceId) {
    return (
      <section className="flex flex-col items-center justify-center gap-4 rounded-md border border-dashed border-line bg-white px-6 py-16 text-center">
        <div className="flex h-12 w-12 items-center justify-center rounded-full bg-panel">
          <Bot className="h-6 w-6 text-ink/55" aria-hidden="true" />
        </div>
        <div>
          <h3 className="text-lg font-semibold text-ink">No workspace selected</h3>
          <p className="mt-1 text-sm text-ink/60">Select a workspace to manage agents</p>
        </div>
      </section>
    );
  }

  const selected = sessions.find((s) => s.id === selectedSessionId) ?? null;

  return (
    <section className="grid h-[calc(100vh-10.5rem)] min-h-[560px] grid-rows-[260px_minmax(0,1fr)] overflow-hidden rounded-lg border border-line bg-white xl:grid-cols-[300px_minmax(0,1fr)] xl:grid-rows-1">
      <aside className="flex min-h-0 flex-col border-b border-line bg-panel xl:border-b-0 xl:border-r">
        <div className="shrink-0 border-b border-line px-4 py-4">
          <p className="text-xs font-semibold uppercase tracking-[0.16em] text-muted">Agent</p>
          <h3 className="mt-1 text-lg font-normal tracking-[-0.01em]">Sessions</h3>
        </div>
        <div className="min-h-0 flex-1">
          <SessionList
            sessions={sessions}
            selectedSessionId={selectedRunId ? null : selectedSessionId}
            loading={loading}
            error={error}
            hasMore={hasMore}
            creating={creating}
            onSelect={(sessionId) => {
              setSelectedSessionId(sessionId);
              setSelectedRunId(null);
            }}
            onNewSession={handleNewSession}
            onLoadMore={loadMore}
            onRename={handleRename}
            onDelete={handleDelete}
          />
        </div>
        <div className="max-h-[45%] shrink-0 overflow-y-auto border-t border-line">
          <h4 className="px-4 pt-3 text-xs font-semibold uppercase tracking-[0.16em] text-muted">
            Setup runs
          </h4>
          <RunHistory
            key={runsVersion}
            workspaceId={workspaceId}
            role="devops"
            emptyText="No setup runs yet."
            selectedRunId={selectedRunId}
            onSelectRun={(run) => setSelectedRunId(run.id)}
          />
        </div>
      </aside>

      {selectedRunId ? (
        <RunView
          key={selectedRunId}
          workspaceId={workspaceId}
          runId={selectedRunId}
          onFinished={handleRunFinished}
        />
      ) : selected ? (
        <SessionThread
          key={selected.id}
          workspaceId={workspaceId}
          session={selected}
          worktreeId={activeWorktree?.id ?? null}
          worktreeBranch={activeWorktree?.branch ?? null}
          onSessionUpdated={handleSessionUpdated}
        />
      ) : (
        <div className="flex flex-col items-center justify-center gap-4 px-6 py-16 text-center">
          <div className="flex h-11 w-11 items-center justify-center rounded-full border border-line bg-white text-primary">
            <MessageSquarePlus className="h-5 w-5" aria-hidden="true" />
          </div>
          <div>
            <h3 className="text-lg font-normal text-ink">Start a session</h3>
            <p className="mt-1 max-w-sm text-sm text-muted">
              Create a session to have a multi-turn conversation with the agent. Follow-up
              messages keep prior context.
            </p>
          </div>
        </div>
      )}
    </section>
  );
}
