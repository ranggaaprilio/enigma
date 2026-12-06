import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  ApiError,
  getAgentFloor,
  listAgentSessions,
  type AgentFloorResponse,
  type AgentRequestResponse,
  type AgentSessionResponse,
} from "../../lib/api";
import { onAgentRequestHint } from "../../lib/agentRequestHint";
import { useAgentRunStream } from "../../lib/useAgentRunStream";
import { AgentRunLink } from "../AgentRunLink";
import { InfoTip } from "../ui/InfoTip";
import { FloorCanvas } from "./FloorCanvas";
import { buildFloor, lastToolCall, plain } from "./floorModel";

/** While something moves the hints and the run's stream do the work; this is the fallback. */
const BUSY_POLL_MS = 10_000;
const IDLE_POLL_MS = 30_000;
const SESSION_LIMIT = 20;

function useMediaQuery(query: string): boolean {
  const read = () => typeof window.matchMedia === "function" && window.matchMedia(query).matches;
  const [matches, setMatches] = useState(read);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const media = window.matchMedia(query);
    const update = () => setMatches(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, [query]);
  return matches;
}

function sessionLabel(session: AgentSessionResponse): string {
  return session.title?.trim() || `Conversation of ${new Date(session.created_at).toLocaleString()}`;
}

/** One request, opened: `need` and `result` are an agent's text and stay text nodes. */
function RequestRow({
  request,
  open,
  onToggle,
}: {
  request: AgentRequestResponse;
  open: boolean;
  onToggle: () => void;
}) {
  return (
    <li className="rounded-md border border-line bg-white">
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        className="flex w-full flex-wrap items-center gap-2 px-3 py-2 text-left text-sm text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
      >
        <span className="font-semibold">
          {request.from_role} asked {request.to_role}
        </span>
        <span className="rounded-full border border-line px-2 py-0.5 text-xs font-semibold text-body">
          {request.status}
        </span>
        <span className="min-w-0 flex-1 truncate text-muted">{plain(request.need)}</span>
      </button>
      {open && (
        <div className="space-y-2 border-t border-line px-3 py-2 text-sm text-body">
          <p className="whitespace-pre-wrap break-words">{plain(request.need)}</p>
          {request.result && (
            <p className="whitespace-pre-wrap break-words border-l-2 border-line pl-3">
              {plain(request.result)}
            </p>
          )}
          <p className="flex flex-wrap gap-3 text-xs">
            {request.handler_run_id && (
              <AgentRunLink runId={request.handler_run_id}>
                Open the {request.to_role} run
              </AgentRunLink>
            )}
            {request.answer_run_id && (
              <AgentRunLink runId={request.answer_run_id}>Open the answer's run</AgentRunLink>
            )}
          </p>
        </div>
      )}
    </li>
  );
}

/**
 * Plan 12 C6: the floor of one conversation. Postgres is the authority: the floor endpoint is
 * read on open, on every `agent_request` hint (and stream reconnect), when the active run
 * ends, and on a slow poll; the active run's stream only adds its last tool call.
 */
