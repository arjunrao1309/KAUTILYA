import { useMemo, useState } from "react";
import {
  Background,
  Controls,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
  type NodeTypes,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  FileText,
  Layers,
  Link2,
  Network,
  Quote,
  ShieldAlert,
} from "lucide-react";
import type { DossierGraph, GraphNode } from "@/lib/api";
import { EmptyState, Panel } from "@/components/ui";

// React Flow edge stroke colours. Tailwind classes cannot colour an SVG stroke,
// so the palette is mirrored here.
const STROKE: Record<string, string> = {
  membership: "#475569",
  correlation_confirmed: "#22c55e",
  correlation: "#e0a53a",
  source_dependency: "#f97316",
  contradiction: "#ef4444",
  evidence: "#334155",
  claim: "#334155",
  entity: "#64748b",
};

const KIND_STYLE: Record<string, string> = {
  dossier: "border-saffron-500 bg-saffron-500/10 text-saffron-200",
  report: "border-sky-500/60 bg-sky-500/10 text-sky-200",
  evidence: "border-ink-600 bg-ink-800 text-ink-200",
  claim: "border-ink-700 bg-ink-950 text-ink-300",
  entity: "border-ink-700 bg-ink-900 text-ink-300",
};

const KIND_ICON: Record<string, typeof FileText> = {
  dossier: Layers,
  report: FileText,
  evidence: FileText,
  claim: Quote,
  entity: Network,
};

type KNodeData = {
  label: string;
  subtitle: string | null;
  status: string | null;
  kind: string;
};

function KautilyaNode({ data }: NodeProps<Node<KNodeData>>) {
  const Icon = KIND_ICON[data.kind] ?? FileText;
  return (
    <div
      className={`w-56 border px-3 py-2 text-left ${KIND_STYLE[data.kind] ?? KIND_STYLE.evidence}`}
      title={data.subtitle ?? undefined}
    >
      <div className="flex items-center gap-1.5">
        <Icon className="h-3 w-3 shrink-0" />
        <span className="font-mono text-[9px] uppercase tracking-[0.14em] opacity-70">{data.kind}</span>
        {data.status && (
          <span className="ml-auto font-mono text-[9px] uppercase tracking-[0.1em] opacity-70">
            {data.status}
          </span>
        )}
      </div>
      <p className="mt-1 truncate text-xs font-medium">{data.label}</p>
      {data.subtitle && <p className="mt-0.5 truncate text-[10px] opacity-70">{data.subtitle}</p>}
    </div>
  );
}

const nodeTypes: NodeTypes = { kautilya: KautilyaNode };

function buildFlow(
  graph: DossierGraph,
  showEvidence: boolean,
  showClaims: boolean,
): { nodes: Node[]; edges: Edge[] } {
  const visible = new Set<string>();
  for (const node of graph.nodes) {
    if (node.kind === "dossier" || node.kind === "report") visible.add(node.id);
    else if (node.kind === "evidence" && showEvidence) visible.add(node.id);
    else if (node.kind === "claim" && showClaims) visible.add(node.id);
    else if (node.kind === "entity") visible.add(node.id);
  }

  const reports = graph.nodes.filter((n) => n.kind === "report" && visible.has(n.id));
  const pos = new Map<string, { x: number; y: number }>();
  const dossier = graph.nodes.find((n) => n.kind === "dossier");
  if (dossier) pos.set(dossier.id, { x: 0, y: 0 });

  const rowGap = 150;
  const centre = (reports.length - 1) / 2;
  reports.forEach((report, index) => {
    const y = (index - centre) * rowGap;
    pos.set(report.id, { x: 340, y });

    const childrenOf = (kind: string) =>
      graph.edges
        .filter((e) => e.kind === kind && e.source === report.id && visible.has(e.target))
        .map((e) => e.target);

    const evidenceIds = showEvidence ? childrenOf("evidence") : [];
    evidenceIds.forEach((id, j) => {
      pos.set(id, { x: 660, y: y + (j - (evidenceIds.length - 1) / 2) * 84 });
    });
    const claimIds = showClaims ? childrenOf("claim") : [];
    claimIds.forEach((id, j) => {
      pos.set(id, { x: 1000, y: y + (j - (claimIds.length - 1) / 2) * 56 });
    });
  });

  const nodes: Node[] = [];
  for (const node of graph.nodes) {
    if (!visible.has(node.id)) continue;
    const position = pos.get(node.id) ?? { x: 0, y: 0 };
    nodes.push({
      id: node.id,
      type: "kautilya",
      position,
      sourcePosition: Position.Right,
      targetPosition: Position.Left,
      data: { label: node.label, subtitle: node.subtitle, status: node.status, kind: node.kind },
    });
  }

  const edges: Edge[] = [];
  for (const edge of graph.edges) {
    if (!visible.has(edge.source) || !visible.has(edge.target)) continue;
    const key = edge.kind === "correlation" && edge.human_confirmed ? "correlation_confirmed" : edge.kind;
    const stroke = STROKE[key] ?? STROKE.membership;
    edges.push({
      id: edge.id,
      source: edge.source,
      target: edge.target,
      label: edge.kind === "membership" ? undefined : edge.label,
      animated: edge.machine_proposed && !edge.human_confirmed,
      labelStyle: { fill: "#94a3b8", fontSize: 9, fontFamily: "monospace" },
      labelBgStyle: { fill: "#0b0f17", fillOpacity: 0.8 },
      style: {
        stroke,
        strokeWidth: edge.kind === "correlation" || edge.kind === "contradiction" ? 2 : 1,
        strokeDasharray: edge.kind === "source_dependency" ? "5 3" : undefined,
      },
      markerEnd: { type: MarkerType.ArrowClosed, color: stroke, width: 14, height: 14 },
    });
  }
  return { nodes, edges };
}

