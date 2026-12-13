"""Run the offline RepoLens citation-accuracy benchmark and enforce CI quality gates.

Usage:
    python -m eval.run_eval --repos-dir .cache --mode both
    python -m eval.run_eval --repos-dir .cache/eval_repos --clone-missing --mode both \
        --min-file-at-1 0.70 --min-span-at-1 0.60 --min-validity 0.99
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from eval.metrics import evaluate_predictions, render_markdown_report
from eval.verify_dataset import ensure_repo_checkout, load_dataset


def _candidate_to_dict(candidate: Any) -> Dict[str, Any]:
    if isinstance(candidate, dict):
        return {
            "file_path": candidate.get("file_path"),
            "line_start": candidate.get("line_start"),
            "line_end": candidate.get("line_end"),
            "score": float(candidate.get("score", 0.0)),
            "symbol_name": candidate.get("symbol_name") or candidate.get("symbol"),
            "chunk_type": candidate.get("chunk_type", "block"),
            "verified": bool(candidate.get("verified", True)),
            "evidence_type": candidate.get("evidence_type", "verified_span"),
        }
    return {
        "file_path": getattr(candidate, "file_path", None),
        "line_start": getattr(candidate, "line_start", None),
        "line_end": getattr(candidate, "line_end", None),
        "score": float(getattr(candidate, "score", 0.0)),
        "symbol_name": getattr(candidate, "symbol_name", None),
        "chunk_type": getattr(candidate, "chunk_type", "block"),
        "verified": bool(getattr(candidate, "verified", True)),
        "evidence_type": getattr(candidate, "evidence_type", "verified_span"),
    }


def _evaluate_retriever_mode(
    mode_name: str,
    build_retriever: Callable[[Path], Any],
    dataset: Dict[str, Any],
    repo_paths: Dict[str, Path],
    repos_dir: Path,
    top_k: int,
) -> Dict[str, Any]:
    started = time.perf_counter()
    retrievers: Dict[str, Any] = {}
    for repo_name, repo_dir in repo_paths.items():
        retrievers[repo_name] = build_retriever(repo_dir)
    index_seconds = time.perf_counter() - started

    query_started = time.perf_counter()
    predictions_by_id: Dict[str, List[Dict[str, Any]]] = {}
    for item in dataset.get("questions", []):
        qid = item["id"]
        repo = item["repo"]
        retriever = retrievers[repo]
        candidates = retriever.search(item["question"], top_k=top_k)
        predictions_by_id[qid] = [_candidate_to_dict(c) for c in candidates]
    query_seconds = time.perf_counter() - query_started

    metrics = evaluate_predictions(
        dataset=dataset,
        predictions_by_id=predictions_by_id,
        repos_dir=repos_dir,
    )
    metrics["mode"] = mode_name
    metrics["top_k"] = top_k
    metrics["timing_seconds"] = {
        "indexing": round(index_seconds, 3),
        "querying": round(query_seconds, 3),
        "total": round(index_seconds + query_seconds, 3),
    }
    return metrics


def check_thresholds(
    evidence_metrics: Dict[str, Any],
    *,
    min_file_at_1: float,
    min_span_at_1: float,
    min_validity: float,
) -> List[str]:
    """Return a list of threshold violation messages (empty if all pass)."""
    overall = evidence_metrics.get("overall", {})
    violations: List[str] = []

    file_at_1 = float(overall.get("file_at_1", 0.0))
    span_at_1 = float(overall.get("span_hit_at_1", 0.0))
    validity = float(overall.get("citation_validity_rate", 0.0))

    if file_at_1 < min_file_at_1:
        violations.append(
            f"EvidenceRetriever File@1 {file_at_1:.4f} < min_file_at_1 {min_file_at_1:.4f}"
        )
    if span_at_1 < min_span_at_1:
        violations.append(
            f"EvidenceRetriever Span-Hit@1 {span_at_1:.4f} < min_span_at_1 {min_span_at_1:.4f}"
        )
    if validity < min_validity:
        violations.append(
            f"EvidenceRetriever Citation Validity {validity:.4f} < min_validity {min_validity:.4f}"
        )
    return violations


def run_benchmark(
    dataset_path: str | Path,
    repos_dir: str | Path,
    *,
    clone_missing: bool = False,
    mode: str = "both",
    top_k: int = 5,
    min_file_at_1: float = 0.70,
    min_span_at_1: float = 0.60,
    min_validity: float = 0.99,
) -> tuple[Dict[str, Any], List[str]]:
    """Run requested retriever mode(s) over the pinned benchmark dataset."""
    from app.services.retrieval import BaselineChunkRetriever, EvidenceRetriever

    dataset = load_dataset(dataset_path)
    repos_root = Path(repos_dir)
    repositories = dataset.get("repositories", {})

    repo_paths: Dict[str, Path] = {}
    for repo_name, meta in repositories.items():
        repo_paths[repo_name] = ensure_repo_checkout(
            repo_name, meta, repos_root, clone_missing=clone_missing
        )

    modes_to_run: List[str]
    if mode == "both":
        modes_to_run = ["baseline", "evidence"]
    elif mode in ("baseline", "evidence"):
        modes_to_run = [mode]
    else:
        raise ValueError(f"Unsupported mode: {mode!r}")

    mode_results: Dict[str, Dict[str, Any]] = {}
    for active_mode in modes_to_run:
        if active_mode == "baseline":
            builder = lambda p: BaselineChunkRetriever.from_directory(p)
        else:
            builder = lambda p: EvidenceRetriever.from_directory(p, use_embeddings=False)
        mode_results[active_mode] = _evaluate_retriever_mode(
            mode_name=active_mode,
            build_retriever=builder,
            dataset=dataset,
            repo_paths=repo_paths,
            repos_dir=repos_root,
            top_k=top_k,
        )

    violations: List[str] = []
    if "evidence" in mode_results:
        violations = check_thresholds(
            mode_results["evidence"],
            min_file_at_1=min_file_at_1,
            min_span_at_1=min_span_at_1,
            min_validity=min_validity,
        )

    combined: Dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset": str(dataset_path),
        "top_k": top_k,
        "repositories": repositories,
        "thresholds": {
            "min_file_at_1": min_file_at_1,
            "min_span_at_1": min_span_at_1,
            "min_validity": min_validity,
        },
        "threshold_passed": len(violations) == 0,
        "threshold_violations": violations,
        "modes": mode_results,
    }
    return combined, violations


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run RepoLens citation-accuracy evaluation (Baseline vs EvidenceRetriever)."
    )
    parser.add_argument(
        "--dataset",
        default="eval/dataset.json",
        help="Path to benchmark dataset JSON (default: eval/dataset.json)",
    )
    parser.add_argument(
        "--repos-dir",
        default=".cache",
        help="Directory containing pinned repository clones (default: .cache)",
    )
    parser.add_argument(
        "--clone-missing",
        action="store_true",
        help="Clone any missing pinned repositories into --repos-dir before evaluating",
    )
    parser.add_argument(
        "--mode",
        choices=("both", "baseline", "evidence"),
        default="both",
        help="Which retriever(s) to evaluate (default: both)",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=5,
        help="Number of top candidates to retrieve per question (default: 5)",
    )
    parser.add_argument(
        "--output",
        default="eval/results.json",
        help="Path to write structured JSON results (default: eval/results.json)",
    )
    parser.add_argument(
        "--markdown",
        default="eval/RESULTS.md",
        help="Path to write Markdown comparison report (default: eval/RESULTS.md)",
    )
    parser.add_argument(
        "--min-file-at-1",
        type=float,
        default=0.70,
        help="Minimum File@1 threshold for EvidenceRetriever (default: 0.70)",
    )
    parser.add_argument(
        "--min-span-at-1",
        type=float,
        default=0.60,
        help="Minimum Span-Hit@1 threshold for EvidenceRetriever (default: 0.60)",
    )
    parser.add_argument(
        "--min-validity",
        type=float,
        default=0.99,
        help="Minimum Citation Validity threshold for EvidenceRetriever (default: 0.99)",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        results, violations = run_benchmark(
            dataset_path=args.dataset,
            repos_dir=args.repos_dir,
            clone_missing=args.clone_missing,
            mode=args.mode,
            top_k=args.top_k,
            min_file_at_1=args.min_file_at_1,
            min_span_at_1=args.min_span_at_1,
            min_validity=args.min_validity,
        )
    except Exception as exc:
        print(f"ERROR: evaluation failed: {exc}", file=sys.stderr)
        return 1

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")

    markdown_text = render_markdown_report(results)
    if args.markdown:
        md_path = Path(args.markdown)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(markdown_text, encoding="utf-8")

    for mode_name, mode_res in results["modes"].items():
        ov = mode_res["overall"]
        t = mode_res["timing_seconds"]["total"]
        print(
            f"[{mode_name}] N={ov['total_questions']} "
            f"File@1={ov['file_at_1']:.3f} "
            f"Span-Hit@1={ov['span_hit_at_1']:.3f} "
            f"Exact@1={ov['exact_span_at_1']:.3f} "
            f"IoU@1={ov['mean_line_iou_at_1']:.3f} "
            f"MRR={ov['mrr']:.3f} "
            f"Recall@5={ov['recall_at_5']:.3f} "
            f"Validity={ov['citation_validity_rate']:.3f} "
            f"({t:.2f}s)"
        )

    if violations:
        print("THRESHOLD GATE FAILED:", file=sys.stderr)
        for v in violations:
            print(f"  - {v}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
