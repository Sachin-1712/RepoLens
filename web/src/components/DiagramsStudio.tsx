import { useEffect, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import { Boxes, Network, Workflow } from 'lucide-react';
import { ArchitectureGraph } from './ArchitectureGraph';
import { ClassDiagramView } from './ClassDiagramView';
import { StudioStyles } from './MermaidCanvas';
import { SequenceDiagramView } from './SequenceDiagramView';

type StudioTab = 'architecture' | 'class' | 'sequence';

const TABS = [
  {
    id: 'architecture',
    label: 'Architecture Flow',
    icon: Network,
    blurb: 'Which modules import which. Every edge is an import statement you can open.',
  },
  {
    id: 'class',
    label: 'Class Hierarchy',
    icon: Boxes,
    blurb: 'Inheritance and composition between classes, with each method linked to its source.',
  },
  {
    id: 'sequence',
    label: 'Sequence Trace',
    icon: Workflow,
    blurb: 'The calls a function makes, in order, followed through the repository.',
  },
] as const;

export function DiagramsStudio(props: {
  repoId: number;
  commitSha: string | null;
  initialTab?: 'architecture' | 'class' | 'sequence';
  initialSymbol?: string;
  onInspectSource: (path: string, start?: number, end?: number) => void;
}) {
  const { repoId, commitSha, initialTab, initialSymbol, onInspectSource } = props;
  const [tab, setTab] = useState<StudioTab>(initialTab ?? 'architecture');
  const tabList = useRef<HTMLDivElement>(null);

  // Tracing another symbol from the wiki must bring its tab forward again, even
  // when `initialTab` itself has not changed.
  useEffect(() => {
    if (initialTab) setTab(initialTab);
  }, [initialTab, initialSymbol]);

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const index = TABS.findIndex((item) => item.id === tab);
    let next: number;
    if (event.key === 'ArrowRight') next = (index + 1) % TABS.length;
    else if (event.key === 'ArrowLeft') next = (index + TABS.length - 1) % TABS.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = TABS.length - 1;
    else return;
    event.preventDefault();
    setTab(TABS[next].id);
    tabList.current?.querySelectorAll('button')[next]?.focus();
  };

  // A new repository or revision starts every view from clean state.
  const scope = `${repoId}@${commitSha ?? ''}`;

  return (
    <section
      className="rl-studio grid min-w-0 grid-cols-1 gap-4 px-4 pt-5 pb-12 sm:px-6"
      aria-label="Diagrams studio"
    >
      <StudioStyles />
      <h1 className="sr-only">Diagrams studio</h1>
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
        <div className="max-w-full overflow-x-auto p-0.5">
          <div
            ref={tabList}
            role="tablist"
            aria-label="Diagram type"
            className="rl-segment"
            onKeyDown={onKeyDown}
          >
            {TABS.map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                id={`studio-tab-${id}`}
                type="button"
                role="tab"
                aria-selected={tab === id}
                aria-controls="studio-panel"
                tabIndex={tab === id ? 0 : -1}
                onClick={() => setTab(id)}
              >
                <Icon size={14} aria-hidden /> {label}
              </button>
            ))}
          </div>
        </div>
        <p className="text-[13px] text-(--s-muted)">
          {TABS.find((item) => item.id === tab)?.blurb}
          {commitSha && (
            <>
              {' '}
              <span className="rl-mono text-xs whitespace-nowrap">@{commitSha.slice(0, 7)}</span>
            </>
          )}
        </p>
      </div>
      <div
        id="studio-panel"
        role="tabpanel"
        aria-labelledby={`studio-tab-${tab}`}
        className="min-w-0"
      >
        {tab === 'architecture' && (
          <ArchitectureGraph key={scope} repoId={repoId} onInspectSource={onInspectSource} />
        )}
        {tab === 'class' && (
          <ClassDiagramView key={scope} repoId={repoId} onInspectSource={onInspectSource} />
        )}
        {tab === 'sequence' && (
          <SequenceDiagramView
            key={scope}
            repoId={repoId}
            initialSymbol={initialSymbol}
            onInspectSource={onInspectSource}
          />
        )}
      </div>
    </section>
  );
}