function LegendRow({ colour, dashed, label }: { colour: string; dashed?: boolean; label: string }) {
  return (
    <span className="flex items-center gap-1.5">
      <span
        className="inline-block h-0 w-5 border-t-2"
        style={{ borderColor: colour, borderStyle: dashed ? "dashed" : "solid" }}
      />
      {label}
    </span>
  );
}

export default function RelationshipGraph({
  graph,
  onNodeClick,
}: {
  graph: DossierGraph;
  onNodeClick?: (node: GraphNode) => void;
}) {
  const [showEvidence, setShowEvidence] = useState(false);
  const [showClaims, setShowClaims] = useState(false);

  const { nodes, edges } = useMemo(
    () => buildFlow(graph, showEvidence, showClaims),
    [graph, showEvidence, showClaims],
  );

  const byId = useMemo(() => new Map(graph.nodes.map((n) => [n.id, n])), [graph.nodes]);

  if (graph.nodes.length === 0) {
    return (
      <Panel title="Relationship explorer" bodyClassName="p-5">
        <EmptyState icon={Network} message="No relationships have been derived for this dossier yet." />
      </Panel>
    );
  }

  return (
    <Panel
      title="Relationship explorer"
      actions={
        <div className="flex flex-wrap items-center gap-3 font-mono text-[10px] uppercase tracking-[0.12em] text-ink-500">
          <span>{graph.counts.reports ?? 0} reports</span>
          <span className="text-ink-700">·</span>
          <span>{graph.counts.correlations ?? 0} links</span>
          <span className="text-ink-700">·</span>
          <span>{graph.counts.source_dependencies ?? 0} shared-source</span>
        </div>
      }
      bodyClassName="p-0"
    >
      <div className="flex flex-wrap items-center gap-4 border-b border-ink-800 px-5 py-3">
        <span className="flex items-center gap-2 font-mono text-[10px] uppercase tracking-[0.12em] text-ink-400">
          <Network className="h-3.5 w-3.5 text-saffron-400" />
          Layers
        </span>
        <label className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.12em] text-ink-400">
          <input
            type="checkbox"
            checked={showEvidence}
            onChange={(e) => setShowEvidence(e.target.checked)}
            className="accent-saffron-500"
          />
          Evidence ({graph.counts.evidence ?? 0})
        </label>
        <label className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.12em] text-ink-400">
          <input
            type="checkbox"
            checked={showClaims}
            onChange={(e) => setShowClaims(e.target.checked)}
            className="accent-saffron-500"
          />
          Claims ({graph.counts.claims ?? 0})
        </label>
        <div className="ml-auto flex flex-wrap items-center gap-3 font-mono text-[10px] uppercase tracking-[0.12em] text-ink-500">
          <LegendRow colour={STROKE.correlation} label="machine proposal" />
          <LegendRow colour={STROKE.correlation_confirmed} label="human-confirmed" />
          <LegendRow colour={STROKE.source_dependency} dashed label="shared source" />
          <LegendRow colour={STROKE.contradiction} label="contradiction" />
        </div>
      </div>

      {graph.notices.length > 0 && (
        <p className="border-b border-ink-800 px-5 py-2 font-mono text-[10px] text-saffron-300">
          {graph.notices.join(" ")}
        </p>
      )}

      <div style={{ height: 520 }} className="bg-ink-950">
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          fitView
          minZoom={0.15}
          proOptions={{ hideAttribution: true }}
          onNodeClick={(_, node) => {
            const original = byId.get(node.id);
            if (original && onNodeClick) onNodeClick(original);
          }}
        >
          <Background color="#1e293b" gap={22} />
          <MiniMap
            pannable
            zoomable
            style={{ background: "#0b0f17" }}
            nodeColor={(n) => {
              const kind = (n.data as { kind?: string }).kind ?? "evidence";
              if (kind === "dossier") return "#e0a53a";
              if (kind === "report") return "#38bdf8";
              return "#475569";
            }}
          />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>

      <p className="flex items-center gap-2 border-t border-ink-800 px-5 py-2 font-mono text-[10px] text-ink-500">
        <ShieldAlert className="h-3.5 w-3.5" />
        Animated edges are machine proposals awaiting an analyst decision; solid green edges were
        confirmed by a human. Shared-source edges are dependencies, never corroboration.
      </p>
      <p className="flex items-center gap-2 border-t border-ink-800 px-5 py-2 font-mono text-[10px] text-ink-600">
        <Link2 className="h-3.5 w-3.5" />
        Click a node to open its supporting material.
      </p>
    </Panel>
  );
}
