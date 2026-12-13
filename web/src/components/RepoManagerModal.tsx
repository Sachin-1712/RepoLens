import { useEffect, useRef, useState } from 'react';
import { Loader2, Lock, Plus, RefreshCw, Trash2, X } from 'lucide-react';
import type { RepositoryItem } from '../types/api';
import {
  ApiError,
  createRepository,
  deleteRepository,
  errorMessage,
  plural,
  syncRepository,
} from '../lib/api';
import { StatusDot } from './TopBar';

/** Accepts a GitHub URL or `owner/repo`; returns the canonical https URL or null. */
export function normalizeRepoUrl(input: string): string | null {
  const match =
    /^(?:(?:https?:\/\/)?(?:www\.)?github\.com\/|git@github\.com:)?([\w-]+)\/([\w.-]+?)(?:\.git)?\/?$/i.exec(
      input.trim(),
    );
  return match ? `https://github.com/${match[1]}/${match[2]}` : null;
}

interface RepoManagerModalProps {
  repos: RepositoryItem[];
  activeRepoId: number | null;
  readOnly: boolean;
  onSelect: (repoId: number) => void;
  /** Refetch the list; resolves once it is up to date. */
  onRefresh: () => Promise<void>;
  onToast: (message: string, tone?: 'ok' | 'error') => void;
  onClose: () => void;
}

