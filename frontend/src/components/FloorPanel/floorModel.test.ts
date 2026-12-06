import { describe, expect, it } from "vitest";

import type {
  AgentFloorResponse,
  AgentFloorRun,
  AgentRequestResponse,
} from "../../lib/api";
import { buildFloor, floorSummary, lastToolCall, type FloorModel, type StationId } from "./floorModel";

function run(id: string, role: AgentFloorRun["role"], status: AgentFloorRun["status"]): AgentFloorRun {
  return { id, role, status, started_at: "2026-12-05T10:00:00Z", completed_at: null };
}

function request(overrides: Partial<AgentRequestResponse> = {}): AgentRequestResponse {
  return {
    id: "req-1",
    workspace_id: "w1",
    session_id: "s1",
    from_run_id: "run-asker",
    from_role: "developer",
    to_role: "devops",
    need: "Redis on 127.0.0.1:6379",
    status: "pending",
    result: null,
    handler_run_id: null,
    answer_run_id: null,
    created_at: "2026-12-05T10:01:00Z",
    resolved_at: null,
    answered_at: null,
    ...overrides,
  };
}

function floor(overrides: Partial<AgentFloorResponse> = {}): AgentFloorResponse {
  return { session_id: "s1", runs: [], requests: [], verification: null, probes_count: 0, ...overrides };
}

function station(model: FloorModel, id: StationId) {
  const found = model.stations.find((item) => item.id === id);
  if (!found) throw new Error(`no station ${id}`);
  return found;
}

function links(model: FloorModel) {
  return model.links.map((link) => [link.kind, link.from, link.to, link.active]);
}

describe("buildFloor: stations", () => {
  it("draws the orchestrator and the five roles, all idle on an empty floor", () => {
    const model = buildFloor(floor(), null);

    expect(model.stations.map((item) => item.id)).toEqual([
      "orchestrator",
      "developer",
      "devops",
      "qa",
      "reviewer",
      "architect",
    ]);
    expect(model.stations.every((item) => item.state === "idle")).toBe(true);
    expect(station(model, "developer").detail).toBe("No run yet");
    expect(station(model, "developer").runId).toBeNull();
    expect(model.links).toEqual([]);
  });

  it("shows a working role with its last tool call and links to its run", () => {
    const model = buildFloor(
      floor({ runs: [run("r1", "developer", "completed"), run("r2", "developer", "executing")] }),
      "read_file",
    );

    const developer = station(model, "developer");
    expect(developer.state).toBe("working");
    expect(developer.detail).toBe("Last tool: read_file");
    expect(developer.runId).toBe("r2");
    expect(station(model, "devops").detail).toBe("No run yet");
  });

  it("says a working role is thinking before its first tool call", () => {
    const model = buildFloor(floor({ runs: [run("r1", "qa", "thinking")] }), null);

    expect(station(model, "qa").detail).toBe("Working");
  });

  it("shows an idle role with how its last run ended", () => {
    const model = buildFloor(floor({ runs: [run("r1", "devops", "error")] }), "read_file");

    const devops = station(model, "devops");
    expect(devops.state).toBe("idle");
    expect(devops.detail).toBe("Last run: error");
    expect(devops.runId).toBe("r1");
  });

  it("shows the asker waiting while its request is open", () => {
    const model = buildFloor(
      floor({ runs: [run("run-asker", "developer", "completed")], requests: [request()] }),
      null,
    );

    const developer = station(model, "developer");
    expect(developer.state).toBe("waiting");
    expect(developer.detail).toBe("Waiting for devops");
    expect(station(model, "orchestrator").state).toBe("working");
    expect(station(model, "orchestrator").detail).toBe("Routing to devops");
  });

  it("shows the orchestrator verifying, then waiting for a person", () => {
    const verification = {
      id: "v1",
      status: "testing" as const,
      source_agent_run_id: "r1",
      reviewer_run_id: null,
      evidence: [],
    };
    const testing = buildFloor(floor({ verification }), null);
    const review = buildFloor(floor({ verification: { ...verification, status: "review" } }), null);

    expect(station(testing, "orchestrator").state).toBe("working");
    expect(station(testing, "orchestrator").detail).toBe("Verification: testing");
    expect(station(testing, "orchestrator").verificationId).toBe("v1");
    expect(station(review, "orchestrator").state).toBe("waiting");
    expect(station(review, "orchestrator").detail).toBe("Waiting for a person's review");
  });

  it("puts artifacts on the stations as markers, never their content", () => {
    const model = buildFloor(
      floor({
        probes_count: 9,
        verification: {
          id: "v1",
          status: "review",
          source_agent_run_id: "r1",
          reviewer_run_id: null,
          evidence: [
            { kind: "test", status: "failed", agent_run_id: null },
            { kind: "fix", status: "passed", agent_run_id: "r3" },
            { kind: "test", status: "passed", agent_run_id: null },
            { kind: "observation", status: "passed", agent_run_id: null },
            { kind: "review", status: "failed", agent_run_id: "r4" },
          ],
        },
      }),
      null,
    );

    expect(station(model, "qa").markers).toEqual(["9 probes"]);
    // The newest evidence of each kind.
    expect(station(model, "orchestrator").markers).toEqual(["test passed", "observation passed"]);
    expect(station(model, "reviewer").markers).toEqual(["review failed"]);
    expect(station(model, "developer").markers).toEqual(["fix passed"]);
  });
});

