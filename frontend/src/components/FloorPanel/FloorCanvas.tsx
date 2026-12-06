import { createContext, useContext, useMemo } from "react";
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

import { GLOSSARY, type GlossaryTerm } from "../../lib/glossary";
import { Tooltip } from "../ui/Tooltip";
import type { FloorModel, Station, StationId, StationState } from "./floorModel";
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

const TERM: Record<StationId, GlossaryTerm> = {
  orchestrator: "Orchestrator",
  developer: "Developer",
  devops: "DevOps",
  qa: "QA",
  reviewer: "Reviewer",
  architect: "Architect",
};

/**
 * Plan 14 E3: a station selects what the detail panel shows instead of leaving the page. React
 * Flow hands a node only its `data`, so the selection reaches the cards through this context.
 */
const SelectionContext = createContext<{
  selectedId: StationId | null;
  onSelect: (station: Station) => void;
}>({ selectedId: null, onSelect: () => undefined });

/** A station has something to show: its role's newest run, or the orchestrator's verification. */
function isSelectable(station: Station): boolean {
  return station.runId !== null || station.verificationId !== null;
}

function StationCard({ data }: NodeProps<StationNode>) {
  const { station, side } = data;
  const Icon = ICON[station.id];
  const state = STATE[station.state];
  const { selectedId, onSelect } = useContext(SelectionContext);
  const selectable = isSelectable(station);
  const pressed = selectable && selectedId === station.id;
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
  const card = `block w-full rounded-md border bg-white text-left ${
    pressed ? "border-ink ring-2 ring-ink" : "border-line"
  }`;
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
      {/* Always a button, so the role's explanation is reachable by keyboard; one with nothing
          to show yet (a role that never ran) is aria-disabled and does nothing. */}
      <Tooltip content={GLOSSARY[TERM[station.id]]}>
        <button
          type="button"
          aria-label={`${station.label}: ${state.label}. ${station.detail}`}
          aria-pressed={selectable ? pressed : undefined}
          aria-disabled={selectable ? undefined : true}
          onClick={() => {
            if (selectable) onSelect(station);
          }}
          className={`nodrag nopan ${card} transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
            selectable ? "hover:border-line-strong" : "cursor-default"
          }`}
        >
          {body}
        </button>
      </Tooltip>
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
 * connected or zoomed, so the page scrolls through it); a station selects its run for the detail
 * panel and a request's line opens its text.
 */
export function FloorCanvas({
  model,
  narrow,
  reducedMotion,
  onOpenRequest,
  selectedStationId,
  onSelectStation,
}: {
  model: FloorModel;
  narrow: boolean;
  reducedMotion: boolean;
  onOpenRequest: (requestId: string) => void;
  selectedStationId: StationId | null;
  onSelectStation: (station: Station) => void;
}) {
  const { nodes, edges } = useMemo(
    () => toFlow(model, { narrow, reducedMotion }),
    [model, narrow, reducedMotion],
  );
  const selection = useMemo(
    () => ({ selectedId: selectedStationId, onSelect: onSelectStation }),
    [selectedStationId, onSelectStation],
  );
  return (
    <SelectionContext.Provider value={selection}>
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
    </SelectionContext.Provider>
  );
}
