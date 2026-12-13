import { ArrowRight, FileCode2, GitBranch, Workflow } from 'lucide-react';
import type {
  IndexedScope,
  WikiOverviewResponse,
  WikiSubsystem,
  WikiSymbolSummary,
} from '../types/api';
import {
  baseName,
  formatCount,
  formatRange,
  languageColor,
  plainText,
  plural,
  type InspectSource,
} from '../lib/api';
import {
  ArticleSkeleton,
  CitedMarkdown,
  DiagramSlot,
  InlineText,
  LoadFailure,
  Section,
} from './WikiPageView';

/* ── Indexed scope ─────────────────────────────────────────── */

function Figure({ value, label, note }: { value: number; label: string; note?: string }) {
  return (
    <div className="px-4 py-3.5">
      <dt className="text-[13px] text-ink-2">{label}</dt>
      <dd className="mt-0.5 text-[22px] font-semibold tabular-nums tracking-tight">
        {formatCount(value)}
      </dd>
      {note && <dd className="text-xs text-ink-3">{note}</dd>}
    </div>
  );
}

function ScopeStrip({ scope }: { scope: IndexedScope }) {
  const languages = Object.entries(scope.languages).sort(([, a], [, b]) => b.lines - a.lines);
  const uncommitted = scope.uncommitted_files ?? 0;
  return (
    <section aria-label="Indexed scope" className="mt-8">
      <dl className="ruled-grid grid-cols-2 @3xl:grid-cols-4">
        <Figure value={scope.indexed_files} label="Files indexed" note="Answers can cite these" />
        <Figure
          value={scope.skipped_files}
          label="Files skipped"
          note="Not readable by the wiki or Copilot"
        />
        <Figure value={scope.total_lines} label="Lines indexed" />
        <Figure
          value={uncommitted}
          label="Files with local changes"
          note={uncommitted ? 'Differ from the pinned commit' : 'All match the pinned commit'}
        />
      </dl>

      {languages.length > 0 && (
        <div className="mt-4">
          <div className="flex h-2 gap-px overflow-hidden rounded-full" aria-hidden="true">
            {languages.map(([language, detail]) => (
              <span
                key={language}
                style={{
                  flexGrow: Math.max(detail.percentage, 0.6),
                  background: languageColor(language),
                }}
              />
            ))}
          </div>
          <ul className="mt-2.5 flex flex-wrap gap-x-5 gap-y-1 text-[13px] text-ink-2">
            {languages.map(([language, detail]) => (
              <li key={language} className="flex items-center gap-1.5">
                <span
                  className="size-2 rounded-full"
                  style={{ background: languageColor(language) }}
                  aria-hidden="true"
                />
                <span className="capitalize text-ink">{language}</span>
                <span className="tabular-nums">{detail.percentage}%</span>
                <span className="text-ink-3">{plural(detail.files, 'file')}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

/* ── Index cells ───────────────────────────────────────────── */

/** One subsystem with its modules, so a single-package repository still reads as a map. */
function SubsystemRow({
  subsystem,
  hasArticle,
  onOpenPage,
}: {
  subsystem: WikiSubsystem;
  hasArticle: boolean;
  onOpenPage: (slug: string) => void;
}) {
  const modules = subsystem.pages.filter((page) => page.slug !== subsystem.slug);
  // A group without an article of its own opens its first page.
  const slug = hasArticle ? subsystem.slug : (modules[0]?.slug ?? subsystem.slug);
  return (
    <li className="grid grid-cols-1 gap-x-10 gap-y-4 px-5 py-5 @3xl:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
      <div>
        <h3>
          <button
            type="button"
            className="group flex items-center gap-2 text-left text-[17px] font-semibold tracking-tight hover:text-accent-strong"
            onClick={() => onOpenPage(slug)}
          >
            {subsystem.name}
            <ArrowRight
              size={15}
              className="flex-none text-ink-3 transition-transform group-hover:translate-x-0.5 group-hover:text-accent-strong"
              aria-hidden="true"
            />
          </button>
        </h3>
        <p className="mt-1.5 text-[13.5px] leading-relaxed text-ink-2">
          <InlineText>{subsystem.description}</InlineText>
        </p>
        <p className="mt-2.5 text-xs tabular-nums text-ink-3">
          {plural(subsystem.file_count, 'file')}, {plural(subsystem.symbol_count, 'symbol')},{' '}
          {plural(subsystem.line_count, 'line')}
        </p>
      </div>
      {modules.length > 0 && (
        <ul
          aria-label={`Modules in ${subsystem.name}`}
          className="grid grid-cols-1 content-start gap-x-6 @md:grid-cols-2"
        >
          {modules.map((page) => (
            <li key={page.slug} className="border-b border-line">
              <button
                type="button"
                title={plainText(page.summary)}
                className="flex w-full items-baseline gap-3 py-1.5 text-left text-[13.5px] text-ink-2 hover:text-accent-strong"
                onClick={() => onOpenPage(page.slug)}
              >
                <span className="min-w-0 flex-1 truncate">{page.title}</span>
                <span className="flex-none text-xs tabular-nums text-ink-3">
                  {plural(page.symbol_count, 'symbol')}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

function EntryPointCell({
  symbol,
  onInspect,
  onTraceSequence,
}: {
  symbol: WikiSymbolSummary;
  onInspect: InspectSource;
  onTraceSequence: (symbol: string) => void;
}) {
  const inspect = () => onInspect(symbol.file_path, symbol.line_start, symbol.line_end);
  const summary = symbol.docstring?.trim().split(/\n\s*\n/)[0];
  return (
    <li className="flex flex-col px-4 py-4">
      <h3>
        <button
          type="button"
          className="max-w-full break-words text-left font-mono text-[13.5px] font-semibold hover:text-accent-strong hover:underline"
          onClick={inspect}
        >
          {symbol.qualified_name}
        </button>
      </h3>
      <p className="mt-0.5 truncate font-mono text-xs text-ink-3" title={symbol.file_path}>
        {baseName(symbol.file_path)}:{formatRange(symbol.line_start, symbol.line_end)}
      </p>
      {summary && (
        <p className="mt-2 line-clamp-2 text-[13.5px] leading-relaxed text-ink-2">{summary}</p>
      )}
      <div className="mt-auto flex flex-wrap items-center gap-1.5 pt-3">
        <button type="button" className="btn btn-sm" onClick={inspect}>
          <FileCode2 size={13} aria-hidden="true" /> Inspect source
        </button>
        {symbol.kind !== 'class' && (
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => onTraceSequence(symbol.qualified_name)}
          >
            <Workflow size={13} aria-hidden="true" /> Trace sequence
          </button>
        )}
        {symbol.callers.length + symbol.callees.length > 0 && (
          <span className="ml-auto text-xs tabular-nums text-ink-3">
            {plural(symbol.callers.length, 'caller')}, {plural(symbol.callees.length, 'call')}
          </span>
        )}
      </div>
    </li>
  );
}

/* ── View ──────────────────────────────────────────────────── */

interface OverviewViewProps {
  overview: WikiOverviewResponse | null;
  error: string | null;
  onRetry: () => void;
  onInspect: InspectSource;
  onOpenPage: (slug: string) => void;
  onTraceSequence: (symbol: string) => void;
}

export function OverviewView({
  overview,
  error,
  onRetry,
  onInspect,
  onOpenPage,
  onTraceSequence,
}: OverviewViewProps) {
  if (error) {
    return (
      <LoadFailure title="The wiki could not be loaded" message={error} onRetry={onRetry} />
    );
  }
  if (!overview) return <ArticleSkeleton label="Loading repository overview" />;

  return (
    <article className="@container mx-auto max-w-5xl px-5 pb-24 pt-10 sm:px-8">
      <header>
        <h1 className="break-words text-[40px] font-semibold leading-[1.05] tracking-[-0.035em] @2xl:text-[56px]">
          {overview.repository_name}
        </h1>
        {overview.headline && (
          <p className="mt-4 max-w-[60ch] text-[17px] leading-relaxed text-ink-2">
            <InlineText>{overview.headline}</InlineText>
          </p>
        )}
        <div className="mt-5 flex flex-wrap gap-1.5">
          {overview.commit_sha && (
            <span
              className="pill pill-accent font-mono"
              title={`Every citation is pinned to ${overview.commit_sha}`}
            >
              @{overview.commit_sha.slice(0, 7)}
            </span>
          )}
          <span className="pill font-mono">
            <GitBranch size={12} aria-hidden="true" /> {overview.branch}
          </span>
        </div>
      </header>

      <ScopeStrip scope={overview.indexed_scope} />

      {overview.subsystems.length > 0 && (
        <Section title="Core subsystems">
          <ul className="ruled-grid grid-cols-1">
            {overview.subsystems.map((subsystem) => (
              <SubsystemRow
                key={subsystem.slug}
                subsystem={subsystem}
                hasArticle={overview.pages.some((page) => page.slug === subsystem.slug)}
                onOpenPage={onOpenPage}
              />
            ))}
          </ul>
        </Section>
      )}

      {overview.architecture_mermaid && (
        <Section title="Architecture">
          <DiagramSlot
            chart={overview.architecture_mermaid}
            title={`${overview.repository_name} architecture`}
            subtitle="Import relationships between core subsystems"
          />
        </Section>
      )}

      {overview.entry_points.length > 0 && (
        <Section title="Key entry points" aside="Where callers usually come in">
          <ul className="ruled-grid grid-cols-1 @2xl:grid-cols-2">
            {overview.entry_points.map((symbol) => (
              <EntryPointCell
                key={`${symbol.file_path}:${symbol.qualified_name}:${symbol.line_start}`}
                symbol={symbol}
                onInspect={onInspect}
                onTraceSequence={onTraceSequence}
              />
            ))}
          </ul>
        </Section>
      )}

      {overview.overview_markdown && (
        <div className="mt-14 border-t border-line pt-10">
          <CitedMarkdown onInspect={onInspect}>{overview.overview_markdown}</CitedMarkdown>
        </div>
      )}
    </article>
  );
}
