import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import dagre from '@dagrejs/dagre';
import {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useNodesState,
  useReactFlow,
  useStore,
} from '@xyflow/react';
import type { Edge, Node, NodeProps } from '@xyflow/react';
import { ArrowDownLeft, ArrowUpRight, FileCode, Search, X } from 'lucide-react';
import type { ArchEdge, ArchNode, ArchitectureResponse } from '../types/api';
import {
  EmptyState,
  ErrorState,
  LoadingState,
  StudioStyles,
  useJson,
  useTheme,
} from './MermaidCanvas';
import type { ThemeName } from './MermaidCanvas';

type InspectSource = (path: string, start?: number, end?: number) => void;
type Direction = 'LR' | 'TB';
type Tone = 'idle' | 'selected' | 'upstream' | 'downstream' | 'match' | 'dim';
type ModuleData = { module: ArchNode; name: string; direction: Direction; tone: Tone };
type ModuleNode = Node<ModuleData, 'module'>;

const NODE_WIDTH = 208;
const NODE_HEIGHT = 84;
const ALL_GROUPS = '';
/** Below this zoom the card details are illegible, so only the name is drawn, large. */
const COMPACT_BELOW = 0.62;

const EDGE_COLORS: Record<ThemeName, { idle: string; upstream: string; downstream: string }> = {
  dark: { idle: '#5b5e69', upstream: '#f59e0b', downstream: '#10b981' },
  light: { idle: '#a3a19a', upstream: '#b45309', downstream: '#047857' },
};

const isTestPath = (path: string) => /(^|\/)(tests?|__tests__)\//.test(path);

const edgeId = (edge: ArchEdge) => `${edge.source}→${edge.target}`;

/** Layer connected modules with Dagre and park unconnected ones in a grid below. */
function layoutModules(modules: ArchNode[], edges: ArchEdge[], direction: Direction): ModuleNode[] {
  const linked = new Set(edges.flatMap((edge) => [edge.source, edge.target]));
  const graph = new dagre.graphlib.Graph();
  graph.setGraph({ rankdir: direction, nodesep: 18, edgesep: 6, ranksep: 64 });
  graph.setDefaultEdgeLabel(() => ({}));
  for (const { id } of modules) {
    if (linked.has(id)) graph.setNode(id, { width: NODE_WIDTH, height: NODE_HEIGHT });
  }
  for (const edge of edges) graph.setEdge(edge.source, edge.target);
  if (linked.size) dagre.layout(graph);

  const gap = 18;
  const bounds = graph.graph() as { width?: number; height?: number };
  const loose = modules.filter((module) => !linked.has(module.id));
  const top = linked.size ? (bounds.height ?? 0) + 60 : 0;
  const pitch = NODE_WIDTH + gap;
  // Empty columns, one left and two right, keep the grid clear of the controls and minimap.
  const inset = linked.size ? pitch : 0;
  const columns = Math.max(
    1,
    Math.floor(((linked.size ? (bounds.width ?? 0) : 0) + gap - 3 * inset) / pitch),
    Math.ceil(Math.sqrt(loose.length)),
  );
  const slots = new Map(loose.map((module, index) => [module.id, index]));

  // Several "__init__.py" or "setup.py" cards say nothing, so name their folder too.
  const uses = new Map<string, number>();
  for (const { label } of modules) uses.set(label, (uses.get(label) ?? 0) + 1);
  const nameOf = ({ id, label }: ArchNode) =>
    label === '__init__.py' || (uses.get(label) ?? 0) > 1 ? id.split('/').slice(-2).join('/') : label;

  return modules.map((module) => {
    const slot = slots.get(module.id);
    const centre = slot === undefined ? graph.node(module.id) : null;
    return {
      id: module.id,
      type: 'module',
      position: centre
        ? { x: centre.x - NODE_WIDTH / 2, y: centre.y - NODE_HEIGHT / 2 }
        : {
            x: inset + ((slot ?? 0) % columns) * pitch,
            y: top + Math.floor((slot ?? 0) / columns) * (NODE_HEIGHT + gap),
          },
      width: NODE_WIDTH,
      height: NODE_HEIGHT,
      sourcePosition: direction === 'LR' ? Position.Right : Position.Bottom,
      targetPosition: direction === 'LR' ? Position.Left : Position.Top,
      ariaLabel: `${module.id}, ${module.in_degree} importers, ${module.out_degree} imports`,
      data: { module, name: nameOf(module), direction, tone: 'idle' },
    };
  });
}

