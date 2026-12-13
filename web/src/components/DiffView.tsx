import { useState } from 'react';
import type { ReactNode } from 'react';
import { ArrowRight, BookOpen } from 'lucide-react';
import type {
  CommitInfo,
  CommitListResponse,
  EdgeChange,
  SemanticDiffResponse,
  SymbolChange,
} from '../types/api';
import {
  CopyButton,
  EmptyState,
  ErrorState,
  LoadingState,
  StudioStyles,
  useJson,
} from './MermaidCanvas';

type InspectSource = (path: string, start?: number, end?: number) => void;

/** Head ref the API reads as "uncommitted files on disk". */
const WORKING_TREE = 'WORKING';
/** Git's well-known empty tree, the only possible base for a first commit. */
const EMPTY_TREE = '4b825dc642cb6eb9a060e54bf8d69288fbee4904';
const COMMIT_LIMIT = 50;
const ROW_LIMIT = 40;

type Change = 'added' | 'modified' | 'removed';

const CHANGE: Record<Change, { sign: string; label: string; ink: string }> = {
  added: { sign: '+', label: 'Added', ink: 'text-(--s-verified-ink)' },
  modified: { sign: '~', label: 'Modified', ink: 'text-(--s-accent-ink)' },
  removed: { sign: '−', label: 'Removed', ink: 'text-(--s-danger-ink)' },
};

const commitLabel = (commit: CommitInfo) => {
  const subject = commit.message.split('\n', 1)[0];
  return `${commit.short_sha}  ${subject.length > 64 ? `${subject.slice(0, 63)}…` : subject}`;
};

export function DiffView(props: {
  repoId: number;
  onInspectSource: (path: string, start?: number, end?: number) => void;
  onOpenWikiPage: (slug: string) => void;
}) {
  const { repoId, onInspectSource, onOpenWikiPage } = props;
  const { data, error, loading, reload } = useJson<CommitListResponse>(
    `/api/v1/repositories/${repoId}/commits?limit=${COMMIT_LIMIT}`,
  );
  let content: ReactNode;
  if (error) {
    content = <ErrorState title="The commit list did not load" message={error} onRetry={reload} />;
  } else if (!data || loading) {
    content = <LoadingState label="Reading commit history…" />;
  } else if (!data.commits.length) {
    content = (
      <EmptyState title="No commits to compare">
        This repository has no readable Git history, so there is nothing to diff.
      </EmptyState>
    );
  } else {
    content = (
      <DiffWorkspace
        key={`${repoId}:${data.commits[0].sha}`}
        repoId={repoId}
        history={data}
        onInspectSource={onInspectSource}
        onOpenWikiPage={onOpenWikiPage}
      />
    );
  }
  return (
    <div className="rl-studio mx-auto max-w-6xl min-w-0 px-4 pt-8 pb-20 sm:px-8">
      <StudioStyles />
      <header className="mb-5">
        <h1 className="text-lg font-semibold tracking-tight">PR wiki diff</h1>
        <p className="mt-1 max-w-[75ch] text-[13px] text-(--s-muted)">
          Compare two revisions by the functions, classes and imports that changed, and see which
          wiki pages they touch.
        </p>
      </header>
      {content}
    </div>
  );
}

