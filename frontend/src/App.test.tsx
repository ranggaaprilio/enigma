import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@xterm/xterm", () => ({
  Terminal: class {
    cols = 100;
    rows = 30;

    loadAddon() {
      return undefined;
    }

    open() {
      return undefined;
    }

    focus() {
      return undefined;
    }

    onData() {
      return { dispose: () => undefined };
    }

    write() {
      return undefined;
    }

    getSelection() {
      return "selected text";
    }

    dispose() {
      return undefined;
    }
  },
}));

vi.mock("@xterm/addon-fit", () => ({
  FitAddon: class {
    fit() {
      return undefined;
    }
  },
}));

import App from "./App";

const authUser = {
  id: "fb6cd934-74f2-404b-bff1-30f964e9326c",
  email: "owner@example.com",
  name: "Owner",
  role: "owner",
  is_active: true,
  created_at: "2026-05-22T00:00:00Z",
  updated_at: "2026-05-22T00:00:00Z",
};

const projectId = "1f0a9b3c-6d21-4a58-9c77-2b8e5d4f1a90";
const teamId = "7c4d2e18-5b93-4f60-8a12-e3d97f5b6c24";

const workspace = {
  id: "3e15be87-2551-4d70-b972-33fdf68c49eb",
  owner_id: authUser.id,
  name: "Demo",
  slug: "demo",
  repo_url: "https://github.com/example/demo",
  default_branch: "main",
  runtime: "daytona",
  sandbox_id: "sandbox-demo",
  snapshot: null,
  workspace_path: "/workspace",
  status: "ready",
  created_at: "2026-05-23T00:00:00Z",
  updated_at: "2026-05-23T00:00:00Z",
  // The shell gates every action on this; "owner" keeps the role-gated controls enabled.
  viewer_role: "owner",
  env_file_path: null,
};

// Workspace views live under the project/team hierarchy — there are no top-level `/files`,
// `/terminal`, … routes, and `*` redirects to `/`.
const workspaceBase = `/projects/${projectId}/teams/${teamId}/workspaces/${workspace.id}`;

const singleProject = {
  id: projectId,
  name: "My project",
  slug: "my-project",
  description: null,
  created_by: "user-1",
  created_at: "2026-11-29T00:00:00Z",
  updated_at: "2026-11-29T00:00:00Z",
};
const singleTeam = {
  id: teamId,
  project_id: projectId,
  name: "My team",
  slug: "my-team",
  description: null,
  created_by: "user-1",
  created_at: "2026-11-29T00:00:00Z",
  updated_at: "2026-11-29T00:00:00Z",
};

const fileTree = {
  path: "",
  name: "workspace",
  type: "directory",
  size: null,
  modified_at: "2026-05-23T00:00:00Z",
  children: [
    {
      path: "src",
      name: "src",
      type: "directory",
      size: null,
      modified_at: "2026-05-23T00:00:00Z",
      children: [
        {
          path: "src/app.ts",
          name: "app.ts",
          type: "file",
          size: 12,
          modified_at: "2026-05-23T00:00:00Z",
          children: [],
        },
      ],
    },
    {
      path: "README.md",
      name: "README.md",
      type: "file",
      size: 5,
      modified_at: "2026-05-23T00:00:00Z",
      children: [],
    },
  ],
};

class MockWebSocket {
  static instances: MockWebSocket[] = [];

  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: (() => void) | null = null;
  onopen: (() => void) | null = null;
  onclose: (() => void) | null = null;
  readyState = 1;
  url: string;

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  close() {
    this.readyState = 3;
    this.onclose?.();
    return undefined;
  }

  send() {
    return undefined;
  }

  emit(payload: unknown) {
    this.onmessage?.({ data: JSON.stringify(payload) } as MessageEvent);
  }
}

function jsonResponse(payload: unknown, ok = true, status = 200) {
  return {
    ok,
    status,
    json: async () => payload,
  };
}

function textResponse(body: string, ok = true, status = 200) {
  return {
    ok,
    status,
    json: async () => ({}),
    text: async () => body,
  };
}

const healthResponse = { status: "ok", database: "ok", redis: "ok" };

// `GET /dashboard/summary`, in the shape `DashboardSummary` declares. The overview route
// renders `summary.workspaces_by_status[...]`, `summary.recent_projects` and
// `summary.recent_workspaces` as soon as `summary` is non-null, so a stand-in that is
// merely truthy is not enough.
const dashboardSummary = {
  projects_total: 0,
  teams_total: 0,
  workspaces_total: 0,
  workspaces_by_status: { creating: 0, ready: 0, busy: 0, error: 0, stopped: 0 },
  recent_projects: [],
  recent_workspaces: [],
};

// `GET /dashboard/usage`, in the shape `UsageSummary` declares (the team route mounts
// `UsagePanel`).
const usageSummary = {
  scope: null,
  scope_id: null,
  date_from: "2026-05-01T00:00:00Z",
  date_to: "2026-05-31T00:00:00Z",
  totals: {
    run_count: 0,
    input_tokens: 0,
    output_tokens: 0,
    tokens_used: 0,
    estimated_cost: 0,
  },
  series: [],
  breakdown_dimension: "project",
  breakdown: [],
  top_spenders: [],
};

/**
 * Fallback for requests a test does not stub itself.
 *
 * Every authenticated view mounts the app shell, which resolves the workspace from the URL
 * and reads its env vars; the overview route additionally loads the dashboard summary and
 * the team route loads usage. Those are hit no matter which tab a test drives, so they are answered here in
 * their real shapes and each test only stubs what it actually asserts on. Serving one
 * catch-all health payload for all of them handed the overview route a `summary` with no
 * `recent_projects`, which crashed the tree on render.
 */
const multiHome = {
  mode: "multi",
  project_id: null,
  project_name: null,
  team_id: null,
  team_name: null,
};

