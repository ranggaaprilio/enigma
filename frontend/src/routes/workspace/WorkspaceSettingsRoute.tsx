import { CustomCommandsPanel } from "../../components/CustomCommandsPanel";
import { Tabs } from "../../components/ui/Tabs";
import type { WorkspaceEnvVarResponse, WorkspaceResponse } from "../../lib/api";
import { AuditLogPanel } from "./AuditLogPanel";
import { WorkspaceEnvironmentSettings, WorkspaceGeneralSettings } from "./WorkspaceGeneral";

/** Plan 14 E2: what is set once and read rarely, one tab each. */
export function WorkspaceSettingsView({
  workspace,
  envVars,
  onWorkspaceChanged,
  onEnvVarsChanged,
}: {
  workspace: WorkspaceResponse;
  envVars: WorkspaceEnvVarResponse[];
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
  onEnvVarsChanged: (envVars: WorkspaceEnvVarResponse[]) => void;
}) {
  return (
    <Tabs
      label="Workspace settings"
      items={[
        {
          id: "general",
          label: "General",
          content: (
            <WorkspaceGeneralSettings workspace={workspace} onWorkspaceChanged={onWorkspaceChanged} />
          ),
        },
        {
          id: "environment",
          label: "Environment",
          content: (
            <WorkspaceEnvironmentSettings
              workspace={workspace}
              envVars={envVars}
              onWorkspaceChanged={onWorkspaceChanged}
              onEnvVarsChanged={onEnvVarsChanged}
            />
          ),
        },
        { id: "commands", label: "Commands", content: <CustomCommandsPanel workspace={workspace} /> },
        { id: "audit", label: "Audit", content: <AuditLogPanel workspace={workspace} /> },
      ]}
    />
  );
}
