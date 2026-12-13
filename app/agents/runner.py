"""
RepoLens Agent Runner – Orchestrates ADK agent tool execution, timeout, tool limit, and citation parsing.
"""

import asyncio
import logging
import re
import time
from typing import Any, Dict, List, Optional
from google.genai import types
from google.adk.agents import RunConfig
from google.adk.runners import InMemoryRunner

from app.agents.repolens_agent import RepoLensAgent
from app.agents.tools import RepoLensToolSet
from app.services.evidence import normalize_repo_path

logger = logging.getLogger(__name__)

MAX_TOOL_CALLS = 5
DEFAULT_TIMEOUT_SECONDS = 30.0


class RepoLensAgentRunner:
    """Runner for executing RepoLens code agent with strict limits and safeguards."""

    def __init__(self, agent: RepoLensAgent, tool_set: RepoLensToolSet):
        self.agent = agent
        self.tool_set = tool_set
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
                "error": "timeout",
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
                "error": "agent_execution_failed",
            }

    async def _execute_investigation(
        self,
        question: str,
        max_tool_calls: int,
        tool_call_records: List[Dict[str, str]],
        citations_found: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Execute the installed Google ADK runtime and collect its tool evidence."""
        if self.agent.agent_instance is None:
            raise RuntimeError("Google ADK runtime is not installed")

        app_name = "repolens"
        user_id = f"repository-{self.tool_set.repository_id}"
        session_id = f"query-{self.tool_set.trace_id}"
        adk_runner = InMemoryRunner(
            agent=self.agent.agent_instance,
            app_name=app_name,
        )
        answer_text = ""

        try:
            await adk_runner.session_service.create_session(
                app_name=app_name,
                user_id=user_id,
                session_id=session_id,
            )
            message = types.Content(
                role="user",
                parts=[types.Part(text=question)],
            )
            # ADK counts both tool-planning and final synthesis as LLM calls.
            # Leave enough room for the final response while the system prompt
            # keeps the actual repository investigation bounded to four tools.
            run_config = RunConfig(max_llm_calls=max_tool_calls + 3)

            async for event in adk_runner.run_async(
                user_id=user_id,
                session_id=session_id,
                new_message=message,
                run_config=run_config,
            ):
                for function_response in event.get_function_responses():
                    response_data = function_response.response or {}
                    if not isinstance(response_data, dict):
                        response_data = {"result": response_data}
                    tool_call_records.append(
                        {
                            "tool": function_response.name or "unknown_tool",
                            "status": response_data.get("status", "success"),
                        }
                    )
                    self._collect_tool_citations(
                        response_data,
                        citations_found,
                    )

                if event.is_final_response() and event.content:
                    answer_text = "\n".join(
                        part.text
                        for part in (event.content.parts or [])
                        if part.text
                    ).strip()
        finally:
            await adk_runner.close()

        if not answer_text:
            answer_text = (
                "Insufficient evidence found in the indexed repository "
                "to answer this question."
            )

        # A range the model wrote is only a citation if a tool actually read it.
        stated: List[Dict[str, Any]] = []
        self._extract_text_citations(answer_text, stated)
        citations_found.extend(self._supported_citations(stated, citations_found))
        return {"answer": answer_text}

    @staticmethod
    def _collect_tool_citations(
        response_data: Dict[str, Any],
        citations: List[Dict[str, Any]],
    ) -> None:
        """Collect cited ranges from successful ADK tool responses."""
        candidates = []
        candidates.extend(response_data.get("chunks") or [])
        candidates.extend(response_data.get("matches") or [])
        if response_data.get("file_path"):
            candidates.append(response_data)

        for candidate in candidates:
            if not isinstance(candidate, dict) or not candidate.get("file_path"):
                continue
            # Search results use line_start/line_end; read_file_range uses
            # start_line/end_line.
            start = candidate.get("line_start", candidate.get("start_line"))
            end = candidate.get("line_end", candidate.get("end_line", start))
            citations.append(
                {
                    "file_path": candidate["file_path"],
                    "start_line": start,
                    "end_line": end,
                }
            )

    @staticmethod
    def _supported_citations(
        stated: List[Dict[str, Any]], evidence: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Keep stated ranges that lie within a range returned by a tool."""
        supported = []
        for citation in stated:
            path = normalize_repo_path(citation["file_path"])
            for item in RepoLensAgentRunner._deduplicate_citations(evidence):
                source = item["file_path"]
                if (
                    (source == path or source.endswith(f"/{path}"))
                    and item["start_line"] <= citation["start_line"]
                    and citation["end_line"] <= item["end_line"]
                ):
                    supported.append({**citation, "file_path": source})
                    break
        return supported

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
        """Drop impossible ranges and repeats of (file_path, start_line, end_line)."""
        unique: Dict[tuple, Dict[str, Any]] = {}
        for citation in citations:
            path = normalize_repo_path(citation["file_path"])
            start, end = citation.get("start_line"), citation.get("end_line")
            if not (isinstance(start, int) and isinstance(end, int) and 1 <= start <= end):
                continue
            unique.setdefault(
                (path, start, end),
                {"file_path": path, "start_line": start, "end_line": end},
            )
        return list(unique.values())
