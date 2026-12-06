import { FileManagementPanel } from "../../components/FileManagementPanel";
import { TerminalPanel } from "../../components/TerminalPanel";
import { Tabs } from "../../components/ui/Tabs";
import type { WorkspaceResponse } from "../../lib/api";
import { RepositoryView } from "./RepositoryPanel";

/** Plan 14 E2: stepping in by hand. Files, the repository and the terminal, one tab each. */
export function CodeView({
  workspace,
  onWorkspaceChanged,
}: {
  workspace: WorkspaceResponse;
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
}) {
  return (
    <Tabs
      label="Code"
      items={[
        { id: "files", label: "Files", content: <FileManagementPanel workspace={workspace} /> },
        {
          id: "repository",
          label: "Repository",
          content: <RepositoryView workspace={workspace} onWorkspaceChanged={onWorkspaceChanged} />,
        },
        // Kept mounted once opened: switching tabs must not drop the PTY session.
        {
          id: "terminal",
          label: "Terminal",
          content: <TerminalPanel workspace={workspace} />,
          keepMounted: true,
        },
      ]}
    />
  );
}
