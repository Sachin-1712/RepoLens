import { memo, useEffect, useMemo, useRef, useState } from 'react';
import hljs from 'highlight.js/lib/common';
import dockerfile from 'highlight.js/lib/languages/dockerfile';
import {
  BadgeCheck,
  Copy,
  FileCode2,
  Loader2,
  MessageSquareText,
  RotateCw,
  TriangleAlert,
  UnfoldVertical,
  X,
} from 'lucide-react';
import type { FileContentResponse, SourceLine } from '../types/api';
import {
  baseName,
  copyText,
  errorMessage,
  fetchWholeFile,
  formatCitation,
  formatCount,
  formatRange,
  isAbort,
  type InspectSource,
  type SourceTarget,
} from '../lib/api';

hljs.registerLanguage('dockerfile', dockerfile);

/* ── Highlighting without innerHTML ────────────────────────── */

export interface CodeToken {
  text: string;
  className?: string;
}

const ENTITIES: Record<string, string> = {
  '&amp;': '&',
  '&lt;': '<',
  '&gt;': '>',
  '&quot;': '"',
  '&#x27;': "'",
};

/**
 * Highlight `code` and return its tokens line by line. highlight.js only emits
 * `<span class="…">`, `</span>` and five entities, so its output is read back
 * into plain tokens that React renders as text. Spans that cross a line break
 * (docstrings, block comments) stay open on the next line.
 */
