'use client';

export const dynamic = 'force-dynamic';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ReactFlow,
  Controls,
  Background,
  applyNodeChanges,
  applyEdgeChanges,
  Node,
  Edge,
  NodeChange,
  EdgeChange,
  MarkerType,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { useAuth } from '@/lib/auth';
import { getGraph, getNode } from '@/lib/api';
import type { GraphEdge, GraphNode, GraphSnapshot } from '@/lib/types';
import { useResource } from '@/lib/useResource';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ErrorBlock, StateBlock } from '@/components/ui/state-block';
import { LoadingSpinner } from '@/components/ui/spinner';
import { EDGE_COLORS, ENTITY_COLORS, NODE_FALLBACK } from '@/lib/colors';
import { formatCount, humanLabel } from '@/lib/format';
import {
  Search,
  RefreshCw,
  GitBranch,
  Info,
} from 'lucide-react';

type NodeDetail = { node: GraphNode; edges: GraphEdge[] };

/** Layout is a fixed grid, not a force simulation: the snapshot only promises an ordering, and a
 *  graph that jumps between loads is harder to read than one that is merely untidy. */
function toFlowData(data: GraphSnapshot): { nodes: Node[]; edges: Edge[] } {
  const flowNodes: Node[] = data.nodes.map((n, i) => {
    const color = ENTITY_COLORS[n.entity_type] || NODE_FALLBACK;
    const row = Math.floor(i / 4);
    const col = i % 4;

    return {
      id: n.id,
      position: { x: col * 290 + 40, y: row * 190 + 40 },
      data: { label: n.label, entity_type: n.entity_type, properties: n.properties },
      style: {
        background: color.bg,
        color: color.text,
        border: `2px solid ${color.border}`,
        borderRadius: '12px',
        padding: '10px',
        fontSize: '11px',
        fontWeight: '600',
        width: '230px',
      },
    };
  });

  const flowEdges: Edge[] = data.edges.map((e) => ({
    id: e.id,
    source: e.source,
    target: e.target,
    label: humanLabel(e.relation),
    animated: e.relation === 'CONTRADICTS' || e.relation === 'REVIEWED_UNDER',
    style: {
      stroke: e.relation === 'CONTRADICTS' ? EDGE_COLORS.contradicts : EDGE_COLORS.default,
      strokeWidth: 2,
    },
    markerEnd: {
      type: MarkerType.ArrowClosed,
      color: e.relation === 'CONTRADICTS' ? EDGE_COLORS.contradicts : EDGE_COLORS.default,
    },
    labelStyle: {
      fontSize: 9,
      fontFamily: '"JetBrains Mono", monospace',
      fill: EDGE_COLORS.label,
      fontWeight: 700,
    },
    labelBgStyle: {
      fill: EDGE_COLORS.labelBg,
      fillOpacity: 0.95,
      rx: 4,
      ry: 4,
    },
  }));

  return { nodes: flowNodes, edges: flowEdges };
}

