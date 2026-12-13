"""Unit tests for eval metrics, report rendering, threshold gating, and dataset verification."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from eval.metrics import (
    evaluate_predictions,
    exact_span_match,
    line_range_iou,
    render_markdown_report,
    span_match,
)
from eval.run_eval import check_thresholds
from eval.verify_dataset import load_dataset, verify_dataset


# ── line_range_iou ──────────────────────────────────────────────────────────


def test_line_range_iou_exact_and_partial():
    assert line_range_iou(10, 20, 10, 20) == pytest.approx(1.0)
    # [10, 19] (10 lines) vs [15, 24] (10 lines): inter = [15, 19] (5), union = 15
    assert line_range_iou(10, 19, 15, 24) == pytest.approx(5 / 15)
    # Touching at a single line 20: inter = 1, union = 11 + 11 - 1 = 21
    assert line_range_iou(10, 20, 20, 30) == pytest.approx(1 / 21)


def test_line_range_iou_disjoint_and_invalid():
    assert line_range_iou(1, 5, 6, 10) == 0.0
    assert line_range_iou(0, 5, 1, 5) == 0.0
    assert line_range_iou(10, 5, 1, 10) == 0.0
    assert line_range_iou(1, 5, 10, 5) == 0.0


# ── span_match ──────────────────────────────────────────────────────────────


def test_span_match_iou_and_path_normalization():
    gt = [{"file_path": "src/pkg/mod.py", "line_start": 10, "line_end": 29}]
    # Exact match with Windows backslashes normalizes cleanly
    assert span_match({"file_path": r"src\pkg\mod.py", "line_start": 10, "line_end": 29}, gt)
    # Wrong file never matches
    assert not span_match({"file_path": "src/pkg/other.py", "line_start": 10, "line_end": 29}, gt)
    # Disjoint in same file never matches
    assert not span_match({"file_path": "src/pkg/mod.py", "line_start": 50, "line_end": 60}, gt)


def test_span_match_coverage_and_subspan_rules():
    gt = [{"file_path": "src/a.py", "line_start": 100, "line_end": 109}]  # 10 lines

    # Covers 100% of GT and length = 25 (<= 3x GT=30), IoU = 10/25 = 0.4 < 0.5 -> passes via 80%/3x rule
    assert span_match({"file_path": "src/a.py", "line_start": 95, "line_end": 119}, gt)

    # Covers 100% of GT but length = 35 (> 3x GT=30) -> rejected
    assert not span_match({"file_path": "src/a.py", "line_start": 90, "line_end": 124}, gt)

    # Clean sub-span >= 5 lines inside a large GT (50 lines): IoU = 6/50 = 0.12 -> passes via sub-span rule
    large_gt = [{"file_path": "src/a.py", "line_start": 10, "line_end": 59}]
    assert span_match({"file_path": "src/a.py", "line_start": 20, "line_end": 25}, large_gt)

    # Sub-span of only 3 lines inside a large GT -> rejected
    assert not span_match({"file_path": "src/a.py", "line_start": 20, "line_end": 22}, large_gt)


# ── exact_span_match ────────────────────────────────────────────────────────


def test_exact_span_match_tolerance():
    gt = [{"file_path": "src/a.py", "line_start": 20, "line_end": 40}]
    assert exact_span_match({"file_path": "src/a.py", "line_start": 20, "line_end": 40}, gt)
    assert exact_span_match({"file_path": "src/a.py", "line_start": 18, "line_end": 42}, gt, tolerance=2)
    assert not exact_span_match({"file_path": "src/a.py", "line_start": 17, "line_end": 40}, gt, tolerance=2)
    assert not exact_span_match({"file_path": "src/b.py", "line_start": 20, "line_end": 40}, gt, tolerance=2)


# ── evaluate_predictions & render_markdown_report ───────────────────────────


def _write_lines(path: Path, count: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(f"line_{i} = {i}" for i in range(1, count + 1)) + "\n", encoding="utf-8")


def test_evaluate_predictions_overall_and_per_repo(tmp_path: Path):
    _write_lines(tmp_path / "repo_a" / "a.py", 100)
    _write_lines(tmp_path / "repo_b" / "b.py", 80)

    dataset = {
        "repositories": {
            "repo_a": {"repo_url": "https://example.com/a.git", "tag": "v1", "commit_sha": "aaa"},
            "repo_b": {"repo_url": "https://example.com/b.git", "tag": "v1", "commit_sha": "bbb"},
        },
        "questions": [
            {
                "id": "a-01",
                "repo": "repo_a",
                "question": "Where is foo?",
                "category": "symbol",
                "difficulty": "easy",
                "ground_truth": [
                    {
                        "file_path": "a.py",
                        "line_start": 10,
                        "line_end": 20,
                        "symbol": "foo",
                        "expected_snippet_anchor": "line_10",
                    }
                ],
            },
            {
                "id": "a-02",
                "repo": "repo_a",
                "question": "Where is bar?",
                "category": "behavior",
                "difficulty": "medium",
                "ground_truth": [
                    {
                        "file_path": "a.py",
                        "line_start": 40,
                        "line_end": 50,
                        "symbol": "bar",
                        "expected_snippet_anchor": "line_40",
                    }
                ],
            },
            {
                "id": "b-01",
                "repo": "repo_b",
                "question": "Where is baz?",
                "category": "error_handling",
                "difficulty": "hard",
                "ground_truth": [
                    {
                        "file_path": "b.py",
                        "line_start": 15,
                        "line_end": 25,
                        "symbol": "baz",
                        "expected_snippet_anchor": "line_15",
                    }
                ],
            },
        ],
    }

    predictions = {
        # Exact top-1 hit (valid citation)
        "a-01": [{"file_path": "a.py", "line_start": 10, "line_end": 20, "symbol_name": "foo"}],
        # Ranked #2 hit; rank #1 is wrong file (non-existent -> invalid citation)
        "a-02": [
            {"file_path": "missing.py", "line_start": 1, "line_end": 5},
            {"file_path": "a.py", "line_start": 41, "line_end": 50, "symbol_name": "bar"},
        ],
        # Complete miss at top-5; line_end exceeds file line count (80) -> invalid citation
        "b-01": [{"file_path": "b.py", "line_start": 70, "line_end": 99}],
    }

    res = evaluate_predictions(dataset, predictions, tmp_path)
    ov = res["overall"]
    assert ov["total_questions"] == 3
    # a-01 (match) and b-01 (same file b.py) => 2/3
    assert ov["file_at_1"] == pytest.approx(2 / 3, abs=1e-4)
    # Only a-01 hits span@1 and exact@1
    assert ov["span_hit_at_1"] == pytest.approx(1 / 3, abs=1e-4)
    assert ov["exact_span_at_1"] == pytest.approx(1 / 3, abs=1e-4)
    # MRR: (1.0 + 0.5 + 0.0) / 3 = 0.5
    assert ov["mrr"] == pytest.approx(0.5, abs=1e-4)
    # Recall@5: 2/3, miss_rate: 1/3
    assert ov["recall_at_5"] == pytest.approx(2 / 3, abs=1e-4)
    assert ov["miss_rate"] == pytest.approx(1 / 3, abs=1e-4)
    # 4 total citations emitted: a-01[0] valid, a-02[0] invalid, a-02[1] valid, b-01[0] invalid => 2/4
    assert ov["valid_citations"] == 2
    assert ov["total_citations"] == 4
    assert ov["citation_validity_rate"] == pytest.approx(0.5, abs=1e-4)

    # Per-repo breakdown present and accurate
    assert set(res["per_repo"].keys()) == {"repo_a", "repo_b"}
    assert res["per_repo"]["repo_a"]["recall_at_5"] == pytest.approx(1.0)
    assert res["per_repo"]["repo_b"]["miss_rate"] == pytest.approx(1.0)

    # Failure diagnostics capture b-01 as miss_at_5 first
    assert len(res["sample_misses"]) == 1
    assert res["sample_misses"][0]["id"] == "b-01"
    assert res["sample_failures"][0]["id"] == "b-01"

    # Markdown rendering with both modes
    combined = {
        "repositories": dataset["repositories"],
        "modes": {
            "baseline": res,
            "evidence": res,
        },
    }
    md = render_markdown_report(combined)
    assert "BaselineChunkRetriever" in md
    assert "EvidenceRetriever" in md
    assert "Per-Repository Breakdown" in md
    assert "Metric Definitions" in md
    assert "Sample Failure Cases" in md
    assert "`b-01`" in md


def test_check_thresholds():
    passing = {
        "overall": {
            "file_at_1": 0.85,
            "span_hit_at_1": 0.75,
            "citation_validity_rate": 1.0,
        }
    }
    assert check_thresholds(passing, min_file_at_1=0.70, min_span_at_1=0.60, min_validity=0.99) == []

    failing = {
        "overall": {
            "file_at_1": 0.65,
            "span_hit_at_1": 0.50,
            "citation_validity_rate": 0.95,
        }
    }
    violations = check_thresholds(failing, min_file_at_1=0.70, min_span_at_1=0.60, min_validity=0.99)
    assert len(violations) == 3


# ── verify_dataset ──────────────────────────────────────────────────────────


def _init_git_repo(repo_dir: Path, files: dict[str, str]) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        fpath = repo_dir / rel
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(content, encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-q", "-m", "init"], check=True)
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def test_verify_dataset_synthetic_pass_and_failure_modes(tmp_path: Path):
    sha_a = _init_git_repo(tmp_path / "r1", {"mod.py": "def alpha():\n    return 1\n"})
    sha_b = _init_git_repo(tmp_path / "r2", {"mod.py": "def beta():\n    return 2\n"})
    sha_c = _init_git_repo(tmp_path / "r3", {"mod.py": "def gamma():\n    return 3\n"})

    valid_dataset = {
        "repositories": {
            "r1": {"repo_url": "https://example.com/r1.git", "tag": "v1", "commit_sha": sha_a},
            "r2": {"repo_url": "https://example.com/r2.git", "tag": "v1", "commit_sha": sha_b},
            "r3": {"repo_url": "https://example.com/r3.git", "tag": "v1", "commit_sha": sha_c},
        },
        "questions": [
            {
                "id": "q-1",
                "repo": "r1",
                "question": "How does alpha work?",
                "category": "behavior",
                "difficulty": "easy",
                "ground_truth": [
                    {
                        "file_path": "mod.py",
                        "line_start": 1,
                        "line_end": 2,
                        "symbol": "alpha",
                        "expected_snippet_anchor": "def alpha():",
                    }
                ],
            },
            {
                "id": "q-2",
                "repo": "r2",
                "question": "How does beta work?",
                "category": "symbol",
                "difficulty": "medium",
                "ground_truth": [
                    {
                        "file_path": "mod.py",
                        "line_start": 1,
                        "line_end": 2,
                        "symbol": "beta",
                        "expected_snippet_anchor": "def beta():",
                    }
                ],
            },
            {
                "id": "q-3",
                "repo": "r3",
                "question": "How does gamma work?",
                "category": "config",
                "difficulty": "hard",
                "ground_truth": [
                    {
                        "file_path": "mod.py",
                        "line_start": 1,
                        "line_end": 2,
                        "symbol": "gamma",
                        "expected_snippet_anchor": "def gamma():",
                    }
                ],
            },
        ],
    }

    ok_report = verify_dataset(valid_dataset, tmp_path, min_questions=3, min_repos=3)
    assert ok_report.ok, ok_report.errors
    assert ok_report.total_questions == 3
    assert ok_report.total_spans == 3

    # Corrupt SHA, duplicate ID, bad line range, and wrong anchor
    broken = {
        "repositories": {
            **valid_dataset["repositories"],
            "r1": {"repo_url": "https://example.com/r1.git", "tag": "v1", "commit_sha": "0" * 40},
        },
        "questions": [
            valid_dataset["questions"][0],
            {
                **valid_dataset["questions"][1],
                "id": "q-1",  # duplicate id
                "category": "invalid_cat",
                "ground_truth": [
                    {
                        "file_path": "mod.py",
                        "line_start": 1,
                        "line_end": 99,  # out of bounds
                        "symbol": "beta",
                        "expected_snippet_anchor": "def beta():",
                    }
                ],
            },
            {
                **valid_dataset["questions"][2],
                "ground_truth": [
                    {
                        "file_path": "mod.py",
                        "line_start": 1,
                        "line_end": 2,
                        "symbol": "gamma",
                        "expected_snippet_anchor": "NON_EXISTENT_ANCHOR",
                    }
                ],
            },
        ],
    }
    bad_report = verify_dataset(broken, tmp_path, min_questions=3, min_repos=3)
    assert not bad_report.ok
    joined = "\n".join(bad_report.errors)
    assert "expected pinned commit_sha" in joined
    assert "duplicate question id" in joined
    assert "invalid category" in joined
    assert "invalid line range" in joined
    assert "expected_snippet_anchor" in joined


def test_real_dataset_passes_verification():
    repo_root = Path(__file__).resolve().parents[1]
    cache_dir = repo_root / ".cache"
    dataset = load_dataset(repo_root / "eval" / "dataset.json")
    assert len(dataset["questions"]) == 60
    assert set(dataset["repositories"].keys()) == {"requests", "flask", "click"}

    if all((cache_dir / name).is_dir() for name in ("requests", "flask", "click")):
        report = verify_dataset(dataset, cache_dir)
        assert report.ok, report.errors
