import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import {
  BookOpen,
  Braces,
  CornerDownLeft,
  FileCode2,
  Loader2,
  Search,
  SquareArrowOutUpRight,
  TextSearch,
} from 'lucide-react';
import type { GlobalSearchHit, WikiPageSummary } from '../types/api';
import {
  errorMessage,
  formatRange,
  globalSearch,
  isAbort,
  plainText,
  type InspectSource,
} from '../lib/api';

export interface PaletteCommand {
  id: string;
  label: string;
  hint: string;
  run: () => void;
}

interface Item {
  id: string;
  title: string;
  detail: string;
  snippet?: string | null;
  icon: ReactNode;
  mono?: boolean;
  run: () => void;
  /** Runs on Shift+Enter. */
  trace?: () => void;
}

interface Group {
  label: string;
  items: Item[];
}

const HIT_GROUPS: { kind: string; label: string; icon: ReactNode }[] = [
  { kind: 'page', label: 'Wiki pages', icon: <BookOpen size={15} /> },
  { kind: 'symbol', label: 'Symbols', icon: <Braces size={15} /> },
  { kind: 'file', label: 'Files', icon: <FileCode2 size={15} /> },
  { kind: 'code', label: 'Verified code', icon: <TextSearch size={15} /> },
];

interface CommandPaletteProps {
  repoId: number;
  repoName: string;
  pages: WikiPageSummary[];
  commands: PaletteCommand[];
  onInspect: InspectSource;
  onOpenPage: (slug: string) => void;
  onTraceSequence: (symbol: string) => void;
  onClose: () => void;
}

