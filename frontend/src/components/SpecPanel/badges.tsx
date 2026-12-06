import { CheckCircle2, CircleDashed, Clock, Loader2, RotateCcw, XCircle } from "lucide-react";

import type { SpecPhaseStatus } from "../../lib/api";

export function PhaseStatusIcon({ status, muted }: { status: SpecPhaseStatus; muted?: boolean }) {
  const className = "h-3.5 w-3.5";
  switch (status) {
    case "approved":
    case "completed":
      return <CheckCircle2 className={`${className} ${muted ? "text-white" : "text-signal"}`} />;
    case "awaiting_review":
      return <Clock className={`${className} ${muted ? "text-white" : "text-warn"}`} />;
    case "running":
      return <Loader2 className={`${className} animate-spin ${muted ? "text-white" : "text-primary"}`} />;
    case "changes_requested":
      return <RotateCcw className={`${className} ${muted ? "text-white" : "text-warn"}`} />;
    case "error":
      return <XCircle className={`${className} ${muted ? "text-white" : "text-danger"}`} />;
    default:
      return <CircleDashed className={`${className} ${muted ? "text-white" : "text-muted"}`} />;
  }
}

export function SeverityBadge({ severity }: { severity: string }) {
  const key = severity.toUpperCase();
  const tone: Record<string, string> = {
    CRITICAL: "bg-[#fff5f2] text-danger ring-1 ring-danger/30",
    HIGH: "bg-[#fff5f2] text-danger ring-1 ring-danger/30",
    MEDIUM: "bg-[#fffbf0] text-warn ring-1 ring-warn/30",
    LOW: "bg-white text-muted ring-1 ring-line",
  };
  const className = tone[key] ?? "bg-white text-muted ring-1 ring-line";
  return (
    <span
      className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-semibold ${className}`}
    >
      {key}
    </span>
  );
}

export function SpecStatusBadge({ status }: { status: string }) {
  const tone: Record<string, string> = {
    pending: "bg-white text-muted ring-1 ring-line",
    running: "bg-line text-warn",
    awaiting_review: "bg-[#fffbf0] text-warn ring-1 ring-warn/30",
    approved: "bg-white text-signal ring-1 ring-line",
    completed: "bg-white text-signal ring-1 ring-line",
    changes_requested: "bg-[#fffbf0] text-warn ring-1 ring-warn/30",
    error: "bg-[#fff5f2] text-danger",
  };
  const className = tone[status] ?? "bg-white text-muted ring-1 ring-line";
  return (
    <span
      className={`inline-flex shrink-0 items-center rounded-full px-2.5 py-1 text-xs font-semibold capitalize ${className}`}
    >
      {status.replace("_", " ")}
    </span>
  );
}
