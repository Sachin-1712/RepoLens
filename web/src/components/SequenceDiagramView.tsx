import { useEffect, useMemo, useState } from 'react';
import { ArrowRight, CornerDownRight, FileCode } from 'lucide-react';
import type { SequenceDiagramResponse, SequenceStep } from '../types/api';
import {
  EmptyState,
  ErrorState,
  LoadingState,
  MermaidCanvas,
  StudioStyles,
  useJson,
} from './MermaidCanvas';

type InspectSource = (path: string, start?: number, end?: number) => void;

const DEPTHS = [2, 3, 4] as const;

export function SequenceDiagramView(props: {
  repoId: number;
  initialSymbol?: string;
  onInspectSource: InspectSource;
}) {
  const { repoId, initialSymbol, onInspectSource } = props;
  // Empty means "let the server pick its highest-value entry point".
  const [symbol, setSymbol] = useState(initialSymbol ?? '');
  const [depth, setDepth] = useState<number>(3);

  useEffect(() => {
    if (initialSymbol) setSymbol(initialSymbol);
  }, [initialSymbol]);

  const params = new URLSearchParams({ max_depth: String(depth) });
  if (symbol) params.set('symbol', symbol);
  const { data, error, loading, reload } = useJson<SequenceDiagramResponse>(
    `/api/v1/repositories/${repoId}/diagrams/sequence?${params}`,
  );

  // The server traces a class from one of its methods, so once a trace arrives its
  // own root is the truth. Until then show what was asked for.
  const traced = !loading && !error ? data?.selected_symbol : undefined;
  const current = traced || symbol || data?.selected_symbol || '';
  const entrypoints = data?.available_entrypoints ?? [];
  // A symbol opened from a wiki page need not be one of the suggested entry points.
  const options =
    current && !entrypoints.includes(current) ? [current, ...entrypoints] : entrypoints;

  return (
    <div className="rl-studio grid min-w-0 grid-cols-1 gap-3">
      <StudioStyles />
      <div className="flex flex-wrap items-center gap-2">
        <select
          className="rl-field rl-mono max-w-full min-w-0 sm:max-w-96"
          aria-label="Starting symbol"
          value={current}
          disabled={!options.length}
          onChange={(event) => setSymbol(event.target.value)}
        >
          {!options.length && <option value="">No entry points</option>}
          {options.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
        <div className="rl-segment" role="group" aria-label="Call depth">
          {DEPTHS.map((value) => (
            <button
              key={value}
              type="button"
              aria-pressed={depth === value}
              onClick={() => setDepth(value)}
            >
              {value} levels
            </button>
          ))}
        </div>
        {data && !error && (
          <p className="ml-auto text-xs text-(--s-muted) tabular-nums" aria-live="polite">
            {loading ? 'Tracing…' : `${data.steps.length} calls traced from source`}
          </p>
        )}
      </div>

      {error ? (
        <ErrorState
          title={symbol ? `Could not trace ${symbol}` : 'The call trace did not load'}
          message={error}
          onRetry={reload}
          action={
            symbol ? (
              <button type="button" className="rl-btn" onClick={() => setSymbol('')}>
                Use the default entry point
              </button>
            ) : undefined
          }
        />
      ) : !data ? (
        <LoadingState label="Tracing calls…" />
      ) : !data.steps.length ? (
        <EmptyState
          title={
            data.selected_symbol
              ? `${data.selected_symbol} makes no calls that resolve here`
              : 'Nothing to trace'
          }
        >
          The trace follows calls between functions in this repository. Calls into the standard
          library or other packages are left out.
        </EmptyState>
      ) : (
        <div
          className={`@container transition-opacity ${loading ? 'opacity-60' : ''}`}
          aria-busy={loading}
        >
          <div className="grid grid-cols-1 items-start gap-3 @5xl:grid-cols-[minmax(0,1fr)_400px]">
            <MermaidCanvas
              chart={data.mermaid}
              title={data.selected_symbol}
              subtitle="Read from the syntax tree, so branches and loops are not shown."
            />
            <CallStack steps={data.steps} onInspectSource={onInspectSource} />
          </div>
        </div>
      )}
    </div>
  );
}

const MAX_INDENT = 3;

function CallStack({
  steps,
  onInspectSource,
}: {
  steps: SequenceStep[];
  onInspectSource: InspectSource;
}) {
  // A callee sits one level below the first caller that reached it. The root is the
  // first caller, and names are only unique together with their file.
  const levels = useMemo(() => {
    const result = new Map<string, number>();
    for (const step of steps) {
      const caller = `${step.caller_file}:${step.caller_symbol}`;
      const callee = `${step.callee_file}:${step.callee_symbol}`;
      if (!result.has(caller)) result.set(caller, 0);
      if (!result.has(callee)) result.set(callee, (result.get(caller) ?? 0) + 1);
    }
    return result;
  }, [steps]);

  return (
    <section className="rl-card min-w-0 overflow-hidden" aria-label="Execution call stack">
      <header className="border-b border-(--s-line) px-3.5 py-2.5">
        <h3 className="text-[13px] font-semibold">Execution call stack</h3>
        <p className="text-xs text-(--s-muted)">Open a call where it happens, or what it calls.</p>
      </header>
      <ol className="max-h-[clamp(320px,58vh,680px)] overflow-y-auto">
        {steps.map((step) => {
          const indent = Math.min(levels.get(`${step.caller_file}:${step.caller_symbol}`) ?? 0, MAX_INDENT);
          const openCall = () =>
            onInspectSource(step.caller_file, step.call_line, step.call_line);
          const openDefinition = () =>
            onInspectSource(step.callee_file, step.callee_line_start, step.callee_line_end);
          return (
            <li
              key={step.order}
              className="border-b border-(--s-line) py-2 pr-3 last:border-b-0"
              style={{ paddingLeft: 8 + indent * 14 }}
            >
              <div className="flex gap-1.5">
                <span className="rl-mono mt-1 w-5 shrink-0 text-right text-[11px] leading-[18px] text-(--s-faint) tabular-nums">
                  {step.order}
                </span>
                <div className="min-w-0 flex-1">
                  <button
                    type="button"
                    className="rl-row rounded-md px-1.5 py-1"
                    title={`Open the call at ${step.caller_file}, line ${step.call_line}`}
                    onClick={openCall}
                  >
                    <span className="rl-mono flex flex-wrap items-center gap-x-1.5 text-xs">
                      <span className="break-all text-(--s-muted)">{step.caller_symbol}</span>
                      <ArrowRight
                        size={11}
                        className="shrink-0 text-(--s-faint)"
                        aria-label="calls"
                      />
                      <span className="font-semibold break-all">{step.callee_symbol}</span>
                    </span>
                    {step.label && (
                      <span className="rl-mono mt-0.5 block truncate text-[11px] text-(--s-muted)">
                        {step.label}
                      </span>
                    )}
                  </button>
                  <div className="mt-1 flex flex-wrap gap-1.5 pl-1.5">
                    <button
                      type="button"
                      className="rl-btn rl-mono !min-h-6 !px-2 !text-[11px]"
                      title={`${step.caller_file}, line ${step.call_line}`}
                      onClick={openCall}
                    >
                      <CornerDownRight size={11} aria-hidden /> Call L{step.call_line}
                    </button>
                    <button
                      type="button"
                      className="rl-btn rl-mono !min-h-6 !px-2 !text-[11px]"
                      title={`${step.callee_file}, lines ${step.callee_line_start} to ${step.callee_line_end}`}
                      onClick={openDefinition}
                    >
                      <FileCode size={11} aria-hidden /> Definition L{step.callee_line_start}–
                      {step.callee_line_end}
                    </button>
                  </div>
                </div>
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
