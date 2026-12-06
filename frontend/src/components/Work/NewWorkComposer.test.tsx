import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../../lib/api";
import { NewWorkComposer } from "./NewWorkComposer";

const WS = "3e15be87-2551-4d70-b972-33fdf68c49eb";

function renderComposer(overrides: Partial<Parameters<typeof NewWorkComposer>[0]> = {}) {
  const onQuick = vi.fn().mockResolvedValue(undefined);
  const onPlanned = vi.fn().mockResolvedValue(undefined);
  render(
    <NewWorkComposer
      workspaceId={WS}
      worktreeBranch={null}
      onQuick={onQuick}
      onPlanned={onPlanned}
      {...overrides}
    />,
  );
  return { onQuick, onPlanned };
}

afterEach(() => {
  window.localStorage.clear();
});

describe("NewWorkComposer", () => {
  it("starts quick work with the prompt, by button or Enter", async () => {
    const { onQuick, onPlanned } = renderComposer();
    const user = userEvent.setup();

    expect(screen.getByRole("radio", { name: "Quick" })).toBeChecked();
    expect(screen.getByRole("button", { name: "Start" })).toBeDisabled();
    await user.type(screen.getByLabelText("What should the agent do?"), "Fix the login test");
    await user.click(screen.getByRole("button", { name: "Start" }));

    expect(onQuick).toHaveBeenCalledWith("Fix the login test");
    expect(onPlanned).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByLabelText("What should the agent do?")).toHaveValue(""));

    await user.type(screen.getByLabelText("What should the agent do?"), "Again{Enter}");
    expect(onQuick).toHaveBeenLastCalledWith("Again");
  });

  it("starts planned work with optional verification criteria (was SpecPanel's)", async () => {
    const { onPlanned, onQuick } = renderComposer();
    const user = userEvent.setup();

    await user.click(screen.getByRole("radio", { name: "Planned" }));
    await user.type(screen.getByLabelText("Feature name"), "Add SSO login");
    await user.type(screen.getByLabelText("Describe what you want built"), "We need SSO");
    await user.click(screen.getByText("Advanced"));
    await user.type(screen.getByLabelText("Verification test command (optional)"), "pytest -q");
    await user.click(screen.getByRole("button", { name: "Start planned work" }));

    expect(onPlanned).toHaveBeenCalledWith({
      feature_name: "Add SSO login",
      description: "We need SSO",
      verification: { test_command: "pytest -q", max_iterations: 2 },
    });
    expect(onQuick).not.toHaveBeenCalled();
  });

  it("omits verification when no test command is given, and needs a feature name", async () => {
    const { onPlanned } = renderComposer();
    const user = userEvent.setup();

    await user.click(screen.getByRole("radio", { name: "Planned" }));
    await user.type(screen.getByLabelText("Describe what you want built"), "We need SSO");
    expect(screen.getByRole("button", { name: "Start planned work" })).toBeDisabled();
    await user.type(screen.getByLabelText("Feature name"), "Add SSO login");
    await user.click(screen.getByRole("button", { name: "Start planned work" }));

    expect(onPlanned).toHaveBeenCalledWith({ feature_name: "Add SSO login", description: "We need SSO" });
  });

  it("remembers the mode per workspace", async () => {
    renderComposer();
    await userEvent.click(screen.getByRole("radio", { name: "Planned" }));
    expect(window.localStorage.getItem(`enigma.work-mode:${WS}`)).toBe("planned");
  });

  it("opens in the mode last used", () => {
    window.localStorage.setItem(`enigma.work-mode:${WS}`, "planned");
    renderComposer();
    expect(screen.getByRole("radio", { name: "Planned" })).toBeChecked();
    expect(screen.getByLabelText("Feature name")).toBeInTheDocument();
  });

  it("explains each mode with the glossary", () => {
    renderComposer();
    expect(screen.getByRole("button", { name: "What is quick?" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "What is planned?" })).toBeInTheDocument();
  });

  it("shows the server's refusal as it is and keeps the text", async () => {
    const onQuick = vi.fn().mockRejectedValue(new ApiError("The agent is already working.", 409));
    renderComposer({ onQuick });
    const user = userEvent.setup();

    await user.type(screen.getByLabelText("What should the agent do?"), "Fix it");
    await user.click(screen.getByRole("button", { name: "Start" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("The agent is already working.");
    expect(screen.getByLabelText("What should the agent do?")).toHaveValue("Fix it");
  });

  it("is read-only without permission to start work", () => {
    renderComposer({ disabled: true });
    expect(screen.getByLabelText("What should the agent do?")).toBeDisabled();
    expect(screen.getByPlaceholderText(/read-only access/)).toBeInTheDocument();
  });
});
