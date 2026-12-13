import { useMemo, useState } from 'react';
import { CircleCheck, CircleX, ExternalLink, FileCode } from 'lucide-react';
import type { EvalMetricBlock, EvalModeResult, EvalResultsPayload } from '../types/api';
import { EmptyState, ErrorState, LoadingState, StudioStyles, useJson } from './MermaidCanvas';

type InspectSource = (path: string, start?: number, end?: number, repoName?: string) => void;
type Repositories = EvalResultsPayload['repositories'];
type MetricKey =
  | 'file_at_1'
  | 'span_hit_at_1'
  | 'exact_span_at_1'
  | 'mrr'
  | 'recall_at_5'
  | 'citation_validity_rate';
type Thresholds = NonNullable<EvalResultsPayload['thresholds']>;

const MODES = [
  { key: 'baseline', name: 'BaselineChunkRetriever', mark: 'bg-(--s-faint)' },
  { key: 'evidence', name: 'EvidenceRetriever', mark: 'bg-(--s-accent)' },
] as const;

/** The gates CI enforces, for result files written before they recorded their own. */
const CI_THRESHOLDS: Thresholds = { min_file_at_1: 0.7, min_span_at_1: 0.6, min_validity: 0.99 };

const METRICS: {
  key: MetricKey;
  label: string;
  meaning: string;
  ratio?: boolean;
  gate?: keyof Thresholds;
}[] = [
  {
    key: 'file_at_1',
    label: 'File@1',
    meaning: 'The top answer is in the right file.',
    gate: 'min_file_at_1',
  },
  {
    key: 'span_hit_at_1',
    label: 'Span-Hit@1',
    meaning: 'The top answer covers the right lines.',
    gate: 'min_span_at_1',
  },
  {
    key: 'exact_span_at_1',
    label: 'Exact-Span@1',
    meaning: 'Its first and last lines are each within two of the truth.',
  },
  {
    key: 'mrr',
    label: 'MRR',
    meaning: 'Mean of 1 ÷ rank for the first correct span.',
    ratio: true,
  },
  {
    key: 'recall_at_5',
    label: 'Recall@5',
    meaning: 'The right lines appear somewhere in the top five.',
  },
  {
    key: 'citation_validity_rate',
    label: 'Citation Validity',
    meaning: 'Cited files and lines exist. It does not mean they answer the question.',
    gate: 'min_validity',
  },
];

const percent = (value: number) => `${(value * 100).toFixed(1)}%`;
const show = (metric: { ratio?: boolean }, value: number) =>
  metric.ratio ? value.toFixed(3) : percent(value);

export function EvalDashboard(props: {
  onInspectSource?: (path: string, start?: number, end?: number, repoName?: string) => void;
}) {
  const { data, error, loading, reload } = useJson<EvalResultsPayload>('/api/v1/eval/results');
  return (
    <div className="rl-studio mx-auto max-w-6xl min-w-0 px-4 pt-8 pb-20 sm:px-8">
      <StudioStyles />
      {error ? (
        <ErrorState title="No benchmark results to show" message={error} onRetry={reload} />
      ) : !data || loading ? (
        <LoadingState label="Loading benchmark results…" />
      ) : data.modes.evidence && data.modes.baseline ? (
        <Report results={data} onInspectSource={props.onInspectSource} />
      ) : (
        <EmptyState title="These results cover only one retriever">
          Run the benchmark in both modes to compare them.
        </EmptyState>
      )}
    </div>
  );
}

function Report({
  results,
  onInspectSource,
}: {
  results: EvalResultsPayload;
  onInspectSource?: InspectSource;
}) {
  const thresholds = results.thresholds ?? CI_THRESHOLDS;
  const evidence = results.modes.evidence.overall;
  const generated = new Date(results.generated_at);

  return (
    <div className="grid grid-cols-1 gap-6">
      <header>
        <h1 className="text-lg font-semibold tracking-tight">Citation accuracy benchmark</h1>
        <p className="mt-1 max-w-[75ch] text-[13px] text-(--s-muted)">
          {evidence.total_questions} questions with known answer lines, asked of{' '}
          {Object.keys(results.repositories).length} pinned open source repositories. Each retriever
          returns {results.top_k} spans per question.
          {!Number.isNaN(generated.getTime()) && (
            <>
              {' '}
              Last run{' '}
              <time dateTime={results.generated_at}>
                {generated.toLocaleDateString(undefined, { dateStyle: 'medium' })}
              </time>
              .
            </>
          )}
        </p>
        <Gates evidence={evidence} thresholds={thresholds} />
      </header>
      <Comparison results={results} thresholds={thresholds} />
      <RepositoryTable results={results} />
      <FailureExplorer results={results} onInspectSource={onInspectSource} />
    </div>
  );
}

