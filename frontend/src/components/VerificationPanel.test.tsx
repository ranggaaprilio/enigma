import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { VerificationPanel } from "./VerificationPanel";
import type {
  VerificationRunDetailResponse,
  VerificationRunResponse,
  WorkspaceResponse,
} from "../lib/api";

const permissions = vi.hoisted(() => ({ allowed: true }));
vi.mock("../auth/permissions", () => ({
  usePermissions: () => ({ can: () => permissions.allowed }),
}));

const WORKSPACE_ID = "11111111-1111-4111-8111-111111111111";
const BASE = `/workspaces/${WORKSPACE_ID}/verification/runs`;

const workspace = {
  id: WORKSPACE_ID,
  owner_id: "22222222-2222-4222-8222-222222222222",
  name: "Demo",
  slug: "demo",
  status: "ready",
} as WorkspaceResponse;

function run(overrides: Partial<VerificationRunResponse> = {}): VerificationRunResponse {
  return {
    id: "r1",
    workspace_id: WORKSPACE_ID,
    plan_ref: "specs/001-login/plan.md",
    status: "review",
    source_agent_run_id: null,
    created_at: "2026-11-26T00:00:00Z",
    updated_at: "2026-11-26T00:01:00Z",
    ...overrides,
  };
}

function detail(overrides: Partial<VerificationRunDetailResponse> = {}): VerificationRunDetailResponse {
  return {
    ...run(),
    evidence: [
      {
        id: "e1",
        kind: "test",
        status: "failed",
        detail: { exit_code: 1, command: "pytest -q" },
        path: null,
        created_at: "2026-11-26T00:00:10Z",
      },
      {
        id: "e2",
        kind: "observation",
        status: "passed",
        detail: {
          port: 5173,
          url: "https://preview.example/app",
          description: "Login page renders",
          snapshot: null,
          screenshot: "screens/r1.png",
        },
        path: "screens/r1.png",
        created_at: "2026-11-26T00:00:20Z",
      },
    ],
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status < 400,
    status,
    headers: new Headers(),
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(JSON.stringify(body)),
  } as Response;
}

type Handler = (url: string, init?: RequestInit) => Response | undefined;

function stubFetch(handler: Handler) {
  const mock = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
    Promise.resolve(handler(String(input), init) ?? jsonResponse({ detail: "unexpected" }, 500)),
  );
  vi.stubGlobal("fetch", mock);
  return mock;
}