const TONE_CLASS: Record<Tone, string> = {
  idle: 'border-(--s-line-strong)',
  selected: 'border-(--s-ink) shadow-[0_0_0_2px_var(--s-ink)]',
  upstream: 'border-(--s-accent) shadow-[0_0_0_1px_var(--s-accent)]',
  downstream: 'border-(--s-verified) shadow-[0_0_0_1px_var(--s-verified)]',
  match: 'border-(--s-accent) shadow-[0_0_0_2px_var(--s-accent)]',
  dim: 'border-(--s-line) opacity-30',
};

const ModuleCard = memo(function ModuleCard({ data }: NodeProps<ModuleNode>) {
  const { module, name, direction, tone } = data;
  const horizontal = direction === 'LR';
  const compact = useStore((store) => store.transform[2] < COMPACT_BELOW);
  return (
    <div
      className={`rl-module flex h-full flex-col justify-between rounded-lg border bg-(--s-surface) px-3 py-2 text-left transition-[opacity,box-shadow,border-color] duration-150 ${TONE_CLASS[tone]}`}
      title={module.id}
    >
      <Handle
        type="target"
        position={horizontal ? Position.Left : Position.Top}
        isConnectable={false}
        className="!h-1.5 !w-1.5 !min-w-0 !border-0 !bg-(--s-faint)"
      />
      {compact ? (
        <span className="line-clamp-2 flex-1 content-center text-[27px] leading-[1.12] font-semibold tracking-tight wrap-anywhere text-(--s-ink)">
          {/* Zero-width spaces let long names wrap at separators. */}
          {name.replace(/([/_])(?=[^/_])/g, '$1\u200b')}
        </span>
      ) : (
        <>
          <div className="flex items-center justify-between gap-2">
            <span className="rl-mono truncate text-[13px] font-semibold text-(--s-ink)">
              {name}
            </span>
            <span className="flex shrink-0 items-center gap-1.5 text-[11px] text-(--s-muted) tabular-nums">
              <span className="inline-flex items-center" title={`Imported by ${module.in_degree}`}>
                <ArrowDownLeft size={11} className="text-(--s-verified-ink)" aria-hidden />
                {module.in_degree}
              </span>
              <span className="inline-flex items-center" title={`Imports ${module.out_degree}`}>
                <ArrowUpRight size={11} className="text-(--s-accent-ink)" aria-hidden />
                {module.out_degree}
              </span>
            </span>
          </div>
          <div className="flex">
            <span className="rl-pill max-w-full truncate !py-0">{module.group}</span>
          </div>
          <p className="text-[11px] text-(--s-muted) tabular-nums">
            {module.line_count.toLocaleString()} lines · {module.symbol_count} symbols
          </p>
        </>
      )}
      <Handle
        type="source"
        position={horizontal ? Position.Right : Position.Bottom}
        isConnectable={false}
        className="!h-1.5 !w-1.5 !min-w-0 !border-0 !bg-(--s-faint)"
      />
    </div>
  );
});

const nodeTypes = { module: ModuleCard };

export function ArchitectureGraph(props: { repoId: number; onInspectSource: InspectSource }) {
  const { data, error, loading, reload } = useJson<ArchitectureResponse>(
    `/api/v1/repositories/${props.repoId}/architecture`,
  );
  let content;
  if (error) {
    content = <ErrorState title="The import graph did not load" message={error} onRetry={reload} />;
  } else if (!data || loading) {
    content = <LoadingState label="Loading the import graph…" />;
  } else if (!data.nodes.length) {
    content = (
      <EmptyState title="No modules to map">
        None of the indexed files are in a language RepoLens reads imports from.
      </EmptyState>
    );
  } else {
    content = (
      <ReactFlowProvider>
        <GraphWorkspace architecture={data} onInspectSource={props.onInspectSource} />
      </ReactFlowProvider>
    );
  }
  return (
    <div className="rl-studio min-w-0">
      <StudioStyles />
      {content}
    </div>
  );
}

