import { describe, expect, it } from "vitest";

import type {
  ComposedServiceResponse,
  PreviewCompositionResponse,
  WorkspaceServiceResponse,
} from "../../lib/api";
import { chooseAutoSelection } from "./autoSelect";

function service(overrides: Partial<WorkspaceServiceResponse>): WorkspaceServiceResponse {
  return {
    id: "svc",
    workspace_id: "ws",
    custom_command_id: null,
    name: "Service",
    role: "dev",
    kind: "service",
    command: null,
    port: 8000,
    status: "running",
    desired: true,
    worktree_id: null,
    branch: null,
    last_error: null,
    exit_code: null,
    started_at: null,
    last_seen_at: null,
    preview_session_id: null,
    public_url: "https://preview.example/",
    health_status: "unknown",
    health_checked_at: null,
    health_path: null,
    is_entry_point: false,
    ...overrides,
  };
}

function composed(
  row: WorkspaceServiceResponse,
  overrides: Partial<ComposedServiceResponse> = {},
): ComposedServiceResponse {
  return {
    service_id: row.id,
    custom_command_id: row.custom_command_id,
    name: row.name,
    role: row.role,
    kind: row.kind,
    port: row.port,
    status: row.status,
    health_status: "unknown",
    health_checked_at: null,
    is_entry_point: false,
    entry_point_source: "inferred",
    branch: null,
    worktree_id: null,
    preview_session_id: null,
    capability_url: row.public_url,
    capability_url_rotates: true,
    localhost_url: null,
    service_class: "other",
    ...overrides,
  };
}

function composition(
  services: ComposedServiceResponse[],
  entryPointId: string | null,
): PreviewCompositionResponse {
  return {
    workspace_id: "ws",
    proxy_base_url: "https://preview.example",
    entry_point_service_id: entryPointId,
    services,
  };
}

const POSTGRES = service({ id: "pg", name: "Postgres", role: "custom", port: 5432 });
const APP = service({ id: "app", name: "App", role: "dev", port: 8000 });
const APP_STARTING = { ...APP, status: "starting", public_url: null } as WorkspaceServiceResponse;
const DOCS = service({ id: "docs", name: "Docs", role: "custom", port: 3000 });

describe("chooseAutoSelection", () => {
  it("waits for the composition before choosing anything", () => {
    expect(chooseAutoSelection([APP], null, "none")).toBeNull();
  });

  it("selects the running entry point", () => {
    const view = composition([composed(POSTGRES), composed(APP)], "app");
    expect(chooseAutoSelection([POSTGRES, APP], view, "none")).toEqual({
      serviceId: "app",
      source: "entry",
    });
  });

  it("never selects a support service that is not known to speak HTTP", () => {
    const view = composition([composed(POSTGRES), composed(APP_STARTING)], "app");
    expect(chooseAutoSelection([POSTGRES, APP_STARTING], view, "none")).toBeNull();
  });

  it("does not take a support service as the entry point just because it is the only one up", () => {
    // The backend infers "the only running service" as the entry point.
    const view = composition([composed(POSTGRES)], "pg");
    expect(chooseAutoSelection([POSTGRES], view, "none")).toBeNull();
  });

  it("honours an explicit entry point whatever it looks like", () => {
    const view = composition(
      [composed(POSTGRES, { is_entry_point: true, entry_point_source: "explicit" })],
      "pg",
    );
    expect(chooseAutoSelection([POSTGRES], view, "none")).toEqual({
      serviceId: "pg",
      source: "entry",
    });
  });

  it("falls back to another HTTP service while the entry point is down", () => {
    const view = composition(
      [composed(POSTGRES), composed(DOCS, { service_class: "web" }), composed(APP_STARTING)],
      "app",
    );
    expect(chooseAutoSelection([POSTGRES, DOCS, APP_STARTING], view, "none")).toEqual({
      serviceId: "docs",
      source: "fallback",
    });
  });

  it("moves from a fallback to the entry point once it runs", () => {
    const view = composition([composed(DOCS, { service_class: "web" }), composed(APP)], "app");
    expect(chooseAutoSelection([DOCS, APP], view, "fallback")).toEqual({
      serviceId: "app",
      source: "entry",
    });
  });

  it("keeps a fallback while the entry point is still down", () => {
    const view = composition(
      [composed(DOCS, { service_class: "web" }), composed(APP_STARTING)],
      "app",
    );
    expect(chooseAutoSelection([DOCS, APP_STARTING], view, "fallback")).toBeNull();
  });

  it.each(["manual", "entry"] as const)("never overrides a %s selection", (source) => {
    const view = composition([composed(DOCS, { service_class: "web" }), composed(APP)], "app");
    expect(chooseAutoSelection([DOCS, APP], view, source)).toBeNull();
  });
});
