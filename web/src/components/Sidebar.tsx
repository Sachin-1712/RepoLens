import { useEffect, useMemo, useState } from 'react';
import { ChevronRight, Compass, Folder, Loader2 } from 'lucide-react';
import type { DocSymbol, FileEntry, WikiOverviewResponse, WikiPageSummary } from '../types/api';
import {
  baseName,
  errorMessage,
  fetchFileContent,
  fetchFiles,
  isAbort,
  languageColor,
  plainText,
  plural,
  type InspectSource,
} from '../lib/api';

/* ── Wiki outline ──────────────────────────────────────────── */

const CATEGORY_LABELS: Record<string, string> = {
  tests: 'Tests',
  docs: 'Docs',
  config: 'Config',
};

function PageLink({
  page,
  active,
  onOpen,
}: {
  page: WikiPageSummary;
  active: boolean;
  onOpen: (slug: string) => void;
}) {
  return (
    <li>
      <button
        type="button"
        aria-current={active ? 'page' : undefined}
        title={plainText(page.summary) || page.title}
        className={`flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-[13.5px] transition-colors ${
          active
            ? 'bg-accent-soft font-medium text-accent-strong'
            : 'text-ink-2 hover:bg-hover hover:text-ink'
        }`}
        onClick={() => onOpen(page.slug)}
      >
        <span className="min-w-0 flex-1 truncate">{page.title}</span>
        <span
          className="flex-none text-xs tabular-nums text-ink-3"
          aria-label={plural(page.symbol_count, 'symbol')}
        >
          {page.symbol_count}
        </span>
      </button>
    </li>
  );
}

function WikiOutline({
  overview,
  activeSlug,
  overviewActive,
  onOpenPage,
}: {
  overview: WikiOverviewResponse | null;
  activeSlug: string | null;
  overviewActive: boolean;
  onOpenPage: (slug: string | null) => void;
}) {
  const pages = overview?.pages ?? [];
  const core = pages.filter((page) => page.category === 'core');
  const support = pages.filter((page) => page.category !== 'core');
  const groups = [...new Set(support.map((page) => page.category))];
  const supportActive = support.some((page) => page.slug === activeSlug);

  return (
    <nav aria-label="Wiki outline" className="min-h-0 flex-1 overflow-y-auto px-2 pb-6">
      <button
        type="button"
        aria-current={overviewActive ? 'page' : undefined}
        className={`flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-[13.5px] font-medium transition-colors ${
          overviewActive ? 'bg-accent-soft text-accent-strong' : 'text-ink hover:bg-hover'
        }`}
        onClick={() => onOpenPage(null)}
      >
        <Compass size={15} aria-hidden="true" /> Overview
      </button>

      <h2 className="px-2.5 pb-1 pt-5 text-xs font-medium text-ink-3">Core subsystems</h2>
      {overview ? (
        core.length ? (
          <ul className="grid grid-cols-1 gap-px">
            {core.map((page) => (
              <PageLink
                key={page.slug}
                page={page}
                active={page.slug === activeSlug}
                onOpen={onOpenPage}
              />
            ))}
          </ul>
        ) : (
          <p className="px-2.5 text-[13px] text-ink-3">No core modules were found.</p>
        )
      ) : (
        <div className="grid gap-2 px-2.5 pt-1" aria-hidden="true">
          {[70, 55, 82, 48, 64].map((width) => (
            <div key={width} className="skeleton h-4" style={{ width: `${width}%` }} />
          ))}
        </div>
      )}

      {support.length > 0 && (
        <details
          // Remount when the active page moves into this section so it opens to show it.
          key={String(supportActive)}
          open={supportActive}
          className="group mt-5 border-t border-line pt-3"
        >
          <summary className="flex list-none items-center gap-1.5 rounded-md px-2 py-1.5 text-[13px] text-ink-2 hover:bg-hover hover:text-ink [&::-webkit-details-marker]:hidden">
            <ChevronRight
              size={14}
              className="transition-transform group-open:rotate-90"
              aria-hidden="true"
            />
            <span className="flex-1">Tests, docs and config</span>
            <span className="text-xs tabular-nums text-ink-3">{support.length}</span>
          </summary>
          {groups.map((group) => (
            <div key={group} className="pt-1">
              {/* A heading over a single page would only repeat its title. */}
              {support.filter((page) => page.category === group).length > 1 && (
                <h3 className="px-2.5 pb-1 pt-2 text-xs text-ink-3">
                  {CATEGORY_LABELS[group] ?? group}
                </h3>
              )}
              <ul className="grid grid-cols-1 gap-px">
                {support
                  .filter((page) => page.category === group)
                  .map((page) => (
                    <PageLink
                      key={page.slug}
                      page={page}
                      active={page.slug === activeSlug}
                      onOpen={onOpenPage}
                    />
                  ))}
              </ul>
            </div>
          ))}
        </details>
      )}
    </nav>
  );
}

