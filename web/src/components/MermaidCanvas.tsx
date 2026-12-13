import { useCallback, useEffect, useRef, useState } from 'react';
import type { PointerEvent as ReactPointerEvent, ReactNode } from 'react';
import { Check, Code, Copy, Maximize, Minus, Plus, RotateCw, TriangleAlert } from 'lucide-react';

/* ── Shared studio primitives ────────────────────────────────
   Used by the diagram, diff and eval views, which own no stylesheet of their
   own. Everything derives from the app tokens, so both themes come for free; the
   fallbacks repeat the dark default. */

const STUDIO_CSS = `
@layer theme, base, components, utilities;
.rl-studio {
  --s-canvas: var(--bg-canvas, #09090b);
  --s-surface: var(--bg-surface, #111216);
  --s-raised: var(--bg-raised, #181a20);
  --s-line: var(--border-subtle, rgba(255, 255, 255, 0.08));
  --s-line-strong: var(--border-strong, rgba(255, 255, 255, 0.18));
  --s-ink: var(--text-primary, #f4f4f5);
  --s-muted: var(--text-secondary, #a1a1aa);
  --s-faint: var(--text-muted, #85858f);
  --s-accent: var(--accent, #f59e0b);
  --s-accent-ink: var(--accent-strong, #fbbf24);
  --s-on-accent: var(--on-accent, #1c1204);
  --s-verified: var(--verified, #10b981);
  --s-verified-ink: var(--verified-text, #34d399);
  --s-danger-ink: var(--danger, #f87171);
  color: var(--s-ink);
}
@layer components {
  .rl-card {
    background: var(--s-surface);
    border: 1px solid var(--s-line);
    border-radius: 10px;
  }
  .rl-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    min-height: 30px;
    padding: 0 10px;
    border: 1px solid var(--s-line);
    border-radius: 7px;
    background: var(--s-surface);
    color: var(--s-muted);
    font-size: 12px;
    font-weight: 500;
    line-height: 1;
    white-space: nowrap;
    cursor: pointer;
    transition: color 120ms, background-color 120ms, border-color 120ms;
  }
  .rl-btn:hover:not(:disabled) { color: var(--s-ink); border-color: var(--s-line-strong); }
  .rl-btn:disabled { opacity: 0.45; cursor: not-allowed; }
  .rl-btn[data-active='true'] {
    color: var(--s-ink);
    background: var(--s-raised);
    border-color: var(--s-line-strong);
  }
  .rl-btn-primary {
    background: var(--s-accent);
    border-color: transparent;
    color: var(--s-on-accent);
    font-weight: 600;
  }
  .rl-btn-primary:hover:not(:disabled) { color: var(--s-on-accent); filter: brightness(1.07); }
  .rl-field {
    min-height: 30px;
    padding: 0 10px;
    border: 1px solid var(--s-line);
    border-radius: 7px;
    background: var(--s-surface);
    color: var(--s-ink);
    font-size: 12px;
  }
  .rl-field::placeholder { color: var(--s-faint); }
  select.rl-field { padding-right: 6px; cursor: pointer; }
  select.rl-field option { background: var(--s-surface); color: var(--s-ink); }
  .rl-segment {
    display: inline-flex;
    gap: 2px;
    padding: 2px;
    border: 1px solid var(--s-line);
    border-radius: 9px;
    background: var(--s-canvas);
  }
  .rl-segment > button {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    min-height: 28px;
    padding: 0 11px;
    border-radius: 7px;
    color: var(--s-muted);
    font-size: 12px;
    font-weight: 500;
    white-space: nowrap;
    cursor: pointer;
    transition: color 120ms, background-color 120ms;
  }
  .rl-segment > button:hover { color: var(--s-ink); }
  .rl-segment > button[aria-selected='true'],
  .rl-segment > button[aria-pressed='true'] {
    background: var(--s-raised);
    color: var(--s-ink);
    box-shadow: 0 0 0 1px var(--s-line-strong);
  }
  .rl-pill {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 2px 7px;
    border: 1px solid var(--s-line);
    border-radius: 5px;
    color: var(--s-muted);
    font-size: 11px;
    line-height: 1.45;
  }
  .rl-row {
    display: block;
    width: 100%;
    text-align: left;
    cursor: pointer;
    transition: background-color 120ms;
  }
  .rl-row:hover { background: var(--s-raised); }
  .rl-mono {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-variant-ligatures: none;
  }
}
.rl-studio :is(button, input, select, summary, a, [tabindex='0']):focus-visible {
  outline: 2px solid var(--s-accent);
  outline-offset: 1px;
}
.rl-studio .react-flow {
  --xy-background-color: var(--s-canvas);
  --xy-controls-button-background-color: var(--s-surface);
  --xy-controls-button-background-color-hover: var(--s-raised);
  --xy-controls-button-color: var(--s-muted);
  --xy-controls-button-color-hover: var(--s-ink);
  --xy-controls-button-border-color: var(--s-line);
  --xy-minimap-background-color: var(--s-surface);
  --xy-attribution-background-color: transparent;
}
.rl-studio .react-flow__node:focus-visible { outline: none; }
.rl-studio .react-flow__node:focus-visible > .rl-module {
  outline: 2px solid var(--s-accent);
  outline-offset: 2px;
}
@media (prefers-reduced-motion: reduce) {
  .rl-studio *, .rl-studio *::before, .rl-studio *::after {
    transition-duration: 0.01ms !important;
    animation-duration: 0.01ms !important;
  }
}
`;

