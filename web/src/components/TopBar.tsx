import { useEffect, useRef, useState } from 'react';
import {
  BookOpen,
  Check,
  ChevronDown,
  FolderGit2,
  Menu,
  MessageSquareText,
  Moon,
  Search,
  Sun,
  Braces,
} from 'lucide-react';
import type { RepositoryItem } from '../types/api';

export type ViewMode = 'wiki' | 'diagrams' | 'diff' | 'eval';

const TABS: { mode: ViewMode; label: string }[] = [
  { mode: 'wiki', label: 'Wiki' },
  { mode: 'diagrams', label: 'Diagrams' },
  { mode: 'diff', label: 'PR Diff' },
  { mode: 'eval', label: 'Eval' },
];

export const SHORTCUT_LABEL = /Mac|iPhone|iPad/.test(navigator.userAgent) ? '⌘K' : 'Ctrl K';

/** Two offset code frames under one lens ring: a cited span inside a file. */
function Mark() {
  return (
    <svg width="22" height="22" viewBox="0 0 22 22" fill="none" aria-hidden="true">
      <rect x="1" y="1" width="20" height="20" rx="4.5" fill="var(--accent)" />
      <path
        d="M8 6H6v10h2M14 6h2v10h-2"
        stroke="var(--on-accent)"
        strokeWidth="1.8"
        strokeLinecap="square"
      />
      <circle cx="11" cy="11" r="2" fill="var(--on-accent)" />
    </svg>
  );
}

const statusTone = (status: string) =>
  status === 'ready' ? 'var(--verified)' : status === 'failed' ? 'var(--danger)' : 'var(--accent)';

export function StatusDot({ status }: { status: string }) {
  return (
    <span
      className="size-2 flex-none rounded-full"
      style={{ background: statusTone(status) }}
      title={status}
    />
  );
}

/* ── Repository switcher ───────────────────────────────────── */

function RepoSwitcher({
  repos,
  activeRepo,
  onSelect,
  onManage,
}: {
  repos: RepositoryItem[];
  activeRepo: RepositoryItem | null;
  onSelect: (repoId: number) => void;
  onManage: () => void;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const menu = rootRef.current?.querySelector<HTMLElement>('[role="menu"]');
    (
      menu?.querySelector<HTMLElement>('[aria-checked="true"]') ??
      menu?.querySelector<HTMLElement>('button')
    )?.focus();
    const onPointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, [open]);

  const onKeyDown = (event: React.KeyboardEvent) => {
    if (!open) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      setOpen(false);
      triggerRef.current?.focus();
      return;
    }
    if (event.key === 'Tab') {
      setOpen(false);
      return;
    }
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const items = [
      ...(rootRef.current?.querySelectorAll<HTMLElement>('[role="menu"] button') ?? []),
    ];
    const index = items.indexOf(document.activeElement as HTMLElement);
    items[(index + step + items.length) % items.length]?.focus();
  };

  return (
    <div ref={rootRef} className="relative min-w-0" onKeyDown={onKeyDown}>
      <button
        ref={triggerRef}
        type="button"
        className="flex h-9 max-w-full items-center gap-2 rounded-md px-2 text-left transition-colors hover:bg-hover"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        {activeRepo ? (
          <>
            <StatusDot status={activeRepo.status} />
            <span className="min-w-0 truncate font-semibold">{activeRepo.name}</span>
            <span className="hidden whitespace-nowrap font-mono text-xs text-ink-3 xl:inline">
              {activeRepo.branch}
              {activeRepo.commit_sha && ` @${activeRepo.commit_sha.slice(0, 7)}`}
            </span>
          </>
        ) : (
          <span className="text-ink-2">No repository</span>
        )}
        <ChevronDown size={14} className="flex-none text-ink-3" aria-hidden="true" />
      </button>

      {open && (
        <div
          role="menu"
          aria-label="Switch repository"
          className="anim-rise absolute left-0 top-full z-50 mt-1.5 max-h-[70vh] w-72 overflow-y-auto rounded-lg border border-line-strong bg-surface p-1 shadow-float"
        >
          {repos.map((repo) => (
            <button
              key={repo.id}
              type="button"
              role="menuitemradio"
              aria-checked={repo.id === activeRepo?.id}
              className="flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left hover:bg-hover focus-visible:bg-hover"
              onClick={() => {
                setOpen(false);
                onSelect(repo.id);
              }}
            >
              <StatusDot status={repo.status} />
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium">{repo.name}</span>
                <span className="block truncate font-mono text-xs text-ink-3">
                  {repo.status === 'ready'
                    ? `${repo.branch}${repo.commit_sha ? ` @${repo.commit_sha.slice(0, 7)}` : ''}`
                    : repo.status}
                </span>
              </span>
              {repo.id === activeRepo?.id && (
                <Check size={15} className="text-accent-strong" aria-hidden="true" />
              )}
            </button>
          ))}
          <button
            type="button"
            role="menuitem"
            className="mt-1 flex w-full items-center gap-2.5 border-t border-line px-2.5 py-2.5 text-left text-ink-2 hover:text-ink"
            onClick={() => {
              setOpen(false);
              onManage();
            }}
          >
            <FolderGit2 size={15} aria-hidden="true" /> Manage repositories
          </button>
        </div>
      )}
    </div>
  );
}

