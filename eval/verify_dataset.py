"""Verify the pinned citation-accuracy benchmark dataset against local clones.

Usage:
    python -m eval.verify_dataset --dataset eval/dataset.json --repos-dir .cache
    python -m eval.verify_dataset --repos-dir .cache/eval_repos --clone-missing
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

VALID_CATEGORIES = frozenset(
    {"behavior", "symbol", "config", "error_handling", "lifecycle"}
)
VALID_DIFFICULTIES = frozenset({"easy", "medium", "hard"})
MIN_QUESTIONS = 50
MIN_REPOS = 3


@dataclass
class VerificationReport:
    """Result of validating a dataset against pinned repository checkouts."""

    total_questions: int = 0
    total_spans: int = 0
    repositories_checked: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0


def load_dataset(dataset_path: str | Path) -> Dict[str, Any]:
    """Load and parse a benchmark dataset JSON file."""
    path = Path(dataset_path)
    if not path.is_file():
        raise FileNotFoundError(f"Dataset file not found: {path}")
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("Dataset root must be a JSON object")
    return data


def get_git_head_sha(repo_dir: Path) -> str:
    """Return the full HEAD commit SHA for a local git repository."""
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"git rev-parse HEAD failed in {repo_dir}: {detail}")
    return proc.stdout.strip()


def ensure_repo_checkout(
    repo_name: str,
    repo_meta: Dict[str, Any],
    repos_dir: Path,
    clone_missing: bool = False,
) -> Path:
    """Ensure a pinned repository exists locally, optionally cloning if missing."""
    repos_dir.mkdir(parents=True, exist_ok=True)
    repo_dir = repos_dir / repo_name
    repo_url = repo_meta.get("repo_url")
    tag = repo_meta.get("tag")
    expected_sha = repo_meta.get("commit_sha")

    if not repo_dir.exists():
        if not clone_missing:
            raise FileNotFoundError(
                f"Repository '{repo_name}' not found at {repo_dir} "
                "(pass --clone-missing to fetch pinned clones)"
            )
        if not repo_url:
            raise ValueError(f"Repository '{repo_name}' missing repo_url in metadata")

        clone_cmd = ["git", "clone", "--depth", "1"]
        if tag:
            clone_cmd.extend(["--branch", str(tag)])
        clone_cmd.extend([str(repo_url), str(repo_dir)])
        proc = subprocess.run(clone_cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            # Fallback to full clone + explicit checkout if shallow tag clone fails
            fallback = subprocess.run(
                ["git", "clone", str(repo_url), str(repo_dir)],
                capture_output=True,
                text=True,
                check=False,
            )
            if fallback.returncode != 0:
                detail = (fallback.stderr or fallback.stdout).strip()
                raise RuntimeError(f"Failed to clone {repo_name} from {repo_url}: {detail}")

        if expected_sha:
            current_sha = get_git_head_sha(repo_dir)
            if current_sha != expected_sha:
                checkout = subprocess.run(
                    ["git", "-C", str(repo_dir), "checkout", str(expected_sha)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if checkout.returncode != 0:
                    subprocess.run(
                        ["git", "-C", str(repo_dir), "fetch", "--unshallow"],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    checkout = subprocess.run(
                        ["git", "-C", str(repo_dir), "checkout", str(expected_sha)],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    if checkout.returncode != 0:
                        detail = (checkout.stderr or checkout.stdout).strip()
                        raise RuntimeError(
                            f"Failed to checkout pinned commit {expected_sha} for {repo_name}: {detail}"
                        )

    return repo_dir


def verify_dataset(
    dataset: Dict[str, Any],
    repos_dir: str | Path,
    *,
    clone_missing: bool = False,
    min_questions: int = MIN_QUESTIONS,
    min_repos: int = MIN_REPOS,
    check_git_sha: bool = True,
) -> VerificationReport:
    """Validate dataset schema, pinned repo SHAs, file paths, line ranges, and anchors."""
    report = VerificationReport()
    repos_root = Path(repos_dir)

    repositories = dataset.get("repositories")
    questions = dataset.get("questions")

    if not isinstance(repositories, dict) or not repositories:
        report.errors.append("Dataset must define a non-empty 'repositories' mapping")
        return report

    if not isinstance(questions, list) or not questions:
        report.errors.append("Dataset must define a non-empty 'questions' list")
        return report

    report.total_questions = len(questions)

    if len(repositories) < min_repos:
        report.errors.append(
            f"Dataset defines {len(repositories)} repositories; minimum required is {min_repos}"
        )

    if len(questions) < min_questions:
        report.errors.append(
            f"Dataset defines {len(questions)} questions; minimum required is {min_questions}"
        )

    # 1. Verify pinned repository metadata and local checkouts
    repo_paths: Dict[str, Path] = {}
    for repo_name, meta in repositories.items():
        if not isinstance(meta, dict):
            report.errors.append(f"Repository '{repo_name}' metadata must be an object")
            continue
        for req_key in ("repo_url", "tag", "commit_sha"):
            val = meta.get(req_key)
            if not isinstance(val, str) or not val.strip():
                report.errors.append(
                    f"Repository '{repo_name}' missing non-empty '{req_key}'"
                )

        try:
            repo_dir = ensure_repo_checkout(
                repo_name, meta, repos_root, clone_missing=clone_missing
            )
            repo_paths[repo_name] = repo_dir
            report.repositories_checked.append(repo_name)
        except Exception as exc:
            report.errors.append(str(exc))
            continue

        expected_sha = meta.get("commit_sha")
        if check_git_sha and isinstance(expected_sha, str) and expected_sha.strip():
            try:
                actual_sha = get_git_head_sha(repo_dir)
                if actual_sha != expected_sha.strip():
                    report.errors.append(
                        f"Repository '{repo_name}' at {repo_dir} has HEAD {actual_sha}, "
                        f"expected pinned commit_sha {expected_sha.strip()}"
                    )
            except Exception as exc:
                report.errors.append(str(exc))

    # 2. Verify questions and every ground-truth span
    seen_ids: set[str] = set()
    repos_referenced: set[str] = set()
    file_line_cache: Dict[Path, List[str]] = {}

    for idx, item in enumerate(questions):
        prefix = f"questions[{idx}]"
        if not isinstance(item, dict):
            report.errors.append(f"{prefix}: entry must be an object")
            continue

        qid = item.get("id")
        if not isinstance(qid, str) or not qid.strip():
            report.errors.append(f"{prefix}: missing non-empty string 'id'")
            qid_label = prefix
        else:
            qid_label = qid
            if qid in seen_ids:
                report.errors.append(f"{qid}: duplicate question id")
            seen_ids.add(qid)

        repo_name = item.get("repo")
        if not isinstance(repo_name, str) or repo_name not in repositories:
            report.errors.append(
                f"{qid_label}: unknown or missing 'repo' ({repo_name!r})"
            )
        else:
            repos_referenced.add(repo_name)

        qtext = item.get("question")
        if not isinstance(qtext, str) or not qtext.strip():
            report.errors.append(f"{qid_label}: missing non-empty 'question'")

        category = item.get("category")
        if category not in VALID_CATEGORIES:
            report.errors.append(
                f"{qid_label}: invalid category {category!r} "
                f"(expected one of {sorted(VALID_CATEGORIES)})"
            )

        difficulty = item.get("difficulty")
        if difficulty not in VALID_DIFFICULTIES:
            report.errors.append(
                f"{qid_label}: invalid difficulty {difficulty!r} "
                f"(expected one of {sorted(VALID_DIFFICULTIES)})"
            )

        gt_list = item.get("ground_truth")
        if not isinstance(gt_list, list) or not gt_list:
            report.errors.append(f"{qid_label}: 'ground_truth' must be a non-empty list")
            continue

        repo_dir = repo_paths.get(repo_name) if isinstance(repo_name, str) else None

        for s_idx, span in enumerate(gt_list):
            report.total_spans += 1
            span_label = f"{qid_label}.ground_truth[{s_idx}]"
            if not isinstance(span, dict):
                report.errors.append(f"{span_label}: span must be an object")
                continue

            file_path = span.get("file_path")
            line_start = span.get("line_start")
            line_end = span.get("line_end")
            symbol = span.get("symbol")
            anchor = span.get("expected_snippet_anchor")

            if not isinstance(file_path, str) or not file_path.strip():
                report.errors.append(f"{span_label}: missing non-empty 'file_path'")
                continue
            if "\\" in file_path or file_path.startswith("/") or ".." in Path(file_path).parts:
                report.errors.append(
                    f"{span_label}: file_path {file_path!r} must be a relative POSIX path"
                )
                continue

            if not isinstance(line_start, int) or isinstance(line_start, bool):
                report.errors.append(f"{span_label}: 'line_start' must be an int")
                continue
            if not isinstance(line_end, int) or isinstance(line_end, bool):
                report.errors.append(f"{span_label}: 'line_end' must be an int")
                continue
            if not isinstance(symbol, str) or not symbol.strip():
                report.errors.append(f"{span_label}: missing non-empty 'symbol'")
            if not isinstance(anchor, str) or not anchor.strip():
                report.errors.append(
                    f"{span_label}: missing non-empty 'expected_snippet_anchor'"
                )
                continue

            if repo_dir is None:
                continue

            target_file = repo_dir / file_path
            if not target_file.is_file():
                report.errors.append(
                    f"{span_label}: file does not exist at {target_file}"
                )
                continue

            lines = file_line_cache.get(target_file)
            if lines is None:
                lines = target_file.read_text(encoding="utf-8", errors="replace").splitlines()
                file_line_cache[target_file] = lines

            line_count = len(lines)
            if not (1 <= line_start <= line_end <= line_count):
                report.errors.append(
                    f"{span_label}: invalid line range [{line_start}, {line_end}] "
                    f"for {file_path} (file has {line_count} lines)"
                )
                continue

            sliced_text = "\n".join(lines[line_start - 1 : line_end])
            if anchor not in sliced_text:
                report.errors.append(
                    f"{span_label}: expected_snippet_anchor {anchor!r} not found "
                    f"within {file_path}:{line_start}-{line_end}"
                )

    if len(repos_referenced) < min_repos:
        report.errors.append(
            f"Questions cover only {len(repos_referenced)} repositories "
            f"({sorted(repos_referenced)}); minimum required is {min_repos}"
        )

    return report


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Verify RepoLens citation-accuracy benchmark dataset against pinned repositories."
    )
    parser.add_argument(
        "--dataset",
        default="eval/dataset.json",
        help="Path to benchmark dataset JSON (default: eval/dataset.json)",
    )
    parser.add_argument(
        "--repos-dir",
        default=".cache",
        help="Directory containing local pinned repository clones (default: .cache)",
    )
    parser.add_argument(
        "--clone-missing",
        action="store_true",
        help="Clone any missing pinned repositories into --repos-dir before verifying",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        dataset = load_dataset(args.dataset)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    report = verify_dataset(
        dataset,
        repos_dir=args.repos_dir,
        clone_missing=args.clone_missing,
    )

    if report.ok:
        print(
            f"OK: verified {report.total_questions} questions "
            f"({report.total_spans} ground-truth spans) across "
            f"{len(report.repositories_checked)} pinned repos: "
            f"{', '.join(report.repositories_checked)}"
        )
        return 0

    print(
        f"FAILED: dataset verification found {len(report.errors)} error(s):",
        file=sys.stderr,
    )
    for err in report.errors:
        print(f"  - {err}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
