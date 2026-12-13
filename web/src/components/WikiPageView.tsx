import { lazy, memo, Suspense, useEffect, useMemo, useState, type ReactNode } from 'react';
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  ArrowLeft,
  ArrowRight,
  ChevronRight,
  FileCode2,
  MessageSquareText,
  RotateCw,
  Workflow,
} from 'lucide-react';
import type {
  ArchEdge,
  SymbolCallRef,
  WikiPageDetail,
  WikiPageSummary,
  WikiSymbolSummary,
} from '../types/api';
import {
  baseName,
  citationPattern,
  errorMessage,
  fetchWikiPage,
  formatCitation,
  formatRange,
  isAbort,
  parseCitation,
  plural,
  type InspectSource,
  type SourceTarget,
} from '../lib/api';
import { CodeTokens, highlightToLines } from './CodeDrawer';

const MermaidCanvas = lazy(() =>
  import('./MermaidCanvas').then((module) => ({ default: module.MermaidCanvas })),
);

/* ── Markdown with clickable citations ─────────────────────── */

const CITE_HREF = '#cite/';

/**
 * Markdown code, fenced or inline, which the citation pass must not rewrite.
 * As in CommonMark, an inline span closes on a backtick run of equal length.
 */
const CODE_SEGMENT =
  /^[ \t]*(`{3,}|~{3,})[\s\S]*?(?:^[ \t]*\1[ \t]*$|(?![\s\S]))|(?<!`)(`+)(?!`)[^\n]+?(?<!`)\2(?!`)/gm;

/**
 * Put bare citations in backticks before Markdown is parsed. Without this the
 * parser would read the underscores in `pkg/__init__.py:L1` as bold markers.
 */
function protectCitations(markdown: string): string {
  let output = '';
  let last = 0;
  const wrap = (text: string) =>
    text.replace(
      new RegExp(`\\[(${citationPattern().source})\\](?!\\()|${citationPattern().source}`, 'g'),
      (match: string, bracketed: string | undefined, offset: number) => {
        // Leave link destinations such as `](src/app.py#L10-L20)` alone.
        if (text.slice(0, offset).endsWith('](')) return match;
        return `\`${bracketed ?? match}\``;
      },
    );
  for (const match of markdown.matchAll(CODE_SEGMENT)) {
    output += wrap(markdown.slice(last, match.index)) + match[0];
    last = match.index + match[0].length;
  }
  return output + wrap(markdown.slice(last));
}

interface MdNode {
  type: string;
  value?: string;
  url?: string;
  children?: MdNode[];
}

const nodeText = (node: MdNode): string =>
  node.value ?? (node.children ?? []).map(nodeText).join('');

/** Turn inline-code citations, and links that point at source lines, into citation links. */
function remarkCitations() {
  const visit = (node: MdNode) => {
    node.children = node.children?.map((child) => {
      if (child.type === 'inlineCode') {
        const target = parseCitation(child.value ?? '');
        return target ? citationNode(target) : child;
      }
      if (child.type === 'link') {
        const target = parseCitation(child.url ?? '') ?? parseCitation(nodeText(child));
        return target ? citationNode(target) : child;
      }
      visit(child);
      return child;
    });
  };
  return (tree: MdNode) => visit(tree);
}

function citationNode(target: SourceTarget): MdNode {
  const label = formatCitation(target);
  return {
    type: 'link',
    url: CITE_HREF + encodeURIComponent(label),
    children: [{ type: 'text', value: label }],
  };
}

const remarkPlugins = [remarkGfm, remarkCitations];

export function CitationPill({
  target,
  onInspect,
}: {
  target: SourceTarget;
  onInspect: InspectSource;
}) {
  const label = formatCitation(target);
  return (
    <button
      type="button"
      className="cite"
      title={`Open ${label}`}
      onClick={() => onInspect(target.path, target.start, target.end)}
    >
      {label}
    </button>
  );
}