function fallbackResponse(url: string) {
  // `AuthProvider`'s sibling `LlmStatusProvider` reads this on every authenticated render, and
  // the first-run gate redirects to /setup on an affirmative `configured: false`. Answering it
  // here keeps these tests exercising the app rather than the setup screen.
  if (url.endsWith("/platform/llm-settings/status")) {
    return Promise.resolve(
      jsonResponse({
        configured: true,
        source: "database",
        base_url: "http://llm.example/v1",
        model: "test-model",
      }),
    );
  }
  // Plan 13 D4: `HomeProvider` reads this on every authenticated render. `multi` keeps today's
  // screens; the single-team and no-team tests answer it themselves.
  if (url.endsWith("/home")) {
    return Promise.resolve(jsonResponse(multiHome));
  }
  if (url.includes("/dashboard/summary")) {
    return Promise.resolve(jsonResponse(dashboardSummary));
  }
  if (url.includes("/dashboard/usage")) {
    return Promise.resolve(jsonResponse(usageSummary));
  }
  if (url.endsWith(`/workspaces/${workspace.id}`)) {
    return Promise.resolve(jsonResponse(workspace));
  }
  if (url.endsWith(`/workspaces/${workspace.id}/env-vars`)) {
    return Promise.resolve(jsonResponse([]));
  }
  if (url.includes("/env-vars/template")) {
    return Promise.resolve(textResponse(""));
  }
  if (url.includes("/env-vars/bulk-delete")) {
    return Promise.resolve(jsonResponse({ deleted: [], missing: [], affected_services: [] }));
  }
  if (url.includes("/env-vars/bulk")) {
    return Promise.resolve(
      jsonResponse({
        items: [],
        created: 0,
        updated: 0,
        unchanged: 0,
        invalid: 0,
        dry_run: true,
        affected_services: [],
        warnings: [],
      }),
    );
  }
  if (url.endsWith("/notifications")) {
    return Promise.resolve(jsonResponse([]));
  }
  // `RepositoryPanel` indexes `data.files` as soon as the request resolves, so the
  // repository view needs a real `RepositoryStatusResponse` even in tests that only pass
  // through it on their way somewhere else.
  if (url.includes("/repo/status")) {
    return Promise.resolve(
      jsonResponse({ cloned: true, branch: "main", is_clean: true, files: [] }),
    );
  }
  if (url.includes("/repo/log")) {
    return Promise.resolve(jsonResponse({ commits: [], has_more: false }));
  }
  if (url.includes("/repo/worktrees") || url.includes("/repo/pull-requests")) {
    return Promise.resolve(jsonResponse([]));
  }
  // Collection endpoints every panel loads on mount. Each of these renders its result
  // immediately (`.map`, `[0]`, `.length`), so an unstubbed one used to crash the view the
  // moment the sidebar navigated to it.
  if (
    url.includes("/agent/runs") ||
    url.includes("/agent/sessions") ||
    url.includes("/audit-logs") ||
    url.includes("/commands") ||
    url.includes("/spec/workflows") ||
    url.includes("/terminal/sessions") ||
    url.includes("/preview/sessions") ||
    url.includes("/budgets") ||
    url.includes("/verification/runs")
  ) {
    return Promise.resolve(jsonResponse([]));
  }
  if (url.includes("/files/tree")) {
    return Promise.resolve(jsonResponse(fileTree));
  }
  if (url.includes("/files/search")) {
    return Promise.resolve(jsonResponse([]));
  }
  if (url.includes("/editor/status")) {
    return Promise.resolve(jsonResponse({ status: "stopped", session: null }));
  }
  if (url.includes("/dev/status") || url.includes("/dev/ensure")) {
    return Promise.resolve(
      jsonResponse({
        status: "idle",
        port: null,
        message: null,
        worktree_id: null,
        branch: null,
      }),
    );
  }
  if (url.includes("/preview/composition")) {
    return Promise.resolve(
      jsonResponse({
        workspace_id: workspace.id,
        preview_alias_enabled: false,
        proxy_base_url: "http://localhost:8001",
        entry_point_service_id: null,
        services: [],
        advisories: [],
      }),
    );
  }
  if (url.includes("/services")) {
    return Promise.resolve(
      jsonResponse({ services: [], environment: { status: "idle", message: null }, limit: 4 }),
    );
  }
  return Promise.resolve(jsonResponse(healthResponse));
}