export function FloorPanel({
  workspaceId,
  sessionId,
  onSelectSession,
}: {
  workspaceId: string;
  /** From `?session=`; null shows the newest conversation. */
  sessionId: string | null;
  onSelectSession: (sessionId: string) => void;
}) {
  const [sessions, setSessions] = useState<AgentSessionResponse[] | null>(null);
  const [floor, setFloor] = useState<AgentFloorResponse | null>(null);
  const [failed, setFailed] = useState(false);
  /** The conversation is gone (deleted, or a link to another workspace's): nothing to retry. */
  const [missing, setMissing] = useState(false);
  const [pollRetry, setPollRetry] = useState(0);
  const [openRequestId, setOpenRequestId] = useState<string | null>(null);
  const narrow = useMediaQuery("(max-width: 767px)");
  const reducedMotion = useMediaQuery("(prefers-reduced-motion: reduce)");

  useEffect(() => {
    const controller = new AbortController();
    listAgentSessions(workspaceId, controller.signal, SESSION_LIMIT)
      .then(setSessions)
      .catch(() => {
        if (!controller.signal.aborted) setSessions([]);
      });
    return () => controller.abort();
  }, [workspaceId]);

  const selected = sessionId ?? sessions?.[0]?.id ?? null;
  const latest = useRef(0);

  const refresh = useCallback(async () => {
    // Only the newest read is applied: a hint, the poll and the run's end can overlap, and an
    // older answer (or one for a conversation the person has left) must not win.
    latest.current += 1;
    const read = latest.current;
    if (!selected) return;
    try {
      const next = await getAgentFloor(workspaceId, selected);
      if (latest.current !== read) return;
      setFloor(next);
      setFailed(false);
    } catch (caught) {
      if (latest.current !== read) return;
      if (caught instanceof ApiError && caught.status === 404) {
        setMissing(true);
        return;
      }
      setFailed(true);
      setPollRetry((count) => count + 1);
    }
  }, [workspaceId, selected]);

  useEffect(() => {
    setFloor(null);
    setFailed(false);
    setMissing(false);
    setOpenRequestId(null);
    void refresh();
  }, [refresh]);

  useEffect(() => onAgentRequestHint(() => void refresh()), [refresh]);

  const activeRunId =
    floor?.runs.find((run) => run.status === "thinking" || run.status === "executing")?.id ?? null;
  const { events } = useAgentRunStream(workspaceId, activeRunId, {
    enabled: activeRunId !== null,
    onTerminal: () => void refresh(),
  });
  const lastTool = useMemo(() => lastToolCall(events), [events]);
  const model = useMemo(() => (floor ? buildFloor(floor, lastTool) : null), [floor, lastTool]);
  const busy = model?.stations.some((station) => station.state !== "idle") ?? false;

  useEffect(() => {
    if (!selected || missing) return;
    const timer = window.setTimeout(() => void refresh(), busy ? BUSY_POLL_MS : IDLE_POLL_MS);
    return () => window.clearTimeout(timer);
    // `floor` re-arms the timer after every refresh, `pollRetry` after a failed one.
  }, [selected, missing, busy, floor, pollRetry, refresh]);

  if (sessions !== null && !selected) {
    return (
      <section className="rounded-md border border-line bg-white p-5">
        <h2 className="text-base font-semibold text-ink">Floor</h2>
        <p className="mt-2 text-sm text-body">
          No conversation yet. Start one in the Agent tab; its roles and requests show up here.
        </p>
      </section>
    );
  }

  return (
    <section aria-label="Floor" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-1 text-base font-semibold text-ink">
            Floor <InfoTip term="Floor" />
          </h2>
          <p className="text-sm text-muted">
            Who is working, who asked whom for what, and where the work is in the loop.
          </p>
        </div>
        {sessions && sessions.length > 0 && selected && (
          <label className="flex items-center gap-2 text-sm text-body">
            Conversation
            <select
              value={selected}
              onChange={(event) => onSelectSession(event.target.value)}
              className="max-w-[16rem] rounded-md border border-line bg-white px-2 py-1.5 text-sm text-ink"
            >
              {!sessions.some((session) => session.id === selected) && (
                <option value={selected}>Linked conversation</option>
              )}
              {sessions.map((session) => (
                <option key={session.id} value={session.id}>
                  {sessionLabel(session)}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>

      {missing && (
        <p role="alert" className="text-sm text-body">
          This conversation no longer exists. Pick another one.
        </p>
      )}

      {failed && (
        <p role="alert" className="text-sm text-danger">
          The floor could not be loaded. Trying again.
        </p>
      )}

      {model && floor ? (
        <>
          <FloorCanvas
            model={model}
            narrow={narrow}
            reducedMotion={reducedMotion}
            onOpenRequest={setOpenRequestId}
          />
          <div>
            <h3 className="flex items-center gap-1 text-sm font-semibold text-ink">
              Requests <InfoTip term="Request" />
            </h3>
            {floor.requests.length === 0 ? (
              <p className="mt-1 text-sm text-muted">No role has asked another for anything yet.</p>
            ) : (
              <ul className="mt-2 space-y-2">
                {floor.requests.map((request) => (
                  <RequestRow
                    key={request.id}
                    request={request}
                    open={openRequestId === request.id}
                    onToggle={() =>
                      setOpenRequestId((current) => (current === request.id ? null : request.id))
                    }
                  />
                ))}
              </ul>
            )}
          </div>
        </>
      ) : (
        !failed && !missing && <p className="text-sm text-muted">Loading the floor…</p>
      )}
    </section>
  );
}