/** Hoisted into <head> once by React, however many views render it. */
export function StudioStyles() {
  return (
    <style href="rl-studio" precedence="default">
      {STUDIO_CSS}
    </style>
  );
}

export type ThemeName = 'dark' | 'light';

const readTheme = (): ThemeName =>
  document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';

/** Follow `<html data-theme>`. Anything other than "light" is the dark default. */
export function useTheme(): ThemeName {
  const [theme, setTheme] = useState<ThemeName>(readTheme);
  useEffect(() => {
    const sync = () => setTheme(readTheme());
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme'],
    });
    return () => observer.disconnect();
  }, []);
  return theme;
}

async function readError(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    const detail = (body as { detail?: unknown } | null)?.detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) {
      const messages = detail
        .map((item: unknown) => (item as { msg?: unknown } | null)?.msg)
        .filter((msg): msg is string => typeof msg === 'string');
      if (messages.length) return messages.join('; ');
    }
  } catch {
    // Not JSON: fall through to the status line.
  }
  return `The server answered ${response.status} ${response.statusText}`.trim();
}

/**
 * GET a JSON resource. The previous payload stays available while a new URL
 * loads, so filters do not flash the view empty. Pass null to skip the request.
 */
export function useJson<T>(url: string | null) {
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<{
    key: string | null;
    data: T | null;
    error: string | null;
  }>({ key: null, data: null, error: null });
  const key = url === null ? null : `${attempt} ${url}`;

  useEffect(() => {
    if (url === null || key === null) return;
    const controller = new AbortController();
    (async () => {
      try {
        const response = await fetch(url, {
          signal: controller.signal,
          headers: { Accept: 'application/json' },
        });
        if (!response.ok) throw new Error(await readError(response));
        const data = (await response.json()) as T;
        if (!controller.signal.aborted) setState({ key, data, error: null });
      } catch (cause) {
        if (controller.signal.aborted) return;
        const message =
          cause instanceof TypeError
            ? 'Could not reach the RepoLens API. Check that the server is running.'
            : cause instanceof Error
              ? cause.message
              : String(cause);
        setState((previous) => ({ key, data: previous.data, error: message }));
      }
    })();
    return () => controller.abort();
  }, [url, key]);

  const settled = state.key === key;
  return {
    data: state.data,
    error: settled ? state.error : null,
    loading: key !== null && !settled,
    reload: useCallback(() => setAttempt((value) => value + 1), []),
  };
}

async function writeClipboard(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // The async clipboard is unavailable outside secure contexts.
    const area = document.createElement('textarea');
    area.value = text;
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.append(area);
    area.select();
    const copied = document.execCommand('copy');
    area.remove();
    return copied;
  }
}

