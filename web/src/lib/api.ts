import type {
  ArchitectureResponse,
  CapabilitiesResponse,
  ChatStreamRequest,
  CitationRef,
  ClassDiagramResponse,
  CommitListResponse,
  EvalResultsPayload,
  FileContentResponse,
  GlobalSearchResponse,
  HealthResponse,
  QuestionListResponse,
  RepositoryFilesResponse,
  RepositoryItem,
  RepositoryListResponse,
  SemanticDiffResponse,
  SequenceDiagramResponse,
  SourceReference,
  SyncResponse,
  WikiOverviewResponse,
  WikiPageDetail,
} from '../types/api';

const BASE = '/api/v1';

/* ── Transport ─────────────────────────────────────────────── */

export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;

  constructor(message: string, status: number, detail: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

function describeDetail(detail: unknown): string | null {
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => (item && typeof item === 'object' && 'msg' in item ? String(item.msg) : null))
      .filter(Boolean);
    return messages.length ? messages.join('; ') : null;
  }
  if (detail && typeof detail === 'object') {
    const { error, message } = detail as { error?: unknown; message?: unknown };
    const parts = [error, message].filter((part): part is string => typeof part === 'string');
    return parts.length ? parts.join(': ') : null;
  }
  return null;
}

async function toApiError(response: Response): Promise<ApiError> {
  let detail: unknown = null;
  try {
    const body = (await response.json()) as { detail?: unknown };
    detail = body?.detail ?? body;
  } catch {
    // Non-JSON error bodies (proxies, HTML pages) carry nothing useful to show.
  }
  const message =
    describeDetail(detail) ?? `Request failed (${response.status} ${response.statusText})`.trim();
  return new ApiError(message, response.status, detail);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, {
      ...init,
      headers: {
        Accept: 'application/json',
        ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
        ...init?.headers,
      },
    });
  } catch (error) {
    if (isAbort(error)) throw error;
    throw new ApiError('Cannot reach the RepoLens API. Is the server running?', 0, null);
  }
  if (!response.ok) throw await toApiError(response);
  return (await response.json()) as T;
}

type QueryValue = string | number | boolean | null | undefined;

function query(params: Record<string, QueryValue>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== '') search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : '';
}

const encodePath = (value: string) => value.split('/').map(encodeURIComponent).join('/');

export function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : 'Something went wrong';
}

/* ── Service ───────────────────────────────────────────────── */

export const fetchCapabilities = (signal?: AbortSignal) =>
  request<CapabilitiesResponse>('/capabilities', { signal });

export const fetchHealth = (signal?: AbortSignal) => request<HealthResponse>('/health', { signal });

export const fetchEvalResults = (signal?: AbortSignal) =>
  request<EvalResultsPayload>('/eval/results', { signal });

/* ── Repositories ──────────────────────────────────────────── */

export const fetchRepositories = (signal?: AbortSignal) =>
  request<RepositoryListResponse>('/repositories?limit=100', { signal });

export interface CreateRepositoryPayload {
  repo_url: string;
  branch?: string;
  name?: string;
}

