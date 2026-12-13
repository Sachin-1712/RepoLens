import {
  Component,
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from 'react';
import { CircleAlert, CircleCheck, Loader2, X } from 'lucide-react';
import type { CapabilitiesResponse, RepositoryItem, WikiOverviewResponse } from './types/api';
import {
  baseName,
  errorMessage,
  fetchCapabilities,
  fetchRepositories,
  fetchWikiOverview,
  isAbort,
  type SourceTarget,
} from './lib/api';
import { CodeDrawer } from './components/CodeDrawer';
import { CommandPalette, type PaletteCommand } from './components/CommandPalette';
import { CopilotDrawer, type CopilotContext } from './components/CopilotDrawer';
import { OverviewView } from './components/OverviewView';
import { RepoManagerModal } from './components/RepoManagerModal';
import { Sidebar } from './components/Sidebar';
import { EmptyWorkspace, TopBar, type ViewMode } from './components/TopBar';
import { ArticleSkeleton, LoadFailure, WikiPageView } from './components/WikiPageView';

// Graph and chart code is large; load it when its tab is first opened.
const DiagramsStudio = lazy(() =>
  import('./components/DiagramsStudio').then((module) => ({ default: module.DiagramsStudio })),
);
const DiffView = lazy(() =>
  import('./components/DiffView').then((module) => ({ default: module.DiffView })),
);
const EvalDashboard = lazy(() =>
  import('./components/EvalDashboard').then((module) => ({ default: module.EvalDashboard })),
);

/* ── Per-browser preferences ───────────────────────────────── */

function readPreference(key: string): string | null {
  try {
    return localStorage.getItem(`repolens.${key}`);
  } catch {
    return null; // Storage can be blocked; every preference has a default.
  }
}

function writePreference(key: string, value: string) {
  try {
    localStorage.setItem(`repolens.${key}`, value);
  } catch {
    // Not persisting a preference is harmless.
  }
}

type Theme = 'dark' | 'light';

const initialTheme: Theme = readPreference('theme') === 'light' ? 'light' : 'dark';
// Set before the first render so the page never flashes the other theme.
document.documentElement.dataset.theme = initialTheme;

/* ── Hash routes ───────────────────────────────────────────── */

type DiagramTab = 'architecture' | 'class' | 'sequence';

interface Route {
  mode: ViewMode;
  /** Wiki page; null is the overview. */
  slug: string | null;
  tab?: DiagramTab;
  symbol?: string;
}

const DIAGRAM_TABS: readonly string[] = ['architecture', 'class', 'sequence'];

function decode(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

/** Returns null for `#repos`, which opens a dialog over the current view. */
function parseRoute(hash: string): Route | null {
  const [head, ...rest] = hash.replace(/^#\/?/, '').split('/').map(decode);
  switch (head) {
    case 'repos':
      return null;
    case 'diagrams': {
      const [tab, ...symbol] = rest;
      return {
        mode: 'diagrams',
        slug: null,
        tab: DIAGRAM_TABS.includes(tab) ? (tab as DiagramTab) : undefined,
        symbol: symbol.join('/') || undefined,
      };
    }
    case 'diff':
    case 'eval':
      return { mode: head, slug: null };
    default:
      return { mode: 'wiki', slug: (head === 'wiki' && rest.join('/')) || null };
  }
}

function routeHash(route: Route): string {
  const parts: string[] = [route.mode];
  if (route.slug) parts.push(...route.slug.split('/'));
  if (route.tab) parts.push(route.tab);
  if (route.tab && route.symbol) parts.push(route.symbol);
  return `#${parts.map(encodeURIComponent).join('/')}`;
}

/* ── Layout ────────────────────────────────────────────────── */

const RAIL_WIDTH = 264;
const COPILOT_WIDTH = 380;
/** Narrowest reading column worth keeping beside docked panels. */
const MIN_READING_WIDTH = 480;

function subscribeResize(callback: () => void) {
  window.addEventListener('resize', callback);
  return () => window.removeEventListener('resize', callback);
}

const useViewportWidth = () => useSyncExternalStore(subscribeResize, () => window.innerWidth);

const clamp = (value: number, min: number, max: number) => Math.min(Math.max(value, min), max);

class ViewBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <LoadFailure
        title="This view stopped working"
        message={this.state.error.message}
        onRetry={() => this.setState({ error: null })}
      />
    );
  }
}

