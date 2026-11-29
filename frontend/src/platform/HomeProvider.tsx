import { type ReactNode, useCallback, useEffect, useMemo, useState } from "react";

import { useAuth } from "../auth/context";
import { getHome } from "../lib/api";
import { HomeContext, type HomeState, type HomeValue, homeFromResponse } from "./home";

export function HomeProvider({ children }: { children: ReactNode }) {
  const { status: authStatus } = useAuth();
  const [home, setHome] = useState<HomeState>({ mode: "loading" });

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      setHome(homeFromResponse(await getHome(signal)));
    } catch (caughtError) {
      if (caughtError instanceof DOMException && caughtError.name === "AbortError") return;
      setHome({ mode: "failed" });
    }
  }, []);

  // Keyed off auth, like LlmStatusProvider: logging in or out does not remount the provider.
  useEffect(() => {
    if (authStatus !== "authenticated") {
      setHome({ mode: "loading" });
      return;
    }
    const controller = new AbortController();
    void load(controller.signal);
    // Re-read when the tab comes back: an owner may have added this user to the team, or
    // created a second team, in the meantime.
    const onFocus = () => void load(controller.signal);
    window.addEventListener("focus", onFocus);
    return () => {
      window.removeEventListener("focus", onFocus);
      controller.abort();
    };
  }, [authStatus, load]);

  const value = useMemo<HomeValue>(() => ({ home, refresh: () => load() }), [home, load]);
  return <HomeContext.Provider value={value}>{children}</HomeContext.Provider>;
}