export const createRepository = (payload: CreateRepositoryPayload) =>
  request<RepositoryItem & { message: string; job_id?: string | null }>('/repositories', {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const deleteRepository = (repoId: number) =>
  request<{ message: string; repository_id: number; deleted_items: Record<string, number> }>(
    `/repositories/${repoId}`,
    { method: 'DELETE' },
  );

export const syncRepository = (repoId: number, force = false) =>
  request<SyncResponse>(`/repositories/${repoId}/sync${query({ force: force || null })}`, {
    method: 'POST',
  });

/* ── Files & source ────────────────────────────────────────── */

export const fetchFiles = (repoId: number, signal?: AbortSignal) =>
  request<RepositoryFilesResponse>(`/repositories/${repoId}/files`, { signal });

export const fetchFileContent = (
  repoId: number,
  path: string,
  startLine = 1,
  endLine?: number,
  signal?: AbortSignal,
) =>
  request<FileContentResponse>(
    `/repositories/${repoId}/files/content${query({ path, start_line: startLine, end_line: endLine })}`,
    { signal },
  );

/**
 * Load every line of a file. The API returns at most one page (400 lines) per
 * call, so the remaining pages are requested a few at a time and joined in order.
 */
export async function fetchWholeFile(
  repoId: number,
  path: string,
  signal?: AbortSignal,
): Promise<FileContentResponse> {
  const first = await fetchFileContent(repoId, path, 1, undefined, signal);
  const pageSize = first.lines.length;
  if (pageSize === 0 || pageSize >= first.total_lines) return first;

  const starts: number[] = [];
  for (let start = pageSize + 1; start <= first.total_lines; start += pageSize) starts.push(start);

  const pages: FileContentResponse[] = [first];
  const concurrency = 4;
  for (let i = 0; i < starts.length; i += concurrency) {
    const batch = starts
      .slice(i, i + concurrency)
      .map((start) =>
        fetchFileContent(
          repoId,
          path,
          start,
          Math.min(start + pageSize - 1, first.total_lines),
          signal,
        ),
      );
    pages.push(...(await Promise.all(batch)));
  }

  return {
    ...first,
    end_line: pages[pages.length - 1].end_line,
    lines: pages.flatMap((page) => page.lines),
    // One unverified page means the file as shown is not verified.
    verified: pages.every((page) => page.verified),
    commit_sha: pages.every((page) => page.commit_sha === first.commit_sha)
      ? first.commit_sha
      : null,
  };
}

/* ── Wiki, diagrams, history ───────────────────────────────── */

export const fetchWikiOverview = (repoId: number, signal?: AbortSignal) =>
  request<WikiOverviewResponse>(`/repositories/${repoId}/wiki`, { signal });

export const fetchWikiPage = (repoId: number, slug: string, signal?: AbortSignal) =>
  request<WikiPageDetail>(`/repositories/${repoId}/wiki/pages/${encodePath(slug)}`, { signal });

export const fetchArchitecture = (repoId: number, signal?: AbortSignal) =>
  request<ArchitectureResponse>(`/repositories/${repoId}/architecture`, { signal });

export const fetchClassDiagram = (
  repoId: number,
  options: { group?: string; includeTests?: boolean } = {},
  signal?: AbortSignal,
) =>
  request<ClassDiagramResponse>(
    `/repositories/${repoId}/diagrams/class${query({
      group: options.group,
      include_tests: options.includeTests,
    })}`,
    { signal },
  );

export const fetchSequenceDiagram = (
  repoId: number,
  options: { symbol?: string; maxDepth?: number } = {},
  signal?: AbortSignal,
) =>
  request<SequenceDiagramResponse>(
    `/repositories/${repoId}/diagrams/sequence${query({
      symbol: options.symbol,
      max_depth: options.maxDepth,
    })}`,
    { signal },
  );

export const fetchCommits = (repoId: number, limit = 15, signal?: AbortSignal) =>
  request<CommitListResponse>(`/repositories/${repoId}/commits${query({ limit })}`, { signal });

export const fetchDiff = (repoId: number, base?: string, head?: string, signal?: AbortSignal) =>
  request<SemanticDiffResponse>(`/repositories/${repoId}/diff${query({ base, head })}`, { signal });

export const globalSearch = (repoId: number, q: string, limit = 20, signal?: AbortSignal) =>
  request<GlobalSearchResponse>(`/repositories/${repoId}/search${query({ q, limit })}`, { signal });

export const fetchQuestions = (repoId: number, limit = 20, signal?: AbortSignal) =>
  request<QuestionListResponse>(`/repositories/${repoId}/questions${query({ limit })}`, { signal });

/* ── Chat stream (SSE over POST) ───────────────────────────── */

/** A citation as the chat panel shows it, from either the stream or saved answers. */
export interface ChatCitation extends CitationRef {
  evidence_type?: string | null;
}

export interface ChatDone {
  answer?: string | null;
  model_used?: string | null;
  processing_time_ms?: number | null;
  question_id?: number | null;
  commit_sha?: string | null;
}

export interface ChatStreamCallbacks {
  onStatus?: (message: string) => void;
  onCitations?: (citations: ChatCitation[]) => void;
  onToken?: (text: string) => void;
  onDone?: (result: ChatDone) => void;
  onError?: (message: string) => void;
}

export function citationFromSource(source: SourceReference): ChatCitation {
  const { file, ...rest } = source;
  return { ...rest, file_path: file };
}

type JsonObject = Record<string, unknown>;

const isObject = (value: unknown): value is JsonObject =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

function pickText(data: unknown, keys: string[]): string {
  if (typeof data === 'string') return data;
  if (isObject(data)) {
    for (const key of keys) if (typeof data[key] === 'string') return data[key];
  }
  return '';
}

function pickCitations(data: unknown): ChatCitation[] {
  const list = Array.isArray(data)
    ? data
    : isObject(data)
      ? (data.citations ?? data.sources ?? [])
      : [];
  if (!Array.isArray(list)) return [];
  return list.filter(isObject).flatMap((item): ChatCitation[] => {
    if (typeof item.file_path === 'string') return [item as unknown as ChatCitation];
    if (typeof item.file === 'string') return [citationFromSource(item as unknown as SourceReference)];
    return [];
  });
}

function parseData(raw: string): unknown {
  try {
    return JSON.parse(raw);
  } catch {
    return raw;
  }
}

/** Split an SSE byte stream into `{event, data}` frames, tolerant of CRLF and split chunks. */
async function* readSse(
  body: ReadableStream<Uint8Array>,
): AsyncGenerator<{ event: string; data: string }> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  const parseFrame = (frame: string) => {
    let event = 'message';
    const data: string[] = [];
    for (const line of frame.split('\n')) {
      if (line.startsWith(':')) continue;
      const colon = line.indexOf(':');
      const field = colon === -1 ? line : line.slice(0, colon);
      const value = colon === -1 ? '' : line.slice(colon + 1).replace(/^ /, '');
      if (field === 'event') event = value;
      else if (field === 'data') data.push(value);
    }
    return data.length ? { event, data: data.join('\n') } : null;
  };

  try {
    for (;;) {
      const { value, done } = await reader.read();
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
      // A CR at the very end may be half of a CRLF pair; leave it for the next chunk.
      const held = !done && buffer.endsWith('\r') ? '\r' : '';
      buffer = buffer.slice(0, buffer.length - held.length).replace(/\r\n?/g, '\n');

      let boundary = buffer.indexOf('\n\n');
      while (boundary !== -1) {
        const frame = parseFrame(buffer.slice(0, boundary));
        buffer = buffer.slice(boundary + 2);
        if (frame) yield frame;
        boundary = buffer.indexOf('\n\n');
      }
      buffer += held;

      if (done) {
        const frame = parseFrame(buffer);
        if (frame) yield frame;
        return;
      }
    }
  } finally {
    await reader.cancel().catch(() => undefined);
  }
}

/**
 * Ask a question and stream the answer. Returns the controller that stops it;
 * an aborted stream calls no further callbacks.
 */
export function streamChat(
  repoId: number,
  payload: ChatStreamRequest,
  callbacks: ChatStreamCallbacks,
): AbortController {
  const controller = new AbortController();

  const run = async () => {
    let settled = false;
    try {
      const response = await fetch(`${BASE}/repositories/${repoId}/chat/stream`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });
      if (!response.ok) throw await toApiError(response);
      if (!response.body) throw new Error('This browser cannot read a streamed answer.');

      for await (const { event, data: raw } of readSse(response.body)) {
        if (controller.signal.aborted) return;
        const data = parseData(raw);
        switch (event) {
          case 'status':
            callbacks.onStatus?.(pickText(data, ['message', 'status', 'stage', 'text']));
            break;
          case 'citations':
            callbacks.onCitations?.(pickCitations(data));
            break;
          case 'token':
            callbacks.onToken?.(pickText(data, ['text', 'token', 'content', 'delta']));
            break;
          case 'error':
            settled = true;
            callbacks.onError?.(
              pickText(data, ['message', 'error', 'detail']) || 'The answer could not be completed.',
            );
            return;
          case 'done': {
            settled = true;
            const result = isObject(data) ? data : {};
            const citations = pickCitations(result);
            if (citations.length) callbacks.onCitations?.(citations);
            callbacks.onDone?.(result as ChatDone);
            return;
          }
        }
      }
      if (!settled && !controller.signal.aborted) {
        callbacks.onError?.('The connection closed before the answer finished.');
      }
    } catch (error) {
      if (controller.signal.aborted || isAbort(error)) return;
      callbacks.onError?.(
        error instanceof TypeError
          ? 'Lost the connection to the RepoLens API.'
          : errorMessage(error),
      );
    }
  };

  void run();
  return controller;
}