function Gates({ evidence, thresholds }: { evidence: EvalMetricBlock; thresholds: Thresholds }) {
  return (
    <ul className="mt-3 flex flex-wrap gap-2" aria-label="CI thresholds for EvidenceRetriever">
      {METRICS.map((metric) => {
        if (!metric.gate) return null;
        const minimum = thresholds[metric.gate];
        const value = evidence[metric.key];
        const passed = value >= minimum;
        const Icon = passed ? CircleCheck : CircleX;
        return (
          <li key={metric.key} className="rl-pill !px-2.5 !py-1 !text-xs">
            <Icon
              size={14}
              className={passed ? 'text-(--s-verified-ink)' : 'text-(--s-danger-ink)'}
              aria-hidden
            />
            <span>
              CI gate ≥ {Math.round(minimum * 100)}% {metric.label}
            </span>
            <span className="font-semibold text-(--s-ink) tabular-nums">
              {passed ? 'passes at' : 'fails at'} {percent(value)}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

function Comparison({
  results,
  thresholds,
}: {
  results: EvalResultsPayload;
  thresholds: Thresholds;
}) {
  return (
    <section className="rl-card @container" aria-labelledby="eval-comparison">
      <header className="flex flex-wrap items-center justify-between gap-x-6 gap-y-1.5 border-b border-(--s-line) px-4 py-3">
        <h2 id="eval-comparison" className="text-[13px] font-semibold">
          Baseline against evidence retrieval
        </h2>
        <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-(--s-muted)">
          {MODES.map((mode) => (
            <li key={mode.key} className="flex items-center gap-1.5">
              <span className={`h-2.5 w-2.5 rounded-[3px] ${mode.mark}`} aria-hidden />
              {mode.name}
            </li>
          ))}
          <li className="flex items-center gap-1.5">
            <span
              className="h-3 border-l-[1.5px] border-dashed border-(--s-muted)"
              aria-hidden
            />
            CI minimum
          </li>
        </ul>
      </header>
      <div className="grid gap-x-10 px-4 py-1 @3xl:grid-cols-2">
        {METRICS.map((metric) => {
          const gate = metric.gate ? thresholds[metric.gate] : null;
          return (
            <div key={metric.key} className="py-3.5">
              <h3 className="text-[13px] font-semibold">{metric.label}</h3>
              <p className="mb-2 text-xs text-(--s-muted)">{metric.meaning}</p>
              <div className="relative grid gap-[2px] pr-14">
                {MODES.map((mode) => {
                  const value = results.modes[mode.key].overall[metric.key];
                  return (
                    <div
                      key={mode.key}
                      className="relative h-4"
                      title={`${mode.name}: ${show(metric, value)}`}
                    >
                      <div
                        className={`absolute inset-y-[2px] left-0 rounded-r-[4px] ${mode.mark}`}
                        style={{ width: `${Math.max(value, 0.004) * 100}%` }}
                      />
                      <span
                        className={`absolute top-0 pl-2 text-xs leading-4 whitespace-nowrap tabular-nums ${
                          mode.key === 'evidence' ? 'font-semibold' : 'text-(--s-muted)'
                        }`}
                        style={{ left: `${value * 100}%` }}
                      >
                        <span className="sr-only">{mode.name}: </span>
                        {show(metric, value)}
                      </span>
                    </div>
                  );
                })}
                <div
                  className="pointer-events-none absolute inset-y-0 left-0 w-px bg-(--s-line-strong)"
                  aria-hidden
                />
                {gate !== null && (
                  <div className="pointer-events-none absolute inset-y-0 right-14 left-0" aria-hidden>
                    <div
                      className="absolute -inset-y-1 border-l-[1.5px] border-dashed border-(--s-muted)"
                      style={{ left: `${gate * 100}%` }}
                    />
                  </div>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

const PREFERRED_ORDER = ['requests', 'flask', 'click'];

function repositoryNames(results: EvalResultsPayload): string[] {
  const names = new Set([
    ...Object.keys(results.repositories),
    ...Object.values(results.modes).flatMap((mode) => Object.keys(mode.per_repo)),
  ]);
  const rank = (name: string) => {
    const index = PREFERRED_ORDER.indexOf(name);
    return index < 0 ? PREFERRED_ORDER.length : index;
  };
  return [...names].sort((a, b) => rank(a) - rank(b) || a.localeCompare(b));
}

/** Web address of a pinned GitHub repository, or null for any other host. */
function githubUrl(repositories: Repositories, name: string): string | null {
  const url = repositories[name]?.repo_url.replace(/\.git$/, '');
  return url && /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+$/.test(url) ? url : null;
}

function RepositoryTable({ results }: { results: EvalResultsPayload }) {
  return (
    <section className="rl-card overflow-hidden" aria-labelledby="eval-repositories">
      <h2
        id="eval-repositories"
        className="border-b border-(--s-line) px-4 py-3 text-[13px] font-semibold"
      >
        By repository
      </h2>
      <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Scores by repository">
        <table className="w-full min-w-[820px] border-collapse text-xs tabular-nums">
          <thead>
            <tr className="text-(--s-muted)">
              <th scope="col" className="px-4 py-2 text-left font-medium">
                Repository
              </th>
              <th scope="col" className="px-3 py-2 text-left font-medium">
                Retriever
              </th>
              <th scope="col" className="px-3 py-2 text-right font-medium">
                Questions
              </th>
              {METRICS.map((metric) => (
                <th key={metric.key} scope="col" className="px-3 py-2 text-right font-medium">
                  {metric.label}
                </th>
              ))}
            </tr>
          </thead>
          {repositoryNames(results).map((name) => {
            const rows = MODES.flatMap((mode) => {
              const scores = results.modes[mode.key].per_repo[name];
              return scores ? [{ mode, scores }] : [];
            });
            const pinned = results.repositories[name];
            const url = githubUrl(results.repositories, name);
            return (
              <tbody key={name} className="border-t border-(--s-line)">
                {rows.map(({ mode, scores }, index) => (
                  <tr key={mode.key}>
                    {index === 0 && (
                      <th
                        scope="rowgroup"
                        rowSpan={rows.length}
                        className="px-4 py-2.5 text-left align-top font-normal"
                      >
                        <span className="rl-mono block text-[13px] font-semibold">{name}</span>
                        {pinned &&
                          (url ? (
                            <a
                              className="rl-mono text-[11px] text-(--s-muted) underline decoration-(--s-line-strong) underline-offset-2 hover:text-(--s-ink)"
                              href={`${url}/tree/${pinned.commit_sha}`}
                              target="_blank"
                              rel="noreferrer"
                            >
                              {pinned.tag} @{pinned.commit_sha.slice(0, 7)}
                            </a>
                          ) : (
                            <span className="rl-mono text-[11px] text-(--s-muted)">
                              {pinned.tag} @{pinned.commit_sha.slice(0, 7)}
                            </span>
                          ))}
                      </th>
                    )}
                    <td className="px-3 py-1.5 whitespace-nowrap text-(--s-muted)">
                      <span
                        className={`mr-2 inline-block h-2 w-2 rounded-[2px] ${mode.mark}`}
                        aria-hidden
                      />
                      {mode.name}
                    </td>
                    <td className="px-3 py-1.5 text-right text-(--s-muted)">
                      {scores.total_questions}
                    </td>
                    {METRICS.map((metric) => (
                      <td
                        key={metric.key}
                        className={`px-3 py-1.5 text-right ${
                          mode.key === 'evidence' ? 'font-semibold' : 'text-(--s-muted)'
                        }`}
                      >
                        {show(metric, scores[metric.key])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            );
          })}
        </table>
      </div>
    </section>
  );
}

/* ── Failures ────────────────────────────────────────────── */

interface Span {
  path: string;
  start?: number;
  end?: number;
  symbol?: string;
}

interface Failure {
  id: string;
  repo: string;
  type: string;
  question: string;
  rank: number | null;
  expected: Span[];
  predicted: Span | null;
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const asText = (value: unknown) => (typeof value === 'string' ? value : '');
const asNumber = (value: unknown) => (typeof value === 'number' ? value : undefined);

/** Read a span given as an object or as `path:12-20 (symbol)` text. */
function parseSpan(value: unknown): Span | null {
  if (isRecord(value)) {
    const path = asText(value.file_path);
    return path
      ? {
          path,
          start: asNumber(value.line_start),
          end: asNumber(value.line_end),
          symbol: asText(value.symbol) || undefined,
        }
      : null;
  }
  const text = asText(value).replaceAll('`', '').trim();
  if (!text) return null;
  const match = /^(\S+?):L?(\d+)(?:\s*[-–]\s*L?(\d+))?(?:\s*\((.+)\))?$/.exec(text);
  return match
    ? {
        path: match[1],
        start: Number(match[2]),
        end: Number(match[3] ?? match[2]),
        symbol: match[4],
      }
    : { path: text };
}

/**
 * `eval/results.json` writes failures with nested spans and a `failure_type`,
 * while `EvalFailureCase` describes them flattened to text. Accept both.
 */
function readFailures(mode: EvalModeResult): Failure[] {
  const extra = (mode as EvalModeResult & { sample_misses?: unknown }).sample_misses;
  const found = new Map<string, Failure>();
  for (const item of [
    ...((mode.sample_failures ?? []) as unknown[]),
    ...(Array.isArray(extra) ? (extra as unknown[]) : []),
  ]) {
    if (!isRecord(item)) continue;
    const id = asText(item.id);
    if (!id || found.has(id)) continue;
    const expected = Array.isArray(item.expected) ? item.expected : [item.expected];
    found.set(id, {
      id,
      repo: asText(item.repo),
      type: asText(item.failure_type) || asText(item.type),
      question: asText(item.question),
      rank: asNumber(item.hit_rank) ?? null,
      expected: expected.map(parseSpan).filter((span): span is Span => span !== null),
      predicted: parseSpan(item.top_prediction ?? item.top1_prediction),
    });
  }
  return [...found.values()];
}

const isMiss = (failure: Failure) => failure.type.startsWith('miss');

type FailureFilter = 'all' | 'miss' | 'ranked';

function FailureExplorer({
  results,
  onInspectSource,
}: {
  results: EvalResultsPayload;
  onInspectSource?: InspectSource;
}) {
  const [modeKey, setModeKey] = useState<'baseline' | 'evidence'>('evidence');
  const [filter, setFilter] = useState<FailureFilter>('all');
  const [repo, setRepo] = useState('');

  const mode = results.modes[modeKey];
  const failures = useMemo(() => readFailures(mode), [mode]);
  const inRepo = repo ? failures.filter((failure) => failure.repo === repo) : failures;
  const misses = inRepo.filter(isMiss);
  const ranked = inRepo.filter((failure) => !isMiss(failure));
  const shown = filter === 'all' ? inRepo : filter === 'miss' ? misses : ranked;

  // The results file keeps a sample, so say how many questions really failed.
  const { total_questions: total, span_hit_at_1: hit, recall_at_5: recall } = mode.overall;
  const wrongFirst = Math.round(total * (1 - hit));
  const missedAll = Math.round(total * (1 - recall));

  const filters: [FailureFilter, string, number][] = [
    ['all', 'All', inRepo.length],
    ['miss', `Not in top ${results.top_k}`, misses.length],
    ['ranked', 'Ranked below 1', ranked.length],
  ];

  return (
    <section aria-labelledby="eval-failures">
      <h2 id="eval-failures" className="text-[15px] font-semibold">
        Honest failure explorer
      </h2>
      <p className="mt-1 max-w-[75ch] text-[13px] text-(--s-muted)">
        {MODES.find((item) => item.key === modeKey)?.name} put the wrong lines first on {wrongFirst}{' '}
        of {total} questions. On {missedAll} of those, the right lines were not in its top{' '}
        {results.top_k} at all. The results file keeps {failures.length} of these cases, listed
        below.
      </p>
      <div className="my-3 flex flex-wrap items-center gap-2">
        <div className="rl-segment" role="group" aria-label="Retriever">
          {[...MODES].reverse().map((item) => (
            <button
              key={item.key}
              type="button"
              aria-pressed={modeKey === item.key}
              onClick={() => setModeKey(item.key)}
            >
              {item.key === 'evidence' ? 'Evidence' : 'Baseline'}
            </button>
          ))}
        </div>
        <div className="rl-segment" role="group" aria-label="Failure type">
          {filters.map(([key, label, count]) => (
            <button
              key={key}
              type="button"
              aria-pressed={filter === key}
              onClick={() => setFilter(key)}
            >
              {label} <span className="text-(--s-faint) tabular-nums">{count}</span>
            </button>
          ))}
        </div>
        <select
          className="rl-field"
          aria-label="Repository"
          value={repo}
          onChange={(event) => setRepo(event.target.value)}
        >
          <option value="">All repositories</option>
          {repositoryNames(results).map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </div>
      {shown.length ? (
        <ul className="rl-card overflow-hidden">
          {shown.map((failure) => (
            <FailureRow
              key={failure.id}
              failure={failure}
              topK={results.top_k}
              repositories={results.repositories}
              onInspectSource={onInspectSource}
            />
          ))}
        </ul>
      ) : (
        <EmptyState title="No recorded cases match">
          The file keeps only a sample, so an empty list does not mean there were no failures.
        </EmptyState>
      )}
    </section>
  );
}

function FailureRow({
  failure,
  topK,
  repositories,
  onInspectSource,
}: {
  failure: Failure;
  topK: number;
  repositories: Repositories;
  onInspectSource?: InspectSource;
}) {
  const verdict = isMiss(failure)
    ? `Not in top ${topK}`
    : failure.rank
      ? `Found at rank ${failure.rank}`
      : 'Ranked below 1';
  return (
    <li className="@container border-b border-(--s-line) px-4 py-3.5 last:border-b-0">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <p className="max-w-[75ch] text-[13px] font-medium">{failure.question}</p>
        <div className="flex items-center gap-1.5">
          <span
            className={`rl-pill ${
              isMiss(failure) ? '!text-(--s-danger-ink)' : '!text-(--s-accent-ink)'
            }`}
          >
            {verdict}
          </span>
          <span className="rl-pill rl-mono">
            {failure.repo} · {failure.id}
          </span>
        </div>
      </div>
      <dl className="mt-2.5 grid gap-x-6 gap-y-2 @2xl:grid-cols-2">
        <div className="min-w-0">
          <dt className="mb-0.5 text-[11px] text-(--s-muted)">Expected</dt>
          {failure.expected.map((span, index) => (
            <dd key={index}>
              <SpanLink
                span={span}
                repo={failure.repo}
                repositories={repositories}
                onInspectSource={onInspectSource}
              />
            </dd>
          ))}
        </div>
        <div className="min-w-0">
          <dt className="mb-0.5 text-[11px] text-(--s-muted)">Ranked first instead</dt>
          <dd>
            {failure.predicted ? (
              <SpanLink
                span={failure.predicted}
                repo={failure.repo}
                repositories={repositories}
                onInspectSource={onInspectSource}
              />
            ) : (
              <span className="text-xs text-(--s-muted)">No prediction recorded</span>
            )}
          </dd>
        </div>
      </dl>
    </li>
  );
}

/**
 * Benchmark spans belong to pinned commits of fixed repositories, which need not
 * be the one open in the workspace. The GitHub permalink is therefore the main
 * link, and opening the path locally is a separate, labelled action.
 */
function SpanLink({
  span,
  repo,
  repositories,
  onInspectSource,
}: {
  span: Span;
  repo: string;
  repositories: Repositories;
  onInspectSource?: InspectSource;
}) {
  const lines = span.start === undefined ? '' : `:${span.start}–${span.end ?? span.start}`;
  const url = githubUrl(repositories, repo);
  const anchor = span.start === undefined ? '' : `#L${span.start}-L${span.end ?? span.start}`;
  return (
    <div className="flex items-start gap-2">
      <div className="rl-mono min-w-0 flex-1 text-xs">
        {url ? (
          <a
            className="break-all underline decoration-(--s-line-strong) underline-offset-2 hover:decoration-(--s-accent)"
            href={`${url}/blob/${repositories[repo].commit_sha}/${encodeURI(span.path)}${anchor}`}
            target="_blank"
            rel="noreferrer"
          >
            {span.path}
            {lines}
            <ExternalLink size={10} className="ml-1 inline" aria-label="(opens GitHub)" />
          </a>
        ) : (
          <span className="break-all">
            {span.path}
            {lines}
          </span>
        )}
        {span.symbol && (
          <span className="block text-[11px] break-all text-(--s-muted)">{span.symbol}</span>
        )}
      </div>
      {onInspectSource && span.start !== undefined && (
        <button
          type="button"
          className="rl-btn !min-h-6 !px-2 !text-[11px]"
          title={`Inspect ${span.path} in ${repo} (switches workspace repository if indexed locally)`}
          onClick={() => onInspectSource(span.path, span.start, span.end, repo)}
        >
          <FileCode size={11} aria-hidden /> Inspect
        </button>
      )}
    </div>
  );
}