describe("buildFloor: a request's hops", () => {
  it("pending: the ask travels from the asker to the orchestrator", () => {
    const model = buildFloor(floor({ requests: [request()] }), null);

    expect(links(model)).toEqual([["ask", "developer", "orchestrator", true]]);
    expect(model.links[0].label).toBe("Redis on 127.0.0.1:6379");
    expect(model.links[0].requestId).toBe("req-1");
  });

  it("running: the orchestrator has handed it to the handler", () => {
    const model = buildFloor(
      floor({ requests: [request({ status: "running", handler_run_id: "run-handler" })] }),
      null,
    );

    expect(links(model)).toEqual([
      ["ask", "developer", "orchestrator", false],
      ["route", "orchestrator", "devops", true],
    ]);
  });

  it("settled: the answer travels back until it is delivered", () => {
    const settled = request({
      status: "fulfilled",
      handler_run_id: "run-handler",
      result: "Redis is listening",
      resolved_at: "2026-12-05T10:03:00Z",
    });
    const travelling = buildFloor(floor({ requests: [settled] }), null);
    const delivered = buildFloor(
      floor({
        requests: [{ ...settled, answer_run_id: "run-answer", answered_at: "2026-12-05T10:03:05Z" }],
      }),
      null,
    );

    expect(links(travelling)).toEqual([
      ["ask", "developer", "orchestrator", false],
      ["route", "orchestrator", "devops", false],
      ["result", "devops", "orchestrator", true],
      ["answer", "orchestrator", "developer", true],
    ]);
    // One label per request: once settled it leads with how the request ended.
    expect(travelling.links.map((link) => link.label)).toEqual([
      "fulfilled: Redis on 127.0.0.1:6379",
      "",
      "",
      "",
    ]);
    expect(links(delivered).map((link) => link[3])).toEqual([false, false, false, false]);
  });

  it("a request refused before a handler started never reached the handler", () => {
    const refused = request({ status: "failed", result: "The budget is spent." });

    expect(links(buildFloor(floor({ requests: [refused] }), null))).toEqual([
      ["ask", "developer", "orchestrator", false],
      ["answer", "orchestrator", "developer", true],
    ]);
  });

  it("removes characters that hide or reorder an agent's text", () => {
    const model = buildFloor(
      floor({ requests: [request({ need: "Redis\u202E on \u200B6379\u0007" })] }),
      null,
    );

    expect(model.links[0].label).toBe("Redis on 6379");
  });

  it("draws only the newest request and cuts a long need", () => {
    const model = buildFloor(
      floor({
        requests: [
          request({ id: "new", need: "x".repeat(200) }),
          request({ id: "old", status: "failed", to_role: "qa" }),
        ],
      }),
      null,
    );

    expect(model.links.map((link) => link.requestId)).toEqual(["new"]);
    expect(model.links[0].label).toHaveLength(61);
    expect(model.links[0].label.endsWith("…")).toBe(true);
  });

  it("ignores a request to a role that has no station", () => {
    const model = buildFloor(floor({ requests: [request({ to_role: "root" })] }), null);

    expect(model.links).toEqual([]);
  });

  it("routes a question to the architect's station", () => {
    const model = buildFloor(
      floor({
        requests: [
          request({ to_role: "architect", status: "running", handler_run_id: "run-handler" }),
        ],
      }),
      null,
    );

    expect(links(model)).toEqual([
      ["ask", "developer", "orchestrator", false],
      ["route", "orchestrator", "architect", true],
    ]);
  });
});

