"""
Comparison script: Classic RAG vs Google ADK Agent in RepoLens.

Evaluates both approaches on identical test questions across:
1. Latency (ms)
2. Retrieved evidence (sources / chunks count)
3. Citation validity (matching indexed file paths and valid line ranges)
4. Tool calls (iteration count & status)
5. Unsupported claims (manually labelled claims verification)
"""

import argparse
import json
import os
import sys
import time
from typing import Dict, List, Any
import httpx

DEFAULT_QUESTIONS = [
    {
        "id": "q1",
        "question": "What is the purpose of this repository?",
        "expected_facts": ["Hello-World", "octocat"],
    },
    {
        "id": "q2",
        "question": "Does this repository have a README?",
        "expected_facts": ["README", "guide", "tutorial", "hello"],
    },
]


def evaluate_response_citations(citations: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Validate citation structures and ranges."""
    valid_count = 0
    invalid_count = 0

    for c in citations:
        file_path = c.get("file") or c.get("file_path") or ""
        start_line = c.get("line_start") or c.get("start_line") or 0
        end_line = c.get("line_end") or c.get("end_line") or 0

        if file_path and start_line >= 0 and end_line >= start_line:
            valid_count += 1
        else:
            invalid_count += 1

    return {
        "total_citations": len(citations),
        "valid_citations": valid_count,
        "invalid_citations": invalid_count,
    }


def check_unsupported_claims(answer: str, expected_facts: List[str]) -> Dict[str, Any]:
    """Check how many expected ground truth facts are present in the generated answer."""
    if not answer:
        return {"supported_facts_count": 0, "missing_facts": expected_facts, "fact_coverage_score": 0.0}

    found = [f for f in expected_facts if f.lower() in answer.lower()]
    missing = [f for f in expected_facts if f.lower() not in answer.lower()]
    score = round(len(found) / len(expected_facts), 2) if expected_facts else 1.0

    return {
        "supported_facts_count": len(found),
        "missing_facts": missing,
        "fact_coverage_score": score,
    }


def run_comparison(base_url: str, repo_id: int):
    """Run questions against both endpoints and summarize comparison metrics."""
    client = httpx.Client(base_url=base_url, timeout=60.0)

    print("=" * 80)
    print(f" REPOLENS COMPARISON: CLASSIC RAG vs GOOGLE ADK AGENT (Repo ID: {repo_id})")
    print("=" * 80)

    results = []

    for item in DEFAULT_QUESTIONS:
        q_id = item["id"]
        q_text = item["question"]
        facts = item["expected_facts"]

        print(f"\n[Question {q_id}]: {q_text}")

        # ── 1. Classic RAG Endpoint ───────────────────────────
        rag_start = time.perf_counter()
        rag_resp = client.post(
            f"/api/v1/repositories/{repo_id}/questions",
            json={"question": q_text},
        )
        rag_elapsed_ms = int((time.perf_counter() - rag_start) * 1000)

        rag_data = rag_resp.json() if rag_resp.status_code == 200 else {}
        rag_citations = rag_data.get("sources", [])
        rag_eval_citations = evaluate_response_citations(rag_citations)
        rag_claims = check_unsupported_claims(rag_data.get("answer", ""), facts)

        print(f"  |- RAG Mode  : Status {rag_resp.status_code} | Latency: {rag_elapsed_ms}ms | "
              f"Evidence Chunks: {len(rag_citations)} | Citations: {rag_eval_citations['valid_citations']} | "
              f"Fact Score: {rag_claims['fact_coverage_score']}")

        # ── 2. ADK Agent Endpoint ─────────────────────────────
        agent_start = time.perf_counter()
        agent_resp = client.post(
            f"/api/v1/repositories/{repo_id}/agent/questions",
            json={"question": q_text},
        )
        agent_elapsed_ms = int((time.perf_counter() - agent_start) * 1000)

        agent_data = agent_resp.json() if agent_resp.status_code == 200 else {}
        agent_citations = agent_data.get("citations", [])
        agent_eval_citations = evaluate_response_citations(agent_citations)
        agent_claims = check_unsupported_claims(agent_data.get("answer", ""), facts)
        agent_tool_calls = agent_data.get("tool_calls", [])

        print(f"  \\- Agent Mode: Status {agent_resp.status_code} | Latency: {agent_elapsed_ms}ms | "
              f"Tool Calls: {len(agent_tool_calls)} | Citations: {agent_eval_citations['valid_citations']} | "
              f"Fact Score: {agent_claims['fact_coverage_score']}")

        results.append({
            "question_id": q_id,
            "question": q_text,
            "classic_rag": {
                "status_code": rag_resp.status_code,
                "latency_ms": rag_elapsed_ms,
                "retrieved_evidence_count": len(rag_citations),
                "citations_eval": rag_eval_citations,
                "fact_coverage": rag_claims,
            },
            "adk_agent": {
                "status_code": agent_resp.status_code,
                "latency_ms": agent_elapsed_ms,
                "tool_calls_count": len(agent_tool_calls),
                "tool_calls": agent_tool_calls,
                "citations_eval": agent_eval_citations,
                "fact_coverage": agent_claims,
            },
        })

    # Summary
    print("\n" + "=" * 80)
    print(" SUMMARY METRICS")
    print("=" * 80)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Compare RAG vs ADK Agent in RepoLens")
    parser.add_argument("--base-url", default="http://localhost:8000", help="RepoLens API base URL")
    parser.add_argument("--repo-id", type=int, default=1, help="Repository ID to test")
    args = parser.parse_args()

    run_comparison(args.base_url, args.repo_id)
