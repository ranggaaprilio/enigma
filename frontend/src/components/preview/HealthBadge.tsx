import { HeartCrack, HeartPulse, Loader2 } from "lucide-react";

import type { WorkspaceServiceHealth } from "../../lib/api";
import { Tooltip } from "../ui/Tooltip";

// Focusable so the explanation reaches keyboard users; the badge sits inside no other control.
const BADGE =
  "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary";

/**
 * A smaller, outline-style chip *next to* `StatusPill`, never replacing it -- `status` answers
 * "is the port bound", this answers "does it actually respond correctly", and a service can be
 * `running` + `unhealthy` at the same time (a 500 on every request). Renders nothing for
 * "unknown" (no `health_path` configured), so the badge's mere presence already tells you this
 * service is health-checked at all.
 */
export function HealthBadge({ health }: { health: WorkspaceServiceHealth }) {
  if (health === "unknown") {
    return null;
  }

  if (health === "starting") {
    return (
      <Tooltip content="Health check hasn't reported healthy yet">
        <span tabIndex={0} className={`${BADGE} text-warn ring-1 ring-warn/30`}>
          <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
          Checking…
        </span>
      </Tooltip>
    );
  }

  if (health === "healthy") {
    return (
      <Tooltip content="Health check is passing">
        <span tabIndex={0} className={`${BADGE} text-signal ring-1 ring-signal/30`}>
          <HeartPulse className="h-3 w-3" aria-hidden="true" />
          Healthy
        </span>
      </Tooltip>
    );
  }

  return (
    <Tooltip content="The service is listening but its health check is failing">
      <span tabIndex={0} className={`${BADGE} text-danger ring-1 ring-danger/30`}>
        <HeartCrack className="h-3 w-3" aria-hidden="true" />
        Unhealthy
      </span>
    </Tooltip>
  );
}
