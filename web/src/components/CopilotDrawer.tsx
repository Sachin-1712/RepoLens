import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowUp,
  BadgeCheck,
  Copy,
  FileCode2,
  Loader2,
  SearchCode,
  Square,
  SquarePen,
  X,
} from 'lucide-react';
import type { ChatHistoryMessage, QuestionResponse } from '../types/api';
import {
  baseName,
  citationFromSource,
  copyText,
  fetchQuestions,
  formatCitation,
  formatRange,
  streamChat,
  type ChatCitation,
  type InspectSource,
} from '../lib/api';
import { CitedMarkdown } from './WikiPageView';

/** What the user is looking at; sent with each question so retrieval can favour it. */
export interface CopilotContext {
  kind: 'overview' | 'page' | 'file';
  label: string;
  page?: string | null;
  file?: string | null;
  symbol?: string | null;
}

type AnswerState = 'streaming' | 'done' | 'stopped' | 'error';

interface Exchange {
  id: number;
  question: string;
  answer: string;
  citations: ChatCitation[];
  state: AnswerState;
  status: string;
  error?: string;
  model?: string | null;
  elapsedMs?: number | null;
}

const HISTORY_TURNS = 4;

function starterPrompts(context: CopilotContext): string[] {
  if (context.kind === 'file') {
    return [
      `What does ${context.label} do?`,
      `What calls into ${context.label}?`,
      `What can fail in ${context.label}, and how is it handled?`,
    ];
  }
  if (context.kind === 'page') {
    return [
      `Explain how ${context.label} works`,
      `What depends on ${context.label}?`,
      `Where should I start reading ${context.label}?`,
    ];
  }
  return [
    'What are the main entry points?',
    'How do the core modules fit together?',
    'How are errors handled?',
  ];
}

const isVerified = (citation: ChatCitation) =>
  citation.verified && citation.evidence_type !== 'retrieval_candidate';

/* ── Evidence ──────────────────────────────────────────────── */

function EvidenceCard({
  citation,
  top,
  onInspect,
  onToast,
}: {
  citation: ChatCitation;
  top: boolean;
  onInspect: InspectSource;
  onToast: (message: string, tone?: 'ok' | 'error') => void;
}) {
  const verified = isVerified(citation);
  const target = {
    path: citation.file_path,
    start: citation.line_start,
    end: citation.line_end,
  };
  const copy = async () => {
    const text = formatCitation(target, citation.commit_sha);
    const copied = await copyText(text);
    onToast(
      copied ? `Copied ${text}` : 'The browser blocked clipboard access',
      copied ? 'ok' : 'error',
    );
  };
  return (
    <li className="px-3 py-3">
      <p className="break-all font-mono text-[12.5px] text-ink">
        {citation.file_path}
        <span className="text-ink-3">:{formatRange(citation.line_start, citation.line_end)}</span>
      </p>
      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        {verified ? (
          <span
            className="pill pill-verified"
            title="These exact lines exist in the indexed source at this commit."
          >
            <BadgeCheck size={12} aria-hidden="true" /> Verified span
          </span>
        ) : (
          <span
            className="pill pill-accent"
            title="Found by search, but the lines were not checked against the stored source."
          >
            <SearchCode size={12} aria-hidden="true" /> Retrieval candidate
          </span>
        )}
        {citation.symbol_name && (
          <span className="pill max-w-full font-mono">
            <span className="truncate">{citation.symbol_name}</span>
          </span>
        )}
        {typeof citation.relevance_score === 'number' && (
          <span
            className="pill tabular-nums"
            title="How closely this span matches the question. It is not the probability that the answer is correct."
          >
            {top ? 'Top match' : 'Match'} {citation.relevance_score.toFixed(2)}
          </span>
        )}
      </div>
      <div className="mt-2 flex gap-1.5">
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => onInspect(target.path, target.start, target.end)}
        >
          <FileCode2 size={13} aria-hidden="true" /> Inspect lines
        </button>
        <button type="button" className="btn btn-sm" onClick={() => void copy()}>
          <Copy size={13} aria-hidden="true" /> Copy citation
        </button>
      </div>
    </li>
  );
}