describe("buildFloor: the verification loop's lines", () => {
  const base = { id: "v1", source_agent_run_id: "r1", reviewer_run_id: null, evidence: [] };

  it("reviewing: a line to the reviewer", () => {
    const model = buildFloor(floor({ verification: { ...base, status: "reviewing" } }), null);

    expect(links(model)).toEqual([["review", "orchestrator", "reviewer", true]]);
  });

  it("fixing: a line to the developer", () => {
    const model = buildFloor(floor({ verification: { ...base, status: "fixing" } }), null);

    expect(links(model)).toEqual([["fix", "orchestrator", "developer", true]]);
  });

  it("no line once the run waits at the gate", () => {
    const model = buildFloor(floor({ verification: { ...base, status: "review" } }), null);

    expect(model.links).toEqual([]);
  });
});

describe("lastToolCall", () => {
  const event = (event_type: string, content: string, metadata: Record<string, unknown> = {}) => ({
    id: content,
    agent_run_id: "r1",
    event_type: event_type as "tool_call",
    content,
    metadata,
    tool_call_id: null,
    created_at: "2026-12-05T10:00:00Z",
  });

  it("names the tool of the newest tool call", () => {
    const events = [
      event("tool_call", "list files", { tool: "list_files" }),
      event("tool_result", "ok", { tool: "list_files" }),
      event("tool_call", "Reading server.py", { tool: "read_file" }),
      event("output_text", "done"),
    ];

    expect(lastToolCall(events)).toBe("read_file");
  });

  it("falls back to the event's text, cut short", () => {
    expect(lastToolCall([event("tool_call", "y".repeat(100))])).toBe(`${"y".repeat(40)}…`);
    // Cut by code point: an emoji is never split into a lone surrogate.
    expect(lastToolCall([event("tool_call", "😀".repeat(41))])).toBe(`${"😀".repeat(40)}…`);
    expect(lastToolCall([])).toBeNull();
  });
});

describe("floorSummary", () => {
  const station = (id: StationId, label: string, state: "idle" | "working" | "waiting", detail: string) => ({
    id,
    label,
    state,
    detail,
    runId: null,
    verificationId: null,
    markers: [],
  });

  it("says who is working and who waits for whom, and leaves idle roles out", () => {
    const model: FloorModel = {
      stations: [
        station("developer", "Developer", "waiting", "Waiting for qa"),
        station("qa", "QA", "working", "Last tool: read_file"),
        station("reviewer", "Reviewer", "idle", "Last run: completed"),
      ],
      links: [],
    };
    expect(floorSummary(model)).toBe("Developer: waiting for qa. QA is working.");
  });

  it("says so when nobody is working", () => {
    expect(floorSummary({ stations: [], links: [] })).toBe("Nobody is working.");
  });
});
