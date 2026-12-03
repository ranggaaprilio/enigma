import type {
  ComposedServiceResponse,
  PreviewCompositionResponse,
  WorkspaceServiceResponse,
} from "../../lib/api";

/** Who chose the service shown in the preview frame. A `fallback` is replaced by the entry
 * point once that runs; an `entry` or `manual` choice is never replaced. */
export type SelectionSource = "none" | "fallback" | "entry" | "manual";

function isOpenable(row: WorkspaceServiceResponse): boolean {
  return row.status === "running" && Boolean(row.public_url);
}

/** A support service (Postgres, Redis) is not something a browser can open. */
function speaksHttp(row: ComposedServiceResponse): boolean {
  return !(row.role === "custom" && (row.service_class ?? "other") === "other");
}

/** The service the preview should open by itself, or `null` to leave the selection alone.
 * Nothing is chosen before the composition is known: it is what says which service is the
 * entry point and which ones are not HTTP. */
export function chooseAutoSelection(
  services: WorkspaceServiceResponse[],
  composition: PreviewCompositionResponse | null,
  source: SelectionSource,
): { serviceId: string; source: "entry" | "fallback" } | null {
  if (!composition || source === "manual" || source === "entry") return null;

  const composed = new Map(composition.services.map((row) => [row.service_id, row]));
  const entryPoint = composition.entry_point_service_id
    ? composed.get(composition.entry_point_service_id)
    : undefined;
  if (entryPoint && (entryPoint.entry_point_source === "explicit" || speaksHttp(entryPoint))) {
    const row = services.find((item) => item.id === entryPoint.service_id);
    if (row && isOpenable(row)) return { serviceId: row.id, source: "entry" };
  }
  if (source === "fallback") return null;

  const fallback = services.find((row) => {
    const view = composed.get(row.id);
    return isOpenable(row) && view !== undefined && speaksHttp(view);
  });
  return fallback ? { serviceId: fallback.id, source: "fallback" } : null;
}