/* ── Mode tabs ─────────────────────────────────────────────── */

function ModeTabs({ mode, onMode }: { mode: ViewMode; onMode: (mode: ViewMode) => void }) {
  return (
    <nav aria-label="Workspace views" className="flex h-full items-stretch">
      {TABS.map((tab) => (
        <a
          key={tab.mode}
          href={`#${tab.mode}`}
          aria-current={tab.mode === mode ? 'page' : undefined}
          className={`relative flex flex-1 items-center justify-center whitespace-nowrap px-3 text-[13px] font-medium transition-colors focus-visible:outline-offset-[-4px] ${
            tab.mode === mode
              ? 'text-ink after:absolute after:inset-x-3 after:bottom-0 after:h-0.5 after:bg-accent'
              : 'text-ink-2 hover:text-ink'
          }`}
          onClick={(event) => {
            if (event.metaKey || event.ctrlKey || event.shiftKey) return;
            event.preventDefault();
            onMode(tab.mode);
          }}
        >
          {tab.label}
        </a>
      ))}
    </nav>
  );
}

/* ── Top bar ───────────────────────────────────────────────── */

interface TopBarProps {
  repos: RepositoryItem[];
  activeRepo: RepositoryItem | null;
  mode: ViewMode;
  theme: 'dark' | 'light';
  copilotOpen: boolean;
  sidebarOpen: boolean;
  onMode: (mode: ViewMode) => void;
  onSelectRepo: (repoId: number) => void;
  onOpenSearch: () => void;
  onToggleSidebar: () => void;
  onToggleCopilot: () => void;
  onManageRepos: () => void;
  onToggleTheme: () => void;
}