/* ── File tree ─────────────────────────────────────────────── */

interface TreeFolder {
  name: string;
  path: string;
  folders: TreeFolder[];
  files: FileEntry[];
}

function buildTree(files: FileEntry[]): TreeFolder {
  const root: TreeFolder = { name: '', path: '', folders: [], files: [] };
  const byPath = new Map<string, TreeFolder>([['', root]]);
  const folderAt = (path: string): TreeFolder => {
    const known = byPath.get(path);
    if (known) return known;
    const cut = path.lastIndexOf('/');
    const folder: TreeFolder = { name: path.slice(cut + 1), path, folders: [], files: [] };
    byPath.set(path, folder);
    folderAt(cut === -1 ? '' : path.slice(0, cut)).folders.push(folder);
    return folder;
  };
  for (const file of files) {
    const cut = file.file_path.lastIndexOf('/');
    folderAt(cut === -1 ? '' : file.file_path.slice(0, cut)).files.push(file);
  }
  const collapse = (folder: TreeFolder): TreeFolder => {
    folder.folders = folder.folders
      .map(collapse)
      // `src` holding only `requests` reads better as one `src/requests` row.
      .map((child) =>
        child.files.length === 0 && child.folders.length === 1
          ? { ...child.folders[0], name: `${child.name}/${child.folders[0].name}` }
          : child,
      )
      .sort((a, b) => a.name.localeCompare(b.name));
    folder.files.sort((a, b) => a.file_path.localeCompare(b.file_path));
    return folder;
  };
  return collapse(root);
}

const isQuietFolder = (path: string) =>
  /(^|\/)(\..+|tests?|docs?|examples?|\w*_tests?)(\/|$)/i.test(path);

