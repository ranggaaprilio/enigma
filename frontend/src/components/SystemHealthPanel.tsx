import { useEffect, useState } from "react";
import { Activity } from "lucide-react";

import { getHealth, type HealthResponse } from "../lib/api";
import { RUNTIMES, runtimeLabel } from "../lib/runtime";

type HealthValue = "ok" | "error" | "unconfigured" | "disabled" | "insecure" | "pending";

// Every sandbox provider: "unconfigured" and "disabled" are not faults.
const SUBSYSTEMS: { label: string; read: (health: HealthResponse) => HealthValue }[] = [
  { label: "Database", read: (health) => health.database },
  { label: "Redis", read: (health) => health.redis },
  ...RUNTIMES.map((runtime) => ({
    label: runtimeLabel(runtime),
    read: (health: HealthResponse): HealthValue => health.runtimes?.[runtime]?.status ?? "error",
  })),
];

/** Subsystem health: an operator's view, shown to the platform owner on /settings (Plan 11 B8). */
export function SystemHealthPanel() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthFailed, setHealthFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    getHealth(controller.signal)
      .then((value) => {
        setHealth(value);
        setHealthFailed(false);
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setHealth(null);
        setHealthFailed(true);
      });
    return () => controller.abort();
  }, []);

  const overall = healthFailed
    ? { label: "Unavailable", tone: "bg-[#fff5f2] text-danger" }
    : health?.status === "ok"
      ? { label: "Operational", tone: "bg-white text-signal ring-1 ring-line" }
      : health?.status === "degraded"
        ? { label: "Degraded", tone: "bg-white text-warn ring-1 ring-line" }
        : { label: "Checking…", tone: "bg-white text-muted ring-1 ring-line" };

  return (
    <section className="mt-6 rounded-xl border border-line bg-panel p-5">
      <div className="mb-4 flex items-center justify-between gap-3">
        <h2 className="flex items-center gap-2 text-base font-semibold text-ink">
          <Activity className="h-4 w-4 text-primary" aria-hidden="true" />
          System health
        </h2>
        <span className={`rounded-full px-3 py-1 text-sm font-semibold ${overall.tone}`}>
          {overall.label}
        </span>
      </div>
      <ul className="grid gap-3 sm:grid-cols-2">
        <HealthRow label="Backend" value={healthFailed ? "error" : health ? "ok" : "pending"} />
        {SUBSYSTEMS.map(({ label, read }) => (
          <HealthRow
            key={label}
            label={label}
            value={healthFailed ? "error" : health ? read(health) : "pending"}
          />
        ))}
      </ul>
    </section>
  );
}

function HealthRow({ label, value }: { label: string; value: HealthValue }) {
  const tone =
    value === "ok"
      ? { dot: "bg-signal", text: "text-signal" }
      : value === "error" || value === "insecure"
        ? { dot: "bg-danger", text: "text-danger" }
        : { dot: "bg-muted-soft", text: "text-muted" };
  return (
    <li className="flex items-center justify-between gap-3 rounded-md border border-line bg-white px-3 py-2">
      <span className="flex items-center gap-2 text-sm text-ink">
        <span className={`h-2.5 w-2.5 rounded-full ${tone.dot}`} aria-hidden="true" />
        {label}
      </span>
      <span className={`text-sm font-medium capitalize ${tone.text}`}>{value}</span>
    </li>
  );
}