export function CommandPalette({
  repoId,
  repoName,
  pages,
  commands,
  onInspect,
  onOpenPage,
  onTraceSequence,
  onClose,
}: CommandPaletteProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const [text, setText] = useState('');
  /** The query these hits answer, so stale results are never shown as current. */
  const [result, setResult] = useState<{ query: string; hits: GlobalSearchHit[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [active, setActive] = useState(0);

  const query = text.trim();

  useEffect(() => {
    const dialog = dialogRef.current;
    // showModal traps focus, makes the page inert and restores focus on close.
    if (dialog && !dialog.open) dialog.showModal();
    return () => dialog?.close();
  }, []);

  useEffect(() => {
    setError(null);
    if (!query) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      globalSearch(repoId, query, 24, controller.signal)
        .then((response) => setResult({ query, hits: response.hits }))
        .catch((reason: unknown) => {
          if (!isAbort(reason)) setError(errorMessage(reason));
        });
    }, 160);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [repoId, query]);

  const groups = useMemo<Group[]>(() => {
    const needle = query.toLowerCase();
    const commandItems = commands
      .filter((command) => !needle || command.label.toLowerCase().includes(needle))
      .map((command) => ({
        id: command.id,
        title: command.label,
        detail: command.hint,
        icon: <SquareArrowOutUpRight size={15} />,
        run: command.run,
      }));

    if (!query) {
      return [
        { label: 'Go to', items: commandItems },
        {
          label: 'Core wiki pages',
          items: pages
            .filter((page) => page.category === 'core')
            .slice(0, 8)
            .map((page) => ({
              id: `page:${page.slug}`,
              title: page.title,
              detail: page.primary_file,
              icon: <BookOpen size={15} />,
              run: () => onOpenPage(page.slug),
            })),
        },
      ].filter((group) => group.items.length);
    }

    const hits = result?.hits ?? [];
    const hitGroups = HIT_GROUPS.map(({ kind, label, icon }) => ({
      label,
      items: hits
        .filter((hit) => hit.kind === kind)
        .flatMap((hit, index): Item[] => {
          const { page_slug: slug, file_path: path } = hit;
          if (!slug && !path) return [];
          const range = hit.line_start ? `:${formatRange(hit.line_start, hit.line_end)}` : '';
          return [
            {
              id: `${kind}:${index}:${hit.title}`,
              title: hit.title,
              detail: kind !== 'page' && path ? `${path}${range}` : plainText(hit.subtitle),
              snippet: kind === 'code' ? hit.snippet : null,
              icon,
              mono: kind !== 'page',
              run: () =>
                kind === 'page' && slug
                  ? onOpenPage(slug)
                  : path
                    ? onInspect(path, hit.line_start ?? undefined, hit.line_end ?? undefined)
                    : onOpenPage(slug!),
              trace: kind === 'symbol' ? () => onTraceSequence(hit.title) : undefined,
            },
          ];
        }),
    }));
    return [...hitGroups, { label: 'Go to', items: commandItems }].filter(
      (group) => group.items.length,
    );
  }, [commands, onInspect, onOpenPage, onTraceSequence, pages, query, result]);

  const items = groups.flatMap((group) => group.items);
  const searching = query !== '' && result?.query !== query && !error;
  const activeIndex = Math.min(active, items.length - 1);
  const selected = items[activeIndex];

  useEffect(() => setActive(0), [query, result]);

  useEffect(() => {
    listRef.current
      ?.querySelector('[aria-selected="true"]')
      ?.scrollIntoView({ block: 'nearest' });
  }, [active]);

  const choose = (item: Item, trace = false) => {
    onClose();
    if (trace && item.trace) item.trace();
    else item.run();
  };

  const onKeyDown = (event: React.KeyboardEvent) => {
    if (event.nativeEvent.isComposing) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      if (!items.length) return;
      const step = event.key === 'ArrowDown' ? 1 : -1;
      setActive((index) => (index + step + items.length) % items.length);
    } else if (event.key === 'Enter' && selected) {
      event.preventDefault();
      choose(selected, event.shiftKey);
    }
  };

  let position = -1;
  return (
    <dialog
      ref={dialogRef}
      aria-label="Search"
      className="fixed inset-0 h-full w-full bg-transparent"
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        className="anim-rise mx-auto mt-[10vh] flex max-h-[70vh] w-[min(640px,calc(100vw-24px))] flex-col overflow-hidden rounded-xl border border-line-strong bg-surface text-ink shadow-float"
        onKeyDown={onKeyDown}
      >
        <div className="flex items-center gap-3 border-b border-line px-4">
          {searching ? (
            <Loader2 size={17} className="flex-none animate-spin text-ink-3" aria-hidden="true" />
          ) : (
            <Search size={17} className="flex-none text-ink-3" aria-hidden="true" />
          )}
          <input
            type="text"
            role="combobox"
            aria-expanded="true"
            aria-controls="palette-results"
            aria-activedescendant={selected ? `palette-option-${activeIndex}` : undefined}
            aria-label={`Search ${repoName}`}
            autoComplete="off"
            spellCheck={false}
            className="h-13 min-w-0 flex-1 bg-transparent text-[15px] outline-none"
            placeholder={`Search ${repoName}`}
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
          <kbd className="kbd">Esc</kbd>
        </div>

        <div
          ref={listRef}
          id="palette-results"
          role="listbox"
          aria-label="Results"
          className="min-h-0 flex-1 overflow-y-auto p-1.5"
        >
          {error && (
            <p role="alert" className="px-3 py-3 text-[13px] text-danger">
              {error}
            </p>
          )}
          {!items.length && !error && (
            <p role="status" className="px-3 py-8 text-center text-[13.5px] text-ink-2">
              {searching ? 'Searching' : `Nothing in ${repoName} matches “${query}”.`}
            </p>
          )}
          {groups.map((group) => (
            <div key={group.label} role="group" aria-label={group.label}>
              <p className="px-2.5 pb-1 pt-2.5 text-xs text-ink-3">{group.label}</p>
              {group.items.map((item) => {
                position += 1;
                const index = position;
                const isActive = item === selected;
                return (
                  <div
                    key={item.id}
                    id={`palette-option-${index}`}
                    role="option"
                    aria-selected={isActive}
                    className={`flex cursor-pointer items-start gap-3 rounded-md px-2.5 py-2 ${isActive ? 'bg-hover' : ''}`}
                    onMouseMove={() => index !== active && setActive(index)}
                    onClick={(event) => choose(item, event.shiftKey)}
                  >
                    <span
                      className={`mt-0.5 flex-none ${isActive ? 'text-accent-strong' : 'text-ink-3'}`}
                      aria-hidden="true"
                    >
                      {item.icon}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className={`block truncate ${item.mono ? 'font-mono text-[13px]' : ''}`}>
                        {item.title}
                      </span>
                      <span className="block truncate text-xs text-ink-3">{item.detail}</span>
                      {item.snippet && (
                        <span className="mt-1 line-clamp-2 whitespace-pre-wrap break-all font-mono text-xs text-ink-2">
                          {item.snippet.trim()}
                        </span>
                      )}
                    </span>
                    {isActive && (
                      <CornerDownLeft
                        size={14}
                        className="mt-1 flex-none text-ink-3"
                        aria-hidden="true"
                      />
                    )}
                  </div>
                );
              })}
            </div>
          ))}
        </div>

        <footer className="hidden items-center gap-4 border-t border-line px-4 py-2 text-xs text-ink-3 sm:flex">
          <span className="flex items-center gap-1.5">
            <kbd className="kbd">↑</kbd>
            <kbd className="kbd">↓</kbd> move
          </span>
          <span className="flex items-center gap-1.5">
            <kbd className="kbd">Enter</kbd> open
          </span>
          {selected?.trace && (
            <span className="flex items-center gap-1.5">
              <kbd className="kbd">Shift Enter</kbd> trace sequence
            </span>
          )}
        </footer>
      </div>
    </dialog>
  );
}
