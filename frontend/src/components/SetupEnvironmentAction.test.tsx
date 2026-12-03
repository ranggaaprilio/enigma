import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SetupEnvironmentAction } from "./SetupEnvironmentAction";

const permissions = vi.hoisted(() => ({ allowed: true }));
vi.mock("../auth/permissions", () => ({
  usePermissions: () => ({ can: () => permissions.allowed }),
}));

const WORKSPACE_ID = "11111111-1111-4111-8111-111111111111";
const RUN_ID = "33333333-3333-4333-8333-333333333333";

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status < 400,
    status,
    headers: new Headers(),
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(JSON.stringify(body)),
  } as Response;
}

function renderAction() {
  return render(
    <MemoryRouter initialEntries={[`/workspaces/${WORKSPACE_ID}/commands`]}>
      <Routes>
        <Route
          path="/workspaces/:workspaceId/commands"
          element={<SetupEnvironmentAction workspaceId={WORKSPACE_ID} />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  permissions.allowed = true;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("SetupEnvironmentAction", () => {
  it("starts a setup run and links to it", async () => {
    const fetchMock = vi.fn(() =>
      Promise.resolve(jsonResponse({ id: RUN_ID, role: "devops", status: "thinking" }, 201)),
    );
    vi.stubGlobal("fetch", fetchMock);
    renderAction();

    await userEvent.click(screen.getByRole("button", { name: "Set up environment" }));

    const link = await screen.findByRole("link", { name: "View progress" });
    expect(link).toHaveAttribute("href", `/workspaces/${WORKSPACE_ID}/agents?run=${RUN_ID}`);
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringMatching(new RegExp(`/workspaces/${WORKSPACE_ID}/agent/setup-runs$`)),
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("shows why a setup run was refused", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() =>
        Promise.resolve(jsonResponse({ detail: "Setup runs are disabled on this installation." }, 409)),
      ),
    );
    renderAction();

    await userEvent.click(screen.getByRole("button", { name: "Set up environment" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Setup runs are disabled on this installation.",
    );
    expect(screen.queryByRole("link", { name: "View progress" })).not.toBeInTheDocument();
  });

  it("is hidden from someone who cannot run agents", () => {
    permissions.allowed = false;
    renderAction();

    expect(screen.queryByRole("button", { name: "Set up environment" })).not.toBeInTheDocument();
  });
});
