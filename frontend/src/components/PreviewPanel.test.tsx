import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PreviewPanel } from "./PreviewPanel";
import type { WorkspaceResponse } from "../lib/api";

vi.mock("../auth/permissions", () => ({
  usePermissions: () => ({ can: () => true }),
}));

const WORKSPACE_ID = "11111111-1111-4111-8111-111111111111";
const workspace = { id: WORKSPACE_ID, name: "Demo", slug: "demo" } as WorkspaceResponse;

function service(id: string, name: string, role: string, port: number, running = true) {
  return {
    id,
    workspace_id: WORKSPACE_ID,
    custom_command_id: `cmd-${id}`,
    name,
    role,
    kind: "service",
    command: null,
    port,
    status: running ? "running" : "stopped",
    desired: running,
    worktree_id: null,
    branch: null,
    last_error: null,
    exit_code: null,
    started_at: null,
    last_seen_at: null,
    preview_session_id: null,
    public_url: running ? `https://${id}.preview.example/` : null,
    health_status: "unknown",
    health_checked_at: null,
    health_path: null,
    is_entry_point: false,
  };
}

type Row = ReturnType<typeof service>;

function stubPreview(services: Row[], entryPointId: string | null, classes: Record<string, string>) {
  const composition = {
    workspace_id: WORKSPACE_ID,
    proxy_base_url: "https://preview.example",
    entry_point_service_id: entryPointId,
    services: services.map((row) => ({
      service_id: row.id,
      custom_command_id: row.custom_command_id,
      name: row.name,
      role: row.role,
      kind: row.kind,
      port: row.port,
      status: row.status,
      health_status: "unknown",
      health_checked_at: null,
      is_entry_point: row.id === entryPointId,
      entry_point_source: "inferred",
      branch: null,
      worktree_id: null,
      preview_session_id: null,
      capability_url: row.public_url,
      capability_url_rotates: true,
      localhost_url: null,
      service_class: classes[row.id] ?? "other",
    })),
  };
  const mock = vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    const body = url.includes("/preview/composition")
      ? composition
      : { services, environment: null, limit: null };
    return Promise.resolve({
      ok: true,
      status: 200,
      headers: new Headers(),
      json: () => Promise.resolve(body),
      text: () => Promise.resolve(JSON.stringify(body)),
    } as Response);
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

afterEach(() => {
  window.localStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("PreviewPanel auto-select", () => {
  it("opens the entry point, not the database listed before it", async () => {
    stubPreview(
      [service("pg", "Postgres", "custom", 5432), service("app", "App", "dev", 8000)],
      "app",
      { app: "api" },
    );

    render(<PreviewPanel workspace={workspace} onStatusChange={vi.fn()} />);

    expect(await screen.findByTitle("App preview")).toHaveAttribute(
      "src",
      "https://app.preview.example/",
    );
    expect(screen.queryByTitle("Postgres preview")).not.toBeInTheDocument();
  });

  it("opens nothing while only a support service runs", async () => {
    const fetchMock = stubPreview(
      [service("pg", "Postgres", "custom", 5432), service("app", "App", "dev", 8000, false)],
      "app",
      {},
    );

    render(<PreviewPanel workspace={workspace} onStatusChange={vi.fn()} />);

    await screen.findAllByText("Postgres");
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/preview/composition"))).toBe(
        true,
      ),
    );
    // Let the composition land before asserting that it selected nothing.
    await screen.findByRole("button", { name: "Open app" });
    expect(document.querySelector("iframe")).toBeNull();
  });

  it("shows the service a person opens instead", async () => {
    stubPreview(
      [service("docs", "Docs", "custom", 3000), service("app", "App", "dev", 8000)],
      "app",
      { docs: "web", app: "api" },
    );

    render(<PreviewPanel workspace={workspace} onStatusChange={vi.fn()} />);
    await screen.findByTitle("App preview");

    await userEvent.click(screen.getByRole("button", { name: "Open" }));

    expect(await screen.findByTitle("Docs preview")).toHaveAttribute(
      "src",
      "https://docs.preview.example/",
    );
  });
});
