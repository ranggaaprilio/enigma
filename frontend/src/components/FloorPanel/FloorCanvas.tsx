import { useMemo } from "react";
import { Link } from "react-router";
import {
  BaseEdge,
  Handle,
  Position,
  ReactFlow,
  getBezierPath,
  type EdgeProps,
  type NodeProps,
} from "@xyflow/react";
import {
  Code2,
  Compass,
  Eye,
  FlaskConical,
  Server,
  Workflow,
  type LucideIcon,
} from "lucide-react";

import "@xyflow/react/dist/style.css";

import type { FloorModel, StationId, StationState } from "./floorModel";
import { toFlow, type FloorEdge, type StationNode } from "./flowElements";

const ICON: Record<StationId, LucideIcon> = {
  orchestrator: Workflow,
  developer: Code2,
  devops: Server,
  qa: FlaskConical,
  reviewer: Eye,
  architect: Compass,
};

// frontend/design.md: the pastel timeline colours are for agent visualisations; the
// orchestrator is Enigma's own code and stays neutral. Gold is the architect's (C7).
const ACCENT: Record<StationId, string> = {
  orchestrator: "bg-line-strong",
  developer: "bg-timeline-read",
  devops: "bg-timeline-grep",
  qa: "bg-timeline-thinking",
  reviewer: "bg-timeline-edit",
  architect: "bg-timeline-done",
};

const STATE: Record<StationState, { label: string; dot: string }> = {
  idle: { label: "Idle", dot: "bg-muted-soft" },
  working: { label: "Working", dot: "bg-signal motion-safe:animate-pulse" },
  waiting: { label: "Waiting", dot: "bg-warn" },
};

function stationHref(station: StationNode["data"]["station"]): string | null {
  if (station.runId) return `../agents?run=${encodeURIComponent(station.runId)}`;
  if (station.verificationId) return `../verify?run=${encodeURIComponent(station.verificationId)}`;
  return null;
}

function StationCard({ data }: NodeProps<StationNode>) {
  const { station, side } = data;
  const Icon = ICON[station.id];
  const state = STATE[station.state];
  const href = stationHref(station);
  const body = (
    <>
      <span className={`block h-1 rounded-t-md ${ACCENT[station.id]}`} aria-hidden="true" />
      <span className="block px-3 py-2">
        <span className="flex items-center gap-1.5 text-sm font-semibold text-ink">
          <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
          {station.label}
        </span>
        <span className="mt-1 flex items-center gap-1.5 text-xs text-body">
          <span className={`h-2 w-2 shrink-0 rounded-full ${state.dot}`} aria-hidden="true" />
          {state.label}
        </span>
        <span className="mt-1 block truncate text-xs text-muted">{station.detail}</span>
        {station.markers.length > 0 && (
          <span className="mt-1.5 flex flex-wrap gap-1">
            {station.markers.map((marker) => (
              <span
                key={marker}
                className="rounded-full border border-line px-1.5 py-0.5 text-[10px] font-semibold uppercase text-body"
              >
                {marker}
              </span>
            ))}
          </span>
        )}
      </span>
    </>
  );
  const card = "block rounded-md border border-line bg-white text-left";
  // A role faces the orchestrator; the orchestrator has a pair of handles on each side.
  const faces: { position: Position; suffix: string }[] =
    side === "centre"
      ? [
          { position: Position.Top, suffix: "-top" },
          { position: Position.Bottom, suffix: "-bottom" },
        ]
      : [{ position: side === "above" ? Position.Bottom : Position.Top, suffix: "" }];
  return (
    <>
      {href ? (
        <Link
          to={href}
          relative="path"
          aria-label={`${station.label}: ${state.label}. ${station.detail}`}
          className={`nodrag nopan ${card} transition hover:border-line-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary`}
        >
          {body}
        </Link>
      ) : (
        <div className={card}>{body}</div>
      )}
      {faces.map(({ position, suffix }) => (
        <span key={suffix}>
          <Handle type="target" id={`in${suffix}`} position={position} style={{ left: "35%" }} />
          <Handle type="source" id={`out${suffix}`} position={position} style={{ left: "65%" }} />
        </span>
      ))}
    </>
  );
}

function FloorLine({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  markerEnd,
  data,
}: EdgeProps<FloorEdge>) {
  const [path, labelX, labelY] = getBezierPath({
    sourceX,
    sourceY,
    targetX,
    targetY,
    sourcePosition,
    targetPosition,
  });
  const active = data?.active ?? false;
  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        markerEnd={markerEnd}
        label={data?.label || undefined}
        labelX={labelX}
        labelY={labelY}
        labelStyle={{ fontSize: 11, fill: "#5a5852" }}
        labelBgStyle={{ fill: "#f7f7f4" }}
        labelBgPadding={[6, 3]}
        labelBgBorderRadius={4}
        style={{ stroke: active ? "#26251e" : "#cfcdc4", strokeWidth: active ? 1.5 : 1 }}
      />
      {data?.moving && (
        <circle r="4" className="fill-primary" data-testid="floor-travelling-dot">
          <animateMotion dur="2.4s" repeatCount="indefinite" path={path} />
        </circle>
      )}
    </>
  );
}

const NODE_TYPES = { station: StationCard };
const EDGE_TYPES = { floor: FloorLine };

/**
 * The drawing: one station per role and the lines between them. Read-only (nothing is dragged,
 * connected or zoomed, so the page scrolls through it); a station is a link to its run and a
 * request's line opens its text.
 */
export function FloorCanvas({
  model,
  narrow,
  reducedMotion,
  onOpenRequest,
}: {
  model: FloorModel;
  narrow: boolean;
  reducedMotion: boolean;
  onOpenRequest: (requestId: string) => void;
}) {
  const { nodes, edges } = useMemo(
    () => toFlow(model, { narrow, reducedMotion }),
    [model, narrow, reducedMotion],
  );
  return (
    <div
      className={`floor-canvas rounded-md border border-line bg-canvas ${narrow ? "h-[640px]" : "h-[380px]"}`}
      role="group"
      aria-label="Floor: the roles and what travels between them. Requests are listed below."
    >
      <ReactFlow
        // The layout changes with the width: mount again so the new one is fitted.
        key={narrow ? "narrow" : "wide"}
        nodes={nodes}
        edges={edges}
        nodeTypes={NODE_TYPES}
        edgeTypes={EDGE_TYPES}
        onEdgeClick={(_event, edge) => {
          if (edge.data?.requestId) onOpenRequest(edge.data.requestId);
        }}
        fitView
        fitViewOptions={{ padding: 0.08, maxZoom: 1 }}
        minZoom={0.3}
        nodesDraggable={false}
        nodesConnectable={false}
        nodesFocusable={false}
        edgesFocusable={false}
        elementsSelectable={false}
        panOnDrag={false}
        zoomOnScroll={false}
        zoomOnPinch={false}
        zoomOnDoubleClick={false}
        preventScrolling={false}
      />
    </div>
  );
}