function Evidence({
  citations,
  onInspect,
  onToast,
}: {
  citations: ChatCitation[];
  onInspect: InspectSource;
  onToast: (message: string, tone?: 'ok' | 'error') => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const verified = citations.filter(isVerified).length;
  const shown = expanded ? citations : citations.slice(0, 3);
  return (
    <section aria-label="Evidence" className="mt-4">
      <h3 className="text-[13px] font-medium">
        Evidence{' '}
        <span className="font-normal text-ink-3">
          {verified} of {citations.length} spans verified
        </span>
      </h3>
      <ul className="mt-2 divide-y divide-line rounded-lg border border-line bg-canvas">
        {shown.map((citation, index) => (
          <EvidenceCard
            key={`${citation.file_path}:${citation.line_start}:${citation.line_end}:${index}`}
            citation={citation}
            top={index === 0}
            onInspect={onInspect}
            onToast={onToast}
          />
        ))}
      </ul>
      <div className="mt-2 flex items-start justify-between gap-3 text-xs text-ink-3">
        <p>Match scores rank relevance to your question, not whether the answer is correct.</p>
        {citations.length > 3 && (
          <button
            type="button"
            className="flex-none text-ink-2 underline underline-offset-2 hover:text-ink"
            onClick={() => setExpanded((value) => !value)}
          >
            {expanded ? 'Show fewer' : `Show all ${citations.length}`}
          </button>
        )}
      </div>
    </section>
  );
}

/* ── Drawer ────────────────────────────────────────────────── */

interface CopilotDrawerProps {
  repoId: number;
  repoName: string;
  /** The component stays mounted while closed so the conversation is kept. */
  open: boolean;
  context: CopilotContext;
  /** False when no model is configured and answers are assembled from evidence only. */
  generative: boolean;
  onInspect: InspectSource;
  onToast: (message: string, tone?: 'ok' | 'error') => void;
  onClose: () => void;
}

let nextId = 1;

export function CopilotDrawer({
  repoId,
  repoName,
  open,
  context,
  generative,
  onInspect,
  onToast,
  onClose,
}: CopilotDrawerProps) {
  const [exchanges, setExchanges] = useState<Exchange[]>([]);
  const [draft, setDraft] = useState('');
  const [saved, setSaved] = useState<QuestionResponse[]>([]);
  const [useContext, setUseContext] = useState(true);
  const streamRef = useRef<AbortController | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const pinnedRef = useRef(true);

  const streaming = exchanges.some((item) => item.state === 'streaming');
  const activeContext: CopilotContext = useContext
    ? context
    : { kind: 'overview', label: 'Overview' };

  const patch = useCallback(
    (id: number, change: Partial<Exchange> | ((item: Exchange) => Partial<Exchange>)) =>
      setExchanges((items) =>
        items.map((item) =>
          item.id === id
            ? { ...item, ...(typeof change === 'function' ? change(item) : change) }
            : item,
        ),
      ),
    [],
  );

  const loadSaved = useCallback(
    (signal?: AbortSignal) =>
      fetchQuestions(repoId, 20, signal)
        .then((response) => setSaved(response.questions))
        // Saved questions are a convenience; the chat works without them.
        .catch(() => undefined),
    [repoId],
  );

  useEffect(() => {
    if (!open) return;
    inputRef.current?.focus();
    const controller = new AbortController();
    void loadSaved(controller.signal);
    return () => controller.abort();
  }, [open, loadSaved]);

  useEffect(() => () => streamRef.current?.abort(), []);

  // A different page or file is a fresh context, even if the last one was dismissed.
  useEffect(() => setUseContext(true), [context.kind, context.label]);

  useEffect(() => {
    const scroller = scrollRef.current;
    if (scroller && pinnedRef.current) scroller.scrollTop = scroller.scrollHeight;
  }, [exchanges, open]);

  const ask = (text: string) => {
    const question = text.trim();
    if (question.length < 3 || streaming) return;

    const history: ChatHistoryMessage[] = exchanges
      .filter((item) => item.answer && item.state !== 'error')
      .slice(-HISTORY_TURNS)
      .flatMap((item) => [
        { role: 'user' as const, content: item.question },
        { role: 'assistant' as const, content: item.answer },
      ]);

    const id = nextId++;
    setExchanges((items) => [
      ...items,
      {
        id,
        question,
        answer: '',
        citations: [],
        state: 'streaming',
        status: 'Searching the index',
      },
    ]);
    setDraft('');
    pinnedRef.current = true;

    // Tokens can arrive faster than frames; render at most once per frame.
    let pending = '';
    let frame = 0;
    const flush = () => {
      cancelAnimationFrame(frame);
      frame = 0;
      if (!pending) return;
      const chunk = pending;
      pending = '';
      patch(id, (item) => ({ answer: item.answer + chunk }));
    };

    streamRef.current = streamChat(
      repoId,
      {
        question,
        history,
        context_page: activeContext.page ?? null,
        context_file: activeContext.file ?? null,
        context_symbol: activeContext.symbol ?? null,
      },
      {
        onStatus: (status) => status && patch(id, { status }),
        onCitations: (citations) => patch(id, { citations }),
        onToken: (token) => {
          pending += token;
          if (!frame) frame = requestAnimationFrame(flush);
        },
        onDone: (result) => {
          flush();
          patch(id, (item) => ({
            state: 'done',
            answer: item.answer || result.answer || '',
            model: result.model_used,
            elapsedMs: result.processing_time_ms,
          }));
          void loadSaved();
        },
        onError: (error) => {
          flush();
          patch(id, { state: 'error', error });
        },
      },
    );
  };

  const stop = () => {
    streamRef.current?.abort();
    setExchanges((items) =>
      items.map((item) => (item.state === 'streaming' ? { ...item, state: 'stopped' } : item)),
    );
  };

  const startOver = () => {
    streamRef.current?.abort();
    setExchanges([]);
    inputRef.current?.focus();
  };

  const openSaved = (question: QuestionResponse) => {
    streamRef.current?.abort();
    pinnedRef.current = false;
    scrollRef.current?.scrollTo({ top: 0 });
    setExchanges([
      {
        id: nextId++,
        question: question.question,
        answer: question.answer ?? '',
        citations: question.sources.map(citationFromSource),
        state: 'done',
        status: '',
        model: question.model_used,
        elapsedMs: question.processing_time_ms,
      },
    ]);
  };

  if (!open) return null;

  return (
    <section aria-label="Copilot" className="flex h-full min-w-0 flex-col bg-surface">
      <header className="border-b border-line px-3 pb-2.5 pt-2">
        <div className="flex items-center gap-1">
          <h2 className="flex-1 text-[14px] font-semibold">Copilot</h2>
          <button
            type="button"
            className="icon-btn"
            aria-label="New conversation"
            title="New conversation"
            disabled={exchanges.length === 0}
            onClick={startOver}
          >
            <SquarePen size={15} />
          </button>
          <button type="button" className="icon-btn" aria-label="Close Copilot" onClick={onClose}>
            <X size={16} />
          </button>
        </div>
        <div className="mt-1 flex items-center gap-1.5">
          <span
            className={`pill max-w-full ${activeContext.kind === 'overview' ? '' : 'pill-accent'}`}
            title={activeContext.file ?? activeContext.page ?? `All of ${repoName}`}
          >
            <span className="truncate">Context: {activeContext.label}</span>
            {activeContext.kind !== 'overview' && (
              <button
                type="button"
                className="-mr-1 rounded-full p-0.5 hover:text-ink"
                aria-label="Use the whole repository instead"
                title="Use the whole repository instead"
                onClick={() => setUseContext(false)}
              >
                <X size={12} />
              </button>
            )}
          </span>
        </div>
        {saved.length > 0 && (
          <select
            className="field mt-2.5 !h-8 !text-xs"
            aria-label="Open a saved question"
            value=""
            onChange={(event) => {
              const question = saved.find(
                (item) => String(item.question_id) === event.target.value,
              );
              if (question) openSaved(question);
            }}
          >
            <option value="">Saved questions ({saved.length})</option>
            {saved.map((question) => (
              <option key={question.question_id} value={question.question_id}>
                {question.question}
              </option>
            ))}
          </select>
        )}
      </header>

      <div
        ref={scrollRef}
        className="min-h-0 flex-1 overflow-y-auto px-4 py-4"
        onScroll={(event) => {
          const { scrollTop, scrollHeight, clientHeight } = event.currentTarget;
          pinnedRef.current = scrollHeight - scrollTop - clientHeight < 48;
        }}
      >
        {exchanges.length === 0 ? (
          <div>
            <p className="text-[15px] font-medium">Ask about {repoName}</p>
            <p className="mt-1.5 text-[13.5px] leading-relaxed text-ink-2">
              {generative
                ? 'Answers are written from retrieved code and link to the lines they rely on.'
                : 'No language model is configured, so answers are assembled directly from the matching code.'}
            </p>
            <ul className="mt-4 grid gap-1.5">
              {starterPrompts(activeContext).map((prompt) => (
                <li key={prompt}>
                  <button
                    type="button"
                    className="w-full rounded-md border border-line px-3 py-2 text-left text-[13.5px] text-ink-2 transition-colors hover:border-line-strong hover:bg-raised hover:text-ink"
                    onClick={() => ask(prompt)}
                  >
                    {prompt}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <ol className="grid grid-cols-1 gap-8">
            {exchanges.map((item) => (
              <li key={item.id} className="min-w-0">
                <p className="ml-auto w-fit max-w-[90%] whitespace-pre-wrap break-words rounded-lg bg-raised px-3 py-2 text-[14px]">
                  {item.question}
                </p>
                <div className="mt-4">
                  {item.answer && (
                    <CitedMarkdown className="prose-chat" onInspect={onInspect}>
                      {item.answer}
                    </CitedMarkdown>
                  )}
                  {item.state === 'streaming' && (
                    <p
                      role="status"
                      className="mt-2 flex items-center gap-2 text-[13px] text-ink-2"
                    >
                      <Loader2 size={14} className="animate-spin" aria-hidden="true" />
                      {item.answer ? 'Writing the answer' : item.status}
                    </p>
                  )}
                  {item.state === 'stopped' && (
                    <p className="mt-2 text-[13px] text-ink-3">You stopped this answer.</p>
                  )}
                  {item.state === 'error' && (
                    <div
                      role="alert"
                      className="mt-2 rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-[13px]"
                    >
                      <p>{item.error}</p>
                      <button
                        type="button"
                        className="btn btn-sm mt-2"
                        disabled={streaming}
                        onClick={() => {
                          setExchanges((items) => items.filter((other) => other.id !== item.id));
                          ask(item.question);
                        }}
                      >
                        Ask again
                      </button>
                    </div>
                  )}
                  {item.state === 'done' && !item.answer && (
                    <p className="text-[13px] text-ink-2">
                      The index has no evidence for this question. Try naming a file or symbol.
                    </p>
                  )}
                </div>
                {item.citations.length > 0 && (
                  <Evidence citations={item.citations} onInspect={onInspect} onToast={onToast} />
                )}
                {item.state === 'done' && item.model && (
                  <p className="mt-2 text-xs text-ink-3">
                    {item.model}
                    {item.elapsedMs ? `, ${(item.elapsedMs / 1000).toFixed(1)} s` : ''}
                  </p>
                )}
              </li>
            ))}
          </ol>
        )}
      </div>

      <form
        className="border-t border-line p-3"
        onSubmit={(event) => {
          event.preventDefault();
          ask(draft);
        }}
      >
        <div className="flex items-end gap-2 rounded-lg border border-line-strong bg-inset p-1.5 pl-3 focus-within:border-accent">
          <textarea
            ref={inputRef}
            className="field-sizing-content max-h-40 min-h-8 min-w-0 flex-1 resize-none bg-transparent py-1.5 text-[14px] leading-5 outline-none"
            rows={1}
            placeholder={
              activeContext.kind === 'overview'
                ? 'Ask about the code'
                : `Ask about ${baseName(activeContext.label)}`
            }
            aria-label="Question"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                ask(draft);
              }
            }}
          />
          {streaming ? (
            <button type="button" className="btn !w-8 !px-0" aria-label="Stop" onClick={stop}>
              <Square size={13} fill="currentColor" />
            </button>
          ) : (
            <button
              type="submit"
              className="btn btn-accent !w-8 !px-0"
              aria-label="Ask"
              disabled={draft.trim().length < 3}
            >
              <ArrowUp size={16} />
            </button>
          )}
        </div>
      </form>
    </section>
  );
}