export function highlightToLines(code: string, language?: string | null): CodeToken[][] {
  const name = language?.toLowerCase() ?? '';
  if (!name || !hljs.getLanguage(name)) {
    return code.split('\n').map((text) => [{ text }]);
  }

  const html = hljs.highlight(code, { language: name, ignoreIllegals: true }).value;
  const lines: CodeToken[][] = [[]];
  const open: string[] = [];

  for (const [part, className] of html.matchAll(/<span class="([^"]*)">|<\/span>|[^<]+/g)) {
    if (className !== undefined) open.push(className);
    else if (part === '</span>') open.pop();
    else {
      const text = part.replace(/&(?:amp|lt|gt|quot|#x27);/g, (entity) => ENTITIES[entity]);
      text.split('\n').forEach((piece, index) => {
        if (index > 0) lines.push([]);
        if (piece) lines[lines.length - 1].push({ text: piece, className: open[open.length - 1] });
      });
    }
  }
  return lines;
}

export function CodeTokens({ tokens }: { tokens: CodeToken[] }) {
  return tokens.map((token, index) =>
    token.className ? (
      <span key={index} className={token.className}>
        {token.text}
      </span>
    ) : (
      token.text
    ),
  );
}

const CodeLine = memo(function CodeLine({
  line,
  tokens,
  hit,
}: {
  line: SourceLine;
  tokens: CodeToken[];
  hit: boolean;
}) {
  return (
    <div className={hit ? 'code-line is-hit' : 'code-line'} data-line={line.line_number}>
      <span className="ln" aria-hidden="true">
        {line.line_number}
      </span>
      <code className="hljs">{tokens.length ? <CodeTokens tokens={tokens} /> : ' '}</code>
    </div>
  );
});

/* ── Drawer ────────────────────────────────────────────────── */

const CONTEXT_LINES = 30;

interface CodeDrawerProps {
  repoId: number;
  /** Commit the repository is indexed at; used to notice revision drift. */
  repoCommitSha: string | null;
  target: SourceTarget;
  onNavigate: InspectSource;
  onAskCopilot: () => void;
  onToast: (message: string, tone?: 'ok' | 'error') => void;
  onClose: () => void;
}

export function CodeDrawer({
  repoId,
  repoCommitSha,
  target,
  onNavigate,
  onAskCopilot,
  onToast,
  onClose,
}: CodeDrawerProps) {
  const [file, setFile] = useState<FileContentResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [showFull, setShowFull] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);

  const { path, start } = target;
  const end = target.end ?? start;

  useEffect(() => {
    const controller = new AbortController();
    setFile(null);
    setError(null);
    fetchWholeFile(repoId, path, controller.signal)
      .then(setFile)
      .catch((reason: unknown) => {
        if (!isAbort(reason)) setError(errorMessage(reason));
      });
    return () => controller.abort();
    // The commit is a dependency so a sync reloads the file.
  }, [repoId, path, repoCommitSha, attempt]);

  useEffect(() => setShowFull(false), [target]);

  const tokens = useMemo(
    () =>
      file ? highlightToLines(file.lines.map((line) => line.text).join('\n'), file.language) : [],
    [file],
  );

  const totalLines = file?.total_lines ?? 0;
  const outOfRange = file !== null && start !== undefined && start > totalLines;
  const windowed = start !== undefined && !outOfRange && !showFull;
  const from = windowed ? Math.max(1, start - CONTEXT_LINES) : 1;
  const to = windowed ? Math.min(totalLines, (end ?? start) + CONTEXT_LINES) : totalLines;
  const isPartial = file !== null && (from > 1 || to < totalLines);

  useEffect(() => {
    const scroller = scrollRef.current;
    if (!file || !scroller) return;
    const first = start && scroller.querySelector<HTMLElement>(`[data-line="${start}"]`);
    if (!first) {
      scroller.scrollTop = 0;
      return;
    }
    const last = scroller.querySelector<HTMLElement>(`[data-line="${end}"]`) ?? first;
    const height = last.offsetTop + last.offsetHeight - first.offsetTop;
    // Centre short ranges; pin the start of ranges taller than the viewport near the top.
    const offset = Math.max(48, (scroller.clientHeight - height) / 2);
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    scroller.scrollTo({ top: first.offsetTop - offset, behavior: reduced ? 'auto' : 'smooth' });
  }, [file, start, end, showFull]);

  const indexedSha = file?.commit_sha ?? null;
  const drift = !file
    ? null
    : repoCommitSha && !indexedSha
      ? `This copy differs from commit @${repoCommitSha.slice(0, 7)}: the file had local changes when it was indexed.`
      : repoCommitSha && indexedSha && indexedSha !== repoCommitSha
        ? `This copy is from @${indexedSha.slice(0, 7)}, but the workspace is now at @${repoCommitSha.slice(0, 7)}.`
        : null;

  const activeSymbol =
    file?.symbols.find((symbol) => symbol.line_start === start && symbol.line_end === end)
      ?.qualified_name ?? '';

  const copyCitation = async () => {
    const citation = formatCitation(target, indexedSha);
    const copied = await copyText(citation);
    onToast(
      copied ? `Copied ${citation}` : 'The browser blocked clipboard access',
      copied ? 'ok' : 'error',
    );
  };

  return (
    <section aria-label={`Source: ${path}`} className="flex h-full min-w-0 flex-col bg-surface">
      <header className="border-b border-line px-3 pb-2.5 pt-2">
        <div className="flex items-center gap-2">
          <FileCode2 size={15} className="flex-none text-ink-3" aria-hidden="true" />
          <h2 className="min-w-0 flex-1 truncate font-mono text-[12.5px] text-ink-2" title={path}>
            {path.slice(0, path.length - baseName(path).length)}
            <span className="font-semibold text-ink">{baseName(path)}</span>
          </h2>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close source">
            <X size={16} />
          </button>
        </div>

        <div className="mt-1 flex flex-wrap items-center gap-1.5">
          {file &&
            (file.verified && !outOfRange ? (
              <span
                className="pill pill-verified"
                title="These lines are the exact text stored when the repository was indexed."
              >
                <BadgeCheck size={13} aria-hidden="true" /> Verified source
              </span>
            ) : (
              <span
                className="pill pill-accent"
                title="These lines were rebuilt from indexed chunks and could not be checked against the original file."
              >
                <TriangleAlert size={13} aria-hidden="true" />{' '}
                {outOfRange ? 'Range not found' : 'Reconstructed'}
              </span>
            ))}
          {(indexedSha ?? repoCommitSha) && (
            <span className="pill font-mono">@{(indexedSha ?? repoCommitSha)!.slice(0, 7)}</span>
          )}
          {start && <span className="pill font-mono">{formatRange(start, end)}</span>}
        </div>

        <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
          {file && file.symbols.length > 0 && (
            <select
              className="field !h-7 min-w-0 flex-1 basis-36 !text-xs"
              aria-label="Jump to symbol"
              value={activeSymbol}
              onChange={(event) => {
                const symbol = file.symbols.find(
                  (item) => item.qualified_name === event.target.value,
                );
                if (symbol) onNavigate(path, symbol.line_start, symbol.line_end);
              }}
            >
              <option value="" disabled>
                Jump to symbol
              </option>
              {file.symbols.map((symbol) => (
                <option
                  key={`${symbol.qualified_name}:${symbol.line_start}`}
                  value={symbol.qualified_name}
                >
                  {symbol.parent_symbol ? `  ${symbol.qualified_name}` : symbol.name} · L
                  {symbol.line_start}
                </option>
              ))}
            </select>
          )}
          <button type="button" className="btn btn-sm" onClick={() => void copyCitation()}>
            <Copy size={13} aria-hidden="true" /> Copy citation
          </button>
          <button type="button" className="btn btn-sm" onClick={onAskCopilot}>
            <MessageSquareText size={13} aria-hidden="true" /> Ask
          </button>
        </div>
      </header>

      {(drift || outOfRange) && (
        <p className="border-b border-accent-line bg-accent-soft px-3 py-2 text-[12.5px] text-ink">
          {outOfRange
            ? `${formatRange(start!, end)} is past the end of this file, which has ${formatCount(totalLines)} lines. The citation may come from an older revision.`
            : drift}
        </p>
      )}

      {error ? (
        <div role="alert" className="flex flex-1 flex-col items-start gap-3 p-5">
          <p className="text-ink">Could not open this file</p>
          <p className="text-[13px] text-ink-2">{error}</p>
          <button type="button" className="btn" onClick={() => setAttempt((value) => value + 1)}>
            <RotateCw size={14} aria-hidden="true" /> Try again
          </button>
        </div>
      ) : !file ? (
        <div className="flex flex-1 items-center justify-center gap-2 text-[13px] text-ink-2">
          <Loader2 size={15} className="animate-spin" aria-hidden="true" /> Loading source
        </div>
      ) : totalLines === 0 ? (
        <p className="p-5 text-[13px] text-ink-2">This file is empty.</p>
      ) : (
        <div
          ref={scrollRef}
          // Focusable so the code can be scrolled from the keyboard.
          tabIndex={0}
          role="region"
          aria-label={`${baseName(path)}, lines ${from} to ${to}`}
          className="relative min-h-0 flex-1 overflow-auto py-2 outline-offset-[-2px]"
        >
          {file.lines.slice(from - 1, to).map((line, index) => (
            <CodeLine
              key={line.line_number}
              line={line}
              tokens={tokens[from - 1 + index] ?? []}
              hit={
                start !== undefined &&
                line.line_number >= start &&
                line.line_number <= (end ?? start)
              }
            />
          ))}
        </div>
      )}

      {file && totalLines > 0 && (
        <footer className="flex items-center justify-between gap-3 border-t border-line px-3 py-1.5 text-xs text-ink-3">
          <span className="tabular-nums">
            {isPartial
              ? `Lines ${formatCount(from)}–${formatCount(to)} of ${formatCount(totalLines)}`
              : `${formatCount(totalLines)} lines`}
          </span>
          {start !== undefined && !outOfRange && (isPartial || showFull) && (
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setShowFull((value) => !value)}
            >
              <UnfoldVertical size={13} aria-hidden="true" />
              {showFull ? 'Show cited range' : 'Show full file'}
            </button>
          )}
        </footer>
      )}
    </section>
  );
}