describe("App auth routing", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    MockWebSocket.instances = [];
    if (typeof window.localStorage?.clear === "function") {
      window.localStorage.clear();
    }
    window.history.pushState({}, "", "/");
  });

  it("renders the public landing page at the root when unauthenticated", async () => {
    window.history.pushState({}, "", "/");
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse({ detail: "Not authenticated" }, false, 401)),
    );

    render(<App />);

    expect(
      await screen.findByRole("heading", {
        name: "Give every coding agent a room you can see.",
      }),
    ).toBeInTheDocument();
    expect(window.location.pathname).toBe("/");
    expect(screen.getByRole("link", { name: "Run Enigma locally" })).toHaveAttribute(
      "href",
      "#quickstart",
    );
    expect(screen.getByRole("link", { name: "Create an account" })).toHaveAttribute(
      "href",
      "/register",
    );
  });

  it("redirects protected dashboard routes to login when unauthenticated", async () => {
    window.history.pushState({}, "", `${workspaceBase}/terminal`);
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse({ detail: "Not authenticated" }, false, 401)),
    );

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Log in" })).toBeInTheDocument();
    expect(window.location.pathname).toBe("/login");
  });

  it("opens and closes the landing page mobile navigation", async () => {
    window.history.pushState({}, "", "/");
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse({ detail: "Not authenticated" }, false, 401)),
    );

    render(<App />);

    const menuButton = await screen.findByRole("button", { name: "Open navigation" });
    expect(screen.queryByRole("navigation", { name: "Mobile navigation" })).not.toBeInTheDocument();

    await userEvent.click(menuButton);

    expect(screen.getByRole("navigation", { name: "Mobile navigation" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Close navigation" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );

    await userEvent.click(
      screen.getByRole("navigation", { name: "Mobile navigation" }).querySelector(
        'a[href="#product"]',
      )!,
    );

    expect(screen.queryByRole("navigation", { name: "Mobile navigation" })).not.toBeInTheDocument();
  });

  it("renders the workspace shell for an authenticated user", async () => {
    window.history.pushState({}, "", workspaceBase);
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/auth/me")) {
          return Promise.resolve(jsonResponse(authUser));
        }
        if (url.endsWith("/workspaces")) {
          return Promise.resolve(jsonResponse([workspace]));
        }
        return fallbackResponse(url);
      }),
    );

    render(<App />);

    expect(await screen.findByText("AI Agent Control Room")).toBeInTheDocument();
    expect(screen.getByText("Owner")).toBeInTheDocument();
    expect(screen.getByText("owner")).toBeInTheDocument();
  });

  it("renders the projects-first overview at the root for an authenticated user", async () => {
    window.history.pushState({}, "", "/");
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/auth/me")) {
          return Promise.resolve(jsonResponse(authUser));
        }
        if (url.endsWith("/workspaces")) {
          return Promise.resolve(jsonResponse([workspace]));
        }
        return fallbackResponse(url);
      }),
    );

    render(<App />);

    expect(
      await screen.findByRole("heading", { name: "Dashboard", level: 1 }),
    ).toBeInTheDocument();
    expect(screen.getByText("System health")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /View all projects/ })).toHaveAttribute(
      "href",
      "/projects",
    );
  });

  it("takes a single-team user straight to the team's workspaces and hides the hierarchy", async () => {
    window.history.pushState({}, "", "/");
    const personal = { ...workspace, id: "personal-ws", name: "Scratch", team_id: null };
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/auth/me")) return Promise.resolve(jsonResponse(authUser));
        if (url.endsWith("/home")) {
          return Promise.resolve(
            jsonResponse({
              mode: "single",
              project_id: projectId,
              project_name: "My project",
              team_id: teamId,
              team_name: "My team",
            }),
          );
        }
        if (url.endsWith(`/projects/${projectId}`)) {
          return Promise.resolve(jsonResponse(singleProject));
        }
        if (url.endsWith(`/projects/${projectId}/teams/${teamId}`)) {
          return Promise.resolve(jsonResponse(singleTeam));
        }
        if (url.endsWith(`/teams/${teamId}/workspaces`)) {
          return Promise.resolve(jsonResponse([{ ...workspace, team_id: teamId }]));
        }
        if (url.endsWith("/members")) return Promise.resolve(jsonResponse([]));
        if (url.endsWith("/workspaces")) {
          return Promise.resolve(jsonResponse([{ ...workspace, team_id: teamId }, personal]));
        }
        return fallbackResponse(url);
      }),
    );

    render(<App />);

    expect(await screen.findByRole("heading", { name: "My team", level: 1 })).toBeInTheDocument();
    expect(window.location.pathname).toBe(`/projects/${projectId}/teams/${teamId}`);
    expect(screen.queryByText("Project", { selector: "p,span,div" })).not.toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "Scratch" })).toHaveAttribute(
      "href",
      "/workspaces/personal-ws",
    );
    expect(screen.getByRole("link", { name: "Projects" })).toBeInTheDocument();
  });

  it("tells a user nobody has added yet who can add them", async () => {
    window.history.pushState({}, "", "/");
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/auth/me")) return Promise.resolve(jsonResponse(authUser));
        if (url.endsWith("/home")) {
          return Promise.resolve(jsonResponse({ ...multiHome, mode: "none" }));
        }
        if (url.endsWith("/workspaces")) return Promise.resolve(jsonResponse([]));
        return fallbackResponse(url);
      }),
    );

    render(<App />);

    expect(
      await screen.findByRole("heading", { name: "You are not on a team yet" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Ask the owner/)).toBeInTheDocument();
  });

  it("adds a team member by email in one action", async () => {
    window.history.pushState({}, "", `/projects/${projectId}/teams/${teamId}/members`);
    const added = {
      id: "m2",
      team_id: teamId,
      user_id: "u2",
      role: "viewer",
      joined_at: "2026-11-29T00:00:00Z",
      email: "mate@example.com",
      name: null,
    };
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/me")) return Promise.resolve(jsonResponse(authUser));
      if (url.endsWith("/members/by-email") && init?.method === "POST") {
        return Promise.resolve(jsonResponse(added, true, 201));
      }
      if (url.endsWith(`/projects/${projectId}`)) {
        return Promise.resolve(jsonResponse(singleProject));
      }
      if (url.endsWith(`/projects/${projectId}/teams/${teamId}`)) {
        return Promise.resolve(jsonResponse(singleTeam));
      }
      if (url.endsWith("/members")) return Promise.resolve(jsonResponse([]));
      return fallbackResponse(url);
    });
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();

    render(<App />);

    await user.type(await screen.findByRole("textbox", { name: "Email" }), "mate@example.com");
    await user.selectOptions(screen.getAllByRole("combobox")[0], "viewer");
    expect(screen.getByText(/Reads the team's workspaces/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add" }));

    expect(await screen.findByText("mate@example.com")).toBeInTheDocument();
    const call = fetchMock.mock.calls.find(([url]) => String(url).endsWith("/members/by-email"));
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({
      email: "mate@example.com",
      role: "viewer",
    });
  });

  it("links a personal (team-less) workspace from the overview", async () => {
    window.history.pushState({}, "", "/");
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/auth/me")) {
          return Promise.resolve(jsonResponse(authUser));
        }
        if (url.includes("/dashboard/summary")) {
          return Promise.resolve(
            jsonResponse({
              ...dashboardSummary,
              recent_workspaces: [
                {
                  id: workspace.id,
                  name: "Solo",
                  status: "ready",
                  project_id: null,
                  project_name: null,
                  team_id: null,
                  team_name: null,
                  created_at: "2026-05-23T00:00:00Z",
                },
              ],
            }),
          );
        }
        return fallbackResponse(url);
      }),
    );

    render(<App />);

    const card = await screen.findByRole("link", { name: /Solo/ });
    expect(card).toHaveAttribute("href", `/workspaces/${workspace.id}`);
  });

  it("opens a personal workspace's dashboard with its own view URLs", async () => {
    const personalBase = `/workspaces/${workspace.id}`;
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/auth/me")) {
          return Promise.resolve(jsonResponse(authUser));
        }
        return fallbackResponse(url);
      }),
    );
    window.history.pushState({}, "", `${personalBase}/terminal`);

    render(<App />);

    const overview = await screen.findByRole("link", { name: "Overview" });
    expect(overview).toHaveAttribute("href", personalBase);
    const files = screen.getByRole("link", { name: "Files" });
    expect(files).toHaveAttribute("href", `${personalBase}/files`);
    await userEvent.click(files);
    await waitFor(() => expect(window.location.pathname).toBe(`${personalBase}/files`));
  });

  it("uses the sidebar as the only view navigation and updates active URLs", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/auth/me")) {
          return Promise.resolve(jsonResponse(authUser));
        }
        if (url.endsWith("/workspaces")) {
          return Promise.resolve(jsonResponse([]));
        }
        return fallbackResponse(url);
      }),
    );
    window.history.pushState({}, "", workspaceBase);

    render(<App />);

    const destinations = [
      ["Overview", workspaceBase],
      ["Repository", `${workspaceBase}/repository`],
      ["Files", `${workspaceBase}/files`],
      ["Commands", `${workspaceBase}/commands`],
      ["Spec", `${workspaceBase}/spec`],
      ["Agent", `${workspaceBase}/agents`],
      ["Verify", `${workspaceBase}/verify`],
      ["Editor", `${workspaceBase}/editor`],
      ["Terminal", `${workspaceBase}/terminal`],
      ["Preview", `${workspaceBase}/preview`],
      ["Audit", `${workspaceBase}/audit`],
    ] as const;

    await screen.findByText("Project workspace");
    expect(screen.queryByRole("button", { name: "Overview" })).not.toBeInTheDocument();

    for (const [label, path] of destinations) {
      const link = screen.getByRole("link", { name: label });
      expect(link).toHaveAttribute("href", path);
      await userEvent.click(link);
      await waitFor(() => expect(window.location.pathname).toBe(path));
      expect(link).toHaveAttribute("aria-current", "page");
    }
  });

  it("supports direct deep links and browser back navigation", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/auth/me")) {
          return Promise.resolve(jsonResponse(authUser));
        }
        if (url.endsWith("/workspaces")) {
          return Promise.resolve(jsonResponse([]));
        }
        return fallbackResponse(url);
      }),
    );
    window.history.pushState({}, "", `${workspaceBase}/terminal`);

    render(<App />);

    expect(await screen.findByRole("link", { name: "Terminal" })).toHaveAttribute(
      "aria-current",
      "page",
    );

    await userEvent.click(screen.getByRole("link", { name: "Repository" }));
    await userEvent.click(screen.getByRole("link", { name: "Files" }));
    expect(window.location.pathname).toBe(`${workspaceBase}/files`);

    act(() => window.history.back());

    await waitFor(() =>
      expect(window.location.pathname).toBe(`${workspaceBase}/repository`),
    );
    expect(screen.getByRole("link", { name: "Repository" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("configures workspace budgets on the overview; usage lives on the team page only", async () => {
    window.history.pushState({}, "", workspaceBase);
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/auth/me")) {
          return Promise.resolve(jsonResponse(authUser));
        }
        if (url.endsWith("/workspaces")) {
          return Promise.resolve(jsonResponse([workspace]));
        }
        return fallbackResponse(url);
      }),
    );

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Budgets" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Usage" })).not.toBeInTheDocument();
  });

  it("redirects unknown routes to the overview", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/auth/me")) {
          return Promise.resolve(jsonResponse(authUser));
        }
        if (url.endsWith("/workspaces")) {
          return Promise.resolve(jsonResponse([]));
        }
        return fallbackResponse(url);
      }),
    );
    window.history.pushState({}, "", "/not-a-real-route");

    render(<App />);

    expect(
      await screen.findByRole("heading", { name: "Dashboard", level: 1 }),
    ).toBeInTheDocument();
    await waitFor(() => expect(window.location.pathname).toBe("/"));
    expect(screen.getByRole("link", { name: "Dashboard" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("keeps the sidebar permanently expanded with the workspace nav and breadcrumbs", async () => {
    window.history.pushState({}, "", workspaceBase);
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/auth/me")) {
          return Promise.resolve(jsonResponse(authUser));
        }
        if (url.endsWith("/workspaces")) {
          return Promise.resolve(jsonResponse([workspace]));
        }
        return fallbackResponse(url);
      }),
    );

    render(<App />);

    await screen.findByText("AI Agent Control Room");
    const sidebar = screen.getByRole("complementary");

    // The sidebar is a fixed-width rail — the old hover-to-expand/collapse control (and the
    // `execute-dashboard-*-sidebar-collapsed` flags it persisted) no longer exist.
    expect(sidebar).toHaveClass("lg:w-[240px]");
    expect(
      screen.queryByRole("button", { name: /Collapse .* sidebar/ }),
    ).not.toBeInTheDocument();

    // Above the workspace nav it links back out to the containing project and team.
    expect(within(sidebar).getByRole("link", { name: "Projects" })).toHaveAttribute(
      "href",
      "/projects",
    );
    expect(within(sidebar).getByRole("link", { name: "Overview" })).toHaveAttribute(
      "href",
      workspaceBase,
    );
  });

  it("renders notifications and workspace audit logs", async () => {
    vi.stubGlobal("WebSocket", MockWebSocket);
    Object.defineProperty(window, "WebSocket", {
      configurable: true,
      value: MockWebSocket,
      writable: true,
    });
    const notification = {
      id: "db59cbaa-c95d-4bd5-8984-16a30e4dce15",
      user_id: authUser.id,
      workspace_id: workspace.id,
      type: "agent_run_completed",
      title: "Agent run completed",
      message: "The agent run completed successfully.",
      read_at: null,
      created_at: "2026-05-25T00:00:00Z",
    };
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/me")) {
        return Promise.resolve(jsonResponse(authUser));
      }
      if (url.endsWith("/workspaces")) {
        return Promise.resolve(jsonResponse([workspace]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/env-vars`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith("/notifications") && !init?.method) {
        return Promise.resolve(jsonResponse([notification]));
      }
      if (url.endsWith(`/notifications/${notification.id}/read`)) {
        return Promise.resolve(
          jsonResponse({ ...notification, read_at: "2026-05-25T00:01:00Z" }),
        );
      }
      if (url.endsWith(`/workspaces/${workspace.id}/audit-logs`)) {
        return Promise.resolve(
          jsonResponse([
            {
              id: "c5a17725-eef1-4542-a80a-c8f79eb7983d",
              user_id: authUser.id,
              workspace_id: workspace.id,
              action: "repo_commit",
              target_type: "repository",
              target_id: workspace.id,
              metadata: { message: "Update README" },
              created_at: "2026-05-25T00:02:00Z",
            },
          ]),
        );
      }
      if (url.endsWith(`/workspaces/${workspace.id}/agent/runs`)) {
        return Promise.resolve(jsonResponse([]));
      }
      return fallbackResponse(url);
    });
    vi.stubGlobal("fetch", fetchMock);
    window.history.pushState({}, "", workspaceBase);

    render(<App />);

    await userEvent.click(await screen.findByRole("button", { name: "Notifications" }));
    expect(await screen.findByText("Agent run completed")).toBeInTheDocument();
    await userEvent.click(screen.getByText("Agent run completed"));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        `http://localhost:8000/notifications/${notification.id}/read`,
        expect.objectContaining({ method: "PATCH" }),
      ),
    );

    await userEvent.click(screen.getByRole("link", { name: "Audit" }));
    expect(await screen.findByText("repo_commit")).toBeInTheDocument();
    expect(screen.getByText("message: Update README")).toBeInTheDocument();
  });

  it("logs out and returns to the login route", async () => {
    const fetchMock = vi.fn((url: string) => {
      if (url.endsWith("/auth/me")) {
        return Promise.resolve(jsonResponse(authUser));
      }
      if (url.endsWith("/auth/logout")) {
        return Promise.resolve(jsonResponse({ ok: true }));
      }
      if (url.endsWith("/workspaces")) {
        return Promise.resolve(jsonResponse([]));
      }
      return fallbackResponse(url);
    });
    vi.stubGlobal("fetch", fetchMock);
    window.history.pushState({}, "", workspaceBase);

    render(<App />);

    await screen.findByText("AI Agent Control Room");
    await userEvent.click(screen.getByRole("button", { name: "Logout" }));

    await waitFor(() => expect(window.location.pathname).toBe("/login"));
    expect(screen.getByRole("heading", { name: "Log in" })).toBeInTheDocument();
  });

  it("renders repository controls and handles diff commit and push flows", async () => {
    let connected = false;
    const fetchMock = vi.fn((url: string) => {
      if (url.endsWith("/auth/me")) {
        return Promise.resolve(jsonResponse(authUser));
      }
      if (url.endsWith("/workspaces")) {
        return Promise.resolve(jsonResponse([workspace]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/agent/runs`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/env-vars`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/repo/status`)) {
        return Promise.resolve(
          jsonResponse({
            cloned: true,
            branch: "main",
            is_clean: false,
            files: [{ path: "README.md", status: "M" }],
          }),
        );
      }
      if (url.includes(`/workspaces/${workspace.id}/repo/diff`)) {
        return Promise.resolve(
          jsonResponse({ diff: "diff --git a/README.md b/README.md\n+hello" }),
        );
      }
      if (url.endsWith(`/workspaces/${workspace.id}/repo/connect`)) {
        connected = true;
        return Promise.resolve(
          jsonResponse({ ...workspace, repo_url: "https://github.com/example/demo.git" }),
        );
      }
      if (url.endsWith(`/workspaces/${workspace.id}/repo/credential`)) {
        if (!connected) {
          return Promise.resolve(
            jsonResponse({ detail: "No repository credential configured" }, false, 404),
          );
        }
        return Promise.resolve(
          jsonResponse({
            provider: "github",
            auth_type: "personal_access_token",
            username: null,
            public_key: null,
            supports_pull_requests: true,
            repo_url: "https://github.com/example/demo.git",
            created_at: workspace.created_at,
            updated_at: workspace.updated_at,
          }),
        );
      }
      if (url.endsWith(`/workspaces/${workspace.id}/repo/commit`)) {
        return Promise.resolve(jsonResponse({ ok: true, message: "Changes committed." }));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/repo/push`)) {
        return Promise.resolve(jsonResponse({ ok: true, message: "Changes pushed." }));
      }
      return fallbackResponse(url);
    });
    vi.stubGlobal("fetch", fetchMock);
    window.history.pushState({}, "", workspaceBase);

    render(<App />);

    await userEvent.click(await screen.findByRole("link", { name: "Repository" }));
    expect(await screen.findByRole("button", { name: "Connect repository" })).toBeInTheDocument();
    expect(await screen.findAllByText("README.md")).toHaveLength(2);
    expect(await screen.findByText(/diff --git/)).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Personal access token"), "raw-secret");
    await userEvent.click(screen.getByRole("button", { name: "Connect repository" }));
    expect(await screen.findByText("Repository credentials saved.")).toBeInTheDocument();
    const connectCall = (fetchMock.mock.calls as unknown as [string, RequestInit?][]).find(
      ([url]) => url.endsWith(`/workspaces/${workspace.id}/repo/connect`),
    );
    expect(JSON.parse(String(connectCall?.[1]?.body))).toMatchObject({
      repo_url: "https://github.com/example/demo",
      auth_type: "personal_access_token",
      token: "raw-secret",
    });

    await userEvent.type(screen.getByLabelText("Commit message"), "Update README");
    await userEvent.click(screen.getByRole("button", { name: "Commit changes" }));
    expect(await screen.findByText("Changes committed.")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Push" }));
    expect(await screen.findByText("Changes pushed.")).toBeInTheDocument();
  });

  it("renders file management and handles search tree download and delete flows", async () => {
    const openMock = vi.fn();
    Object.defineProperty(window, "open", { value: openMock, writable: true });
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/me")) {
        return Promise.resolve(jsonResponse(authUser));
      }
      if (url.endsWith("/workspaces")) {
        return Promise.resolve(jsonResponse([workspace]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/env-vars`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/agent/runs`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/files/tree`)) {
        return Promise.resolve(jsonResponse(fileTree));
      }
      if (url.includes(`/workspaces/${workspace.id}/files/search`)) {
        return Promise.resolve(
          jsonResponse(url.endsWith("q=README") ? [fileTree.children[1]] : []),
        );
      }
      if (
        url.endsWith(`/workspaces/${workspace.id}/files?path=README.md`) &&
        init?.method === "DELETE"
      ) {
        return Promise.resolve(jsonResponse({ ok: true }));
      }
      return fallbackResponse(url);
    });
    vi.stubGlobal("fetch", fetchMock);
    window.history.pushState({}, "", workspaceBase);

    render(<App />);

    await userEvent.click(await screen.findByRole("link", { name: "Files" }));
    expect(await screen.findByText("src")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Expand src" }));
    await userEvent.click(await screen.findByText("src/app.ts"));
    expect(screen.getByText("12 B")).toBeInTheDocument();

    const search = screen.getByPlaceholderText("Search files");
    await userEvent.type(search, "README");
    await userEvent.click(await screen.findByText("README.md"));
    await userEvent.click(screen.getByRole("button", { name: "Download" }));
    expect(openMock).toHaveBeenCalledWith(
      `http://localhost:8000/workspaces/${workspace.id}/files/download?path=README.md`,
      "_blank",
      "noopener",
    );

    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(screen.getByText("Confirm delete")).toBeInTheDocument();
    const deleteButtons = screen.getAllByRole("button", { name: "Delete" });
    await userEvent.click(deleteButtons[deleteButtons.length - 1]);

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        `http://localhost:8000/workspaces/${workspace.id}/files?path=README.md`,
        expect.objectContaining({ method: "DELETE" }),
      ),
    );
  });

  // Skipped since it was written (5b4d09f) and now also out of date: the one-shot
  // "Prompt" + "Run" composer it drives was replaced by the session-based agent tab
  // (SessionList + SessionThread + PromptComposer). Those flows are covered directly by
  // SessionThread.test.tsx, SessionList.test.tsx and RunHistory.test.tsx; re-enabling this
  // would mean writing a new end-to-end session test rather than repairing this one.
  it.skip("starts an agent run, renders streamed output, and stops it", async () => {
    vi.stubGlobal("WebSocket", MockWebSocket);
    Object.defineProperty(window, "WebSocket", {
      configurable: true,
      value: MockWebSocket,
      writable: true,
    });
    const run = {
      id: "68b44d9c-4c0a-4770-8c6a-a4a462d0528d",
      workspace_id: workspace.id,
      user_id: authUser.id,
      session_id: null,
      prompt: "Inspect files",
      status: "thinking",
      provider: "mock",
      model: "mock-agent",
      tokens_used: null,
      started_at: "2026-05-23T00:00:00Z",
      completed_at: null,
      error_message: null,
    };
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/me")) {
        return Promise.resolve(jsonResponse(authUser));
      }
      if (url.endsWith("/workspaces")) {
        return Promise.resolve(jsonResponse([workspace]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/env-vars`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/repo/status`)) {
        return Promise.resolve(
          jsonResponse({ cloned: true, branch: "main", is_clean: true, files: [] }),
        );
      }
      if (url.endsWith(`/workspaces/${workspace.id}/agent/runs`) && init?.method === "POST") {
        return Promise.resolve(jsonResponse(run));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/agent/runs`)) {
        return Promise.resolve(jsonResponse([run]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/agent/runs/${run.id}/stop`)) {
        return Promise.resolve(jsonResponse({ ...run, status: "stopped" }));
      }
      return fallbackResponse(url);
    });
    vi.stubGlobal("fetch", fetchMock);
    window.history.pushState({}, "", workspaceBase);

    render(<App />);

    await screen.findByText("AI Agent Control Room");
    await userEvent.type(screen.getByLabelText("Prompt"), "Inspect files");
    await userEvent.click(screen.getByRole("button", { name: "Run" }));

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        `http://localhost:8000/workspaces/${workspace.id}/agent/runs`,
        expect.objectContaining({ method: "POST" }),
      ),
    );
    await waitFor(() =>
      expect(
        MockWebSocket.instances.some((socket) =>
          socket.url.endsWith(`/workspaces/${workspace.id}/agent/runs/${run.id}/stream`),
        ),
      ).toBe(true),
    );
    const agentSocket = MockWebSocket.instances.find((socket) =>
      socket.url.endsWith(`/workspaces/${workspace.id}/agent/runs/${run.id}/stream`),
    );
    act(() => {
      agentSocket?.emit({
        id: "9f835690-6ac1-4bbf-a53f-68cde51f21e5",
        agent_run_id: run.id,
        event_type: "output_text",
        content: "Hello from agent",
        metadata: {},
        created_at: "2026-05-23T00:00:01Z",
      });
    });

    expect(await screen.findByText("Hello from agent")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(await screen.findAllByText("stopped")).not.toHaveLength(0);
  });

  it("creates and runs a confirmed custom command with streamed output", async () => {
    vi.stubGlobal("WebSocket", MockWebSocket);
    Object.defineProperty(window, "WebSocket", {
      configurable: true,
      value: MockWebSocket,
      writable: true,
    });
    const command = {
      id: "68b44d9c-4c0a-4770-8c6a-a4a462d0528d",
      workspace_id: workspace.id,
      name: "Tests",
      command: "pnpm test",
      description: "Run frontend tests",
      icon: null,
      hotkey: "T",
      requires_confirmation: true,
      created_at: "2026-05-25T00:00:00Z",
      updated_at: "2026-05-25T00:00:00Z",
    };
    const run = {
      id: "a4b5e02f-fb93-4e0f-acf5-d7a78dc34fee",
      custom_command_id: command.id,
      workspace_id: workspace.id,
      user_id: authUser.id,
      status: "running",
      exit_code: null,
      output: "",
      started_at: "2026-05-25T00:00:00Z",
      completed_at: null,
    };
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/me")) {
        return Promise.resolve(jsonResponse(authUser));
      }
      if (url.endsWith("/workspaces")) {
        return Promise.resolve(jsonResponse([workspace]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/env-vars`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/agent/runs`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/commands`) && init?.method === "POST") {
        return Promise.resolve(jsonResponse(command, true, 201));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/commands`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/commands/${command.id}/runs`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/commands/${command.id}/run`)) {
        return Promise.resolve(jsonResponse(run, true, 201));
      }
      return fallbackResponse(url);
    });
    vi.stubGlobal("fetch", fetchMock);
    window.history.pushState({}, "", workspaceBase);

    render(<App />);

    await userEvent.click(await screen.findByRole("link", { name: "Commands" }));
    await userEvent.click(await screen.findByRole("button", { name: "New command" }));
    await userEvent.type(screen.getByLabelText("Name"), "Tests");
    await userEvent.type(screen.getByLabelText("Command"), "pnpm test");
    await userEvent.type(screen.getByLabelText("Description"), "Run frontend tests");
    await userEvent.type(screen.getByLabelText("Hotkey"), "T");
    // Renamed in Epic 10: the flag is about intent ("ask me first"), not permission.
    await userEvent.click(screen.getByLabelText(/Ask me first/));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findAllByText("pnpm test")).not.toHaveLength(0);
    await userEvent.click(screen.getByRole("button", { name: "Run command" }));
    expect(screen.getByRole("heading", { name: "Confirm command" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Confirm run" }));

    await waitFor(() =>
      expect(
        MockWebSocket.instances.some((socket) =>
          socket.url.endsWith(`/workspaces/${workspace.id}/command-runs/${run.id}/stream`),
        ),
      ).toBe(true),
    );
    const commandSocket = MockWebSocket.instances.find((socket) =>
      socket.url.endsWith(`/workspaces/${workspace.id}/command-runs/${run.id}/stream`),
    );
    act(() => {
      commandSocket?.emit({ type: "output", content: "ok\n" });
      commandSocket?.emit({ type: "status", status: "completed", exit_code: 0 });
    });

    expect(await screen.findByText("ok")).toBeInTheDocument();
    expect(screen.getAllByText("completed")).not.toHaveLength(0);
  });

  it("opens the terminal tab and connects a websocket session", async () => {
    vi.stubGlobal("WebSocket", MockWebSocket);
    Object.defineProperty(window, "WebSocket", {
      configurable: true,
      value: MockWebSocket,
      writable: true,
    });
    Object.defineProperty(window, "ResizeObserver", {
      configurable: true,
      value: class {
        observe() {
          return undefined;
        }
        disconnect() {
          return undefined;
        }
      },
      writable: true,
    });
    const session = {
      id: "a4b5e02f-fb93-4e0f-acf5-d7a78dc34fee",
      workspace_id: workspace.id,
      user_id: authUser.id,
      name: "Terminal",
      pty_session_id: "execute-demo",
      status: "active",
      created_at: "2026-05-23T00:00:00Z",
      last_active_at: "2026-05-23T00:00:00Z",
    };
    const fetchMock = vi.fn((url: string) => {
      if (url.endsWith("/auth/me")) {
        return Promise.resolve(jsonResponse(authUser));
      }
      if (url.endsWith("/workspaces")) {
        return Promise.resolve(jsonResponse([workspace]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/agent/runs`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/env-vars`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/terminal/sessions`)) {
        return Promise.resolve(jsonResponse(session));
      }
      return fallbackResponse(url);
    });
    vi.stubGlobal("fetch", fetchMock);
    window.history.pushState({}, "", workspaceBase);

    render(<App />);

    await userEvent.click(await screen.findByRole("link", { name: "Terminal" }));

    await waitFor(() =>
      expect(
        MockWebSocket.instances.some((socket) =>
          socket.url.endsWith(`/workspaces/${workspace.id}/terminal/sessions/${session.id}`),
        ),
      ).toBe(true),
    );
    expect(
      MockWebSocket.instances.some(
        (socket) =>
          socket.url ===
          `ws://localhost:8000/workspaces/${workspace.id}/terminal/sessions/${session.id}`,
      ),
    ).toBe(true);
  });

  it("opens the editor tab and embeds code-server in an iframe", async () => {
    const editorUrl = "http://editor-a1b2c3d4e5f6.localhost:8001/?folder=/workspace/demo";
    const editorSession = {
      id: "0ea59c8a-698c-4ec1-84c7-1c40271760e7",
      workspace_id: workspace.id,
      user_id: authUser.id,
      url: editorUrl,
      prime_url: `${editorUrl}&__enigma_cap=grant-token`,
      status: "active",
      worktree_id: null,
      folder: "/workspace/demo",
      started_at: "2026-05-23T00:00:00Z",
      last_active_at: "2026-05-23T00:00:00Z",
    };
    const openSpy = vi.spyOn(window, "open").mockReturnValue({} as Window);
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/me")) {
        return Promise.resolve(jsonResponse(authUser));
      }
      if (url.endsWith("/workspaces")) {
        return Promise.resolve(jsonResponse([workspace]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/agent/runs`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/env-vars`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/editor/status`)) {
        return Promise.resolve(jsonResponse({ status: "inactive", session: null }));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/editor/start`) && init?.method === "POST") {
        return Promise.resolve(jsonResponse(editorSession));
      }
      return fallbackResponse(url);
    });
    vi.stubGlobal("fetch", fetchMock);
    window.history.pushState({}, "", workspaceBase);

    render(<App />);

    await userEvent.click(await screen.findByRole("link", { name: "Editor" }));
    expect(
      await screen.findByText("Editor is not running. Start it to open code-server here."),
    ).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Start editor" }));

    // The editor now lives inside the dashboard, so starting it must not open a tab at all.
    const frame = await screen.findByTitle("Demo editor");
    expect(frame).toHaveAttribute("src", `${editorUrl}&__enigma_cap=grant-token`);
    expect(openSpy).not.toHaveBeenCalled();
  });

  it("opens a new tab with the prime URL, not the bare alias URL", async () => {
    // The grant cookie is partitioned per top-level site, so a first-party tab has no cookie of
    // its own -- it must carry a grant or it lands on a 404.
    const editorUrl = "http://editor-a1b2c3d4e5f6.localhost:8001/?folder=/workspace/demo";
    const primeUrl = `${editorUrl}&__enigma_cap=grant-token`;
    const editorSession = {
      id: "0ea59c8a-698c-4ec1-84c7-1c40271760e7",
      workspace_id: workspace.id,
      user_id: authUser.id,
      url: editorUrl,
      prime_url: primeUrl,
      status: "active",
      worktree_id: null,
      folder: "/workspace/demo",
      started_at: "2026-05-23T00:00:00Z",
      last_active_at: "2026-05-23T00:00:00Z",
    };
    const openSpy = vi.spyOn(window, "open").mockReturnValue({} as Window);
    const fetchMock = vi.fn((url: string) => {
      if (url.endsWith("/auth/me")) {
        return Promise.resolve(jsonResponse(authUser));
      }
      if (url.endsWith("/workspaces")) {
        return Promise.resolve(jsonResponse([workspace]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/agent/runs`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/env-vars`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/editor/status`)) {
        return Promise.resolve(jsonResponse({ status: "active", session: editorSession }));
      }
      return fallbackResponse(url);
    });
    vi.stubGlobal("fetch", fetchMock);
    window.history.pushState({}, "", workspaceBase);

    render(<App />);

    await userEvent.click(await screen.findByRole("link", { name: "Editor" }));
    await userEvent.click(await screen.findByRole("button", { name: "Open new tab" }));

    expect(openSpy).toHaveBeenCalledWith(primeUrl, "_blank", "noopener,noreferrer");
  });

  it("shows a fallback code-server link when the popup is blocked", async () => {
    const editorUrl = "http://editor-a1b2c3d4e5f6.localhost:8001/?folder=/workspace/demo";
    const primeUrl = `${editorUrl}&__enigma_cap=grant-token`;
    const editorSession = {
      id: "0ea59c8a-698c-4ec1-84c7-1c40271760e7",
      workspace_id: workspace.id,
      user_id: authUser.id,
      url: editorUrl,
      prime_url: primeUrl,
      status: "active",
      worktree_id: null,
      folder: "/workspace/demo",
      started_at: "2026-05-23T00:00:00Z",
      last_active_at: "2026-05-23T00:00:00Z",
    };
    vi.spyOn(window, "open").mockReturnValue(null);
    const fetchMock = vi.fn((url: string) => {
      if (url.endsWith("/auth/me")) {
        return Promise.resolve(jsonResponse(authUser));
      }
      if (url.endsWith("/workspaces")) {
        return Promise.resolve(jsonResponse([workspace]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/agent/runs`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/env-vars`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/editor/status`)) {
        return Promise.resolve(jsonResponse({ status: "active", session: editorSession }));
      }
      return fallbackResponse(url);
    });
    vi.stubGlobal("fetch", fetchMock);
    window.history.pushState({}, "", workspaceBase);

    render(<App />);

    await userEvent.click(await screen.findByRole("link", { name: "Editor" }));
    await userEvent.click(await screen.findByRole("button", { name: "Open new tab" }));

    expect(await screen.findByRole("link", { name: "Continue to code-server" })).toHaveAttribute(
      "href",
      primeUrl,
    );
  });

  it("shows editor failure state and can restart", async () => {
    const editorUrl = "http://editor-a1b2c3d4e5f6.localhost:8001/?folder=/workspace/demo";
    const failedSession = {
      id: "0ea59c8a-698c-4ec1-84c7-1c40271760e7",
      workspace_id: workspace.id,
      user_id: authUser.id,
      url: editorUrl,
      prime_url: "",
      status: "error",
      worktree_id: null,
      folder: "/workspace/demo",
      started_at: "2026-05-23T00:00:00Z",
      last_active_at: "2026-05-23T00:00:00Z",
    };
    const activeSession = {
      ...failedSession,
      status: "active",
      prime_url: `${editorUrl}&__enigma_cap=grant-token`,
    };
    const openSpy = vi.spyOn(window, "open").mockReturnValue({} as Window);
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/me")) {
        return Promise.resolve(jsonResponse(authUser));
      }
      if (url.endsWith("/workspaces")) {
        return Promise.resolve(jsonResponse([workspace]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/agent/runs`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/env-vars`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/editor/status`)) {
        return Promise.resolve(jsonResponse({ status: "error", session: failedSession }));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/editor/stop`) && init?.method === "POST") {
        return Promise.resolve(jsonResponse({ ...failedSession, status: "stopped" }));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/editor/start`) && init?.method === "POST") {
        return Promise.resolve(jsonResponse(activeSession));
      }
      return fallbackResponse(url);
    });
    vi.stubGlobal("fetch", fetchMock);
    window.history.pushState({}, "", workspaceBase);

    render(<App />);

    await userEvent.click(await screen.findByRole("link", { name: "Editor" }));
    expect(await screen.findByText("Editor session is unavailable.")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Restart" }));

    expect(await screen.findByTitle("Demo editor")).toHaveAttribute(
      "src",
      `${editorUrl}&__enigma_cap=grant-token`,
    );
    expect(openSpy).not.toHaveBeenCalled();
  });

  it("opens the preview tab, shows a running service, and controls the iframe", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    const publicUrl = "http://signed-capability.localhost:8001/";
    const serviceId = "6f9d15db-19e2-4c04-95ad-a4e4508ef80d";
    let currentService = {
      id: serviceId,
      workspace_id: workspace.id,
      custom_command_id: "cmd-web",
      name: "Web",
      role: "dev",
      kind: "service",
      command: "pnpm dev",
      port: 5173,
      status: "running",
      desired: true,
      worktree_id: null,
      branch: "main",
      last_error: null,
      exit_code: null,
      started_at: "2026-05-25T00:00:00Z",
      last_seen_at: "2026-05-25T00:00:00Z",
      preview_session_id: "prev-1",
      public_url: publicUrl as string | null,
      health_status: "healthy" as string,
      health_checked_at: "2026-05-25T00:00:00Z" as string | null,
      health_path: "/healthz",
      is_entry_point: true,
    };
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/me")) {
        return Promise.resolve(jsonResponse(authUser));
      }
      if (url.endsWith("/workspaces")) {
        return Promise.resolve(jsonResponse([workspace]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/agent/runs`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/env-vars`)) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.endsWith(`/workspaces/${workspace.id}/services/ensure`) && init?.method === "POST") {
        return Promise.resolve(
          jsonResponse({
            services: [currentService],
            environment: { status: "idle", message: null },
            limit: 4,
          }),
        );
      }
      if (url.includes(`/workspaces/${workspace.id}/preview/composition`)) {
        return Promise.resolve(
          jsonResponse({
            workspace_id: workspace.id,
            preview_alias_enabled: false,
            proxy_base_url: "http://localhost:8001",
            entry_point_service_id: currentService.is_entry_point ? currentService.id : null,
            services: [
              {
                service_id: currentService.id,
                custom_command_id: currentService.custom_command_id,
                name: currentService.name,
                role: currentService.role,
                kind: currentService.kind,
                port: currentService.port,
                status: currentService.status,
                health_status: currentService.health_status,
                health_checked_at: currentService.health_checked_at,
                is_entry_point: currentService.is_entry_point,
                entry_point_source: "explicit",
                branch: currentService.branch,
                worktree_id: currentService.worktree_id,
                preview_session_id: currentService.preview_session_id,
                capability_url: currentService.public_url,
                capability_url_rotates: true,
                alias: null,
                alias_url: null,
                alias_prime_url: null,
                localhost_url: currentService.port
                  ? `http://127.0.0.1:${currentService.port}`
                  : null,
                diagnoses: [],
              },
            ],
            advisories: [],
          }),
        );
      }
      if (
        url.endsWith(`/workspaces/${workspace.id}/services/${serviceId}/stop`) &&
        init?.method === "POST"
      ) {
        currentService = { ...currentService, status: "stopped", public_url: null };
        return Promise.resolve(jsonResponse({ service: currentService, warning: null }));
      }
      return fallbackResponse(url);
    });
    vi.stubGlobal("fetch", fetchMock);
    window.history.pushState({}, "", workspaceBase);

    render(<App />);

    await userEvent.click(await screen.findByRole("link", { name: "Preview" }));

    // The running service auto-opens once the poll finds it.
    const frame = await screen.findByTitle("Web preview");
    expect(frame).toHaveAttribute("src", publicUrl);

    // Epic 13: the entry-point card (its own "Copy app URL" button, distinct from
    // ServiceRow's "Copy URL") and the healthy badge -- rendered once in the entry-point
    // card and once in the service row below it.
    expect(await screen.findByRole("button", { name: "Copy app URL" })).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getAllByText("Healthy").length).toBeGreaterThan(0);
    });

    await userEvent.click(screen.getByRole("button", { name: "Mobile" }));
    expect(frame).toHaveClass("max-w-[390px]");

    await userEvent.click(screen.getByRole("button", { name: "Copy URL" }));
    expect(writeText).toHaveBeenCalledWith(publicUrl);

    await userEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(await screen.findByText(/Preview: 0\/1 running/)).toBeInTheDocument();
  });

  // --- first-run LLM setup gate ------------------------------------------------------------
  // `HomeRoute` and `AdaptiveDashboardRoute` hand-roll their auth check instead of going
  // through `PrivateRoute`, so the gate has to be applied to each of them separately. These
  // are the regression tests for exactly that bypass.

  function stubUnconfigured(
    overrides: (url: string) => ReturnType<typeof jsonResponse> | undefined = () => undefined,
  ) {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        const handled = overrides(url);
        if (handled) return Promise.resolve(handled);
        if (url.endsWith("/auth/me")) {
          return Promise.resolve(jsonResponse(authUser));
        }
        if (url.endsWith("/platform/llm-settings/status")) {
          return Promise.resolve(
            jsonResponse({ configured: false, source: null, base_url: null, model: null }),
          );
        }
        if (url.endsWith("/workspaces")) {
          return Promise.resolve(jsonResponse([workspace]));
        }
        return fallbackResponse(url);
      }),
    );
  }

  it("sends an authenticated user to setup while no LLM is configured", async () => {
    window.history.pushState({}, "", "/");
    stubUnconfigured();

    render(<App />);

    expect(
      await screen.findByRole("heading", { name: "Connect a language model" }),
    ).toBeInTheDocument();
    expect(window.location.pathname).toBe("/setup");
  });

  it("gates the workspace dashboard too, not just PrivateRoute pages", async () => {
    window.history.pushState({}, "", workspaceBase);
    stubUnconfigured();

    render(<App />);

    expect(
      await screen.findByRole("heading", { name: "Connect a language model" }),
    ).toBeInTheDocument();
    expect(window.location.pathname).toBe("/setup");
  });

  it("never redirects the setup page itself", async () => {
    window.history.pushState({}, "", "/setup");
    stubUnconfigured();

    render(<App />);

    expect(
      await screen.findByRole("heading", { name: "Connect a language model" }),
    ).toBeInTheDocument();
    expect(window.location.pathname).toBe("/setup");
  });

  it("keeps the app reachable after skipping setup", async () => {
    window.history.pushState({}, "", "/");
    stubUnconfigured();

    render(<App />);

    await userEvent.click(await screen.findByRole("button", { name: "Skip for now" }));

    expect(
      await screen.findByRole("heading", { name: "Dashboard", level: 1 }),
    ).toBeInTheDocument();
    expect(window.location.pathname).toBe("/");
    expect(window.localStorage.getItem("enigma.llmSetupSkipped")).toBe("1");
  });

  it("shows a non-owner an explanation rather than a form they cannot use", async () => {
    window.history.pushState({}, "", "/");
    stubUnconfigured((url) =>
      url.endsWith("/auth/me")
        ? jsonResponse({ ...authUser, role: "viewer" })
        : undefined,
    );

    render(<App />);

    expect(
      await screen.findByRole("heading", { name: /Enigma isn.t set up yet/ }),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText("Base URL")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Continue to Enigma" })).toBeInTheDocument();
  });

  it("does not block the app when the status endpoint fails", async () => {
    window.history.pushState({}, "", "/");
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/auth/me")) {
          return Promise.resolve(jsonResponse(authUser));
        }
        if (url.endsWith("/platform/llm-settings/status")) {
          return Promise.resolve(jsonResponse({ detail: "boom" }, false, 500));
        }
        return fallbackResponse(url);
      }),
    );

    render(<App />);

    // Fails open: the gate is UX only, the backend is what refuses an unconfigured run.
    expect(
      await screen.findByRole("heading", { name: "Dashboard", level: 1 }),
    ).toBeInTheDocument();
    expect(window.location.pathname).toBe("/");
  });

  it("renders the global settings page for an authenticated user", async () => {
    window.history.pushState({}, "", "/settings");
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/auth/me")) {
          return Promise.resolve(jsonResponse(authUser));
        }
        if (url.endsWith("/platform/llm-settings")) {
          return Promise.resolve(
            jsonResponse({
              base_url: "http://llm.example/v1",
              model: "test-model",
              has_api_key: true,
              masked_api_key: "********",
              source: "database",
              updated_at: "2026-09-11T00:00:00Z",
            }),
          );
        }
        return fallbackResponse(url);
      }),
    );

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Settings" })).toBeInTheDocument();
    expect(await screen.findByLabelText("Base URL")).toHaveValue("http://llm.example/v1");
  });
});