function FileRow({
  repoId,
  file,
  depth,
  active,
  onInspect,
}: {
  repoId: number;
  file: FileEntry;
  depth: number;
  active: boolean;
  onInspect: InspectSource;
}) {
  const [open, setOpen] = useState(false);
  const [symbols, setSymbols] = useState<DocSymbol[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || symbols) return;
    const controller = new AbortController();
    setError(null);
    // The symbol table comes with any slice of the file, so one line is enough.
    fetchFileContent(repoId, file.file_path, 1, 1, controller.signal)
      .then((content) => setSymbols(content.symbols))
      .catch((reason: unknown) => {
        if (!isAbort(reason)) setError(errorMessage(reason));
      });
    return () => controller.abort();
  }, [open, symbols, repoId, file.file_path]);

  const indent = { paddingLeft: 8 + depth * 12 };
  return (
    <li>
      <div
        className={`flex items-center rounded-md ${active ? 'bg-accent-soft text-accent-strong' : 'text-ink-2 hover:bg-hover hover:text-ink'}`}
        style={indent}
      >
        {file.symbol_count > 0 ? (
          <button
            type="button"
            className="flex size-6 flex-none items-center justify-center rounded text-ink-3 hover:text-ink"
            aria-expanded={open}
            aria-label={`${open ? 'Hide' : 'Show'} symbols in ${file.file_path}`}
            onClick={() => setOpen((value) => !value)}
          >
            <ChevronRight
              size={13}
              className={`transition-transform ${open ? 'rotate-90' : ''}`}
              aria-hidden="true"
            />
          </button>
        ) : (
          <span className="size-6 flex-none" />
        )}
        <button
          type="button"
          className="flex min-w-0 flex-1 items-center gap-2 py-1 pr-2 text-left text-[13px]"
          title={`${file.file_path} (${plural(file.line_count, 'line')})`}
          onClick={() => onInspect(file.file_path)}
        >
          <span
            className="size-2 flex-none rounded-full"
            style={{ background: languageColor(file.language) }}
            aria-hidden="true"
          />
          <span className="min-w-0 flex-1 truncate">{baseName(file.file_path)}</span>
          {file.symbol_count > 0 && (
            <span
              className="flex-none text-xs tabular-nums text-ink-3"
              aria-label={plural(file.symbol_count, 'symbol')}
            >
              {file.symbol_count}
            </span>
          )}
        </button>
      </div>
      {open && (
        <ul className="py-0.5" style={{ paddingLeft: 34 + depth * 12 }}>
          {error ? (
            <li className="py-1 text-xs text-danger">{error}</li>
          ) : !symbols ? (
            <li className="flex items-center gap-1.5 py-1 text-xs text-ink-3">
              <Loader2 size={12} className="animate-spin" aria-hidden="true" /> Loading symbols
            </li>
          ) : (
            symbols.map((symbol) => (
              <li key={`${symbol.qualified_name}:${symbol.line_start}`}>
                <button
                  type="button"
                  className={`flex w-full items-center gap-2 rounded px-1.5 py-0.5 text-left font-mono text-xs text-ink-2 hover:bg-hover hover:text-ink ${symbol.parent_symbol ? 'pl-4' : ''}`}
                  title={symbol.signature ?? symbol.qualified_name}
                  onClick={() => onInspect(file.file_path, symbol.line_start, symbol.line_end)}
                >
                  <span className="min-w-0 flex-1 truncate">{symbol.name}</span>
                  <span className="flex-none tabular-nums text-ink-3">{symbol.line_start}</span>
                </button>
              </li>
            ))
          )}
        </ul>
      )}
    </li>
  );
}