function GraphWorkspace({
  architecture,
  onInspectSource,
}: {
  architecture: ArchitectureResponse;
  onInspectSource: InspectSource;
}) {
  const theme = useTheme();
  const flow = useReactFlow<ModuleNode>();
  // A repository made only of tests would otherwise open on an empty canvas.
  const [showTests, setShowTests] = useState(() =>
    architecture.nodes.every((node) => isTestPath(node.id)),
  );
  const [group, setGroup] = useState(ALL_GROUPS);
  const [direction, setDirection] = useState<Direction>('LR');
  const [query, setQuery] = useState('');
  const [nodes, setNodes, onNodesChange] = useNodesState<ModuleNode>([]);
  const matchCursor = useRef(-1);

  const scoped = useMemo(
    () => architecture.nodes.filter((node) => showTests || !isTestPath(node.id)),
    [architecture, showTests],
  );
  const groups = useMemo(() => {
    const counts = new Map<string, number>();
    for (const node of scoped) counts.set(node.group, (counts.get(node.group) ?? 0) + 1);
    return [...counts].sort(([a], [b]) => a.localeCompare(b));
  }, [scoped]);
  // Hiding tests can remove the chosen group; show everything rather than nothing.
  const activeGroup = groups.some(([name]) => name === group) ? group : ALL_GROUPS;

  const visible = useMemo(
    () => (activeGroup ? scoped.filter((node) => node.group === activeGroup) : scoped),
    [scoped, activeGroup],
  );
  const visibleIds = useMemo(() => new Set(visible.map((node) => node.id)), [visible]);
  const visibleEdges = useMemo(
    () =>
      architecture.edges.filter(
        (edge) => visibleIds.has(edge.source) && visibleIds.has(edge.target),
      ),
    [architecture, visibleIds],
  );
  const layout = useMemo(
    () => layoutModules(visible, visibleEdges, direction),
    [visible, visibleEdges, direction],
  );

  useEffect(() => {
    setNodes((previous) => {
      const selected = previous.find((node) => node.selected)?.id;
      return layout.map((node) => (node.id === selected ? { ...node, selected: true } : node));
    });
    const frame = requestAnimationFrame(() => {
      void flow.fitView({ padding: 0.04, minZoom: 0.28, maxZoom: 1 });
    });
    return () => cancelAnimationFrame(frame);
  }, [layout, setNodes, flow]);

  const selectedId = nodes.find((node) => node.selected)?.id ?? null;
  const selected = useMemo(
    () => architecture.nodes.find((node) => node.id === selectedId) ?? null,
    [architecture, selectedId],
  );
  const { imports, importers } = useMemo(
    () => ({
      imports: architecture.edges.filter((edge) => edge.source === selectedId),
      importers: architecture.edges.filter((edge) => edge.target === selectedId),
    }),
    [architecture, selectedId],
  );

  const needle = query.trim().toLowerCase();
  const matches = useMemo(
    () => (needle ? visible.filter((node) => node.id.toLowerCase().includes(needle)) : []),
    [visible, needle],
  );

  const tones = useMemo(() => {
    const result = new Map<string, Tone>();
    if (selectedId) {
      for (const edge of importers) result.set(edge.source, 'downstream');
      for (const edge of imports) result.set(edge.target, 'upstream');
      result.set(selectedId, 'selected');
    } else {
      for (const node of matches) result.set(node.id, 'match');
    }
    return result;
  }, [selectedId, imports, importers, matches]);
  const focused = Boolean(selectedId || needle);

  const drawnNodes = useMemo(
    () =>
      nodes.map((node) => {
        const tone = tones.get(node.id) ?? (focused ? 'dim' : 'idle');
        return tone === node.data.tone ? node : { ...node, data: { ...node.data, tone } };
      }),
    [nodes, tones, focused],
  );

  const drawnEdges = useMemo<Edge[]>(() => {
    const colors = EDGE_COLORS[theme];
    return visibleEdges.map((edge) => {
      const tone =
        edge.source === selectedId
          ? 'upstream'
          : edge.target === selectedId
            ? 'downstream'
            : 'idle';
      const active = tone !== 'idle';
      return {
        id: edgeId(edge),
        source: edge.source,
        target: edge.target,
        focusable: false,
        zIndex: active ? 2 : 0,
        style: {
          stroke: colors[tone],
          strokeWidth: active ? 2 : 1,
          opacity: active ? 1 : focused ? 0.12 : 0.9,
        },
        markerEnd: { type: MarkerType.ArrowClosed, color: colors[tone], width: 14, height: 14 },
      };
    });
  }, [visibleEdges, selectedId, focused, theme]);

  const select = useCallback(
    (id: string | null) =>
      setNodes((current) =>
        current.map((node) =>
          Boolean(node.selected) === (node.id === id) ? node : { ...node, selected: node.id === id },
        ),
      ),
    [setNodes],
  );

  const jumpToMatch = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Escape' && query) {
      event.stopPropagation();
      setQuery('');
    }
    if (event.key !== 'Enter' || !matches.length) return;
    event.preventDefault();
    matchCursor.current = (matchCursor.current + 1) % matches.length;
    const id = matches[matchCursor.current].id;
    select(id);
    void flow.fitView({ nodes: [{ id }], maxZoom: 1.1, duration: 300, padding: 0.4 });
  };

  const hiddenTests = architecture.nodes.length - scoped.length;

  return (
    <div className="grid grid-cols-1 gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <label className="relative min-w-48 flex-1 sm:max-w-72">
          <span className="sr-only">Highlight modules by path</span>
          <Search
            size={13}
            className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-(--s-faint)"
            aria-hidden
          />
          <input
            className="rl-field w-full pl-8"
            placeholder="Highlight by path, Enter to jump"
            value={query}
            onChange={(event) => {
              matchCursor.current = -1;
              select(null);
              setQuery(event.target.value);
            }}
            onKeyDown={jumpToMatch}
          />
        </label>
        <select
          className="rl-field max-w-60"
          aria-label="Group"
          value={activeGroup}
          onChange={(event) => setGroup(event.target.value)}
        >
          <option value={ALL_GROUPS}>All groups ({scoped.length})</option>
          {groups.map(([name, count]) => (
            <option key={name} value={name}>
              {name} ({count})
            </option>
          ))}
        </select>
        <div className="rl-segment" role="group" aria-label="Layout direction">
          {(['LR', 'TB'] as const).map((value) => (
            <button
              key={value}
              type="button"
              aria-pressed={direction === value}
              onClick={() => setDirection(value)}
            >
              {value === 'LR' ? 'Left to right' : 'Top down'}
            </button>
          ))}
        </div>
        <label className="rl-btn">
          <input
            type="checkbox"
            className="accent-(--s-accent)"
            checked={showTests}
            onChange={(event) => setShowTests(event.target.checked)}
          />
          Include tests
        </label>
        <p className="ml-auto text-xs text-(--s-muted) tabular-nums" aria-live="polite">
          {needle
            ? `${matches.length} of ${visible.length} modules match`
            : `${visible.length} modules, ${visibleEdges.length} imports${
                hiddenTests ? `, ${hiddenTests} test files hidden` : ''
              }`}
        </p>
      </div>

      <div className="rl-card relative h-[clamp(460px,calc(100vh-270px),900px)] overflow-hidden">
        <ReactFlow
          nodes={drawnNodes}
          edges={drawnEdges}
          nodeTypes={nodeTypes}
          onNodesChange={onNodesChange}
          onPaneClick={() => select(null)}
          onEdgeClick={(_, edge) => {
            const match = visibleEdges.find((item) => edgeId(item) === edge.id);
            if (match) onInspectSource(match.source, match.line_number, match.line_number);
          }}
          colorMode={theme}
          minZoom={0.08}
          maxZoom={2}
          nodesConnectable={false}
          edgesReconnectable={false}
          deleteKeyCode={null}
          multiSelectionKeyCode={null}
          selectionKeyCode={null}
          aria-label="Module import graph"
        >
          <Background variant={BackgroundVariant.Dots} gap={22} size={1} />
          <Controls showInteractive={false} position="bottom-left" />
          <MiniMap
            pannable
            zoomable
            position="bottom-right"
            className="!hidden sm:!block"
            style={{ width: 132, height: 84 }}
            maskColor={theme === 'dark' ? 'rgba(9, 9, 11, 0.55)' : 'rgba(250, 250, 248, 0.6)'}
            nodeColor={(node: ModuleNode) => {
              const { tone } = node.data;
              const colors = EDGE_COLORS[theme];
              if (tone === 'upstream' || tone === 'match') return colors.upstream;
              if (tone === 'downstream') return colors.downstream;
              if (tone === 'selected') return theme === 'dark' ? '#f4f4f5' : '#18181b';
              return theme === 'dark' ? '#3f424d' : '#d4d2ca';
            }}
            nodeStrokeWidth={0}
            ariaLabel="Map of the whole graph"
          />
        </ReactFlow>
        {selected && (
          <NodeInspector
            module={selected}
            imports={imports}
            importers={importers}
            visibleIds={visibleIds}
            onClose={() => select(null)}
            onInspectSource={onInspectSource}
          />
        )}
      </div>
      <ul className="flex flex-wrap gap-x-5 gap-y-1 text-xs text-(--s-muted)">
        <li>Select a module to trace its imports.</li>
        <li className="flex items-center gap-1.5">
          <span className="h-0.5 w-4 rounded bg-(--s-accent)" aria-hidden />
          Upstream: what it imports
        </li>
        <li className="flex items-center gap-1.5">
          <span className="h-0.5 w-4 rounded bg-(--s-verified)" aria-hidden />
          Downstream: what imports it
        </li>
      </ul>
    </div>
  );
}