function DiffWorkspace({
  repoId,
  history,
  onInspectSource,
  onOpenWikiPage,
}: {
  repoId: number;
  history: CommitListResponse;
  onInspectSource: InspectSource;
  onOpenWikiPage: (slug: string) => void;
}) {
  const { commits, has_uncommitted_changes: dirty } = history;
  // Open on the change most likely under review: uncommitted work, else the last commit.
  const [head, setHead] = useState(dirty ? WORKING_TREE : commits[0].sha);
  const [base, setBase] = useState(dirty ? commits[0].sha : (commits[1]?.sha ?? EMPTY_TREE));

  const same = base === head;
  const { data, error, loading, reload } = useJson<SemanticDiffResponse>(
    same
      ? null
      : `/api/v1/repositories/${repoId}/diff?${new URLSearchParams({ base, head }).toString()}`,
  );

  const position = (ref: string) => {
    if (ref === WORKING_TREE) return -1;
    const index = commits.findIndex((commit) => commit.sha === ref);
    return index < 0 ? Infinity : index;
  };
  const reversed = !same && position(base) < position(head);

  return (
    <div className="grid grid-cols-1 gap-4">
      <div className="flex flex-wrap items-end gap-x-3 gap-y-2">
        <RefSelect label="Base" value={base} onChange={setBase}>
          {commits.map((commit) => (
            <option key={commit.sha} value={commit.sha}>
              {commitLabel(commit)}
            </option>
          ))}
          <option value={EMPTY_TREE}>Empty tree (compare with nothing)</option>
        </RefSelect>
        <ArrowRight size={15} className="mb-2 hidden text-(--s-faint) sm:block" aria-hidden />
        <RefSelect label="Head" value={head} onChange={setHead}>
          {dirty && <option value={WORKING_TREE}>Working tree (uncommitted)</option>}
          {commits.map((commit) => (
            <option key={commit.sha} value={commit.sha}>
              {commitLabel(commit)}
            </option>
          ))}
        </RefSelect>
        <CopyButton
          className="rl-btn-primary ml-auto"
          text={same || loading || error ? '' : (data?.pr_markdown ?? '')}
          label="Copy PR Wiki Summary"
        />
      </div>

      {reversed && (
        <p className="text-[13px] text-(--s-accent-ink)">
          The base is newer than the head, so this reads backwards: additions appear as removals.
        </p>
      )}

      {same ? (
        <EmptyState title="Base and head are the same revision">
          Pick two different revisions to compare.
        </EmptyState>
      ) : error ? (
        <ErrorState title="The comparison failed" message={error} onRetry={reload} />
      ) : !data ? (
        <LoadingState label="Comparing syntax trees…" />
      ) : (
        <div
          className={`grid grid-cols-1 gap-4 transition-opacity ${loading ? 'opacity-60' : ''}`}
          aria-busy={loading}
        >
          <DiffReport
            // Expanded lists belong to one comparison.
            key={`${data.base_ref}..${data.head_ref}`}
            diff={data}
            onInspectSource={onInspectSource}
            onOpenWikiPage={onOpenWikiPage}
          />
        </div>
      )}
    </div>
  );
}

function RefSelect({
  label,
  value,
  onChange,
  children,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  children: ReactNode;
}) {
  return (
    <label className="grid min-w-0 flex-1 basis-64 gap-1 text-xs text-(--s-muted) sm:max-w-96">
      {label}
      <select
        className="rl-field rl-mono w-full min-w-0"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      >
        {children}
      </select>
    </label>
  );
}