export const CitedMarkdown = memo(function CitedMarkdown({
  children,
  onInspect,
  className = '',
}: {
  children: string;
  onInspect: InspectSource;
  className?: string;
}) {
  const components = useMemo<Components>(
    () => ({
      a({ href = '', children: label }) {
        if (href.startsWith(CITE_HREF)) {
          const target = parseCitation(decodeURIComponent(href.slice(CITE_HREF.length)));
          if (target) return <CitationPill target={target} onInspect={onInspect} />;
        }
        if (href.startsWith('#wiki')) return <a href={href}>{label}</a>;
        if (/^https?:/.test(href)) {
          return (
            <a href={href} target="_blank" rel="noreferrer">
              {label}
            </a>
          );
        }
        // Relative links from a README have no destination inside this app.
        return <span>{label}</span>;
      },
      // Repository text is untrusted: never load remote images it points at.
      img({ alt }) {
        return alt ? <em>{alt}</em> : null;
      },
      table({ children: rows }) {
        return (
          <div className="table-scroll">
            <table>{rows}</table>
          </div>
        );
      },
      code({ className: languageClass, children: code }) {
        const language = /language-([\w+#-]+)/.exec(languageClass ?? '')?.[1];
        const text = String(code ?? '');
        if (!language) return <code>{code}</code>;
        return (
          <code className="hljs">
            {highlightToLines(text.replace(/\n$/, ''), language).map((tokens, index) => (
              <span key={index}>
                {index > 0 && '\n'}
                <CodeTokens tokens={tokens} />
              </span>
            ))}
          </code>
        );
      },
    }),
    [onInspect],
  );
  const source = useMemo(() => protectCitations(children), [children]);

  return (
    <div className={`prose-wiki ${className}`}>
      <ReactMarkdown remarkPlugins={remarkPlugins} components={components}>
        {source}
      </ReactMarkdown>
    </div>
  );
});

/* ── Shared article pieces ─────────────────────────────────── */

/** A one-line summary whose `identifiers` are set in code type. */
export function InlineText({ children }: { children: string }) {
  return children.split(/(`[^`]+`)/).map((part, index) =>
    index % 2 ? (
      <code key={index} className="text-[0.92em] text-ink">
        {part.slice(1, -1)}
      </code>
    ) : (
      part
    ),
  );
}

export function LoadFailure({
  title,
  message,
  onRetry,
}: {
  title: string;
  message: string;
  onRetry: () => void;
}) {
  return (
    <div role="alert" className="mx-auto max-w-5xl px-6 py-16">
      <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
      <p className="mt-2 max-w-prose text-ink-2">{message}</p>
      <button type="button" className="btn mt-5" onClick={onRetry}>
        <RotateCw size={14} aria-hidden="true" /> Try again
      </button>
    </div>
  );
}

export function ArticleSkeleton({ label }: { label: string }) {
  return (
    <div role="status" aria-label={label} className="mx-auto max-w-5xl px-6 py-10">
      <div className="skeleton h-4 w-40" />
      <div className="skeleton mt-6 h-10 w-2/3" />
      <div className="skeleton mt-4 h-4 w-full max-w-xl" />
      <div className="skeleton mt-2 h-4 w-4/5 max-w-lg" />
      <div className="skeleton mt-10 h-64 w-full" />
    </div>
  );
}

export function DiagramSlot({
  chart,
  title,
  subtitle,
}: {
  chart: string;
  title: string;
  subtitle?: string;
}) {
  return (
    <Suspense fallback={<div className="skeleton h-72 w-full" />}>
      <MermaidCanvas chart={chart} title={title} subtitle={subtitle} />
    </Suspense>
  );
}

export function Section({
  title,
  aside,
  children,
}: {
  title: string;
  aside?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="mt-12">
      <div className="mb-4 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 className="text-lg font-semibold tracking-tight">{title}</h2>
        {aside && <div className="text-[13px] text-ink-3">{aside}</div>}
      </div>
      {children}
    </section>
  );
}

/* ── Dependencies ──────────────────────────────────────────── */

function DependencyList({
  title,
  empty,
  edges,
  labelFor,
  onInspect,
}: {
  title: string;
  empty: string;
  edges: ArchEdge[];
  labelFor: (edge: ArchEdge) => string;
  onInspect: InspectSource;
}) {
  const [expanded, setExpanded] = useState(false);
  const shown = expanded ? edges : edges.slice(0, 10);
  return (
    <div className="p-4">
      <h3 className="text-[13px] font-medium text-ink-2">
        {title} <span className="tabular-nums text-ink-3">{edges.length}</span>
      </h3>
      {edges.length === 0 ? (
        <p className="mt-2 text-[13px] text-ink-3">{empty}</p>
      ) : (
        <ul className="mt-2.5 flex flex-wrap gap-1.5">
          {shown.map((edge) => (
            <li key={`${edge.source}:${edge.target}:${edge.line_number}`} className="max-w-full">
              <button
                type="button"
                className="tag"
                title={`${edge.statement}\n${edge.source}:L${edge.line_number}`}
                onClick={() => onInspect(edge.source, edge.line_number, edge.line_number)}
              >
                <span className="truncate">{labelFor(edge)}</span>
                <span className="ml-1.5 text-ink-3">L{edge.line_number}</span>
              </button>
            </li>
          ))}
          {edges.length > shown.length && (
            <li>
              <button type="button" className="tag" onClick={() => setExpanded(true)}>
                {edges.length - shown.length} more
              </button>
            </li>
          )}
        </ul>
      )}
    </div>
  );
}

/* ── Symbols ───────────────────────────────────────────────── */

function CallList({
  label,
  refs,
  onInspect,
}: {
  label: string;
  refs: SymbolCallRef[];
  onInspect: InspectSource;
}) {
  const [expanded, setExpanded] = useState(false);
  if (refs.length === 0) return null;
  const shown = expanded ? refs : refs.slice(0, 6);
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="w-16 flex-none text-xs text-ink-3">{label}</span>
      {shown.map((ref, index) => (
        <button
          key={`${ref.file_path}:${ref.line_number}:${index}`}
          type="button"
          className="tag"
          title={`${ref.file_path}:L${ref.line_number}`}
          onClick={() => onInspect(ref.file_path, ref.line_number, ref.line_number)}
        >
          <span className="truncate">{ref.symbol_name}</span>
        </button>
      ))}
      {refs.length > shown.length && (
        <button type="button" className="tag" onClick={() => setExpanded(true)}>
          {refs.length - shown.length} more
        </button>
      )}
    </div>
  );
}

const isCallable = (kind: string) => kind === 'function' || kind === 'method';

function SymbolCard({
  symbol,
  onInspect,
  onTraceSequence,
}: {
  symbol: WikiSymbolSummary;
  onInspect: InspectSource;
  onTraceSequence: (symbol: string) => void;
}) {
  const signature = useMemo(
    () => (symbol.signature ? highlightToLines(symbol.signature, 'python') : null),
    [symbol.signature],
  );
  return (
    <li className="px-4 py-4">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="min-w-0">
          <h3 className="break-words font-mono text-[13.5px] font-semibold">
            {symbol.qualified_name}
          </h3>
          <p className="mt-0.5 text-xs text-ink-3">
            {symbol.kind} in {baseName(symbol.file_path)},{' '}
            {formatRange(symbol.line_start, symbol.line_end)}
          </p>
        </div>
        <div className="flex flex-none gap-1.5">
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => onInspect(symbol.file_path, symbol.line_start, symbol.line_end)}
          >
            <FileCode2 size={13} aria-hidden="true" /> Inspect source
          </button>
          {isCallable(symbol.kind) && (
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => onTraceSequence(symbol.qualified_name)}
            >
              <Workflow size={13} aria-hidden="true" /> Trace sequence
            </button>
          )}
        </div>
      </div>
      {signature && (
        <pre className="mt-3 overflow-x-auto rounded-md bg-inset px-3 py-2 text-[12.5px] leading-5">
          <code className="hljs">
            {signature.map((tokens, index) => (
              <span key={index}>
                {index > 0 && '\n'}
                <CodeTokens tokens={tokens} />
              </span>
            ))}
          </code>
        </pre>
      )}
      {symbol.docstring && (
        <p className="mt-3 line-clamp-4 max-w-[74ch] whitespace-pre-line text-[13.5px] text-ink-2">
          {symbol.docstring}
        </p>
      )}
      {(symbol.callers.length > 0 || symbol.callees.length > 0) && (
        <div className="mt-3 grid gap-1.5">
          <CallList label="Callers" refs={symbol.callers} onInspect={onInspect} />
          <CallList label="Calls" refs={symbol.callees} onInspect={onInspect} />
        </div>
      )}
    </li>
  );
}

function SymbolSection({
  symbols,
  onInspect,
  onTraceSequence,
}: {
  symbols: WikiSymbolSummary[];
  onInspect: InspectSource;
  onTraceSequence: (symbol: string) => void;
}) {
  const [filter, setFilter] = useState('');
  const needle = filter.trim().toLowerCase();
  const shown = needle
    ? symbols.filter((symbol) => symbol.qualified_name.toLowerCase().includes(needle))
    : symbols;
  return (
    <Section
      title="Symbols and call graph"
      aside={
        symbols.length > 6 ? (
          <input
            type="search"
            className="field !h-8 w-56"
            placeholder={`Filter ${symbols.length} symbols`}
            aria-label="Filter symbols"
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
          />
        ) : undefined
      }
    >
      {shown.length ? (
        <ul className="divide-y divide-line rounded-lg border border-line bg-surface">
          {shown.map((symbol) => (
            <SymbolCard
              key={`${symbol.file_path}:${symbol.qualified_name}:${symbol.line_start}`}
              symbol={symbol}
              onInspect={onInspect}
              onTraceSequence={onTraceSequence}
            />
          ))}
        </ul>
      ) : (
        <p className="text-[13px] text-ink-2">No symbol matches “{filter.trim()}”.</p>
      )}
    </Section>
  );
}

/* ── Page ──────────────────────────────────────────────────── */

export interface WikiPageViewProps {
  repoId: number;
  repoName: string;
  /** Reloads the article when a sync moves the repository to a new commit. */
  revision: string | null;
  slug: string;
  pages: WikiPageSummary[];
  onInspect: InspectSource;
  onOpenPage: (slug: string | null) => void;
  onTraceSequence: (symbol: string) => void;
  onAskCopilot: () => void;
}

export function WikiPageView({
  repoId,
  repoName,
  revision,
  slug,
  pages,
  onInspect,
  onOpenPage,
  onTraceSequence,
  onAskCopilot,
}: WikiPageViewProps) {
  const [page, setPage] = useState<WikiPageDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setPage(null);
    setError(null);
    fetchWikiPage(repoId, slug, controller.signal)
      .then(setPage)
      .catch((reason: unknown) => {
        if (!isAbort(reason)) setError(errorMessage(reason));
      });
    return () => controller.abort();
  }, [repoId, slug, revision, attempt]);

  if (error) {
    return (
      <LoadFailure
        title="This wiki page could not be loaded"
        message={error}
        onRetry={() => setAttempt((value) => value + 1)}
      />
    );
  }
  if (!page) return <ArticleSkeleton label="Loading wiki page" />;

  const siblings = pages.filter((item) => item.category === page.category);
  const position = siblings.findIndex((item) => item.slug === page.slug);
  const previous = position > 0 ? siblings[position - 1] : null;
  const next = position >= 0 ? (siblings[position + 1] ?? null) : null;

  return (
    <article className="@container mx-auto max-w-5xl px-5 pb-24 pt-8 sm:px-8">
      <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-1 text-[13px]">
        <button
          type="button"
          className="rounded text-ink-2 hover:text-ink hover:underline"
          onClick={() => onOpenPage(null)}
        >
          {repoName}
        </button>
        <ChevronRight size={13} className="text-ink-3" aria-hidden="true" />
        <span aria-current="page" className="min-w-0 truncate text-ink">
          {page.title}
        </span>
      </nav>

      <header className="mt-6">
        <h1 className="break-words text-[28px] font-semibold leading-tight tracking-[-0.025em] @2xl:text-4xl">
          {page.title}
        </h1>
        {page.summary && (
          <p className="mt-3 max-w-[66ch] text-[16px] leading-relaxed text-ink-2">
            <InlineText>{page.summary}</InlineText>
          </p>
        )}
        <div className="mt-5 flex flex-wrap items-center gap-1.5">
          <span className="pill capitalize">{page.category}</span>
          {page.commit_sha && (
            <span className="pill font-mono" title={page.commit_sha}>
              @{page.commit_sha.slice(0, 7)}
            </span>
          )}
          <span className="pill">{plural(page.file_paths.length, 'file')}</span>
          <span className="pill">{plural(page.key_symbols.length, 'key symbol')}</span>
          <button type="button" className="btn btn-sm ml-auto" onClick={onAskCopilot}>
            <MessageSquareText size={13} aria-hidden="true" /> Ask about this page
          </button>
        </div>
        {page.file_paths.length > 0 && (
          <ul className="mt-3 flex flex-wrap gap-1.5">
            {page.file_paths.slice(0, 8).map((path) => (
              <li key={path} className="max-w-full">
                <button type="button" className="tag" onClick={() => onInspect(path)}>
                  <span className="truncate">{path}</span>
                </button>
              </li>
            ))}
            {page.file_paths.length > 8 && (
              <li className="self-center text-xs text-ink-3">
                and {page.file_paths.length - 8} more
              </li>
            )}
          </ul>
        )}
      </header>

      <hr className="my-8 border-line" />

      <CitedMarkdown onInspect={onInspect}>{page.narrative_markdown}</CitedMarkdown>

      {page.mermaid_diagram && (
        <Section title="How the modules connect">
          <DiagramSlot chart={page.mermaid_diagram} title={page.title} subtitle="Module flow" />
        </Section>
      )}

      <Section title="Dependencies" aside="Each badge opens the import line">
        <div className="ruled-grid @2xl:grid-cols-2">
          <DependencyList
            title="Imports from"
            empty="Nothing inside this repository."
            edges={page.imports_from}
            labelFor={(edge) => edge.target}
            onInspect={onInspect}
          />
          <DependencyList
            title="Imported by"
            empty="No other module imports this one."
            edges={page.imported_by}
            labelFor={(edge) => edge.source}
            onInspect={onInspect}
          />
        </div>
      </Section>

      {page.key_symbols.length > 0 && (
        <SymbolSection
          key={page.slug}
          symbols={page.key_symbols}
          onInspect={onInspect}
          onTraceSequence={onTraceSequence}
        />
      )}

      {(previous || next) && (
        <nav
          aria-label="Wiki pages"
          className="mt-14 flex flex-wrap justify-between gap-3 border-t border-line pt-5"
        >
          {previous && (
            <button type="button" className="btn" onClick={() => onOpenPage(previous.slug)}>
              <ArrowLeft size={14} aria-hidden="true" /> {previous.title}
            </button>
          )}
          {next && (
            <button type="button" className="btn ml-auto" onClick={() => onOpenPage(next.slug)}>
              {next.title} <ArrowRight size={14} aria-hidden="true" />
            </button>
          )}
        </nav>
      )}
    </article>
  );
}
