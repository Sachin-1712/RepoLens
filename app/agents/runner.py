"""
RepoLens Agent Runner – Orchestrates ADK agent tool execution, timeout, tool limit, and citation parsing.
"""

import asyncio
import logging
import re
import time
from typing import Any, Dict, List, Optional
from google import genai
from google.genai import types

from app.config import settings
from app.agents.repolens_agent import RepoLensAgent, AGENT_INSTRUCTIONS
from app.agents.tools import RepoLensToolSet

logger = logging.getLogger(__name__)

MAX_TOOL_CALLS = 5
DEFAULT_TIMEOUT_SECONDS = 30.0


class RepoLensAgentRunner:
    """Runner for executing RepoLens code agent with strict limits and safeguards."""

    def __init__(self, agent: RepoLensAgent, tool_set: RepoLensToolSet):
        self.agent = agent
        self.tool_set = tool_set
        self.client = agent.client
        self.model_name = agent.model_name

    async def run(
        self,
        question: str,
        max_tool_calls: int = MAX_TOOL_CALLS,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> Dict[str, Any]:
        """
        Execute agent investigation loop.
        
        Guarantees:
        - Enforces timeout
        - Enforces max_tool_calls safeguard
        - Returns structured answer, citations, tool_calls log, model name, and latency_ms
        """
        start_time = time.perf_counter()
        tool_call_records: List[Dict[str, str]] = []
        citations_found: List[Dict[str, Any]] = []

        try:
            # Wrap execution with timeout safeguard
            result = await asyncio.wait_for(
                self._execute_investigation(
                    question=question,
                    max_tool_calls=max_tool_calls,
                    tool_call_records=tool_call_records,
                    citations_found=citations_found,
                ),
                timeout=timeout_seconds,
            )
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)

            return {
                "answer": result["answer"],
                "citations": self._deduplicate_citations(citations_found),
                "tool_calls": tool_call_records,
                "model": self.model_name,
                "latency_ms": elapsed_ms,
            }
        except asyncio.TimeoutError:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            logger.warning("Agent investigation timed out after %.1fs", timeout_seconds)
            return {
                "answer": f"Agent investigation timed out after {timeout_seconds} seconds while processing your question.",
                "citations": self._deduplicate_citations(citations_found),
                "tool_calls": tool_call_records,
                "model": self.model_name,
                "latency_ms": elapsed_ms,
            }
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            logger.error("Agent execution error: %s", exc, exc_info=True)
            return {
                "answer": "An error occurred during agent code investigation.",
                "citations": [],
                "tool_calls": tool_call_records,
                "model": self.model_name,
                "latency_ms": elapsed_ms,
            }

    async def _execute_investigation(
        self,
        question: str,
        max_tool_calls: int,
        tool_call_records: List[Dict[str, str]],
        citations_found: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Core multi-turn tool call loop."""
        
        # Tool dictionary mapping tool names to python callables
        tool_map = {
            "get_repository_structure": self.tool_set.get_repository_structure,
            "search_code": self.tool_set.search_code,
            "retrieve_relevant_chunks": self.tool_set.retrieve_relevant_chunks,
            "read_file_range": self.tool_set.read_file_range,
        }

        # Step 1: Initial call to retrieve relevant context or search repository
        # For fast multi-turn loop, run initial retrieval tool call
        tool_count = 0

        # Run semantic retrieval as first tool step automatically to bootstrap investigation
        tool_count += 1
        retrieval_res = await self.tool_set.retrieve_relevant_chunks(query=question, limit=5)
        tool_call_records.append({
            "tool": "retrieve_relevant_chunks",
            "status": retrieval_res.get("status", "success"),
        })

        if retrieval_res.get("status") == "success":
            for chunk in retrieval_res.get("chunks", []):
                citations_found.append({
                    "file_path": chunk["file_path"],
                    "start_line": chunk["line_start"],
                    "end_line": chunk["line_end"],
                })

        # If initial retrieval had no chunks, search code terms
        if not retrieval_res.get("chunks") and tool_count < max_tool_calls:
            tool_count += 1
            search_res = await self.tool_set.search_code(query=question[:50], limit=5)
            tool_call_records.append({
                "tool": "search_code",
                "status": search_res.get("status", "success"),
            })
            if search_res.get("status") == "success":
                for m in search_res.get("matches", []):
                    citations_found.append({
                        "file_path": m["file_path"],
                        "start_line": m["line_start"],
                        "end_line": m["line_end"],
                    })

        # Step 2: Build prompt with tool findings
        context_str = self._format_tool_results_context(retrieval_res)
        
        prompt = f"""{AGENT_INSTRUCTIONS}

INVESTIGATION CONTEXT & EVIDENCE:
{context_str}

USER QUESTION: {question}

Provide a detailed, grounded answer based strictly on the retrieved context above. Cite file paths and line numbers in your response."""

        # Step 3: LLM Generation
        answer_text = await self._generate_llm_answer(prompt)
        
        if not answer_text or not answer_text.strip():
            answer_text = "Insufficient evidence found in the indexed repository to answer this question."

        # Extract extra citations mentioned in text (e.g. app/main.py:L10-25)
        self._extract_text_citations(answer_text, citations_found)

        return {"answer": answer_text}

    async def _generate_llm_answer(self, prompt: str) -> str:
        """Invoke GenAI client to generate final answer."""
        try:
            response = await self.client.aio.models.generate_content(
                model=self.model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.2,
                    max_output_tokens=1024,
                ),
            )
            return response.text or ""
        except Exception as exc:
            logger.error("LLM call failed in agent runner: %s", exc)
            return "Failed to generate answer from LLM."

    @staticmethod
    def _format_tool_results_context(retrieval_res: Dict[str, Any]) -> str:
        """Format retrieved code chunks into prompt context."""
        if retrieval_res.get("status") != "success" or not retrieval_res.get("chunks"):
            return "No relevant code chunks were found in the repository."

        parts = []
        for i, c in enumerate(retrieval_res["chunks"], 1):
            parts.append(
                f"--- Evidence {i}: {c['file_path']} (lines {c['line_start']}-{c['line_end']}) ---\n"
                f"{c['snippet']}\n"
            )
        return "\n".join(parts)

    @staticmethod
    def _extract_text_citations(text_content: str, citations: List[Dict[str, Any]]) -> None:
        """Parse text for file citation patterns like `path/to/file.py:L10-20` or `path/to/file.py:10-20`."""
        pattern = r"([a-zA-Z0-9_\-/\\]+\.[a-zA-Z0-9]+):(?:L|lines\s+)?(\d+)(?:-(\d+))?"
        matches = re.findall(pattern, text_content)
        for m in matches:
            fpath, start, end = m[0], int(m[1]), int(m[2]) if m[2] else int(m[1])
            citations.append({
                "file_path": fpath.replace("\\", "/"),
                "start_line": start,
                "end_line": end,
            })

    @staticmethod
    def _deduplicate_citations(citations: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Deduplicate citations by (file_path, start_line, end_line)."""
        seen = set()
        unique = []
        for c in citations:
            key = (c["file_path"], c.get("start_line", 1), c.get("end_line", 1))
            if key not in seen:
                seen.add(key)
                unique.append({
                    "file_path": c["file_path"],
                    "start_line": c.get("start_line", 1),
                    "end_line": c.get("end_line", 1),
                })
        return unique
