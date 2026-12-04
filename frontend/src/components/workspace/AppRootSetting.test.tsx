import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AppRootSetting } from "./AppRootSetting";
import type { WorkspaceResponse } from "../../lib/api";

const permissions = vi.hoisted(() => ({ allowed: true }));
vi.mock("../../auth/permissions", () => ({
  usePermissions: () => ({ can: () => permissions.allowed }),
}));

const WORKSPACE_ID = "11111111-1111-4111-8111-111111111111";
const workspace = { id: WORKSPACE_ID, name: "Demo", app_root: null } as WorkspaceResponse;

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status < 400,
    status,
    headers: new Headers(),
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(JSON.stringify(body)),
  } as Response;
}

afterEach(() => {
  permissions.allowed = true;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("AppRootSetting", () => {
  it("saves the app root and reports the updated workspace", async () => {
    const updated = { ...workspace, app_root: "apps/api" };
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse(updated)));
    vi.stubGlobal("fetch", fetchMock);
    const onWorkspaceChanged = vi.fn();
    render(<AppRootSetting workspace={workspace} onWorkspaceChanged={onWorkspaceChanged} />);

    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    await userEvent.type(screen.getByLabelText("App root"), " apps/api ");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(onWorkspaceChanged).toHaveBeenCalledWith(updated));
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toMatch(new RegExp(`/workspaces/${WORKSPACE_ID}$`));
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(String(init.body))).toEqual({ app_root: "apps/api" });
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    expect(screen.getByLabelText("App root")).toHaveValue("apps/api");
  });

  it("clears a saved app root", async () => {
    const saved = { ...workspace, app_root: "apps/api" };
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse(workspace)));
    vi.stubGlobal("fetch", fetchMock);
    render(<AppRootSetting workspace={saved} onWorkspaceChanged={vi.fn()} />);

    await userEvent.clear(screen.getByLabelText("App root"));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await screen.findByText("Saved");
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ app_root: "" });
  });

  it("shows why the app root was refused", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(jsonResponse({ detail: "app_root must stay inside the repository" }, 422))),
    );
    render(<AppRootSetting workspace={workspace} onWorkspaceChanged={vi.fn()} />);

    await userEvent.type(screen.getByLabelText("App root"), "../etc");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "app_root must stay inside the repository",
    );
  });

  it("is read-only for someone who cannot manage commands", () => {
    permissions.allowed = false;
    render(
      <AppRootSetting
        workspace={{ ...workspace, app_root: "apps/web" }}
        onWorkspaceChanged={vi.fn()}
      />,
    );

    expect(screen.getByLabelText("App root")).toBeDisabled();
    expect(screen.getByLabelText("App root")).toHaveValue("apps/web");
  });
});