function FolderRow({
  folder,
  depth,
  children,
}: {
  folder: TreeFolder;
  depth: number;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(!isQuietFolder(folder.path));
  return (
    <li>
      <button
        type="button"
        aria-expanded={open}
        className="flex w-full items-center gap-1.5 rounded-md py-1 pr-2 text-left text-[13px] text-ink hover:bg-hover"
        style={{ paddingLeft: 13 + depth * 12 }}
        onClick={() => setOpen((value) => !value)}
      >
        <ChevronRight
          size={13}
          className={`flex-none text-ink-3 transition-transform ${open ? 'rotate-90' : ''}`}
          aria-hidden="true"
        />
        <Folder size={13} className="flex-none text-ink-3" aria-hidden="true" />
        <span className="min-w-0 truncate">{folder.name}</span>
      </button>
      {open && children}
    </li>
  );
}

function FileTree({
  repoId,
  revision,
  activePath,
  onInspect,
}: {
  repoId: number;
  revision: string | null;
  activePath: string | null;
  onInspect: InspectSource;
}) {
  const [files, setFiles] = useState<FileEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [filter, setFilter] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    setFiles(null);
    setError(null);
    fetchFiles(repoId, controller.signal)
      .then((response) => setFiles(response.files))
      .catch((reason: unknown) => {
        if (!isAbort(reason)) setError(errorMessage(reason));
      });
    return () => controller.abort();
  }, [repoId, revision, attempt]);

  const needle = filter.trim().toLowerCase();
  const matches = useMemo(
    () =>
      needle ? (files ?? []).filter((file) => file.file_path.toLowerCase().includes(needle)) : [],
    [files, needle],
  );
  const tree = useMemo(() => buildTree(files ?? []), [files]);

  const renderFolder = (folder: TreeFolder, depth: number): React.ReactNode => (
    <ul className="grid grid-cols-1 gap-px">
      {folder.folders.map((child) => (
        <FolderRow key={child.path} folder={child} depth={depth}>
          {renderFolder(child, depth + 1)}
        </FolderRow>
      ))}
      {folder.files.map((file) => (
        <FileRow
          key={file.file_path}
          repoId={repoId}
          file={file}
          depth={depth}
          active={file.file_path === activePath}
          onInspect={onInspect}
        />
      ))}
    </ul>
  );

  return (
    <>
      <div className="px-3 pb-2">
        <input
          type="search"
          className="field !h-8"
          placeholder="Filter files"
          aria-label="Filter files"
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
        />
      </div>
      <nav aria-label="File tree" className="min-h-0 flex-1 overflow-y-auto px-2 pb-6">
        {error ? (
          <div role="alert" className="px-2 text-[13px] text-ink-2">
            <p>{error}</p>
            <button
              type="button"
              className="btn btn-sm mt-2"
              onClick={() => setAttempt((value) => value + 1)}
            >
              Try again
            </button>
          </div>
        ) : !files ? (
          <p className="flex items-center gap-2 px-2 text-[13px] text-ink-2">
            <Loader2 size={14} className="animate-spin" aria-hidden="true" /> Loading files
          </p>
        ) : needle ? (
          matches.length ? (
            <ul className="grid grid-cols-1 gap-px">
              {matches.map((file) => (
                <FileRow
                  key={file.file_path}
                  repoId={repoId}
                  file={file}
                  depth={0}
                  active={file.file_path === activePath}
                  onInspect={onInspect}
                />
              ))}
            </ul>
          ) : (
            <p className="px-2 text-[13px] text-ink-2">No file path contains “{filter.trim()}”.</p>
          )
        ) : (
          // Row state (open folders, loaded symbols) belongs to one index of one repository.
          <div key={`${repoId}:${revision}`}>{renderFolder(tree, 0)}</div>
        )}
      </nav>
    </>
  );
}

/* ── Rail ──────────────────────────────────────────────────── */

type RailMode = 'wiki' | 'files';

interface SidebarProps {
  repoId: number;
  revision: string | null;
  overview: WikiOverviewResponse | null;
  activeSlug: string | null;
  overviewActive: boolean;
  activePath: string | null;
  onOpenPage: (slug: string | null) => void;
  onInspect: InspectSource;
}

export function Sidebar({
  repoId,
  revision,
  overview,
  activeSlug,
  overviewActive,
  activePath,
  onOpenPage,
  onInspect,
}: SidebarProps) {
  const [mode, setMode] = useState<RailMode>('wiki');
  return (
    <div className="flex h-full flex-col bg-surface">
      <div className="p-3">
        <div
          role="group"
          aria-label="Navigation type"
          className="grid grid-cols-2 gap-0.5 rounded-full bg-inset p-0.5"
        >
          {(
            [
              ['wiki', 'Wiki outline'],
              ['files', 'File tree'],
            ] as const
          ).map(([value, label]) => (
            <button
              key={value}
              type="button"
              aria-pressed={mode === value}
              className={`h-7 rounded-full text-[12.5px] font-medium transition-colors ${
                mode === value ? 'bg-hover text-ink' : 'text-ink-2 hover:text-ink'
              }`}
              onClick={() => setMode(value)}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      {mode === 'wiki' ? (
        <WikiOutline
          overview={overview}
          activeSlug={activeSlug}
          overviewActive={overviewActive}
          onOpenPage={onOpenPage}
        />
      ) : (
        <FileTree
          repoId={repoId}
          revision={revision}
          activePath={activePath}
          onInspect={onInspect}
        />
      )}
    </div>
  );
}