function GraphExplorerPage() {
  const { currentOrg } = useAuth();
  const [search, setSearch] = useState('');
  /** Only a committed search reaches the request, so typing does not re-traverse the graph. */
  const [query, setQuery] = useState('');

  const [nodes, setNodes] = useState<Node[]>([]);
  const [edges, setEdges] = useState<Edge[]>([]);
  const [selectedNode, setSelectedNode] = useState<NodeDetail | null>(null);
  const [nodeBusy, setNodeBusy] = useState(false);
  const [nodeError, setNodeError] = useState<string | null>(null);
  const [lastNodeId, setLastNodeId] = useState<string | null>(null);

  const graph = useResource(() => getGraph(query || undefined), {
    deps: [currentOrg?.id, query],
    isEmpty: (data) => data.nodes.length === 0,
  });

  const flow = useMemo(() => (graph.data ? toFlowData(graph.data) : { nodes: [], edges: [] }), [graph.data]);

  useEffect(() => {
    setNodes(flow.nodes);
    setEdges(flow.edges);
    // A selection from the previous traversal is not evidence about this one; keeping it would
    // show provenance for an entity that may not be in the visible set.
    setSelectedNode(null);
    setNodeError(null);
    setLastNodeId(null);
  }, [flow]);

  const runSearch = () => {
    setQuery(search.trim());
    graph.refetch();
  };

  const onNodesChange = useCallback(
    (changes: NodeChange[]) => setNodes((nds) => applyNodeChanges(changes, nds)),
    []
  );

  const onEdgesChange = useCallback(
    (changes: EdgeChange[]) => setEdges((eds) => applyEdgeChanges(changes, eds)),
    []
  );

  /** A caption on each of ~360 edges is wallpaper. The relation is named where it answers a
   *  question — the edges of the entity you selected — and the legend counts the rest. */
  const shownEdges = useMemo(
    () =>
      edges.map((e) => ({
        ...e,
        label:
          selectedNode && (e.source === selectedNode.node.id || e.target === selectedNode.node.id)
            ? e.label
            : undefined,
      })),
    [edges, selectedNode]
  );

  const relations = useMemo(() => {
    const counts = new Map<string, number>();
    for (const e of graph.data?.edges ?? []) counts.set(e.relation, (counts.get(e.relation) ?? 0) + 1);
    return [...counts.entries()].sort((a, b) => b[1] - a[1]);
  }, [graph.data]);

  const loadNode = async (id: string) => {
    // Two clicks are two requests, and the second can answer first — the inspector would then show
    // whichever arrived last rather than the node the reviewer chose.
    if (nodeBusy) return;
    setNodeBusy(true);
    setNodeError(null);
    try {
      const detail = await getNode(id);
      setSelectedNode(detail);
    } catch (err: any) {
      setSelectedNode(null);
      setNodeError(err?.message || 'This entity’s provenance could not be read.');
    } finally {
      setNodeBusy(false);
    }
  };

  const handleNodeClick = (_: any, node: Node) => {
    setLastNodeId(node.id);
    void loadNode(node.id);
  };

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between border-b border-white/10 pb-4">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-white">Knowledge graph</h1>
          <p className="mt-1 text-xs text-white/50">
            Entities and relations behind every review.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="relative w-64">
            <Search className="absolute left-3 top-2.5 h-3.5 w-3.5 text-white/35" aria-hidden="true" />
            <input
              type="text"
              aria-label="Search graph entities"
              placeholder="Search entities"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && runSearch()}
              className="w-full rounded-lg border border-white/10 bg-white/[0.04] py-1.5 pl-8 pr-3 text-xs text-white placeholder-white/30 focus:border-sakura-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400"
            />
          </div>
          <Button
            variant="outline"
            size="sm"
            onClick={runSearch}
            disabled={graph.isReloading}
            className="gap-1.5 text-xs"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${graph.isReloading ? 'animate-spin' : ''}`} />
            {query ? 'Search' : 'Refresh'}
          </Button>
        </div>
      </div>

      {/* Graph canvas + provenance inspector */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-4">
        <div className="lg:col-span-3">
          <Card className="overflow-hidden">
            <div className="bg-ink-void">
              <StateBlock
                resource={graph}
                skeletonRows={3}
                errorTitle="The graph could not be loaded"
                emptyTitle={query ? `No entity matches “${query}”` : 'This workspace has no graph yet'}
                emptyBody={
                  query
                    ? 'The traversal ran and found nothing for this term.'
                    : 'Approve knowledge or run a review to create nodes.'
                }
                emptyAction={
                  query ? (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        setSearch('');
                        setQuery('');
                      }}
                    >
                      Clear search
                    </Button>
                  ) : (
                    <Button size="sm" variant="outline" onClick={graph.refetch} className="gap-1.5">
                      <RefreshCw className="h-3.5 w-3.5" /> Refresh
                    </Button>
                  )
                }
              >
                {() => (
                  <div className="h-[560px] w-full">
                    <ReactFlow
                      nodes={nodes}
                      edges={shownEdges}
                      onNodesChange={onNodesChange}
                      onEdgesChange={onEdgesChange}
                      onNodeClick={handleNodeClick}
                      proOptions={{ hideAttribution: true }}
                      fitView
                    >
                      <Background color="rgba(250, 9, 128, 0.12)" gap={24} size={1} />
                      <Controls className="overflow-hidden rounded-lg border border-white/10 bg-ink-900/70 text-white backdrop-blur-md" />
                    </ReactFlow>
                  </div>
                )}
              </StateBlock>
            </div>
            {nodes.length > 0 && (
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-t border-white/10 px-3 py-2 text-[11px]">
                <span className="font-semibold text-white/50">Legend</span>
                {Object.entries(ENTITY_COLORS).map(([key, col]) => (
                  <span key={key} className="inline-flex items-center gap-1.5">
                    <span
                      className="h-2 w-2 rounded-full"
                      style={{ backgroundColor: col.border }}
                    />
                    <span className="text-white/60">{humanLabel(key)}</span>
                  </span>
                ))}
                <span className="ml-2 font-semibold text-white/50">Relations</span>
                {relations.map(([relation, n]) => (
                  <span key={relation} className="inline-flex items-center gap-1.5">
                    <span
                      className="h-0.5 w-4 rounded"
                      style={{
                        backgroundColor:
                          relation === 'CONTRADICTS' ? EDGE_COLORS.contradicts : EDGE_COLORS.default,
                      }}
                    />
                    <span className="text-white/60">
                      {humanLabel(relation)} <span className="tabular-nums text-white/35">{n}</span>
                    </span>
                  </span>
                ))}
                {!selectedNode && relations.length > 0 && (
                  <span className="text-white/35">Select an entity to name its relations</span>
                )}
              </div>
            )}
          </Card>
        </div>

        {/* Selected node inspector */}
        <div className="lg:col-span-1">
          <Card className="flex h-full flex-col">
            <CardHeader className="border-b border-white/10 px-4 py-3">
              <CardTitle className="flex items-center gap-1.5 text-xs font-semibold text-white">
                <Info className="h-4 w-4 text-white/50" />
                Node provenance
              </CardTitle>
            </CardHeader>
            <CardContent className="flex-1 space-y-3 px-4 py-3 text-xs">
              {nodeBusy ? (
                <div className="flex h-40 flex-col items-center justify-center gap-2 text-white/50">
                  <LoadingSpinner size="default" />
                  <p className="text-xs">Reading provenance…</p>
                </div>
              ) : nodeError ? (
                <ErrorBlock
                  error={{ message: nodeError } as Error}
                  title="Provenance could not be read"
                  onRetry={() => lastNodeId && void loadNode(lastNodeId)}
                />
              ) : selectedNode ? (
                <div className="space-y-3">
                  <div>
                    <Badge variant="secondary" className="text-[11px]" title={selectedNode.node.entity_type}>
                      {humanLabel(selectedNode.node.entity_type)}
                    </Badge>
                    <h4 className="mt-1.5 text-xs font-semibold text-white">{selectedNode.node.label}</h4>
                    <p className="mt-0.5 truncate font-mono text-[11px] text-white/40" title={selectedNode.node.id}>
                      ID: {selectedNode.node.id.slice(0, 12)}…
                    </p>
                  </div>

                  {selectedNode.node.ref_id && (
                    <div className="rounded-lg border border-white/10 bg-white/[0.03] px-2.5 py-2">
                      <span className="block text-[11px] font-semibold text-white/50">Source object</span>
                      <p className="truncate font-mono text-[11px] text-white/80" title={selectedNode.node.ref_id}>
                        {selectedNode.node.ref_id.slice(0, 12)}…
                      </p>
                    </div>
                  )}

                  <div>
                    <span className="mb-1 block text-[11px] font-semibold text-white/60">
                      Relations <span className="tabular-nums text-white/40">({formatCount(selectedNode.edges.length)})</span>
                    </span>
                    {selectedNode.edges.length === 0 ? (
                      <p className="rounded-lg border border-dashed border-white/15 px-2.5 py-2 text-[11px] text-white/50">
                        Nothing links to this entity yet.
                      </p>
                    ) : (
                      <div className="scrollbar-thin max-h-48 space-y-1.5 overflow-y-auto pr-1">
                        {selectedNode.edges.map((e, idx) => {
                          const why = typeof e.provenance?.why === 'string' ? e.provenance.why : null;
                          const by =
                            typeof e.provenance?.established_by === 'string'
                              ? e.provenance.established_by
                              : null;
                          return (
                            <div
                              key={idx}
                              className="space-y-0.5 rounded-lg border border-white/10 bg-white/[0.03] p-2 text-[11px]"
                            >
                              <div className="flex items-center justify-between gap-2">
                                <span className="text-white/85" title={e.relation}>
                                  {humanLabel(e.relation)}
                                </span>
                                {by && <span className="text-[11px] text-white/45">by {by}</span>}
                              </div>
                              {why && <p className="text-white/60">&ldquo;{why}&rdquo;</p>}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>

                  {selectedNode.node.properties && Object.keys(selectedNode.node.properties).length > 0 && (
                    <div>
                      <span className="mb-1 block text-[11px] font-semibold text-white/60">Metadata</span>
                      <pre className="scrollbar-thin max-h-36 overflow-y-auto rounded-lg border border-white/10 bg-ink-void p-2 font-mono text-[11px] text-white/70">
                        {JSON.stringify(selectedNode.node.properties, null, 2)}
                      </pre>
                    </div>
                  )}
                </div>
              ) : (
                <div className="flex h-40 flex-col items-center justify-center text-center">
                  <GitBranch className="mb-2 h-7 w-7 stroke-1 text-white/25" />
                  <p className="text-xs text-white/70">Select a node</p>
                  <p className="mt-1 text-[11px] text-white/40">Its origins, relations and metadata appear here.</p>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}

export default GraphExplorerPage;