function NodeInspector({
  module,
  imports,
  importers,
  visibleIds,
  onClose,
  onInspectSource,
}: {
  module: ArchNode;
  imports: ArchEdge[];
  importers: ArchEdge[];
  visibleIds: Set<string>;
  onClose: () => void;
  onInspectSource: InspectSource;
}) {
  const facts: [string, number][] = [
    ['Lines', module.line_count],
    ['Symbols', module.symbol_count],
    ['Imports', module.out_degree],
    ['Importers', module.in_degree],
  ];
  return (
    <aside
      aria-label={`Details for ${module.id}`}
      className="absolute inset-x-3 bottom-3 z-10 flex max-h-[60%] flex-col overflow-hidden rounded-[10px] border border-(--s-line-strong) bg-(--s-surface) shadow-[0_12px_32px_rgba(0,0,0,0.35)] sm:inset-x-auto sm:top-3 sm:right-3 sm:bottom-auto sm:max-h-[calc(100%-1.5rem)] sm:w-[330px]"
    >
      <header className="flex items-start gap-2 border-b border-(--s-line) p-3.5">
        <div className="min-w-0 flex-1">
          <h3 className="rl-mono text-sm font-semibold break-all">{module.label}</h3>
          <p className="rl-mono mt-0.5 text-[11px] break-all text-(--s-muted)">{module.id}</p>
          <div className="mt-2 flex flex-wrap gap-1.5">
            <span className="rl-pill">{module.group}</span>
            <span className="rl-pill">{module.language}</span>
          </div>
        </div>
        <button
          type="button"
          className="rl-btn w-[30px] px-0"
          aria-label="Close details"
          onClick={onClose}
        >
          <X size={14} aria-hidden />
        </button>
      </header>
      <dl className="grid shrink-0 grid-cols-4 border-b border-(--s-line)">
        {facts.map(([label, value]) => (
          <div key={label} className="flex flex-col-reverse px-3.5 py-2">
            <dt className="text-[11px] text-(--s-muted)">{label}</dt>
            <dd className="text-[13px] font-semibold tabular-nums">{value.toLocaleString()}</dd>
          </div>
        ))}
      </dl>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <EdgeList
          title="Upstream"
          hint="imported by this module"
          swatch="bg-(--s-accent)"
          edges={imports}
          end="target"
          visibleIds={visibleIds}
          onInspectSource={onInspectSource}
        />
        <EdgeList
          title="Downstream"
          hint="modules importing this one"
          swatch="bg-(--s-verified)"
          edges={importers}
          end="source"
          visibleIds={visibleIds}
          onInspectSource={onInspectSource}
        />
      </div>
      <footer className="border-t border-(--s-line) p-3">
        <button
          type="button"
          className="rl-btn rl-btn-primary w-full"
          onClick={() => onInspectSource(module.id)}
        >
          <FileCode size={13} aria-hidden /> Inspect Source
        </button>
      </footer>
    </aside>
  );
}