afterEach(() => {
  permissions.allowed = true;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("VerificationPanel", () => {
  it("opens on the run it was given rather than the newest one", async () => {
    const fetchMock = stubFetch((url) => {
      if (url.endsWith(`${BASE}?limit=100`))
        return jsonResponse([run({ id: "r2", plan_ref: "newest" }), run()]);
      if (url.endsWith(`${BASE}/r1`)) return jsonResponse(detail());
      if (url.endsWith(`${BASE}/r2`)) return jsonResponse(detail({ id: "r2", plan_ref: "newest" }));
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} initialRunId="r1" />);

    const evidence = await screen.findByRole("region", { name: "Evidence" });
    expect(within(evidence).getByText("pytest -q")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith(`${BASE}/r2`))).toBe(false);
  });

  it("lists runs and shows the selected run's test and observation evidence", async () => {
    stubFetch((url) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run()]);
      if (url.endsWith(`${BASE}/r1`)) return jsonResponse(detail());
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} />);

    expect((await screen.findAllByText("specs/001-login/plan.md")).length).toBeGreaterThan(0);
    const evidence = await screen.findByRole("region", { name: "Evidence" });
    expect(within(evidence).getByText("pytest -q")).toBeInTheDocument();
    expect(within(evidence).getByText("Exit code 1")).toBeInTheDocument();
    expect(within(evidence).getByText("Login page renders")).toBeInTheDocument();
    expect(within(evidence).getByRole("link", { name: "https://preview.example/app" })).toHaveAttribute(
      "href",
      "https://preview.example/app",
    );
    // The old placeholder reference is no longer shown: the image (or why there is none) is.
    expect(within(evidence).queryByText("screens/r1.png")).not.toBeInTheDocument();
  });

  it("shows an empty state when there are no runs", async () => {
    stubFetch((url) => (url.endsWith(`${BASE}?limit=100`) ? jsonResponse([]) : undefined));

    render(<VerificationPanel workspace={workspace} />);

    expect(await screen.findByText(/No verification runs yet/)).toBeInTheDocument();
  });

  it("triggers a run with the form values and selects the result", async () => {
    const user = userEvent.setup();
    const created = detail({ id: "r2", plan_ref: "specs/002/plan.md", evidence: [] });
    const fetchMock = stubFetch((url, init) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([]);
      if (url.endsWith(BASE) && init?.method === "POST") return jsonResponse(created, 201);
      if (url.endsWith(`${BASE}/r2`)) return jsonResponse(created);
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} />);
    await screen.findByText(/No verification runs yet/);
    await user.click(screen.getByRole("button", { name: "Verify…" }));

    await user.type(screen.getByLabelText("Plan reference"), "specs/002/plan.md");
    await user.type(screen.getByLabelText("Test command"), "pytest -q");
    await user.type(screen.getByLabelText("Observe port (optional)"), "5173");
    await user.click(screen.getByRole("button", { name: "Run verification" }));

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringMatching(new RegExp(`${BASE}$`)),
        expect.objectContaining({ method: "POST" }),
      ),
    );
    const postCall = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(String(postCall?.[1]?.body))).toEqual({
      plan_ref: "specs/002/plan.md",
      test_command: "pytest -q",
      observe_port: 5173,
      max_iterations: 1,
    });
    // Shown in both the run list and the selected run's header.
    expect(await screen.findAllByText("specs/002/plan.md")).toHaveLength(2);
  });

  it("reports a conflict when a run is already active", async () => {
    const user = userEvent.setup();
    stubFetch((url, init) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([]);
      if (url.endsWith(BASE) && init?.method === "POST") {
        return jsonResponse({ detail: "Workspace already has an active verification run" }, 409);
      }
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} />);
    await screen.findByText(/No verification runs yet/);
    await user.click(screen.getByRole("button", { name: "Verify…" }));
    await user.type(screen.getByLabelText("Plan reference"), "p");
    await user.type(screen.getByLabelText("Test command"), "t");
    await user.click(screen.getByRole("button", { name: "Run verification" }));

    expect(
      await screen.findByText("Workspace already has an active verification run"),
    ).toBeInTheDocument();
  });

  it("approves a run awaiting review", async () => {
    const user = userEvent.setup();
    let status: VerificationRunResponse["status"] = "review";
    stubFetch((url, init) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run({ status })]);
      if (url.endsWith(`${BASE}/r1/approve`) && init?.method === "POST") {
        status = "approved";
        return jsonResponse(run({ status }));
      }
      if (url.endsWith(`${BASE}/r1`)) return jsonResponse(detail({ status }));
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} />);
    await user.click(await screen.findByRole("button", { name: "Approve" }));

    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument(),
    );
    expect(screen.getAllByText("approved").length).toBeGreaterThan(0);
  });

  it("rejects a run awaiting review", async () => {
    const user = userEvent.setup();
    const fetchMock = stubFetch((url, init) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run()]);
      if (url.endsWith(`${BASE}/r1/reject`) && init?.method === "POST") {
        return jsonResponse(run({ status: "rejected" }));
      }
      if (url.endsWith(`${BASE}/r1`)) return jsonResponse(detail());
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} />);
    await user.click(await screen.findByRole("button", { name: "Reject" }));

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringMatching(/\/r1\/reject$/),
        expect.objectContaining({ method: "POST" }),
      ),
    );
  });

  it("hides the gate for runs that are not awaiting review", async () => {
    stubFetch((url) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run({ status: "approved" })]);
      if (url.endsWith(`${BASE}/r1`)) return jsonResponse(detail({ status: "approved" }));
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} />);
    await screen.findByRole("region", { name: "Evidence" });

    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reject" })).not.toBeInTheDocument();
  });

  it("explains the missing permission instead of calling the API", async () => {
    // Every verification endpoint requires drive access, so a viewer would only get 403s.
    permissions.allowed = false;
    const fetchMock = stubFetch(() => undefined);

    render(<VerificationPanel workspace={workspace} />);

    expect(screen.getByText(/You need permission to run agents/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Run verification" })).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("never gates the previous run after switching selection", async () => {
    const user = userEvent.setup();
    let releaseR2: (() => void) | undefined;
    const r2 = run({ id: "r2", plan_ref: "specs/r2/plan.md" });
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith(`${BASE}?limit=100`)) return Promise.resolve(jsonResponse([run(), r2]));
      if (url.endsWith(`${BASE}/r1`)) return Promise.resolve(jsonResponse(detail()));
      if (url.endsWith(`${BASE}/r2`)) {
        // Hold r2's detail so the old run's detail is still in state while r2 is selected.
        return new Promise<Response>((resolve) => {
          releaseR2 = () => resolve(jsonResponse(detail({ id: "r2", plan_ref: "specs/r2/plan.md" })));
        });
      }
      return Promise.resolve(jsonResponse({ detail: "unexpected" }, 500));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<VerificationPanel workspace={workspace} />);
    await screen.findByRole("button", { name: "Approve" });

    await user.click(screen.getByRole("button", { name: /specs\/r2\/plan\.md/ }));

    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.getByText("Loading run…")).toBeInTheDocument();

    releaseR2?.();
    expect(await screen.findByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(screen.getAllByText("specs/r2/plan.md")).toHaveLength(2);
  });

  it("stops an in-flight run", async () => {
    const user = userEvent.setup();
    let status: VerificationRunResponse["status"] = "testing";
    const fetchMock = stubFetch((url, init) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run({ status })]);
      if (url.endsWith(`${BASE}/r1/stop`) && init?.method === "POST") {
        status = "rejected";
        return jsonResponse(run({ status }));
      }
      if (url.endsWith(`${BASE}/r1`)) return jsonResponse(detail({ status }));
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} />);
    await user.click(await screen.findByRole("button", { name: "Stop" }));

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringMatching(/\/r1\/stop$/),
        expect.objectContaining({ method: "POST" }),
      ),
    );
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Stop" })).not.toBeInTheDocument(),
    );
    expect(screen.getAllByText("rejected").length).toBeGreaterThan(0);
  });

  it("offers Stop only while a run is in flight", async () => {
    stubFetch((url) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run()]);
      if (url.endsWith(`${BASE}/r1`)) return jsonResponse(detail());
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} />);
    await screen.findByRole("button", { name: "Approve" });

    expect(screen.queryByRole("button", { name: "Stop" })).not.toBeInTheDocument();
  });

  it("shows why a run could not be stopped", async () => {
    const user = userEvent.setup();
    let detailCalls = 0;
    stubFetch((url, init) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run({ status: "testing" })]);
      if (url.endsWith(`${BASE}/r1/stop`) && init?.method === "POST") {
        return jsonResponse({ detail: "Verification run is not active (status=review)" }, 409);
      }
      if (url.endsWith(`${BASE}/r1`)) {
        detailCalls += 1;
        return jsonResponse(detail({ status: detailCalls === 1 ? "testing" : "review" }));
      }
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} />);
    await user.click(await screen.findByRole("button", { name: "Stop" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("not active");
    expect(await screen.findByRole("button", { name: "Approve" })).toBeInTheDocument();
  });

  describe("observation screenshots (Plan 6)", () => {
    function observed(detailOverrides: Record<string, unknown>): VerificationRunDetailResponse {
      return detail({
        evidence: [
          {
            id: "e2",
            kind: "observation",
            status: "passed",
            detail: {
              port: 5173,
              url: "https://preview.example/app",
              description: "Login page renders",
              screenshot: "verification/r1/5173.png",
              ...detailOverrides,
            },
            path: "verification/r1/5173.png",
            created_at: "2026-11-26T00:00:20Z",
          },
        ],
      });
    }

    function stubObjectUrls() {
      const create = vi.fn(() => "blob:shot");
      const revoke = vi.fn();
      vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke }));
      return { create, revoke };
    }

    it("shows the captured screenshot", async () => {
      const { create } = stubObjectUrls();
      const fetchMock = stubFetch((url) => {
        if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run()]);
        if (url.endsWith(`${BASE}/r1/evidence/e2/screenshot`)) {
          return {
            ok: true,
            status: 200,
            headers: new Headers({ "content-type": "image/png" }),
            blob: () => Promise.resolve(new Blob(["png"], { type: "image/png" })),
          } as unknown as Response;
        }
        if (url.endsWith(`${BASE}/r1`)) return jsonResponse(observed({ screenshot_captured: true }));
        return undefined;
      });

      render(<VerificationPanel workspace={workspace} />);

      const image = await screen.findByRole("img", { name: /Login page renders/ });
      expect(image).toHaveAttribute("src", "blob:shot");
      expect(create).toHaveBeenCalled();
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringMatching(/\/r1\/evidence\/e2\/screenshot$/),
        expect.objectContaining({ credentials: "include" }),
      );
    });

    it("explains a screenshot that could not be taken, without fetching one", async () => {
      const fetchMock = stubFetch((url) => {
        if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run()]);
        if (url.endsWith(`${BASE}/r1`)) {
          return jsonResponse(
            observed({ screenshot_captured: false, screenshot_error: "artifact storage is not configured" }),
          );
        }
        return undefined;
      });

      render(<VerificationPanel workspace={workspace} />);

      expect(
        await screen.findByText(/Screenshot unavailable: artifact storage is not configured/),
      ).toBeInTheDocument();
      expect(screen.queryByRole("img")).not.toBeInTheDocument();
      expect(fetchMock).not.toHaveBeenCalledWith(
        expect.stringMatching(/screenshot$/),
        expect.anything(),
      );
    });
  });

  it("refreshes the run after a gate conflict", async () => {
    const user = userEvent.setup();
    let detailCalls = 0;
    stubFetch((url, init) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run()]);
      if (url.endsWith(`${BASE}/r1/approve`) && init?.method === "POST") {
        return jsonResponse({ detail: "Verification run is not awaiting review (status=approved)" }, 409);
      }
      if (url.endsWith(`${BASE}/r1`)) {
        detailCalls += 1;
        return jsonResponse(detail({ status: detailCalls === 1 ? "review" : "approved" }));
      }
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} />);
    await user.click(await screen.findByRole("button", { name: "Approve" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("not awaiting review");
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument(),
    );
  });

  it("polls an in-flight run until it reaches the gate", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let status: VerificationRunResponse["status"] = "testing";
      let detailCalls = 0;
      stubFetch((url) => {
        if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run({ status: "testing" })]);
        if (url.endsWith(`${BASE}/r1`)) {
          detailCalls += 1;
          return jsonResponse(detail({ status, evidence: [] }));
        }
        return undefined;
      });

      render(<VerificationPanel workspace={workspace} />);
      await screen.findByText("Loading run…").catch(() => undefined);
      await waitFor(() => expect(detailCalls).toBe(1));

      status = "fixing";
      await act(() => vi.advanceTimersByTimeAsync(3_000));
      await waitFor(() => expect(detailCalls).toBe(2));
      expect((await screen.findAllByText("fixing")).length).toBeGreaterThan(0);

      status = "review";
      await act(() => vi.advanceTimersByTimeAsync(3_000));
      expect(await screen.findByRole("button", { name: "Approve" })).toBeInTheDocument();

      // Parked at the gate: no more polling.
      await act(() => vi.advanceTimersByTimeAsync(10_000));
      expect(detailCalls).toBe(3);
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows fix attempts and the failing test output", async () => {
    const user = userEvent.setup();
    stubFetch((url) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run()]);
      if (url.endsWith(`${BASE}/r1`)) {
        return jsonResponse(
          detail({
            evidence: [
              {
                id: "t1",
                kind: "test",
                status: "failed",
                detail: {
                  command: "pytest -q",
                  exit_code: 1,
                  output: "E   AssertionError: boom",
                  truncated: true,
                },
                path: null,
                created_at: "2026-11-26T00:00:10Z",
              },
              {
                id: "f1",
                kind: "fix",
                status: "passed",
                detail: { agent_run_id: "a1", agent_status: "completed" },
                path: null,
                created_at: "2026-11-26T00:00:20Z",
              },
              {
                id: "f2",
                kind: "fix",
                status: "error",
                detail: { error: "an enforcing budget is over its limit" },
                path: null,
                created_at: "2026-11-26T00:00:30Z",
              },
            ],
          }),
        );
      }
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} />);
    const evidence = await screen.findByRole("region", { name: "Evidence" });

    await user.click(within(evidence).getByText("Output (tail)"));
    expect(within(evidence).getByText(/AssertionError: boom/)).toBeVisible();
    expect(within(evidence).getByText("Agent run completed")).toBeInTheDocument();
    expect(within(evidence).getByText("an enforcing budget is over its limit")).toBeInTheDocument();
  });

  it("keeps polling after a failed refresh", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let detailCalls = 0;
      stubFetch((url) => {
        if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run({ status: "testing" })]);
        if (url.endsWith(`${BASE}/r1`)) {
          detailCalls += 1;
          if (detailCalls === 2) return jsonResponse({ detail: "Bad gateway" }, 502);
          return jsonResponse(detail({ status: detailCalls >= 3 ? "review" : "testing", evidence: [] }));
        }
        return undefined;
      });

      render(<VerificationPanel workspace={workspace} />);
      await waitFor(() => expect(detailCalls).toBe(1));

      await act(() => vi.advanceTimersByTimeAsync(3_000)); // fails
      expect(await screen.findByRole("alert")).toHaveTextContent("Bad gateway");
      await act(() => vi.advanceTimersByTimeAsync(3_000)); // retried
      expect(await screen.findByRole("button", { name: "Approve" })).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("VerificationPanel evidence-first layout, probes and setup proofs", () => {
  const PROBES = {
    id: "e3",
    kind: "observation" as const,
    status: "failed" as const,
    detail: {
      port: 8000,
      passed: 1,
      total: 2,
      app_restarted: true,
      app_note: "Enigma restarted the dev service to observe the current code.",
      probes: [
        {
          method: "POST",
          path: "/notes",
          expect_status: 201,
          status: 500,
          passed: false,
          response_excerpt: '{"detail": "<img src=x onerror=alert(1)>"}',
        },
        { method: "GET", path: "/notes/999", expect_status: 404, status: 404, passed: true },
        { method: "GET", path: 42 },
        "not a row",
      ],
    },
    path: null,
    created_at: "2026-12-04T00:00:30Z",
  };

  it("shows the evidence first; the manual form opens only from Verify…", async () => {
    const user = userEvent.setup();
    stubFetch((url) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run()]);
      if (url.endsWith(`${BASE}/r1`)) return jsonResponse(detail());
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} />);
    await screen.findByRole("region", { name: "Evidence" });

    const verify = screen.getByRole("button", { name: "Verify…" });
    expect(verify).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByLabelText("Plan reference")).not.toBeInTheDocument();
    await user.click(verify);
    expect(verify).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByLabelText("Plan reference")).toBeInTheDocument();
    expect(screen.getByText(/not linked to this work/)).toBeInTheDocument();
  });

  it("keeps the form closed when there is no run, too", async () => {
    stubFetch((url) => (url.endsWith(`${BASE}?limit=100`) ? jsonResponse([]) : undefined));

    render(<VerificationPanel workspace={workspace} />);
    await screen.findByText(/No verification runs yet/);

    expect(screen.getByRole("button", { name: "Verify…" })).toHaveAttribute("aria-expanded", "false");
  });

  it("lists only the shown work's runs, plus the one a link names, and reports a selection", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    stubFetch((url) => {
      if (url.endsWith(`${BASE}?limit=100`)) {
        return jsonResponse([
          run({ id: "mine", plan_ref: "mine", source_agent_run_id: "turn-1" }),
          run({ id: "other", plan_ref: "other", source_agent_run_id: "turn-9" }),
          run({ id: "named", plan_ref: "named" }),
        ]);
      }
      if (url.endsWith(`${BASE}/mine`)) return jsonResponse(detail({ id: "mine", plan_ref: "mine" }));
      if (url.endsWith(`${BASE}/named`)) return jsonResponse(detail({ id: "named", plan_ref: "named" }));
      return undefined;
    });

    render(
      <VerificationPanel
        workspace={workspace}
        initialRunId="named"
        belongs={(entry) => entry.source_agent_run_id === "turn-1"}
        onSelect={onSelect}
      />,
    );

    expect(await screen.findByRole("button", { name: /^mine/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^named/ })).toHaveAttribute("aria-current", "true");
    expect(screen.queryByRole("button", { name: /^other/ })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /^mine/ }));
    expect(onSelect).toHaveBeenCalledWith("mine");
  });

  it("asks the server for a workflow's runs only and reports a decided gate", async () => {
    const user = userEvent.setup();
    const onGateChanged = vi.fn();
    const fetchMock = stubFetch((url, init) => {
      if (url.endsWith(`${BASE}?limit=100&spec_workflow_id=wf-1`)) return jsonResponse([run()]);
      if (url.endsWith(`${BASE}/r1`)) return jsonResponse(detail());
      if (url.endsWith(`${BASE}/r1/approve`) && init?.method === "POST") {
        return jsonResponse(run({ status: "approved" }));
      }
      return undefined;
    });

    render(
      <VerificationPanel workspace={workspace} specWorkflowId="wf-1" onGateChanged={onGateChanged} />,
    );
    await user.click(await screen.findByRole("button", { name: "Approve" }));

    await waitFor(() =>
      expect(onGateChanged).toHaveBeenCalledWith(expect.objectContaining({ status: "approved" })),
    );
    expect(fetchMock.mock.calls.every(([url]) => !String(url).endsWith(`${BASE}?limit=100`))).toBe(true);
  });

  it("says who wrote the probes and links to that run", async () => {
    const qaRun = "9b2f6c1e-4a3d-4e8f-9c0a-1b2c3d4e5f60";
    const written = {
      ...PROBES,
      detail: {
        ...PROBES.detail,
        probes_source: { role: "qa", request_id: "r", agent_run_id: qaRun },
      },
    };
    stubFetch((url) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run()]);
      if (url.endsWith(`${BASE}/r1`)) return jsonResponse(detail({ evidence: [written] }));
      return undefined;
    });

    render(
      <MemoryRouter initialEntries={[`/workspaces/${WORKSPACE_ID}/verify`]}>
        <Routes>
          <Route
            path="/workspaces/:workspaceId/verify"
            element={<VerificationPanel workspace={workspace} />}
          />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText(/Written by the QA role/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "its run" })).toHaveAttribute(
      "href",
      `/workspaces/${WORKSPACE_ID}?run=${qaRun}`,
    );
  });

  it.each([
    ["an unknown role", { role: "<b>root</b>", agent_run_id: "x" }],
    ["no source", undefined],
    ["a malformed source", "qa"],
  ])("names no author for %s", async (_name, source) => {
    const evidence = { ...PROBES, detail: { ...PROBES.detail, probes_source: source } };
    stubFetch((url) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run()]);
      if (url.endsWith(`${BASE}/r1`)) return jsonResponse(detail({ evidence: [evidence] }));
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} />);

    await screen.findByRole("table", { name: "API probes" });
    expect(screen.queryByText(/Written by/)).toBeNull();
  });

  it("shows the reviewer's findings as text and links to its run", async () => {
    const reviewerRun = "7c1d2e3f-4a5b-4c6d-8e9f-0a1b2c3d4e5f";
    const review = {
      id: "e9",
      kind: "review" as const,
      status: "failed" as const,
      detail: {
        agent_run_id: reviewerRun,
        agent_status: "completed",
        changed_files: 2,
        findings: [
          { severity: "blocking", file: "app/users.py", line: 12, summary: "<b>Crashes</b> here." },
          { severity: "advisory", file: "README.md", line: null, summary: "A nit." },
          { severity: "critical", file: "x", summary: "dropped" },
          "not a finding",
        ],
      },
      path: null,
      created_at: "2026-11-26T00:00:30Z",
    };
    stubFetch((url) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run()]);
      if (url.endsWith(`${BASE}/r1`)) return jsonResponse(detail({ evidence: [review] }));
      return undefined;
    });

    render(
      <MemoryRouter initialEntries={[`/workspaces/${WORKSPACE_ID}/verify`]}>
        <Routes>
          <Route
            path="/workspaces/:workspaceId/verify"
            element={<VerificationPanel workspace={workspace} />}
          />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("1 blocking, 1 advisory")).toBeInTheDocument();
    expect(screen.getByText("app/users.py:12")).toBeInTheDocument();
    expect(screen.getByText("<b>Crashes</b> here.")).toBeInTheDocument();
    expect(screen.getByText("A nit.")).toBeInTheDocument();
    expect(screen.queryByText("dropped")).toBeNull();
    expect(screen.getByText(/also changed 2 files/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "its run" })).toHaveAttribute(
      "href",
      `/workspaces/${WORKSPACE_ID}?run=${reviewerRun}`,
    );
  });

  it("says why a change was not reviewed", async () => {
    const refused = {
      id: "e9",
      kind: "review" as const,
      status: "error" as const,
      detail: { error: "the workspace already has an active agent run", findings: [] },
      path: null,
      created_at: "2026-11-26T00:00:30Z",
    };
    stubFetch((url) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run()]);
      if (url.endsWith(`${BASE}/r1`)) return jsonResponse(detail({ evidence: [refused] }));
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} />);

    expect(
      await screen.findByText("the workspace already has an active agent run"),
    ).toBeInTheDocument();
    expect(screen.queryByText(/reported no findings/)).toBeNull();
  });

  it("offers Stop and the reviewer's run while a change is being reviewed", async () => {
    const reviewerRun = "7c1d2e3f-4a5b-4c6d-8e9f-0a1b2c3d4e5f";
    const reviewing = { status: "reviewing" as const, reviewer_run_id: reviewerRun };
    stubFetch((url) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run(reviewing)]);
      if (url.endsWith(`${BASE}/r1`)) return jsonResponse(detail({ ...reviewing, evidence: [] }));
      return undefined;
    });

    render(
      <MemoryRouter initialEntries={[`/workspaces/${WORKSPACE_ID}/verify`]}>
        <Routes>
          <Route
            path="/workspaces/:workspaceId/verify"
            element={<VerificationPanel workspace={workspace} />}
          />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText(/reviewer role is reading the change/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open its run" })).toHaveAttribute(
      "href",
      `/workspaces/${WORKSPACE_ID}?run=${reviewerRun}`,
    );
  });

  it("renders API probes as a table with what the app answered", async () => {
    stubFetch((url) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([run()]);
      if (url.endsWith(`${BASE}/r1`)) return jsonResponse(detail({ evidence: [PROBES] }));
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} />);

    const table = await screen.findByRole("table", { name: "API probes" });
    // The header row, two valid probes and one row for the failed probe's answer; the two
    // malformed entries are dropped.
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(4);
    expect(within(rows[1]).getByText("POST")).toBeInTheDocument();
    expect(within(rows[1]).getByText("/notes")).toBeInTheDocument();
    expect(within(rows[1]).getByText("201")).toBeInTheDocument();
    expect(within(rows[1]).getByText("500")).toBeInTheDocument();
    expect(within(rows[1]).getByText("fail")).toBeInTheDocument();
    expect(within(rows[3]).getByText("pass")).toBeInTheDocument();
    // The app's answer is shown as text, never as markup.
    expect(within(table).getByText('{"detail": "<img src=x onerror=alert(1)>"}')).toBeInTheDocument();
    expect(table.querySelector("img")).toBeNull();

    const evidence = screen.getByRole("region", { name: "Evidence" });
    expect(within(evidence).getByText("1 of 2 passed")).toBeInTheDocument();
    expect(
      within(evidence).getByText("Enigma restarted the dev service to observe the current code."),
    ).toBeInTheDocument();
  });

  it("sends the probes entered in the editor", async () => {
    const user = userEvent.setup();
    const created = detail({ id: "r2", plan_ref: "notes api", evidence: [] });
    const fetchMock = stubFetch((url, init) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([]);
      if (url.endsWith(BASE) && init?.method === "POST") return jsonResponse(created, 201);
      if (url.endsWith(`${BASE}/r2`)) return jsonResponse(created);
      return undefined;
    });

    render(<VerificationPanel workspace={workspace} />);
    await screen.findByText(/No verification runs yet/);
    await user.click(screen.getByRole("button", { name: "Verify…" }));

    await user.type(screen.getByLabelText("Plan reference"), "notes api");
    await user.type(screen.getByLabelText("Test command"), "pytest -q");
    await user.click(screen.getByRole("button", { name: "Add probe" }));
    await user.click(screen.getByRole("button", { name: "Add probe" }));
    await user.selectOptions(screen.getByLabelText("Probe 1 method"), "POST");
    await user.type(screen.getByLabelText("Probe 1 path"), "/notes");
    await user.clear(screen.getByLabelText("Probe 1 expected status"));
    await user.type(screen.getByLabelText("Probe 1 expected status"), "201");
    await user.click(screen.getByRole("button", { name: "Remove probe 2" }));
    await user.click(screen.getByRole("button", { name: "Run verification" }));

    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(true),
    );
    const postCall = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(String(postCall?.[1]?.body))).toEqual({
      plan_ref: "notes api",
      test_command: "pytest -q",
      max_iterations: 1,
      probes: [{ method: "POST", path: "/notes", expect_status: 201 }],
    });
  });

  it("labels a setup proof, asks to approve the environment and links to its setup run", async () => {
    const setupRunId = "33333333-3333-4333-8333-333333333333";
    const proof = run({ kind: "setup", setup_agent_run_id: setupRunId, plan_ref: "Setup proof" });
    stubFetch((url) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([proof]);
      if (url.endsWith(`${BASE}/r1`))
        return jsonResponse({
          ...proof,
          evidence: [
            {
              id: "e9",
              kind: "setup",
              status: "passed",
              detail: { step: "install", name: "Install deps", command: "uv sync" },
              path: null,
              created_at: "2026-12-04T00:00:30Z",
            },
          ],
        });
      return undefined;
    });

    render(
      <MemoryRouter initialEntries={[`/workspaces/${WORKSPACE_ID}/verify`]}>
        <Routes>
          <Route
            path="/workspaces/:workspaceId/verify"
            element={<VerificationPanel workspace={workspace} />}
          />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByRole("button", { name: "Approve environment" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.getAllByText("Setup").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByRole("link", { name: "Open setup run" })).toHaveAttribute(
      "href",
      `/workspaces/${WORKSPACE_ID}?run=${setupRunId}`,
    );
    const evidence = screen.getByRole("region", { name: "Evidence" });
    expect(within(evidence).getByText("install")).toBeInTheDocument();
    expect(within(evidence).getByText("Install deps")).toBeInTheDocument();
    expect(within(evidence).getByText("uv sync")).toBeInTheDocument();
  });

  it("says when Enigma approved a setup proof without a person", async () => {
    const proof = run({
      kind: "setup",
      status: "approved",
      auto_approved_reason: "additive",
      plan_ref: "Setup proof",
    });
    stubFetch((url) => {
      if (url.endsWith(`${BASE}?limit=100`)) return jsonResponse([proof]);
      if (url.endsWith(`${BASE}/r1`)) return jsonResponse({ ...proof, evidence: [] });
      return undefined;
    });

    render(
      <MemoryRouter initialEntries={[`/workspaces/${WORKSPACE_ID}/verify`]}>
        <Routes>
          <Route
            path="/workspaces/:workspaceId/verify"
            element={<VerificationPanel workspace={workspace} />}
          />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText(/Auto-approved: additive/)).toBeInTheDocument();
  });
});