export function TopBar({
  repos,
  activeRepo,
  mode,
  theme,
  copilotOpen,
  sidebarOpen,
  onMode,
  onSelectRepo,
  onOpenSearch,
  onToggleSidebar,
  onToggleCopilot,
  onManageRepos,
  onToggleTheme,
}: TopBarProps) {
  const nextTheme = theme === 'dark' ? 'light' : 'dark';
  return (
    <header className="flex-none border-b border-line bg-surface">
      <div className="grid h-[var(--topbar-h)] grid-cols-[minmax(0,1fr)_auto] items-center gap-3 px-2.5 lg:grid-cols-[minmax(0,1fr)_minmax(200px,400px)_minmax(0,1fr)]">
        <div className="flex min-w-0 items-center gap-1">
          <button
            type="button"
            className="icon-btn"
            aria-label="Toggle navigation"
            aria-expanded={sidebarOpen}
            onClick={onToggleSidebar}
          >
            <Menu size={17} />
          </button>
          <a
            href="#wiki"
            className="flex flex-none items-center gap-2 rounded-md px-1.5 py-1"
            aria-label="RepoLens home"
          >
            <Mark />
            <span className="hidden text-[15px] font-semibold tracking-tight sm:inline">
              RepoLens
            </span>
          </a>
          <span className="mx-1 h-5 w-px flex-none bg-line-strong" aria-hidden="true" />
          <RepoSwitcher
            repos={repos}
            activeRepo={activeRepo}
            onSelect={onSelectRepo}
            onManage={onManageRepos}
          />
        </div>

        <button
          type="button"
          className="hidden h-[34px] w-full items-center gap-2 rounded-md border border-line bg-inset px-3 text-left text-[13px] text-ink-2 transition-colors hover:border-line-strong hover:text-ink lg:flex"
          onClick={onOpenSearch}
          aria-keyshortcuts="Control+K Meta+K"
        >
          <Search size={14} className="flex-none" aria-hidden="true" />
          <span className="min-w-0 flex-1 truncate">Search symbols, wiki pages, code…</span>
          <kbd className="kbd">{SHORTCUT_LABEL}</kbd>
        </button>

        <div className="flex h-full items-center justify-end gap-0.5">
          <div className="hidden h-full md:block">
            <ModeTabs mode={mode} onMode={onMode} />
          </div>
          <button
            type="button"
            className="icon-btn lg:hidden"
            aria-label="Search"
            onClick={onOpenSearch}
          >
            <Search size={16} />
          </button>
          <button
            type="button"
            aria-pressed={copilotOpen}
            aria-label="Copilot"
            className={`btn btn-sm mx-1 ${
              copilotOpen
                ? '!border-accent-line !bg-accent-soft !text-accent-strong shadow-[0_0_18px_-4px_var(--accent)]'
                : ''
            }`}
            onClick={onToggleCopilot}
          >
            <MessageSquareText size={14} aria-hidden="true" />
            <span className="hidden sm:inline">Copilot</span>
          </button>
          <button
            type="button"
            className="icon-btn !hidden sm:!inline-flex"
            aria-label="Manage repositories"
            title="Manage repositories"
            onClick={onManageRepos}
          >
            <FolderGit2 size={16} />
          </button>
          <a
            className="icon-btn !hidden sm:!inline-flex"
            href="/docs"
            target="_blank"
            rel="noreferrer"
            aria-label="API reference"
            title="API reference"
          >
            <Braces size={16} />
          </a>
          <button
            type="button"
            className="icon-btn"
            aria-label={`Switch to ${nextTheme} theme`}
            title={`Switch to ${nextTheme} theme`}
            onClick={onToggleTheme}
          >
            {theme === 'dark' ? <Sun size={16} /> : <Moon size={16} />}
          </button>
        </div>
      </div>

      <div className="h-10 border-t border-line md:hidden">
        <ModeTabs mode={mode} onMode={onMode} />
      </div>
    </header>
  );
}

/** Shown before any repository is indexed. */
export function EmptyWorkspace({
  readOnly,
  onManageRepos,
}: {
  readOnly: boolean;
  onManageRepos: () => void;
}) {
  return (
    <div className="mx-auto flex max-w-xl flex-col items-start px-6 py-24">
      <BookOpen size={28} className="text-accent-strong" aria-hidden="true" />
      <h1 className="mt-5 text-3xl font-semibold tracking-tight">No repository indexed yet</h1>
      <p className="mt-3 text-[15px] leading-relaxed text-ink-2">
        {readOnly
          ? 'This deployment is read-only, so repositories have to be added by whoever runs it.'
          : 'Add a public GitHub repository and RepoLens will write a wiki for it, with every claim linked to the exact lines it came from.'}
      </p>
      {!readOnly && (
        <button type="button" className="btn btn-accent mt-6" onClick={onManageRepos}>
          <FolderGit2 size={15} aria-hidden="true" /> Add a repository
        </button>
      )}
    </div>
  );
}