function DiffReport({
  diff,
  onInspectSource,
  onOpenWikiPage,
}: {
  diff: SemanticDiffResponse;
  onInspectSource: InspectSource;
  onOpenWikiPage: (slug: string) => void;
}) {
  const symbols: [Change, SymbolChange[]][] = [
    ['added', diff.added_symbols],
    ['modified', diff.modified_symbols],
    ['removed', diff.removed_symbols],
  ];
  const changed = symbols.filter(([, items]) => items.length);
  const edges = [...diff.added_edges, ...diff.removed_edges];

  return (
    <>
      <dl className="rl-card grid grid-cols-2 gap-px overflow-hidden !bg-(--s-line) sm:grid-cols-3 lg:grid-cols-5">
        <Kpi label="Files changed">{diff.files_changed.toLocaleString()}</Kpi>
        {symbols.map(([change, items]) => (
          <Kpi key={change} label={`${CHANGE[change].label} symbols`}>
            <span className={`mr-1 ${CHANGE[change].ink}`}>{CHANGE[change].sign}</span>
            {items.length.toLocaleString()}
          </Kpi>
        ))}
        <Kpi label="Import edges delta">
          <span className={`mr-1 ${CHANGE.added.ink}`}>+</span>
          {diff.added_edges.length.toLocaleString()}
          <span className={`mr-1 ml-2.5 ${CHANGE.removed.ink}`}>−</span>
          {diff.removed_edges.length.toLocaleString()}
        </Kpi>
      </dl>

      {diff.affected_pages.length > 0 && (
        <section aria-label="Affected wiki pages">
          <h2 className="mb-2 text-[13px] font-semibold">
            Affected wiki pages{' '}
            <span className="font-normal text-(--s-muted) tabular-nums">
              {diff.affected_pages.length}
            </span>
          </h2>
          <ul className="flex flex-wrap gap-1.5">
            {diff.affected_pages.map((page) => (
              <li key={page.slug} className="max-w-full">
                <button
                  type="button"
                  className="rl-btn max-w-full"
                  title={page.summary}
                  onClick={() => onOpenWikiPage(page.slug)}
                >
                  <BookOpen size={12} className="shrink-0" aria-hidden />
                  <span className="truncate leading-normal">{page.title}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {changed.length ? (
        <div className="@container">
          <div
            className={`grid grid-cols-1 items-start gap-3 ${
              changed.length === 3
                ? '@3xl:grid-cols-2 @5xl:grid-cols-3'
                : changed.length === 2
                  ? '@3xl:grid-cols-2'
                  : ''
            }`}
          >
            {changed.map(([change, items]) => (
              <SymbolCard
                key={change}
                change={change}
                items={items}
                onInspectSource={onInspectSource}
              />
            ))}
          </div>
        </div>
      ) : (
        <EmptyState title="No functions, methods or classes changed">
          {diff.files_changed
            ? 'The changed files differ only outside Python definitions.'
            : 'These two revisions are identical.'}
        </EmptyState>
      )}

      {edges.length > 0 && <EdgeCard edges={edges} onInspectSource={onInspectSource} />}

      {diff.changed_files.length > 0 && (
        <details className="rl-card">
          <summary className="cursor-pointer px-3.5 py-2.5 text-[13px] font-semibold">
            Changed files{' '}
            <span className="font-normal text-(--s-muted) tabular-nums">
              {diff.changed_files.length}
            </span>
          </summary>
          <ul className="rl-mono max-h-80 overflow-y-auto border-t border-(--s-line) py-1.5 text-xs">
            {diff.changed_files.map((path) => (
              <li key={path} className="px-3.5 py-1 break-all text-(--s-muted)">
                {path}
              </li>
            ))}
          </ul>
        </details>
      )}

      {diff.pr_markdown && (
        <details className="rl-card">
          <summary className="cursor-pointer px-3.5 py-2.5 text-[13px] font-semibold">
            Preview the PR summary
          </summary>
          <pre className="rl-mono max-h-96 overflow-auto border-t border-(--s-line) p-3.5 text-xs leading-relaxed whitespace-pre-wrap text-(--s-muted)">
            {diff.pr_markdown}
          </pre>
        </details>
      )}
    </>
  );
}

function Kpi({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col-reverse justify-end gap-0.5 bg-(--s-surface) px-4 py-3 last:col-span-2 lg:last:col-span-1">
      <dt className="text-xs text-(--s-muted)">{label}</dt>
      <dd className="text-xl font-semibold tracking-tight tabular-nums">{children}</dd>
    </div>
  );
}

/** First ROW_LIMIT items, then a button for the rest: a first commit adds thousands. */
function useCapped<T>(items: T[]) {
  const [all, setAll] = useState(false);
  const rest = items.length - ROW_LIMIT;
  return {
    shown: all ? items : items.slice(0, ROW_LIMIT),
    more:
      !all && rest > 0 ? (
        <button
          type="button"
          className="rl-row border-t border-(--s-line) px-3.5 py-2 text-xs font-medium text-(--s-muted)"
          onClick={() => setAll(true)}
        >
          Show {rest.toLocaleString()} more
        </button>
      ) : null,
  };
}

function SymbolCard({
  change,
  items,
  onInspectSource,
}: {
  change: Change;
  items: SymbolChange[];
  onInspectSource: InspectSource;
}) {
  const { sign, label, ink } = CHANGE[change];
  const { shown, more } = useCapped(items);
  return (
    <section className="rl-card min-w-0 overflow-hidden" aria-label={`${label} symbols`}>
      <header className="border-b border-(--s-line) px-3.5 py-2.5">
        <h2 className="text-[13px] font-semibold">
          <span className={`rl-mono mr-2 ${ink}`} aria-hidden>
            {sign}
          </span>
          {label}{' '}
          <span className="font-normal text-(--s-muted) tabular-nums">
            {items.length.toLocaleString()}
          </span>
        </h2>
        {change === 'removed' && (
          <p className="mt-0.5 text-xs text-(--s-muted)">
            Line numbers come from the base, so the indexed file may no longer match.
          </p>
        )}
      </header>
      <ul className="max-h-[560px] overflow-y-auto">
        {shown.map((symbol, index) => (
          <li
            key={`${symbol.file_path}:${symbol.symbol_name}:${index}`}
            className="border-b border-(--s-line) last:border-b-0"
          >
            <button
              type="button"
              className="rl-row px-3.5 py-2"
              title={`Open ${symbol.file_path}`}
              onClick={() =>
                onInspectSource(
                  symbol.file_path,
                  symbol.line_start ?? undefined,
                  symbol.line_end ?? undefined,
                )
              }
            >
              <span className="flex items-baseline justify-between gap-3">
                <span className="rl-mono min-w-0 text-[13px] font-semibold break-all">
                  {symbol.symbol_name}
                </span>
                <span className="shrink-0 text-[11px] text-(--s-muted)">{symbol.kind}</span>
              </span>
              <span className="rl-mono block text-[11px] break-all text-(--s-faint)">
                {symbol.file_path}
                {symbol.line_start != null &&
                  `:${symbol.line_start}${symbol.line_end != null ? `–${symbol.line_end}` : ''}`}
              </span>
              <Signature change={change} symbol={symbol} />
            </button>
          </li>
        ))}
      </ul>
      {more}
    </section>
  );
}

function Signature({ change, symbol }: { change: Change; symbol: SymbolChange }) {
  const { old_signature: before, new_signature: after } = symbol;
  if (change !== 'modified') {
    const signature = change === 'added' ? after : before;
    return signature ? (
      <span className="rl-mono mt-1 block text-[11px] break-words text-(--s-muted)">
        {signature}
      </span>
    ) : null;
  }
  if (!before || !after || before === after) {
    return (
      <span className="mt-1 block text-[11px] text-(--s-muted)">
        Body changed, signature unchanged
      </span>
    );
  }
  return (
    <span className="rl-mono mt-1 grid gap-0.5 text-[11px] text-(--s-muted)">
      <span className="break-words">
        <span className={CHANGE.removed.ink}>− </span>
        <span className="sr-only">Was </span>
        {before}
      </span>
      <span className="break-words">
        <span className={CHANGE.added.ink}>+ </span>
        <span className="sr-only">Now </span>
        {after}
      </span>
    </span>
  );
}

function EdgeCard({
  edges,
  onInspectSource,
}: {
  edges: EdgeChange[];
  onInspectSource: InspectSource;
}) {
  const { shown, more } = useCapped(edges);
  return (
    <section className="rl-card min-w-0 overflow-hidden" aria-label="Import edge changes">
      <h2 className="border-b border-(--s-line) px-3.5 py-2.5 text-[13px] font-semibold">
        Import edges{' '}
        <span className="font-normal text-(--s-muted) tabular-nums">
          {edges.length.toLocaleString()} changed
        </span>
      </h2>
      <ul>
        {shown.map((edge, index) => {
          const { sign, label, ink } = CHANGE[edge.change_type === 'removed' ? 'removed' : 'added'];
          return (
            <li
              key={`${edge.change_type}:${edge.source}:${edge.target}:${index}`}
              className="border-b border-(--s-line) last:border-b-0"
            >
              <button
                type="button"
                className="rl-row rl-mono flex items-baseline gap-2.5 px-3.5 py-2 text-xs"
                title={`Open ${edge.source}, line ${edge.line_number}`}
                onClick={() => onInspectSource(edge.source, edge.line_number, edge.line_number)}
              >
                <span className={`shrink-0 font-semibold ${ink}`} aria-label={label}>
                  {sign}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="break-all">{edge.source}</span>
                  <span className="text-(--s-faint)"> → </span>
                  <span className="break-all">{edge.target}</span>
                  <span className="mt-0.5 block truncate text-[11px] text-(--s-muted)">
                    {edge.statement}
                  </span>
                </span>
                <span className="shrink-0 text-[11px] text-(--s-faint)">L{edge.line_number}</span>
              </button>
            </li>
          );
        })}
      </ul>
      {more}
    </section>
  );
}
