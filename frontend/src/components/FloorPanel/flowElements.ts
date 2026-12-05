import { MarkerType, type Edge, type Node } from "@xyflow/react";

import { cut, type FloorLink, type FloorModel, type Station, type StationId } from "./floorModel";

/**
 * Plan 12 C6: the floor model laid out for React Flow. Positions are fixed (nothing is
 * dragged): the roles in a row under the orchestrator, or around it on a narrow screen.
 */

export type StationSide = "above" | "below" | "centre";
export type StationNodeData = { station: Station; side: StationSide };
export type StationNode = Node<StationNodeData, "station">;
export type FloorEdgeData = {
  label: string;
  active: boolean;
  /** A dot travels along the line. Never with `prefers-reduced-motion`. */
  moving: boolean;
  requestId: string | null;
};
export type FloorEdge = Edge<FloorEdgeData, "floor">;

type Placement = { x: number; y: number; side: StationSide };

const WIDE_WIDTH = 168;
const NARROW_WIDTH = 150;

const WIDE: Record<StationId, Placement> = {
  orchestrator: { x: 416, y: 0, side: "centre" },
  developer: { x: 0, y: 200, side: "below" },
  devops: { x: 208, y: 200, side: "below" },
  qa: { x: 416, y: 200, side: "below" },
  reviewer: { x: 624, y: 200, side: "below" },
  architect: { x: 832, y: 200, side: "below" },
};

const NARROW: Record<StationId, Placement> = {
  // The architect is consulted by the developer: it sits on the developer's side, a row up.
  architect: { x: 83, y: 0, side: "above" },
  developer: { x: 0, y: 150, side: "above" },
  devops: { x: 166, y: 150, side: "above" },
  orchestrator: { x: 83, y: 320, side: "centre" },
  qa: { x: 0, y: 490, side: "below" },
  reviewer: { x: 166, y: 490, side: "below" },
};

const INK = "#26251e";
const LINE = "#cfcdc4";
const WIDE_LABEL = 60;
const NARROW_LABEL = 22;

function toEdge(
  link: FloorLink,
  layout: Record<StationId, Placement>,
  labelMax: number,
  reducedMotion: boolean,
): FloorEdge {
  // A role's handles face the orchestrator; the orchestrator has a pair on each side.
  const role = link.from === "orchestrator" ? link.to : link.from;
  const face = layout[role].side === "above" ? "top" : "bottom";
  const color = link.active ? INK : LINE;
  return {
    id: link.id,
    type: "floor",
    source: link.from,
    target: link.to,
    sourceHandle: link.from === "orchestrator" ? `out-${face}` : "out",
    targetHandle: link.to === "orchestrator" ? `in-${face}` : "in",
    markerEnd: { type: MarkerType.ArrowClosed, color },
    focusable: false,
    data: {
      label: cut(link.label, labelMax),
      active: link.active,
      moving: link.active && !reducedMotion,
      requestId: link.requestId,
    },
  };
}

export function toFlow(
  model: FloorModel,
  options: { narrow: boolean; reducedMotion: boolean },
): { nodes: StationNode[]; edges: FloorEdge[] } {
  const layout = options.narrow ? NARROW : WIDE;
  const width = options.narrow ? NARROW_WIDTH : WIDE_WIDTH;
  const labelMax = options.narrow ? NARROW_LABEL : WIDE_LABEL;
  return {
    nodes: model.stations.map((station) => ({
      id: station.id,
      type: "station",
      position: { x: layout[station.id].x, y: layout[station.id].y },
      width,
      data: { station, side: layout[station.id].side },
    })),
    edges: model.links.map((link) => toEdge(link, layout, labelMax, options.reducedMotion)),
  };
}
