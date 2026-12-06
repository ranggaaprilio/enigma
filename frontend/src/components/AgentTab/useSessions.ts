import { useCallback, useEffect, useState } from "react";

import {
  createAgentSession,
  deleteAgentSession,
  listAgentSessions,
  updateAgentSession,
  type AgentSessionResponse,
} from "../../lib/api";

const PAGE_SIZE = 20;

/**
 * A workspace's conversations, newest first, paged; shared by the Agent page and the Floor page
 * (Plan 14 E3). Selection is the caller's: `create` returns the new session and `remove`
 * returns what is left, so the caller decides what to show next.
 */
export function useSessions(workspaceId: string | null) {
  const [sessions, setSessions] = useState<AgentSessionResponse[]>([]);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    if (!workspaceId) {
      setSessions([]);
      setOffset(0);
      setHasMore(false);
      setError(null);
      setLoaded(false);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setLoaded(false);
    setError(null);
    listAgentSessions(workspaceId, undefined, PAGE_SIZE, 0)
      .then((data) => {
        if (cancelled) return;
        setSessions(data);
        setOffset(data.length);
        setHasMore(data.length === PAGE_SIZE);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : "Failed to load sessions");
      })
      .finally(() => {
        if (cancelled) return;
        setLoading(false);
        setLoaded(true);
      });

    return () => {
      cancelled = true;
    };
  }, [workspaceId]);

  const loadMore = useCallback(() => {
    if (!workspaceId || loading || !hasMore) return;
    setLoading(true);
    setError(null);
    listAgentSessions(workspaceId, undefined, PAGE_SIZE, offset)
      .then((data) => {
        // `offset` is kept in step with create/delete below, but belt-and-braces: drop any
        // row already on screen so a shifted window can never produce duplicate React keys.
        setSessions((prev) => {
          const seen = new Set(prev.map((s) => s.id));
          return [...prev, ...data.filter((s) => !seen.has(s.id))];
        });
        setOffset((prev) => prev + data.length);
        setHasMore(data.length === PAGE_SIZE);
      })
      .catch((err) => {
        setError(err instanceof Error ? err.message : "Failed to load more sessions");
      })
      .finally(() => {
        setLoading(false);
      });
  }, [workspaceId, offset, loading, hasMore]);

  /** Resolves to the new session, or null when it could not be created (`error` says why). */
  const create = useCallback(async (): Promise<AgentSessionResponse | null> => {
    if (!workspaceId || creating) return null;
    setCreating(true);
    setError(null);
    try {
      const session = await createAgentSession(workspaceId);
      setSessions((prev) => [session, ...prev]);
      // A new session is prepended server-side too, shifting every loaded row down one.
      // Without this the next page re-fetches a row already on screen (duplicate keys).
      setOffset((prev) => prev + 1);
      return session;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create session");
      return null;
    } finally {
      setCreating(false);
    }
  }, [workspaceId, creating]);

  /** Adds a session created elsewhere (the New work composer) at the top. */
  const prepend = useCallback((session: AgentSessionResponse) => {
    setSessions((prev) => (prev.some((s) => s.id === session.id) ? prev : [session, ...prev]));
    setOffset((prev) => prev + 1);
  }, []);

  const update = useCallback((updated: AgentSessionResponse) => {
    setSessions((prev) => prev.map((s) => (s.id === updated.id ? updated : s)));
  }, []);

  const rename = useCallback(
    async (sessionId: string, title: string) => {
      if (!workspaceId) return;
      try {
        update(await updateAgentSession(workspaceId, sessionId, { title }));
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to rename session");
      }
    },
    [workspaceId, update],
  );

  /** Resolves to the sessions left, or null when the delete failed (`error` says why). */
  const remove = useCallback(
    async (sessionId: string): Promise<AgentSessionResponse[] | null> => {
      if (!workspaceId) return null;
      try {
        await deleteAgentSession(workspaceId, sessionId);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to delete session");
        return null;
      }
      // Rows shift up one server-side; without this the next page skips a session.
      setOffset((prev) => Math.max(0, prev - 1));
      const next = sessions.filter((s) => s.id !== sessionId);
      setSessions(next);
      return next;
    },
    [workspaceId, sessions],
  );

  return {
    sessions,
    loading,
    loaded,
    error,
    hasMore,
    creating,
    loadMore,
    create,
    prepend,
    update,
    rename,
    remove,
  };
}