export function CopyButton({
  text,
  label,
  className = '',
  iconSize = 13,
}: {
  text: string;
  label: string;
  className?: string;
  iconSize?: number;
}) {
  const [status, setStatus] = useState<'idle' | 'copied' | 'failed'>('idle');
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const copy = async () => {
    setStatus((await writeClipboard(text)) ? 'copied' : 'failed');
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setStatus('idle'), 1800);
  };

  return (
    <button type="button" className={`rl-btn ${className}`} onClick={copy} disabled={!text}>
      {status === 'copied' ? (
        <Check size={iconSize} aria-hidden />
      ) : (
        <Copy size={iconSize} aria-hidden />
      )}
      <span aria-live="polite">
        {status === 'copied' ? 'Copied' : status === 'failed' ? 'Copy failed' : label}
      </span>
    </button>
  );
}

export function LoadingState({ label }: { label: string }) {
  return (
    <div
      role="status"
      className="rl-card flex min-h-60 items-center justify-center gap-2.5 p-8 text-[13px] text-(--s-muted)"
    >
      <RotateCw size={14} className="animate-spin" aria-hidden />
      {label}
    </div>
  );
}

export function ErrorState({
  title,
  message,
  onRetry,
  action,
}: {
  title: string;
  message: string;
  onRetry?: () => void;
  action?: ReactNode;
}) {
  return (
    <div
      role="alert"
      className="rl-card flex min-h-60 flex-col items-center justify-center gap-3 p-8 text-center"
    >
      <TriangleAlert size={18} className="text-(--s-accent-ink)" aria-hidden />
      <div>
        <p className="text-sm font-medium">{title}</p>
        <p className="mt-1 max-w-[60ch] text-[13px] text-(--s-muted)">{message}</p>
      </div>
      <div className="flex flex-wrap justify-center gap-2">
        {onRetry && (
          <button type="button" className="rl-btn" onClick={onRetry}>
            <RotateCw size={13} aria-hidden /> Try again
          </button>
        )}
        {action}
      </div>
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="rl-card flex min-h-40 flex-col items-center justify-center gap-1 p-8 text-center">
      <p className="text-sm font-medium">{title}</p>
      {children && <div className="max-w-[60ch] text-[13px] text-(--s-muted)">{children}</div>}
    </div>
  );
}

/* ── Mermaid rendering ───────────────────────────────────── */

const FONT = 'Inter, ui-sans-serif, system-ui, sans-serif';

function themeVariables(theme: ThemeName): Record<string, string | boolean> {
  const dark = theme === 'dark';
  const ink = dark ? '#f4f4f5' : '#18181b';
  const muted = dark ? '#a1a1aa' : '#52525b';
  const canvas = dark ? '#09090b' : '#fafaf8';
  const surface = dark ? '#111216' : '#ffffff';
  const raised = dark ? '#1c1e25' : '#ffffff';
  const border = dark ? '#b07a1e' : '#b45309';
  const quietBorder = dark ? '#3f424d' : '#c9c7be';
  const line = dark ? '#8b8b95' : '#71717a';
  const note = dark ? '#2a2110' : '#fef3c7';
  return {
    darkMode: dark,
    fontFamily: FONT,
    fontSize: '14px',
    background: canvas,
    primaryColor: raised,
    primaryTextColor: ink,
    primaryBorderColor: border,
    secondaryColor: dark ? '#181a20' : '#f4f4f1',
    secondaryTextColor: ink,
    secondaryBorderColor: quietBorder,
    tertiaryColor: surface,
    tertiaryTextColor: ink,
    tertiaryBorderColor: quietBorder,
    mainBkg: raised,
    nodeBorder: border,
    nodeTextColor: ink,
    textColor: ink,
    titleColor: ink,
    classText: ink,
    lineColor: line,
    defaultLinkColor: line,
    clusterBkg: surface,
    clusterBorder: quietBorder,
    edgeLabelBackground: canvas,
    actorBkg: raised,
    actorBorder: border,
    actorTextColor: ink,
    actorLineColor: quietBorder,
    signalColor: line,
    signalTextColor: ink,
    labelBoxBkgColor: surface,
    labelBoxBorderColor: quietBorder,
    labelTextColor: ink,
    loopTextColor: muted,
    noteBkgColor: note,
    noteBorderColor: border,
    noteTextColor: ink,
    activationBkgColor: dark ? '#3a2c10' : '#fde68a',
    activationBorderColor: border,
    sequenceNumberColor: dark ? '#18120a' : '#ffffff',
  };
}

let renderCount = 0;
// `initialize` writes global state, so each initialize + render pair must finish
// before the next canvas starts, or two canvases could swap themes mid-render.
let renderQueue: Promise<unknown> = Promise.resolve();