export function RepoManagerModal({
  repos,
  activeRepoId,
  readOnly,
  onSelect,
  onRefresh,
  onToast,
  onClose,
}: RepoManagerModalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [source, setSource] = useState('');
  const [branch, setBranch] = useState('main');
  const [adding, setAdding] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);
  const [busy, setBusy] = useState<{ id: number; action: 'sync' | 'delete' } | null>(null);
  const [confirming, setConfirming] = useState<number | null>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (dialog && !dialog.open) {
      dialog.showModal();
      // showModal focuses the close button; adding a repository is the likelier next step.
      dialog.querySelector<HTMLInputElement>('form input')?.focus();
    }
    return () => dialog?.close();
  }, []);

  const add = async () => {
    const url = normalizeRepoUrl(source);
    if (!url) {
      setAddError('Enter a GitHub URL, or a name like pallets/flask.');
      return;
    }
    setAdding(true);
    setAddError(null);
    try {
      const created = await createRepository({ repo_url: url, branch: branch.trim() || 'main' });
      await onRefresh();
      setSource('');
      if (created.status === 'ready') {
        onToast(`${created.name} is ready`);
        onSelect(created.id);
        onClose();
      } else {
        onToast(`${created.name} is being indexed`);
      }
    } catch (error) {
      const existing =
        error instanceof ApiError && error.status === 409
          ? (error.detail as { repository_id?: number } | null)?.repository_id
          : undefined;
      if (existing) {
        onToast('That repository is already indexed');
        onSelect(existing);
        onClose();
      } else {
        setAddError(errorMessage(error));
      }
    } finally {
      setAdding(false);
    }
  };

  const sync = async (repo: RepositoryItem) => {
    setBusy({ id: repo.id, action: 'sync' });
    try {
      const result = await syncRepository(repo.id);
      await onRefresh();
      onToast(
        result.job_id
          ? `${repo.name}: sync started`
          : result.reindexed
            ? `${repo.name}: ${result.changed_files} changed, ${result.added_files} added, ${result.deleted_files} removed`
            : `${repo.name} is already up to date`,
      );
    } catch (error) {
      onToast(`Could not sync ${repo.name}. ${errorMessage(error)}`, 'error');
    } finally {
      setBusy(null);
    }
  };

  const remove = async (repo: RepositoryItem) => {
    setBusy({ id: repo.id, action: 'delete' });
    try {
      await deleteRepository(repo.id);
      await onRefresh();
      onToast(`${repo.name} was deleted from this workspace`);
    } catch (error) {
      onToast(`Could not delete ${repo.name}. ${errorMessage(error)}`, 'error');
    } finally {
      setBusy(null);
      setConfirming(null);
    }
  };

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="repo-manager-title"
      className="fixed inset-0 h-full w-full overflow-y-auto bg-transparent"
      onCancel={(event) => {
        event.preventDefault();
        // Keep the first Esc for backing out of a pending delete.
        if (confirming !== null) setConfirming(null);
        else onClose();
      }}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="anim-rise mx-auto my-[8vh] w-[min(680px,calc(100vw-24px))] rounded-xl border border-line-strong bg-surface text-ink shadow-float">
        <header className="flex items-center justify-between border-b border-line py-3 pl-5 pr-3">
          <h2 id="repo-manager-title" className="text-[16px] font-semibold tracking-tight">
            Repositories
          </h2>
          <button type="button" className="icon-btn" aria-label="Close" onClick={onClose}>
            <X size={17} />
          </button>
        </header>

        {readOnly ? (
          <p className="flex items-center gap-2.5 border-b border-line px-5 py-3.5 text-[13.5px] text-ink-2">
            <Lock size={15} className="flex-none" aria-hidden="true" />
            This deployment is read-only. You can switch repositories, but not add, sync or delete
            them.
          </p>
        ) : (
          <form
            className="border-b border-line px-5 py-4"
            onSubmit={(event) => {
              event.preventDefault();
              void add();
            }}
          >
            <div className="flex flex-wrap items-end gap-2">
              <label className="min-w-0 flex-[1_1_260px]">
                <span className="mb-1 block text-[13px] text-ink-2">GitHub repository</span>
                <input
                  className="field font-mono"
                  placeholder="owner/repo"
                  value={source}
                  disabled={adding}
                  aria-invalid={addError !== null}
                  aria-describedby={addError ? 'repo-add-error' : undefined}
                  onChange={(event) => {
                    setSource(event.target.value);
                    setAddError(null);
                  }}
                />
              </label>
              <label className="w-28">
                <span className="mb-1 block text-[13px] text-ink-2">Branch</span>
                <input
                  className="field font-mono"
                  value={branch}
                  disabled={adding}
                  onChange={(event) => setBranch(event.target.value)}
                />
              </label>
              <button
                type="submit"
                className="btn btn-accent !h-[34px]"
                disabled={adding || !source.trim()}
              >
                {adding ? (
                  <Loader2 size={15} className="animate-spin" aria-hidden="true" />
                ) : (
                  <Plus size={15} aria-hidden="true" />
                )}
                {adding ? 'Adding' : 'Add repository'}
              </button>
            </div>
            {adding && (
              <p role="status" className="mt-2.5 text-[13px] text-ink-2">
                Cloning and indexing. Large repositories can take a minute or two.
              </p>
            )}
            {addError && (
              <p id="repo-add-error" role="alert" className="mt-2.5 text-[13px] text-danger">
                {addError}
              </p>
            )}
          </form>
        )}

        {repos.length === 0 ? (
          <p className="px-5 py-8 text-[13.5px] text-ink-2">No repositories yet.</p>
        ) : (
          <ul className="divide-y divide-line">
            {repos.map((repo) => {
              const active = repo.id === activeRepoId;
              const working = busy?.id === repo.id ? busy.action : null;
              return (
                <li key={repo.id} className="flex flex-wrap items-center gap-x-4 gap-y-2.5 px-5 py-3.5">
                  <StatusDot status={repo.status} />
                  <div className="min-w-0 flex-[1_1_220px]">
                    <p className="flex items-center gap-2 font-medium">
                      <span className="truncate">{repo.name}</span>
                      {active && <span className="pill pill-accent">Open</span>}
                      {repo.status !== 'ready' && <span className="pill">{repo.status}</span>}
                    </p>
                    <p className="truncate text-xs text-ink-3">
                      <span className="font-mono">
                        {repo.branch}
                        {repo.commit_sha && ` @${repo.commit_sha.slice(0, 7)}`}
                      </span>
                      {', '}
                      {plural(repo.total_files, 'file')}, {plural(repo.total_lines, 'line')}
                    </p>
                  </div>

                  {confirming === repo.id ? (
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-[13px]">Delete its index and saved questions?</span>
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        disabled={busy !== null}
                        onClick={() => void remove(repo)}
                      >
                        {working === 'delete' ? 'Deleting' : 'Delete'}
                      </button>
                      <button
                        autoFocus
                        type="button"
                        className="btn btn-sm"
                        disabled={busy !== null}
                        onClick={() => setConfirming(null)}
                      >
                        Keep
                      </button>
                    </div>
                  ) : (
                    <div className="flex items-center gap-1">
                      {!active && (
                        <button
                          type="button"
                          className="btn btn-sm"
                          disabled={repo.status !== 'ready'}
                          onClick={() => {
                            onSelect(repo.id);
                            onClose();
                          }}
                        >
                          Open
                        </button>
                      )}
                      {!readOnly && (
                        <>
                          <button
                            type="button"
                            className="btn btn-sm"
                            disabled={busy !== null}
                            onClick={() => void sync(repo)}
                          >
                            <RefreshCw
                              size={13}
                              className={working === 'sync' ? 'animate-spin' : ''}
                              aria-hidden="true"
                            />
                            {working === 'sync' ? 'Syncing' : 'Sync'}
                          </button>
                          <button
                            type="button"
                            className="icon-btn hover:!text-danger"
                            aria-label={`Delete ${repo.name}`}
                            title="Delete"
                            disabled={busy !== null}
                            onClick={() => setConfirming(repo.id)}
                          >
                            <Trash2 size={15} />
                          </button>
                        </>
                      )}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </dialog>
  );
}
