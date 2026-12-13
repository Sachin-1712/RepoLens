"""Pure evaluation metrics and Markdown report rendering for RepoLens citation benchmarks."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence


def normalize_posix_path(path: str) -> str:
    """Normalize a relative repository path to POSIX forward slashes."""
    normalized = str(path).strip().replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


def line_range_iou(
    pred_start: int,
    pred_end: int,
    gt_start: int,
    gt_end: int,
) -> float:
    """Compute inclusive 1-based line-range Intersection over Union (IoU)."""
    if (
        pred_start <= 0
        or pred_end < pred_start
        or gt_start <= 0
        or gt_end < gt_start
    ):
        return 0.0

    inter_start = max(pred_start, gt_start)
    inter_end = min(pred_end, gt_end)
    if inter_start > inter_end:
        return 0.0

    inter_len = inter_end - inter_start + 1
    pred_len = pred_end - pred_start + 1
    gt_len = gt_end - gt_start + 1
    union_len = pred_len + gt_len - inter_len
    if union_len <= 0:
        return 0.0
    return inter_len / union_len


def _extract_range(span: Dict[str, Any]) -> Optional[tuple[str, int, int]]:
    file_path = span.get("file_path")
    line_start = span.get("line_start")
    line_end = span.get("line_end")
    if (
        not isinstance(file_path, str)
        or not file_path.strip()
        or not isinstance(line_start, int)
        or isinstance(line_start, bool)
        or not isinstance(line_end, int)
        or isinstance(line_end, bool)
    ):
        return None
    if line_start <= 0 or line_end < line_start:
        return None
    return normalize_posix_path(file_path), line_start, line_end


def span_match(
    pred: Dict[str, Any],
    gt_spans: Sequence[Dict[str, Any]],
    iou_threshold: float = 0.5,
) -> bool:
    """Return True if a predicted span matches any ground-truth span.

    Matches when same POSIX file_path AND at least one holds:
    1. line_range_iou >= iou_threshold
    2. predicted span covers >= 80% of ground truth while not exceeding 3x ground-truth length
    3. ground truth cleanly contains a predicted sub-span of at least 5 lines
    """
    parsed_pred = _extract_range(pred)
    if parsed_pred is None:
        return False
    pred_file, pred_start, pred_end = parsed_pred
    pred_len = pred_end - pred_start + 1

    for gt in gt_spans:
        parsed_gt = _extract_range(gt)
        if parsed_gt is None:
            continue
        gt_file, gt_start, gt_end = parsed_gt
        if pred_file != gt_file:
            continue

        iou = line_range_iou(pred_start, pred_end, gt_start, gt_end)
        if iou >= iou_threshold:
            return True

        inter_start = max(pred_start, gt_start)
        inter_end = min(pred_end, gt_end)
        if inter_start <= inter_end:
            inter_len = inter_end - inter_start + 1
            gt_len = gt_end - gt_start + 1
            if (inter_len / gt_len) >= 0.8 and pred_len <= 3 * gt_len:
                return True
            if gt_start <= pred_start and pred_end <= gt_end and pred_len >= 5:
                return True

    return False


def exact_span_match(
    pred: Dict[str, Any],
    gt_spans: Sequence[Dict[str, Any]],
    tolerance: int = 2,
) -> bool:
    """Return True if pred matches any ground-truth span within +/- tolerance lines."""
    parsed_pred = _extract_range(pred)
    if parsed_pred is None:
        return False
    pred_file, pred_start, pred_end = parsed_pred

    for gt in gt_spans:
        parsed_gt = _extract_range(gt)
        if parsed_gt is None:
            continue
        gt_file, gt_start, gt_end = parsed_gt
        if (
            pred_file == gt_file
            and abs(pred_start - gt_start) <= tolerance
            and abs(pred_end - gt_end) <= tolerance
        ):
            return True
    return False


def _best_iou_for_pred(pred: Dict[str, Any], gt_spans: Sequence[Dict[str, Any]]) -> float:
    parsed_pred = _extract_range(pred)
    if parsed_pred is None:
        return 0.0
    pred_file, pred_start, pred_end = parsed_pred
    best = 0.0
    for gt in gt_spans:
        parsed_gt = _extract_range(gt)
        if parsed_gt is None:
            continue
        gt_file, gt_start, gt_end = parsed_gt
        if pred_file != gt_file:
            continue
        best = max(best, line_range_iou(pred_start, pred_end, gt_start, gt_end))
    return best


def _file_match(pred: Dict[str, Any], gt_spans: Sequence[Dict[str, Any]]) -> bool:
    pred_file = pred.get("file_path")
    if not isinstance(pred_file, str) or not pred_file.strip():
        return False
    norm_pred = normalize_posix_path(pred_file)
    for gt in gt_spans:
        gt_file = gt.get("file_path")
        if isinstance(gt_file, str) and normalize_posix_path(gt_file) == norm_pred:
            return True
    return False


def _is_valid_citation(
    pred: Dict[str, Any],
    repo_dir: Path,
    line_count_cache: Dict[Path, Optional[int]],
) -> bool:
    parsed = _extract_range(pred)
    if parsed is None:
        return False
    rel_file, line_start, line_end = parsed
    if rel_file.startswith("/") or ".." in Path(rel_file).parts:
        return False

    target = repo_dir / rel_file
    if target not in line_count_cache:
        if target.is_file():
            content = target.read_text(encoding="utf-8", errors="replace")
            line_count_cache[target] = len(content.splitlines())
        else:
            line_count_cache[target] = None

    total_lines = line_count_cache[target]
    if total_lines is None or total_lines <= 0:
        return False
    return 1 <= line_start <= line_end <= total_lines


def _summarize_bucket(records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    total = len(records)
    if total == 0:
        return {
            "total_questions": 0,
            "file_at_1": 0.0,
            "span_hit_at_1": 0.0,
            "exact_span_at_1": 0.0,
            "mean_line_iou_at_1": 0.0,
            "mrr": 0.0,
            "recall_at_5": 0.0,
            "citation_validity_rate": 0.0,
            "miss_rate": 1.0,
            "valid_citations": 0,
            "total_citations": 0,
        }

    file_hits = sum(1 for r in records if r["file_at_1"])
    span_hits = sum(1 for r in records if r["span_hit_at_1"])
    exact_hits = sum(1 for r in records if r["exact_span_at_1"])
    iou_sum = sum(r["iou_at_1"] for r in records)
    mrr_sum = sum(r["reciprocal_rank"] for r in records)
    recall5_hits = sum(1 for r in records if r["hit_at_5"])
    valid_cites = sum(r["valid_citations"] for r in records)
    total_cites = sum(r["total_citations"] for r in records)

    recall_at_5 = recall5_hits / total
    validity_rate = (valid_cites / total_cites) if total_cites > 0 else 0.0

    return {
        "total_questions": total,
        "file_at_1": round(file_hits / total, 4),
        "span_hit_at_1": round(span_hits / total, 4),
        "exact_span_at_1": round(exact_hits / total, 4),
        "mean_line_iou_at_1": round(iou_sum / total, 4),
        "mrr": round(mrr_sum / total, 4),
        "recall_at_5": round(recall_at_5, 4),
        "citation_validity_rate": round(validity_rate, 4),
        "miss_rate": round(1.0 - recall_at_5, 4),
        "valid_citations": valid_cites,
        "total_citations": total_cites,
    }


def evaluate_predictions(
    dataset: Dict[str, Any],
    predictions_by_id: Dict[str, List[Dict[str, Any]]],
    repos_dir: Path | str,
    *,
    iou_threshold: float = 0.5,
    exact_tolerance: int = 2,
    max_sample_failures: int = 12,
) -> Dict[str, Any]:
    """Evaluate ranked span predictions against a ground-truth benchmark dataset."""
    repos_root = Path(repos_dir)
    questions = dataset.get("questions", [])
    line_count_cache: Dict[Path, Optional[int]] = {}

    records: List[Dict[str, Any]] = []
    by_repo: Dict[str, List[Dict[str, Any]]] = {}
    failures: List[Dict[str, Any]] = []

    for q in questions:
        qid = q["id"]
        repo = q["repo"]
        gt_spans = q.get("ground_truth", [])
        preds = list(predictions_by_id.get(qid, []) or [])
        top5 = preds[:5]
        repo_dir = repos_root / repo

        valid_count = sum(
            1 for p in preds if _is_valid_citation(p, repo_dir, line_count_cache)
        )
        total_count = len(preds)

        if top5:
            top1 = top5[0]
            f1 = _file_match(top1, gt_spans)
            s1 = span_match(top1, gt_spans, iou_threshold=iou_threshold)
            e1 = exact_span_match(top1, gt_spans, tolerance=exact_tolerance)
            iou1 = _best_iou_for_pred(top1, gt_spans)
        else:
            top1 = None
            f1 = False
            s1 = False
            e1 = False
            iou1 = 0.0

        hit_rank: Optional[int] = None
        for rank_idx, pred in enumerate(preds, start=1):
            if span_match(pred, gt_spans, iou_threshold=iou_threshold):
                hit_rank = rank_idx
                break

        rr = (1.0 / hit_rank) if hit_rank is not None else 0.0
        hit_at_5 = hit_rank is not None and hit_rank <= 5

        rec = {
            "id": qid,
            "repo": repo,
            "file_at_1": f1,
            "span_hit_at_1": s1,
            "exact_span_at_1": e1,
            "iou_at_1": iou1,
            "hit_rank": hit_rank,
            "reciprocal_rank": rr,
            "hit_at_5": hit_at_5,
            "valid_citations": valid_count,
            "total_citations": total_count,
        }
        records.append(rec)
        by_repo.setdefault(repo, []).append(rec)

        if not s1:
            expected_summary = [
                {
                    "file_path": g.get("file_path"),
                    "line_start": g.get("line_start"),
                    "line_end": g.get("line_end"),
                    "symbol": g.get("symbol"),
                }
                for g in gt_spans
            ]
            top_pred_summary = (
                {
                    "file_path": top1.get("file_path"),
                    "line_start": top1.get("line_start"),
                    "line_end": top1.get("line_end"),
                    "symbol": top1.get("symbol") or top1.get("symbol_name"),
                    "score": top1.get("score"),
                }
                if top1 is not None
                else None
            )
            failures.append(
                {
                    "id": qid,
                    "repo": repo,
                    "category": q.get("category"),
                    "difficulty": q.get("difficulty"),
                    "question": q.get("question"),
                    "failure_type": "miss_at_5" if not hit_at_5 else "ranked_below_1",
                    "hit_rank": hit_rank,
                    "iou_at_1": round(iou1, 4),
                    "expected": expected_summary,
                    "top_prediction": top_pred_summary,
                }
            )

    # Prioritize hard misses (miss_at_5) first in sample_failures for transparent reporting
    failures.sort(key=lambda f: (0 if f["failure_type"] == "miss_at_5" else 1, f["id"]))

    overall = _summarize_bucket(records)
    per_repo = {
        repo_name: _summarize_bucket(repo_recs)
        for repo_name, repo_recs in sorted(by_repo.items())
    }

    return {
        "total_questions": overall["total_questions"],
        "overall": overall,
        "per_repo": per_repo,
        "sample_failures": failures[:max_sample_failures],
        "sample_misses": [f for f in failures if f["failure_type"] == "miss_at_5"][
            :max_sample_failures
        ],
    }


def _fmt_pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def _fmt_num(value: float) -> str:
    return f"{value:.3f}"


def _format_span_short(span: Optional[Dict[str, Any]]) -> str:
    if not span:
        return "*(no prediction)*"
    fp = span.get("file_path") or "?"
    ls = span.get("line_start")
    le = span.get("line_end")
    sym = span.get("symbol")
    loc = f"`{fp}:{ls}-{le}`"
    return f"{loc} (`{sym}`)" if sym else loc


def _extract_mode_map(results: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    if isinstance(results.get("modes"), dict):
        return {
            name: val
            for name, val in results["modes"].items()
            if isinstance(val, dict) and "overall" in val
        }
    if "overall" in results:
        return {"evidence": results}
    mode_map: Dict[str, Dict[str, Any]] = {}
    for key in ("baseline", "evidence"):
        val = results.get(key)
        if isinstance(val, dict) and "overall" in val:
            mode_map[key] = val
    return mode_map


def render_markdown_report(results: Dict[str, Any]) -> str:
    """Render a concise, honest Markdown benchmark comparison report."""
    modes = _extract_mode_map(results)
    lines: List[str] = [
        "# RepoLens Citation-Accuracy Benchmark Results",
        "",
    ]

    repositories = results.get("repositories")
    if isinstance(repositories, dict) and repositories:
        repo_parts = []
        for name, meta in repositories.items():
            tag = meta.get("tag", "")
            sha = str(meta.get("commit_sha", ""))[:10]
            repo_parts.append(f"`{name}` @ `{tag}` (`{sha}`)")
        lines.append("Pinned repositories: " + ", ".join(repo_parts) + ".")
        lines.append("")

    if not modes:
        lines.append("_No evaluation results available._")
        return "\n".join(lines) + "\n"

    ordered_modes = [m for m in ("baseline", "evidence") if m in modes] + [
        m for m in modes if m not in ("baseline", "evidence")
    ]
    labels = {
        "baseline": "BaselineChunkRetriever",
        "evidence": "EvidenceRetriever",
    }

    lines.extend(
        [
            "## Overall Comparison",
            "",
            "| Retriever | Questions | File@1 | Span-Hit@1 | Exact-Span@1 | Mean IoU@1 | MRR | Recall@5 | Miss Rate | Citation Validity |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )

    for mode_name in ordered_modes:
        ov = modes[mode_name]["overall"]
        display = labels.get(mode_name, mode_name)
        lines.append(
            f"| {display} | {ov['total_questions']} | {_fmt_pct(ov['file_at_1'])} | "
            f"{_fmt_pct(ov['span_hit_at_1'])} | {_fmt_pct(ov['exact_span_at_1'])} | "
            f"{_fmt_num(ov['mean_line_iou_at_1'])} | {_fmt_num(ov['mrr'])} | "
            f"{_fmt_pct(ov['recall_at_5'])} | {_fmt_pct(ov['miss_rate'])} | "
            f"{_fmt_pct(ov['citation_validity_rate'])} |"
        )

    # Per-repository breakdown
    all_repos: List[str] = sorted(
        {repo for mode_res in modes.values() for repo in mode_res.get("per_repo", {})}
    )
    if all_repos:
        lines.extend(
            [
                "",
                "## Per-Repository Breakdown",
                "",
                "| Repository | Retriever | N | File@1 | Span-Hit@1 | Exact-Span@1 | Mean IoU@1 | MRR | Recall@5 | Miss Rate | Validity |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for repo in all_repos:
            for mode_name in ordered_modes:
                repo_metrics = modes[mode_name].get("per_repo", {}).get(repo)
                if not repo_metrics:
                    continue
                display = labels.get(mode_name, mode_name)
                lines.append(
                    f"| `{repo}` | {display} | {repo_metrics['total_questions']} | "
                    f"{_fmt_pct(repo_metrics['file_at_1'])} | {_fmt_pct(repo_metrics['span_hit_at_1'])} | "
                    f"{_fmt_pct(repo_metrics['exact_span_at_1'])} | {_fmt_num(repo_metrics['mean_line_iou_at_1'])} | "
                    f"{_fmt_num(repo_metrics['mrr'])} | {_fmt_pct(repo_metrics['recall_at_5'])} | "
                    f"{_fmt_pct(repo_metrics['miss_rate'])} | {_fmt_pct(repo_metrics['citation_validity_rate'])} |"
                )

    lines.extend(
        [
            "",
            "## Metric Definitions",
            "",
            "- **File@1**: Top-1 prediction points to the exact ground-truth file.",
            "- **Span-Hit@1**: Top-1 prediction matches the ground-truth file and line span (IoU >= 0.5, >= 80% GT coverage within 3x GT length, or clean >= 5-line sub-span inside GT).",
            "- **Exact-Span@1**: Top-1 prediction matches the ground-truth file with start and end lines within +/- 2 lines.",
            "- **Mean IoU@1**: Mean 1-based inclusive line-range IoU of the top-1 prediction (0.0 when file differs).",
            "- **MRR**: Mean Reciprocal Rank of the first `span_match` in the ranked candidates.",
            "- **Recall@5 / Miss Rate**: Fraction of questions with a `span_match` in the top 5 (`Miss Rate = 1 - Recall@5`).",
            "- **Citation Validity**: Fraction of emitted citations whose file exists and whose `[line_start, line_end]` falls within the file's actual line count.",
        ]
    )

    # Sample failures (prefer EvidenceRetriever if present, else first mode)
    focus_mode = "evidence" if "evidence" in modes else ordered_modes[0]
    focus_failures = modes[focus_mode].get("sample_failures", [])[:6]
    focus_label = labels.get(focus_mode, focus_mode)

    lines.extend(["", f"## Sample Failure Cases ({focus_label})", ""])
    if not focus_failures:
        lines.append("No top-1 failures observed in this run.")
    else:
        lines.append(
            "| ID | Repo | Type | Question | Expected | Top-1 Prediction |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for fail in focus_failures:
            exp_list = fail.get("expected") or []
            exp_str = _format_span_short(exp_list[0] if exp_list else None)
            pred_str = _format_span_short(fail.get("top_prediction"))
            q_clean = str(fail.get("question", "")).replace("|", "\\|")
            lines.append(
                f"| `{fail['id']}` | `{fail['repo']}` | `{fail['failure_type']}` | "
                f"{q_clean} | {exp_str} | {pred_str} |"
            )

    return "\n".join(lines) + "\n"
