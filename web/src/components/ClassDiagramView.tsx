import { useMemo, useRef, useState } from 'react';
import { ChevronRight, FileCode, Search } from 'lucide-react';
import type { ClassDiagramResponse, ClassMethodInfo, ClassNodeInfo } from '../types/api';
import {
  EmptyState,
  ErrorState,
  LoadingState,
  MermaidCanvas,
  StudioStyles,
  useJson,
} from './MermaidCanvas';

type InspectSource = (path: string, start?: number, end?: number) => void;

/** Bases arrive as written in source, so `ast.Node` should still find `Node`. */
const shortName = (name: string) => name.replace(/\[.*$/, '').split('.').pop() ?? name;
const classKey = (cls: ClassNodeInfo) => `${cls.file_path}:${cls.line_start}`;
const firstLine = (text: string) => text.trim().split('\n', 1)[0];

export function ClassDiagramView(props: { repoId: number; onInspectSource: InspectSource }) {
  const { repoId, onInspectSource } = props;
  const [group, setGroup] = useState('');
  const [includeTests, setIncludeTests] = useState(false);

  const params = new URLSearchParams({ include_tests: String(includeTests) });
  if (group) params.set('group', group);
  const { data, error, loading, reload } = useJson<ClassDiagramResponse>(
    `/api/v1/repositories/${repoId}/diagrams/class?${params}`,
  );

  const groups = data?.available_groups ?? [];
  const relations = data?.relations ?? [];
  const inherits = relations.filter((relation) => relation.kind === 'inherits').length;

  return (
    <div className="rl-studio grid min-w-0 grid-cols-1 gap-3">
      <StudioStyles />
      <div className="flex flex-wrap items-center gap-2">
        <select
          className="rl-field max-w-72"
          aria-label="Group"
          value={group}
          onChange={(event) => setGroup(event.target.value)}
        >
          <option value="">All groups</option>
          {(group && !groups.includes(group) ? [group, ...groups] : groups).map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
        <label className="rl-btn">
          <input
            type="checkbox"
            className="accent-(--s-accent)"
            checked={includeTests}
            onChange={(event) => {
              setIncludeTests(event.target.checked);
              // Groups differ between the two scopes.
              setGroup('');
            }}
          />
          Include tests
        </label>
        {data && !error && (
          <p className="ml-auto text-xs text-(--s-muted) tabular-nums" aria-live="polite">
            {loading
              ? 'Updating…'
              : `${data.classes.length} classes, ${inherits} inheritance and ${
                  relations.length - inherits
                } composition links`}
          </p>
        )}
      </div>

      {error ? (
        <ErrorState title="The class diagram did not load" message={error} onRetry={reload} />
      ) : !data ? (
        <LoadingState label="Reading class definitions…" />
      ) : !data.classes.length ? (
        <EmptyState title="No classes here">
          {includeTests
            ? 'This scope has no Python classes.'
            : 'This scope has no Python classes outside its tests. Include tests to widen it.'}
        </EmptyState>
      ) : (
        <div
          className={`@container transition-opacity ${loading ? 'opacity-60' : ''}`}
          aria-busy={loading}
        >
          <div className="grid grid-cols-1 items-start gap-3 @5xl:grid-cols-[minmax(0,1fr)_380px]">
            <MermaidCanvas
              chart={data.mermaid}
              title={group || 'Class hierarchy'}
              subtitle="Large scopes draw only their main classes. The directory lists every one."
            />
            <ClassDirectory classes={data.classes} onInspectSource={onInspectSource} />
          </div>
        </div>
      )}
    </div>
  );
}

function ClassDirectory({
  classes,
  onInspectSource,
}: {
  classes: ClassNodeInfo[];
  onInspectSource: InspectSource;
}) {
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  const list = useRef<HTMLUListElement>(null);
  const needle = query.trim().toLowerCase();

  const byName = useMemo(() => {
    const index = new Map<string, ClassNodeInfo>();
    for (const cls of classes) if (!index.has(cls.name)) index.set(cls.name, cls);
    return index;
  }, [classes]);

  // A class whose own name matches keeps all its methods; otherwise only the
  // matching methods are listed.
  const results = useMemo(() => {
    const has = (text: string) => text.toLowerCase().includes(needle);
    return classes.flatMap((cls) => {
      if (!needle || has(cls.qualified_name) || has(cls.name) || has(cls.file_path)) {
        return [{ cls, methods: cls.methods }];
      }
      const methods = cls.methods.filter((method) => has(method.name));
      return methods.length || cls.attributes.some(has) || cls.bases.some(has)
        ? [{ cls, methods }]
        : [];
    });
  }, [classes, needle]);

  const toggle = (key: string) =>
    setOpen((current) => {
      const next = new Set(current);
      if (!next.delete(key)) next.add(key);
      return next;
    });

  const reveal = (cls: ClassNodeInfo) => {
    const key = classKey(cls);
    setQuery('');
    setOpen((current) => new Set(current).add(key));
    requestAnimationFrame(() => {
      const row = list.current?.querySelector<HTMLElement>(`[data-class="${CSS.escape(key)}"]`);
      row?.scrollIntoView({ block: 'nearest' });
      row?.querySelector('button')?.focus({ preventScroll: true });
    });
  };

  return (
    <section className="rl-card flex min-w-0 flex-col overflow-hidden" aria-label="Class directory">
      <header className="border-b border-(--s-line) p-3">
        <div className="mb-2 flex items-baseline justify-between gap-2">
          <h3 className="text-[13px] font-semibold">Classes and methods</h3>
          <p className="text-xs text-(--s-muted) tabular-nums" aria-live="polite">
            {needle ? `${results.length} of ${classes.length}` : classes.length}
          </p>
        </div>
        <label className="relative block">
          <span className="sr-only">Search classes and methods</span>
          <Search
            size={13}
            className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-(--s-faint)"
            aria-hidden
          />
          <input
            className="rl-field w-full pl-8"
            placeholder="Class, method, attribute or file"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
      </header>
      {results.length ? (
        <ul ref={list} className="max-h-[clamp(320px,58vh,680px)] overflow-y-auto">
          {results.map(({ cls, methods }) => {
            const key = classKey(cls);
            const expanded = Boolean(needle) || open.has(key);
            return (
              <li
                key={`${key}:${cls.qualified_name}`}
                data-class={key}
                className="border-b border-(--s-line) last:border-b-0"
              >
                <button
                  type="button"
                  className="rl-row flex items-start gap-2 px-3 py-2"
                  aria-expanded={expanded}
                  onClick={() => toggle(key)}
                >
                  <ChevronRight
                    size={13}
                    className={`mt-1 shrink-0 text-(--s-faint) transition-transform ${
                      expanded ? 'rotate-90' : ''
                    }`}
                    aria-hidden
                  />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-baseline justify-between gap-2">
                      <span className="rl-mono truncate text-[13px] font-semibold">{cls.name}</span>
                      <span className="shrink-0 text-[11px] text-(--s-muted) tabular-nums">
                        {cls.methods.length} {cls.methods.length === 1 ? 'method' : 'methods'}
                      </span>
                    </span>
                    <span className="rl-mono block truncate text-[11px] text-(--s-faint)">
                      {cls.file_path}:{cls.line_start}
                    </span>
                  </span>
                </button>
                {expanded && (
                  <ClassDetails
                    cls={cls}
                    methods={methods}
                    baseFor={(base) => {
                      const match = byName.get(shortName(base));
                      return match && match !== cls ? match : undefined;
                    }}
                    onReveal={reveal}
                    onInspectSource={onInspectSource}
                  />
                )}
              </li>
            );
          })}
        </ul>
      ) : (
        <p className="p-6 text-center text-[13px] text-(--s-muted)">
          Nothing matches “{query.trim()}”.
        </p>
      )}
    </section>
  );
}

function ClassDetails({
  cls,
  methods,
  baseFor,
  onReveal,
  onInspectSource,
}: {
  cls: ClassNodeInfo;
  methods: ClassMethodInfo[];
  baseFor: (base: string) => ClassNodeInfo | undefined;
  onReveal: (cls: ClassNodeInfo) => void;
  onInspectSource: InspectSource;
}) {
  return (
    <div className="pb-2.5">
      <div className="grid gap-2 pr-3 pb-2 pl-8">
        {cls.docstring && (
          <p className="text-xs leading-relaxed text-(--s-muted)">{firstLine(cls.docstring)}</p>
        )}
        {cls.bases.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-(--s-muted)">
            Inherits
            {cls.bases.map((base, index) => {
              const target = baseFor(base);
              return target ? (
                <button
                  key={`${base}${index}`}
                  type="button"
                  className="rl-pill rl-mono cursor-pointer !text-(--s-accent-ink) hover:!border-(--s-line-strong)"
                  title={`Show ${target.name} in this directory`}
                  onClick={() => onReveal(target)}
                >
                  {base}
                </button>
              ) : (
                <span key={`${base}${index}`} className="rl-pill rl-mono">
                  {base}
                </span>
              );
            })}
          </div>
        )}
        {cls.attributes.length > 0 && (
          <p className="text-[11px] leading-relaxed text-(--s-muted)">
            Attributes{' '}
            <span className="rl-mono break-words text-(--s-ink)">{cls.attributes.join(', ')}</span>
          </p>
        )}
        <div>
          <button
            type="button"
            className="rl-btn"
            onClick={() => onInspectSource(cls.file_path, cls.line_start, cls.line_end)}
          >
            <FileCode size={13} aria-hidden /> Inspect class
          </button>
        </div>
      </div>
      <ul>
        {methods.map((method) => (
          <li key={`${method.name}:${method.line_start}`}>
            <button
              type="button"
              className="rl-row py-1.5 pr-3 pl-8"
              title={`Open ${cls.file_path}, lines ${method.line_start} to ${method.line_end}`}
              onClick={() => onInspectSource(cls.file_path, method.line_start, method.line_end)}
            >
              <span className="flex items-baseline justify-between gap-3">
                <span className="rl-mono min-w-0 text-xs break-words">
                  {method.signature || method.name}
                </span>
                <span className="rl-mono shrink-0 text-[11px] text-(--s-faint)">
                  L{method.line_start}–{method.line_end}
                </span>
              </span>
              {method.docstring && (
                <span className="mt-0.5 block truncate text-[11px] text-(--s-muted)">
                  {firstLine(method.docstring)}
                </span>
              )}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