/* ── Toasts ────────────────────────────────────────────────── */

interface Toast {
  id: number;
  message: string;
  tone: 'ok' | 'error';
}

let nextToastId = 1;

function ToastStack({ toasts, onDismiss }: { toasts: Toast[]; onDismiss: (id: number) => void }) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const element = ref.current;
    if (!element?.showPopover) return;
    // Reopening moves the stack back above any dialog opened since the last toast.
    if (element.matches(':popover-open')) element.hidePopover();
    if (toasts.length) element.showPopover();
  }, [toasts]);

  return (
    <div
      ref={ref}
      popover="manual"
      role="status"
      className="fixed inset-x-0 bottom-4 top-auto m-auto w-fit max-w-[calc(100vw-24px)] overflow-visible bg-transparent"
    >
      <ul className="grid justify-items-center gap-2">
        {toasts.map((toast) => (
          <li
            key={toast.id}
            className="anim-rise flex max-w-full items-center gap-2.5 rounded-lg border border-line-strong bg-raised py-2 pl-3 pr-1.5 text-[13px] text-ink shadow-float"
          >
            {toast.tone === 'error' ? (
              <CircleAlert size={15} className="flex-none text-danger" aria-hidden="true" />
            ) : (
              <CircleCheck size={15} className="flex-none text-verified-ink" aria-hidden="true" />
            )}
            <span className="min-w-0 break-words">{toast.message}</span>
            <button
              type="button"
              className="icon-btn !size-6"
              aria-label="Dismiss"
              onClick={() => onDismiss(toast.id)}
            >
              <X size={13} />
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/* ── Workspace ─────────────────────────────────────────────── */

const isSettled = (repo: RepositoryItem) => repo.status === 'ready' || repo.status === 'failed';

export default function App() {
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const [route, setRoute] = useState<Route>(
    () => parseRoute(location.hash) ?? { mode: 'wiki', slug: null },
  );
  const [managerOpen, setManagerOpen] = useState(() => parseRoute(location.hash) === null);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [copilotOpen, setCopilotOpen] = useState(false);
  const [railOpen, setRailOpen] = useState(() => readPreference('rail') !== 'closed');
  const [railSheetOpen, setRailSheetOpen] = useState(false);
  const [source, setSource] = useState<SourceTarget | null>(null);
  const [toasts, setToasts] = useState<Toast[]>([]);

  const [capabilities, setCapabilities] = useState<CapabilitiesResponse | null>(null);
  const [repos, setRepos] = useState<RepositoryItem[] | null>(null);
  const [reposError, setReposError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(
    () => Number(readPreference('repo')) || null,
  );
  const [overview, setOverview] = useState<WikiOverviewResponse | null>(null);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  const [overviewAttempt, setOverviewAttempt] = useState(0);

  const mainRef = useRef<HTMLElement>(null);
  const viewport = useViewportWidth();

  /* ── Data ── */

  const refreshRepos = useCallback(async () => {
    try {
      const response = await fetchRepositories();
      setRepos(response.repositories);
      setReposError(null);
    } catch (error) {
      setReposError(errorMessage(error));
    }
  }, []);

  useEffect(() => {
    void refreshRepos();
    const controller = new AbortController();
    fetchCapabilities(controller.signal)
      .then(setCapabilities)
      // Unknown capabilities only affect wording; the API still enforces read-only mode.
      .catch(() => undefined);
    return () => controller.abort();
  }, [refreshRepos]);

  const indexing = repos?.some((repo) => !isSettled(repo)) ?? false;
  useEffect(() => {
    if (!indexing) return;
    const timer = setInterval(() => void refreshRepos(), 4000);
    return () => clearInterval(timer);
  }, [indexing, refreshRepos]);

  const repo = useMemo(
    () =>
      repos?.find((item) => item.id === selectedId) ??
      repos?.find((item) => item.status === 'ready') ??
      repos?.[0] ??
      null,
    [repos, selectedId],
  );
  const repoId = repo?.id ?? null;
  const ready = repo?.status === 'ready';
  const commitSha = repo?.commit_sha ?? null;
  // Changes after every reindex, including ones that stay on the same commit.
  const revision = repo ? `${repo.id}:${repo.analyzed_at ?? commitSha ?? ''}` : null;

  useEffect(() => {
    setOverview(null);
    setOverviewError(null);
    if (repoId === null || !ready) return;
    const controller = new AbortController();
    fetchWikiOverview(repoId, controller.signal)
      .then(setOverview)
      .catch((error: unknown) => {
        if (!isAbort(error)) setOverviewError(errorMessage(error));
      });
    return () => controller.abort();
  }, [repoId, ready, revision, overviewAttempt]);

  /* ── Navigation ── */

  useEffect(() => {
    const onHashChange = () => {
      const next = parseRoute(location.hash);
      setRailSheetOpen(false);
      if (next) setRoute(next);
      setManagerOpen(next === null);
    };
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);

  useEffect(() => {
    mainRef.current?.scrollTo({ top: 0 });
  }, [route, repoId]);

  const go = useCallback((next: Route) => {
    const hash = routeHash(next);
    if (location.hash === hash) {
      setRoute(next);
      setRailSheetOpen(false);
    } else {
      location.hash = hash;
    }
  }, []);

  const openPage = useCallback((slug: string | null) => go({ mode: 'wiki', slug }), [go]);
  const openMode = useCallback((mode: ViewMode) => go({ mode, slug: null }), [go]);

  const inspect = useCallback((path: string, start?: number, end?: number) => {
    setRailSheetOpen(false);
    setSource({ path, start, end });
  }, []);

  const codeDockable = viewport >= (copilotOpen ? 1280 : 1024);
  const copilotDockable = viewport >= 1024;

  const traceSequence = useCallback(
    (symbol: string) => {
      go({ mode: 'diagrams', slug: null, tab: 'sequence', symbol });
      // A sheet would cover the diagram the user just asked for.
      if (!codeDockable) setSource(null);
    },
    [codeDockable, go],
  );

  const closeManager = useCallback(() => {
    setManagerOpen(false);
    if (parseRoute(location.hash) === null) history.replaceState(null, '', routeHash(route));
  }, [route]);

  const selectRepo = useCallback(
    (id: number) => {
      setSelectedId(id);
      writePreference('repo', String(id));
      if (id === repoId) return;
      setSource(null);
      // Pages and symbols belong to one repository; the view itself carries over.
      go({ mode: route.mode, slug: null });
    },
    [go, repoId, route.mode],
  );

  const toggleTheme = useCallback(() => {
    const next: Theme = theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    writePreference('theme', next);
    setTheme(next);
  }, [theme]);

  /* ── Toasts ── */

  const dismissToast = useCallback(
    (id: number) => setToasts((items) => items.filter((item) => item.id !== id)),
    [],
  );

  const toast = useCallback(
    (message: string, tone: 'ok' | 'error' = 'ok') => {
      const id = nextToastId++;
      setToasts((items) => [...items.slice(-2), { id, message, tone }]);
      setTimeout(() => dismissToast(id), tone === 'error' ? 8000 : 3500);
    },
    [dismissToast],
  );

  const inspectEval = useCallback(
    (path: string, start?: number, end?: number, repoName?: string) => {
      if (!repoName || repo?.name.toLowerCase() === repoName.toLowerCase()) {
        inspect(path, start, end);
        return;
      }
      const target = repos?.find(
        (item) => item.status === 'ready' && item.name.toLowerCase() === repoName.toLowerCase(),
      );
      if (!target) {
        toast(
          `"${repoName}" is not indexed in this workspace. Open the GitHub link to view ${path}.`,
          'error',
        );
        return;
      }
      setSelectedId(target.id);
      writePreference('repo', String(target.id));
      setRailSheetOpen(false);
      setSource({ path, start, end });
      toast(`Switched to ${target.name} to inspect ${baseName(path)}.`);
    },
    [inspect, repo?.name, repos, toast],
  );

  /* ── Keyboard ── */

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && !event.altKey && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        if (ready && !managerOpen) setPaletteOpen((value) => !value);
        return;
      }
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      // Dialogs close themselves, and Esc in a filled search box only clears it.
      if (document.querySelector('dialog[open]')) return;
      if (event.target instanceof HTMLInputElement && event.target.value) return;
      if (railSheetOpen) setRailSheetOpen(false);
      else if (source) setSource(null);
      else if (copilotOpen) setCopilotOpen(false);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [copilotOpen, managerOpen, railSheetOpen, ready, source]);

  /* ── Derived view state ── */

  const pages = useMemo(() => overview?.pages ?? [], [overview]);
  const currentPage = route.slug ? pages.find((page) => page.slug === route.slug) : undefined;

  const context = useMemo<CopilotContext>(() => {
    const page = route.mode === 'wiki' ? route.slug : null;
    if (source) {
      return { kind: 'file', label: baseName(source.path), file: source.path, page };
    }
    if (page) {
      return {
        kind: 'page',
        label: currentPage?.title ?? page,
        page,
        file: currentPage?.primary_file ?? null,
      };
    }
    return { kind: 'overview', label: 'Overview' };
  }, [currentPage, route.mode, route.slug, source]);

  useEffect(() => {
    const view = { diagrams: 'Diagrams', diff: 'PR Diff', eval: 'Eval' }[
      route.mode as Exclude<ViewMode, 'wiki'>
    ];
    const parts = [view ?? currentPage?.title, repo?.name, 'RepoLens'];
    document.title = parts.filter(Boolean).join(' · ');
  }, [currentPage, repo?.name, route.mode]);

  const commands = useMemo<PaletteCommand[]>(() => {
    const diagram = (tab: DiagramTab) => () => go({ mode: 'diagrams', slug: null, tab });
    return [
      { id: 'go-wiki', label: 'Overview', hint: 'Wiki', run: () => openPage(null) },
      {
        id: 'go-arch',
        label: 'Architecture flow',
        hint: 'Diagrams',
        run: diagram('architecture'),
      },
      { id: 'go-class', label: 'Class hierarchy', hint: 'Diagrams', run: diagram('class') },
      { id: 'go-sequence', label: 'Sequence trace', hint: 'Diagrams', run: diagram('sequence') },
      {
        id: 'go-diff',
        label: 'PR diff',
        hint: 'Compare commits by symbol',
        run: () => openMode('diff'),
      },
      {
        id: 'go-eval',
        label: 'Eval results',
        hint: 'Citation accuracy benchmark',
        run: () => openMode('eval'),
      },
      {
        id: 'ask',
        label: 'Ask Copilot',
        hint: 'Chat with cited answers',
        run: () => setCopilotOpen(true),
      },
      {
        id: 'repos',
        label: 'Manage repositories',
        hint: 'Switch, add or sync',
        run: () => setManagerOpen(true),
      },
    ];
  }, [go, openMode, openPage]);

  const codeWidth = clamp(viewport * 0.4, 420, 720);
  const docked =
    (source && codeDockable ? codeWidth : 0) +
    (copilotOpen && copilotDockable ? COPILOT_WIDTH : 0);
  const railDockable = viewport >= 1024 && viewport - docked - RAIL_WIDTH >= MIN_READING_WIDTH;
  const railDocked = ready && railOpen && railDockable;
  const railVisible = railDocked || (ready && railSheetOpen && !railDockable);

  const toggleRail = () => {
    if (!railDockable) {
      setRailSheetOpen((value) => !value);
      return;
    }
    writePreference('rail', railOpen ? 'closed' : 'open');
    setRailOpen(!railOpen);
  };

  const readOnly = capabilities?.deployment.read_only ?? false;

  /* ── Views ── */

  const renderView = () => {
    if (!repos) {
      return reposError ? (
        <LoadFailure
          title="The workspace could not be loaded"
          message={reposError}
          onRetry={() => void refreshRepos()}
        />
      ) : (
        <ArticleSkeleton label="Loading workspace" />
      );
    }
    // The benchmark describes RepoLens itself, so it needs no repository.
    if (route.mode === 'eval') return <EvalDashboard onInspectSource={inspectEval} />;
    if (!repo || repoId === null) {
      return <EmptyWorkspace readOnly={readOnly} onManageRepos={() => setManagerOpen(true)} />;
    }
    if (!ready) {
      return repo.status === 'failed' ? (
        <LoadFailure
          title={`${repo.name} could not be indexed`}
          message="Check the repository URL and branch, then sync it again from Manage repositories."
          onRetry={() => void refreshRepos()}
        />
      ) : (
        <div role="status" className="mx-auto max-w-5xl px-6 py-16">
          <Loader2 size={22} className="animate-spin text-accent-strong" aria-hidden="true" />
          <h1 className="mt-4 text-xl font-semibold tracking-tight">Indexing {repo.name}</h1>
          <p className="mt-2 text-ink-2">
            The wiki opens here as soon as indexing finishes. You can switch to another repository
            meanwhile.
          </p>
        </div>
      );
    }
    switch (route.mode) {
      case 'diagrams':
        return (
          <DiagramsStudio
            key={revision}
            repoId={repoId}
            commitSha={commitSha}
            initialTab={route.tab}
            initialSymbol={route.symbol}
            onInspectSource={inspect}
          />
        );
      case 'diff':
        return (
          <DiffView
            key={revision}
            repoId={repoId}
            onInspectSource={inspect}
            onOpenWikiPage={openPage}
          />
        );
      default:
        return route.slug ? (
          <WikiPageView
            repoId={repoId}
            repoName={repo.name}
            revision={revision}
            slug={route.slug}
            pages={pages}
            onInspect={inspect}
            onOpenPage={openPage}
            onTraceSequence={traceSequence}
            onAskCopilot={() => setCopilotOpen(true)}
          />
        ) : (
          <OverviewView
            overview={overview}
            error={overviewError}
            onRetry={() => setOverviewAttempt((value) => value + 1)}
            onInspect={inspect}
            onOpenPage={openPage}
            onTraceSequence={traceSequence}
          />
        );
    }
  };

  const codeSheet = source !== null && !codeDockable;
  const copilotSheet = copilotOpen && !copilotDockable;
  const sheetOpen = codeSheet || copilotSheet || (railVisible && !railDocked);

  return (
    <div className="flex h-full flex-col">
      <a
        href="#content"
        className="sr-only focus:not-sr-only focus:!fixed focus:left-3 focus:top-3 focus:z-50 focus:rounded-md focus:bg-raised focus:px-3 focus:py-2"
        onClick={(event) => {
          event.preventDefault();
          mainRef.current?.focus();
        }}
      >
        Skip to content
      </a>

      <TopBar
        repos={repos ?? []}
        activeRepo={repo}
        mode={route.mode}
        theme={theme}
        copilotOpen={copilotOpen}
        sidebarOpen={railVisible}
        onMode={openMode}
        onSelectRepo={selectRepo}
        onOpenSearch={() => ready && setPaletteOpen(true)}
        onToggleSidebar={toggleRail}
        onToggleCopilot={() => setCopilotOpen((value) => !value)}
        onManageRepos={() => setManagerOpen(true)}
        onToggleTheme={toggleTheme}
      />

      <div className="relative flex min-h-0 flex-1">
        {sheetOpen && (
          <div
            className="absolute inset-0 z-20"
            style={{ background: 'var(--scrim)' }}
            aria-hidden="true"
            onClick={() => {
              if (railSheetOpen) setRailSheetOpen(false);
              else if (codeSheet) setSource(null);
              else setCopilotOpen(false);
            }}
          />
        )}

        {railVisible && repoId !== null && (
          <aside
            className={
              railDocked
                ? 'flex-none border-r border-line'
                : 'anim-rail absolute inset-y-0 left-0 z-40 border-r border-line shadow-float'
            }
            style={{ width: railDocked ? RAIL_WIDTH : 'min(300px, 86vw)' }}
          >
            <Sidebar
              repoId={repoId}
              revision={revision}
              overview={overview}
              activeSlug={route.mode === 'wiki' ? route.slug : null}
              overviewActive={route.mode === 'wiki' && !route.slug}
              activePath={source?.path ?? null}
              onOpenPage={openPage}
              onInspect={inspect}
            />
          </aside>
        )}

        <main
          ref={mainRef}
          tabIndex={-1}
          className="min-w-0 flex-1 overflow-y-auto outline-none"
        >
          <ViewBoundary key={`${route.mode}:${route.slug}:${revision}`}>
            <Suspense fallback={<ArticleSkeleton label="Loading view" />}>{renderView()}</Suspense>
          </ViewBoundary>
        </main>

        {source && repoId !== null && (
          <aside
            className={
              codeDockable
                ? 'anim-panel flex-none border-l border-line'
                : 'anim-panel absolute inset-y-0 right-0 z-30 border-l border-line shadow-float'
            }
            style={{ width: codeDockable ? codeWidth : 'min(680px, 100%)' }}
          >
            <CodeDrawer
              key={revision}
              repoId={repoId}
              repoCommitSha={commitSha}
              target={source}
              onNavigate={inspect}
              onAskCopilot={() => {
                setCopilotOpen(true);
                // On small screens the source sheet would sit on top of the chat.
                if (!copilotDockable) setSource(null);
              }}
              onToast={toast}
              onClose={() => setSource(null)}
            />
          </aside>
        )}

        {ready && repo && repoId !== null && (
          // Stays mounted while closed so the conversation survives.
          <aside
            hidden={!copilotOpen}
            className={
              copilotDockable
                ? 'anim-panel flex-none border-l border-line'
                : 'anim-panel absolute inset-y-0 right-0 z-[25] border-l border-line shadow-float'
            }
            style={{ width: copilotDockable ? COPILOT_WIDTH : 'min(440px, 100%)' }}
          >
            <CopilotDrawer
              key={repoId}
              repoId={repoId}
              repoName={repo.name}
              open={copilotOpen}
              context={context}
              generative={capabilities?.classic_rag.generative_configured ?? true}
              onInspect={inspect}
              onToast={toast}
              onClose={() => setCopilotOpen(false)}
            />
          </aside>
        )}
      </div>

      {paletteOpen && ready && repo && repoId !== null && (
        <CommandPalette
          repoId={repoId}
          repoName={repo.name}
          pages={pages}
          commands={commands}
          onInspect={inspect}
          onOpenPage={openPage}
          onTraceSequence={traceSequence}
          onClose={() => setPaletteOpen(false)}
        />
      )}

      {managerOpen && (
        <RepoManagerModal
          repos={repos ?? []}
          activeRepoId={repoId}
          readOnly={readOnly}
          onSelect={selectRepo}
          onRefresh={refreshRepos}
          onToast={toast}
          onClose={closeManager}
        />
      )}

      <ToastStack toasts={toasts} onDismiss={dismissToast} />
    </div>
  );
}