/* ── Citations and small formatters ────────────────────────── */

export interface SourceTarget {
  path: string;
  start?: number;
  end?: number;
}

export type InspectSource = (path: string, start?: number, end?: number) => void;

export function formatRange(start: number, end?: number | null): string {
  return end && end !== start ? `L${start}-L${end}` : `L${start}`;
}

export function formatCitation(target: SourceTarget, commitSha?: string | null): string {
  const range = target.start ? `:${formatRange(target.start, target.end)}` : '';
  const revision = commitSha ? ` @${commitSha.slice(0, 7)}` : '';
  return `${target.path}${range}${revision}`;
}

// `path/to/file.py:L10-L25`, `file.py:L10`, `file.py:10-25` and `file.py#L10-L25`.
// A bare `host:8080` never matches: without an `L`, a range is required.
const CITATION =
  /(?:[\w.@+-]+\/)*(?:[\w@+-][\w.@+-]*\.[A-Za-z]\w{0,9}|Dockerfile|Makefile|LICENSE)(?::|#)(?:L\d+(?:\s?[-–]\s?L?\d+)?|\d+\s?[-–]\s?\d+)/
    .source;

export const citationPattern = () => new RegExp(CITATION, 'g');

export function parseCitation(text: string): SourceTarget | null {
  const match = new RegExp(`^(?:${CITATION})$`).exec(text.trim());
  if (!match) return null;
  const [, path, start, end] = /^(.*)[:#]L?(\d+)(?:\s?[-–]\s?L?(\d+))?$/.exec(match[0]) ?? [];
  if (!path || Number(start) < 1) return null;
  const first = Number(start);
  const last = end ? Number(end) : first;
  return { path, start: Math.min(first, last), end: Math.max(first, last) };
}

/** Wiki summaries mark identifiers with backticks; drop them where only plain text fits. */
export const plainText = (text: string) => text.replaceAll('`', '');

export const baseName = (path: string) => path.split('/').pop() || path;

export const formatCount = (value: number) => value.toLocaleString('en-US');

export const plural = (count: number, noun: string, many = `${noun}s`) =>
  `${formatCount(count)} ${count === 1 ? noun : many}`;

const LANGUAGE_COLORS: Record<string, string> = {
  python: '#5b9bd5',
  javascript: '#e0c341',
  typescript: '#4a86cf',
  markdown: '#9a9aa5',
  text: '#6f6f7a',
  json: '#b58b5a',
  yaml: '#c96f6f',
  toml: '#a9714b',
  html: '#dd6b4a',
  css: '#8a78c9',
  go: '#4db6cf',
  rust: '#cf8a63',
  java: '#c98a3c',
  shell: '#7fb069',
  bash: '#7fb069',
  sql: '#c77fa3',
  c: '#8793a6',
  cpp: '#d06c93',
  ruby: '#c9504c',
  php: '#7d86b8',
};

export const languageColor = (language: string) =>
  LANGUAGE_COLORS[language.toLowerCase()] ?? '#7d8590';

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}