function renderMermaid(chart: string, theme: ThemeName): Promise<string> {
  const task = renderQueue.then(async () => {
    const { default: mermaid } = await import('mermaid');
    const id = `rl-mermaid-${++renderCount}`;
    mermaid.initialize({
      startOnLoad: false,
      securityLevel: 'strict',
      suppressErrorRendering: true,
      theme: 'base',
      fontFamily: FONT,
      themeVariables: themeVariables(theme),
      flowchart: { useMaxWidth: false, curve: 'basis' },
      class: { useMaxWidth: false },
      sequence: { useMaxWidth: false, mirrorActors: false },
    });
    try {
      return (await mermaid.render(id, chart)).svg;
    } finally {
      // Mermaid can leave its measuring node behind when a parse fails.
      document.getElementById(`d${id}`)?.remove();
    }
  });
  renderQueue = task.catch(() => undefined);
  return task;
}

const MIN_ZOOM = 0.1;
const MAX_ZOOM = 3;
// Below this, labels stop being readable, so a large diagram opens scrollable
// instead of shrunk. The Fit button still shows all of it.
const READABLE_ZOOM = 0.75;
const PADDING = 48;
const clampZoom = (zoom: number) => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, zoom));

export function MermaidCanvas(props: { chart: string; title?: string; subtitle?: string }) {
  const { title, subtitle } = props;
  const chart = props.chart.trim();
  const theme = useTheme();
  const [svg, setSvg] = useState<string | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [showSource, setShowSource] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [size, setSize] = useState<{ width: number; height: number } | null>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const drag = useRef<{ x: number; y: number; left: number; top: number } | null>(null);
  const fittedChart = useRef<string | null>(null);

  useEffect(() => {
    if (!chart) return;
    let current = true;
    renderMermaid(chart, theme).then(
      (markup) => {
        if (!current) return;
        setSvg(markup);
        setFailure(null);
      },
      (cause: unknown) => {
        if (!current) return;
        setSvg(null);
        setFailure(cause instanceof Error ? cause.message : String(cause));
      },
    );
    return () => {
      current = false;
    };
  }, [chart, theme]);

  const fitZoom = useCallback((natural: { width: number; height: number }) => {
    const box = viewport.current;
    if (!box) return 1;
    return clampZoom(
      Math.min(
        1,
        (box.clientWidth - PADDING) / natural.width,
        (box.clientHeight - PADDING) / natural.height,
      ),
    );
  }, []);

  // Measure the new drawing. Zoom resets only when the chart itself changed, so
  // switching theme keeps the reader's place.
  useEffect(() => {
    const element = stage.current?.querySelector('svg');
    if (!svg || !element) return;
    const box = element.viewBox.baseVal;
    const natural = {
      width: box?.width || element.clientWidth || 1,
      height: box?.height || element.clientHeight || 1,
    };
    setSize(natural);
    if (fittedChart.current !== chart) {
      fittedChart.current = chart;
      setZoom(Math.max(fitZoom(natural), READABLE_ZOOM));
      viewport.current?.scrollTo({ left: 0, top: 0 });
    }
  }, [svg, chart, fitZoom]);

  // Resize the SVG itself instead of scaling a layer, so text stays sharp.
  useEffect(() => {
    const element = stage.current?.querySelector('svg');
    if (!element || !size) return;
    element.style.maxWidth = 'none';
    element.style.display = 'block';
    element.setAttribute('width', String(size.width * zoom));
    element.setAttribute('height', String(size.height * zoom));
  }, [svg, size, zoom]);

  const onPointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    // Touch already pans by scrolling.
    if (event.pointerType !== 'mouse' || event.button !== 0) return;
    const box = event.currentTarget;
    drag.current = {
      x: event.clientX,
      y: event.clientY,
      left: box.scrollLeft,
      top: box.scrollTop,
    };
    box.setPointerCapture(event.pointerId);
  };
  const onPointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const start = drag.current;
    if (!start) return;
    event.currentTarget.scrollLeft = start.left - (event.clientX - start.x);
    event.currentTarget.scrollTop = start.top - (event.clientY - start.y);
  };
  const endDrag = () => {
    drag.current = null;
  };

  const name = title ?? 'Diagram';
  const zoomable = Boolean(svg && size);

  return (
    <figure className="rl-studio rl-card m-0 min-w-0 overflow-hidden">
      <StudioStyles />
      <figcaption className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-(--s-line) px-3.5 py-2.5">
        <div className="min-w-0">
          {title && <p className="truncate text-[13px] font-semibold">{title}</p>}
          {subtitle && <p className="text-xs text-(--s-muted)">{subtitle}</p>}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <div className="flex items-center gap-1" role="group" aria-label="Zoom">
            <button
              type="button"
              className="rl-btn w-[30px] px-0"
              aria-label="Zoom out"
              disabled={!zoomable || zoom <= MIN_ZOOM}
              onClick={() => setZoom((value) => clampZoom(value / 1.2))}
            >
              <Minus size={13} aria-hidden />
            </button>
            <button
              type="button"
              className="rl-btn min-w-[52px] px-1.5 tabular-nums"
              title="Reset to 100%"
              aria-label={`Zoom ${Math.round(zoom * 100)}%. Reset to 100%`}
              disabled={!zoomable}
              onClick={() => setZoom(1)}
            >
              {Math.round(zoom * 100)}%
            </button>
            <button
              type="button"
              className="rl-btn w-[30px] px-0"
              aria-label="Zoom in"
              disabled={!zoomable || zoom >= MAX_ZOOM}
              onClick={() => setZoom((value) => clampZoom(value * 1.2))}
            >
              <Plus size={13} aria-hidden />
            </button>
            <button
              type="button"
              className="rl-btn"
              disabled={!zoomable}
              onClick={() => size && setZoom(fitZoom(size))}
            >
              <Maximize size={12} aria-hidden /> Fit
            </button>
          </div>
          <CopyButton text={chart} label="Copy Mermaid" />
          <button
            type="button"
            className="rl-btn"
            data-active={showSource}
            aria-expanded={showSource}
            disabled={!chart}
            onClick={() => setShowSource((value) => !value)}
          >
            <Code size={13} aria-hidden /> {showSource ? 'Hide source' : 'Show source'}
          </button>
        </div>
      </figcaption>

      {!chart ? (
        <p className="px-4 py-12 text-center text-[13px] text-(--s-muted)">
          There is nothing to draw for this selection.
        </p>
      ) : failure ? (
        <div className="p-4">
          <div role="alert" className="mb-3 flex gap-2.5 text-[13px]">
            <TriangleAlert
              size={15}
              className="mt-0.5 shrink-0 text-(--s-accent-ink)"
              aria-hidden
            />
            <div className="min-w-0">
              <p className="font-medium">Mermaid could not draw this diagram. Its source is below.</p>
              <p className="rl-mono mt-1 text-xs break-words whitespace-pre-wrap text-(--s-muted)">
                {failure}
              </p>
            </div>
          </div>
          <SourceBlock chart={chart} />
        </div>
      ) : (
        <div
          ref={viewport}
          role="region"
          tabIndex={0}
          aria-label={`${name}. Drag or use the arrow keys to pan`}
          className="h-[clamp(320px,58vh,680px)] cursor-grab overflow-auto bg-(--s-canvas) active:cursor-grabbing"
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={endDrag}
          onPointerCancel={endDrag}
        >
          {svg ? (
            // `safe` keeps the left and top edges reachable once the drawing overflows.
            <div className="grid h-max min-h-full w-max min-w-full place-items-center-safe p-6">
              <div
                ref={stage}
                role="img"
                aria-label={name}
                className="select-none"
                dangerouslySetInnerHTML={{ __html: svg }}
              />
            </div>
          ) : (
            <div
              role="status"
              className="flex h-full items-center justify-center text-[13px] text-(--s-muted)"
            >
              Drawing diagram…
            </div>
          )}
        </div>
      )}

      {showSource && chart && !failure && (
        <div className="border-t border-(--s-line) p-3.5">
          <SourceBlock chart={chart} />
        </div>
      )}
    </figure>
  );
}

function SourceBlock({ chart }: { chart: string }) {
  return (
    <pre
      tabIndex={0}
      aria-label="Mermaid source"
      className="rl-mono max-h-96 overflow-auto rounded-md border border-(--s-line) bg-(--s-canvas) p-3 text-xs leading-relaxed"
    >
      {chart}
    </pre>
  );
}