function EdgeList({
  title,
  hint,
  swatch,
  edges,
  end,
  visibleIds,
  onInspectSource,
}: {
  title: string;
  hint: string;
  swatch: string;
  edges: ArchEdge[];
  end: 'source' | 'target';
  visibleIds: Set<string>;
  onInspectSource: InspectSource;
}) {
  return (
    <section className="border-b border-(--s-line) py-2.5 last:border-b-0">
      <h4 className="flex items-center gap-2 px-3.5 pb-1 text-xs font-semibold">
        <span className={`h-2 w-2 rounded-full ${swatch}`} aria-hidden />
        {title}
        <span className="font-normal text-(--s-muted)">
          {edges.length ? hint : end === 'target' ? 'no internal imports' : 'nothing imports this'}
        </span>
      </h4>
      <ul>
        {edges.map((edge) => {
          const other = edge[end];
          return (
            <li key={edgeId(edge)}>
              <button
                type="button"
                className="rl-row px-3.5 py-1.5"
                title={`Open ${edge.source}, line ${edge.line_number}`}
                onClick={() => onInspectSource(edge.source, edge.line_number, edge.line_number)}
              >
                <span className="flex items-baseline justify-between gap-2">
                  <span className="rl-mono truncate text-xs">{other}</span>
                  <span className="rl-mono shrink-0 text-[11px] text-(--s-faint)">
                    {visibleIds.has(other) ? '' : 'hidden · '}L{edge.line_number}
                  </span>
                </span>
                <span className="rl-mono block truncate text-[11px] text-(--s-muted)">
                  {edge.statement}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
