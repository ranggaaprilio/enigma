import { lazy, Suspense, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router";
import { MessageSquarePlus } from "lucide-react";

import { usePermissions } from "../../auth/permissions";
import { RunView } from "../../components/AgentTab/RunView";
import { SessionList } from "../../components/AgentTab/SessionList";
import { SessionThread } from "../../components/AgentTab/SessionThread";
import { useSessions } from "../../components/AgentTab/useSessions";
import type { Station } from "../../components/FloorPanel/floorModel";
import { PreviewPanel } from "../../components/PreviewPanel";
import { InfoTip } from "../../components/ui/InfoTip";
import { Tabs } from "../../components/ui/Tabs";
import { useActiveWorktree } from "../../lib/activeWorktree";
import type { AgentSessionResponse, WorkspaceResponse } from "../../lib/api";
import { useMediaQuery } from "../../lib/useMediaQuery";
import { useWorkspaceHref } from "../../lib/workspacePath";
import { RUN_ID_PATTERN, type PreviewStatusSnapshot } from "./context";
import { EnvironmentCard } from "./WorkspaceGeneral";

// React Flow is only needed for the canvas: its own chunk, loaded behind a skeleton.
const FloorPanel = lazy(() =>
  import("../../components/FloorPanel").then((module) => ({ default: module.FloorPanel })),
);

/** Three columns from here up; below it the page's columns are tabs. */
const WIDE_QUERY = "(min-width: 1280px)";

function idParam(value: string | null): string | null {
  return value && RUN_ID_PATTERN.test(value) ? value : null;
}

/** A conversation the list has not loaded (a link to an older one) until its thread reads it. */
function placeholderSession(id: string, workspaceId: string): AgentSessionResponse {
  return {
    id,
    workspace_id: workspaceId,
    user_id: "",
    title: null,
    status: "active",
    created_at: "",
    updated_at: "",
  };
}

/**
 * Plan 14 E3: the workspace's own page. The work on the left, the Floor of the selected
 * conversation in the middle, and on the right what a station or a request points at. The page
 * state is in the URL: `?session=` (the conversation; the newest when absent), `?run=` (a run
 * shown in the detail panel) or `?verification=` (the orchestrator's verification).
 */
export function FloorHomeView({
  workspace,
  onPreviewStatusChange,
}: {
  workspace: WorkspaceResponse;
  onPreviewStatusChange: (snapshot: PreviewStatusSnapshot) => void;
}) {
  const [searchParams, setSearchParams] = useSearchParams();
  const sessionsApi = useSessions(workspace.id);
  const { sessions } = sessionsApi;
  const [linked, setLinked] = useState<AgentSessionResponse | null>(null);
  const wide = useMediaQuery(WIDE_QUERY);
  const href = useWorkspaceHref();
  const [activeWorktree] = useActiveWorktree(workspace.id);
  const detailRef = useRef<HTMLDivElement | null>(null);
  const [focusComposer, setFocusComposer] = useState(false);

  const sessionId = idParam(searchParams.get("session")) ?? sessions[0]?.id ?? null;
  const runId = idParam(searchParams.get("run"));
  const verificationId = runId ? null : idParam(searchParams.get("verification"));
  const session = sessionId
    ? (sessions.find((item) => item.id === sessionId) ??
      (linked?.id === sessionId ? linked : placeholderSession(sessionId, workspace.id)))
    : null;

  /** Changes the page state; selecting something also brings the detail panel forward. */
  const navigate = useCallback(
    (changes: Record<string, string | null>, options: { showDetail?: boolean } = {}) => {
      setSearchParams((current) => {
        const next = new URLSearchParams(current);
        for (const [key, value] of Object.entries(changes)) {
          if (value === null) next.delete(key);
          else next.set(key, value);
        }
        if (options.showDetail) {
          next.set("pane", "detail");
          next.set("detail", "activity");
        }
        return next;
      });
    },
    [setSearchParams],
  );

  const selectStation = useCallback(
    (station: Station) =>
      navigate(
        station.runId
          ? { run: station.runId, verification: null }
          : { run: null, verification: station.verificationId },
        { showDetail: true },
      ),
    [navigate],
  );
  const openRun = useCallback(
    (id: string) => navigate({ run: id, verification: null }, { showDetail: true }),
    [navigate],
  );
  const showConversation = useCallback(
    () => navigate({ run: null, verification: null }),
    [navigate],
  );
  const selectSession = useCallback(
    (id: string) => navigate({ session: id, run: null, verification: null }),
    [navigate],
  );

  const newConversation = useCallback(async () => {
    const created = await sessionsApi.create();
    if (!created) return;
    navigate({ session: created.id, run: null, verification: null }, { showDetail: true });
    setFocusComposer(true);
  }, [sessionsApi, navigate]);

  const deleteSession = useCallback(
    async (id: string) => {
      const left = await sessionsApi.remove(id);
      if (left && id === sessionId) {
        navigate({ session: left[0]?.id ?? null, run: null, verification: null });
      }
    },
    [sessionsApi, sessionId, navigate],
  );

  const handleSessionUpdated = useCallback(
    (updated: AgentSessionResponse) => {
      sessionsApi.update(updated);
      setLinked(updated);
    },
    [sessionsApi],
  );

  // "New" puts the cursor in the composer of the conversation it created.
  useEffect(() => {
    if (!focusComposer || !session || runId || verificationId) return;
    const frame = window.requestAnimationFrame(() => {
      detailRef.current
        ?.querySelector<HTMLTextAreaElement>('[data-testid="agent-composer"] textarea')
        ?.focus();
      setFocusComposer(false);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [focusComposer, session, runId, verificationId]);

  const work = (
    <section aria-labelledby="floor-work-heading" className="flex h-full min-h-0 flex-col overflow-hidden rounded-md border border-line bg-panel">
      <h2
        id="floor-work-heading"
        className="flex shrink-0 items-center gap-1 border-b border-line px-4 py-3 text-base font-semibold text-ink"
      >
        Work <InfoTip term="Work" />
      </h2>
      <div className="min-h-0 flex-1">
        <SessionList
          sessions={sessions}
          selectedSessionId={sessionId}
          loading={sessionsApi.loading}
          error={sessionsApi.error}
          hasMore={sessionsApi.hasMore}
          creating={sessionsApi.creating}
          onSelect={selectSession}
          onNewSession={() => void newConversation()}
          onLoadMore={sessionsApi.loadMore}
          onRename={(id, title) => void sessionsApi.rename(id, title)}
          onDelete={(id) => void deleteSession(id)}
        />
      </div>
    </section>
  );

  const floor = (
    <Suspense fallback={<FloorSkeleton />}>
      {sessionsApi.loaded || sessionId ? (
        <FloorPanel
          key={workspace.id}
          workspaceId={workspace.id}
          sessionId={sessionId}
          selectedRunId={runId}
          selectedVerificationId={verificationId}
          onSelectStation={selectStation}
          onOpenRun={openRun}
          emptyState={
            <div className="mt-2 space-y-4">
              <p className="text-sm text-body">
                No conversation yet. Start one with <strong>New session</strong> in Work; its roles
                and requests show up here.
              </p>
              <EnvironmentCard workspace={workspace} agentsPath={href("agents")} />
            </div>
          }
        />
      ) : (
        <FloorSkeleton />
      )}
    </Suspense>
  );

  const detail = (
    <div ref={detailRef} className="h-full min-h-0">
      <DetailPanel
        workspace={workspace}
        session={session}
        runId={runId}
        verificationId={verificationId}
        worktreeId={activeWorktree?.id ?? null}
        worktreeBranch={activeWorktree?.branch ?? null}
        onShowConversation={showConversation}
        onNewConversation={() => void newConversation()}
        onSessionUpdated={handleSessionUpdated}
        onPreviewStatusChange={onPreviewStatusChange}
      />
    </div>
  );

  if (!wide) {
    return (
      <div data-testid="floor-home" data-layout="tabs">
        <Tabs
          label="Workspace"
          param="pane"
          items={[
            { id: "floor", label: "Floor", content: floor, keepMounted: true },
            { id: "work", label: "Work", content: <div className="h-[60vh]">{work}</div>, keepMounted: true },
            { id: "detail", label: "Detail", content: <div className="h-[calc(100vh-14rem)] min-h-[520px]">{detail}</div>, keepMounted: true },
          ]}
        />
      </div>
    );
  }

  return (
    <div
      data-testid="floor-home"
      data-layout="columns"
      className="grid h-[calc(100vh-10.5rem)] min-h-[600px] grid-cols-[240px_minmax(0,1fr)_400px] gap-4"
    >
      {work}
      <div className="min-h-0 overflow-y-auto">{floor}</div>
      {detail}
    </div>
  );
}

function FloorSkeleton() {
  return (
    <div
      role="status"
      className="h-[380px] animate-pulse rounded-md border border-line bg-panel motion-reduce:animate-none"
    >
      <span className="sr-only">Loading the floor…</span>
    </div>
  );
}

/** The right column: what the selection points at (Activity) and the app (Preview). */
function DetailPanel({
  workspace,
  session,
  runId,
  verificationId,
  worktreeId,
  worktreeBranch,
  onShowConversation,
  onNewConversation,
  onSessionUpdated,
  onPreviewStatusChange,
}: {
  workspace: WorkspaceResponse;
  session: AgentSessionResponse | null;
  runId: string | null;
  verificationId: string | null;
  worktreeId: string | null;
  worktreeBranch: string | null;
  onShowConversation: () => void;
  onNewConversation: () => void;
  onSessionUpdated: (session: AgentSessionResponse) => void;
  onPreviewStatusChange: (snapshot: PreviewStatusSnapshot) => void;
}) {
  const href = useWorkspaceHref();
  const { can } = usePermissions();

  let header: ReactNode = null;
  let activity: ReactNode;
  if (runId) {
    header = (
      <DetailHeader
        fullPage={href(`agents?run=${encodeURIComponent(runId)}`)}
        onBack={session ? onShowConversation : null}
      />
    );
    activity = <RunView key={runId} workspaceId={workspace.id} runId={runId} />;
  } else if (verificationId) {
    header = (
      <DetailHeader
        fullPage={href(`verify?run=${encodeURIComponent(verificationId)}`)}
        onBack={session ? onShowConversation : null}
      />
    );
    activity = (
      <div className="space-y-2 p-5 text-sm text-body">
        <h3 className="text-base font-semibold text-ink">Verification</h3>
        <p>
          The orchestrator is checking this conversation's work: tests, probes and, when the
          option is on, a review. Its evidence and the decision are on its full page.
        </p>
      </div>
    );
  } else if (session) {
    activity = (
      <SessionThread
        key={session.id}
        workspaceId={workspace.id}
        session={session}
        worktreeId={worktreeId}
        worktreeBranch={worktreeBranch}
        onSessionUpdated={onSessionUpdated}
      />
    );
  } else {
    activity = (
      <div className="flex flex-col items-center gap-3 px-6 py-12 text-center">
        <MessageSquarePlus className="h-6 w-6 text-primary" aria-hidden="true" />
        <p className="max-w-xs text-sm text-muted">
          Start a session: describe a change and the developer starts on it.
        </p>
        {can("agent.run") && (
          <button
            type="button"
            onClick={onNewConversation}
            className="rounded-md bg-primary px-4 py-2 text-sm font-semibold text-white transition hover:bg-primary-active"
          >
            New session
          </button>
        )}
      </div>
    );
  }

  return (
    <section
      aria-label="Detail"
      className="flex h-full min-h-0 flex-col overflow-hidden rounded-md border border-line bg-white"
    >
      <div className="min-h-0 flex-1 overflow-y-auto px-3 pt-2">
        <Tabs
          label="Detail"
          param="detail"
          items={[
            {
              id: "activity",
              label: "Activity",
              content: (
                <div className="flex h-[calc(100vh-17rem)] min-h-[440px] flex-col overflow-hidden rounded-md border border-line">
                  {header}
                  {activity}
                </div>
              ),
            },
            {
              id: "preview",
              label: "Preview",
              content: (
                <PreviewPanel workspace={workspace} onStatusChange={onPreviewStatusChange} compact />
              ),
            },
          ]}
        />
      </div>
    </section>
  );
}

function DetailHeader({ fullPage, onBack }: { fullPage: string; onBack: (() => void) | null }) {
  return (
    <div className="flex shrink-0 items-center justify-between gap-2 border-b border-line bg-panel px-4 py-2 text-sm">
      {onBack ? (
        <button
          type="button"
          onClick={onBack}
          className="text-body underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
        >
          Back to the conversation
        </button>
      ) : (
        <span />
      )}
      <Link to={fullPage} relative="path" className="text-primary underline">
        Open full page
      </Link>
    </div>
  );
}
