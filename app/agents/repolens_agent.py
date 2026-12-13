"""
RepoLens Code Investigation Agent using Google ADK.

Agent definition:
- Name: repolens_code_agent
- Configurable Gemini model via GEMINI_MODEL
- Vertex AI + Application Default Credentials (ADC) as mandatory production auth
- Clear instructions: investigate before answering, cite file ranges, no invented symbols/lines
"""

import logging
from typing import List, Any, Optional

from google import genai
from app.config import settings

logger = logging.getLogger(__name__)

# System instructions enforcing strict evidence, citation, and investigation rules
AGENT_INSTRUCTIONS = """You are repolens_code_agent, an expert software architecture and code analysis agent.
Your objective is to answer user questions about a code repository by actively investigating the code using your provided tools.

INVESTIGATION RULES:
1. Active Investigation: Always call relevant tools (e.g. `get_repository_structure`, `retrieve_relevant_chunks`, `search_code`, or `read_file_range`) before giving a final answer. Do NOT guess code details.
2. Grounded Claims: Every claim you make about code, classes, functions, or file contents MUST be grounded in evidence returned by your tools.
3. No Hallucinations: NEVER invent file paths, symbol names, function signatures, or line numbers.
4. Exact Citations: Include precise file paths and line ranges for all code references in standard format, e.g., `app/main.py:L10-25`.
5. Insufficient Evidence: If the retrieved code is insufficient to answer the user's question, state clearly: "Insufficient evidence found in the indexed repository to answer this question."
6. Bounded Investigation: Use no more than four focused tool calls. After retrieval, synthesize the best supported answer immediately; do not keep searching for perfect evidence.

SAFETY & CONSTRAINTS:
- Do NOT perform code execution.
- Do NOT write or modify files.
- Keep tool calls focused and limited.
"""


class RepoLensAgent:
    """Wrapper and factory for repolens_code_agent using Google ADK."""

    def __init__(self, tools: List[Any], model_name: Optional[str] = None):
        self.tools = tools
        self.model_name = model_name or settings.GEMINI_MODEL
        self.client = self._init_genai_client()
        self.agent_instance = self._build_adk_agent()

    def _init_genai_client(self) -> Optional[genai.Client]:
        """
        Initialize Google GenAI client.
        Production MUST use Vertex AI + ADC.
        GEMINI_API_KEY is allowed ONLY as an explicit local-development fallback.
        Returns None when neither is configured, which disables the agent.
        """
        if settings.USE_VERTEX_AI or (settings.GCP_PROJECT and not settings.GEMINI_API_KEY):
            logger.info(
                "Initializing GenAI client with Vertex AI ADC (project=%s, location=%s, model=%s)",
                settings.GCP_PROJECT,
                settings.GCP_LOCATION,
                self.model_name,
            )
            client_args = {"vertexai": True}
            if settings.GCP_PROJECT:
                client_args["project"] = settings.GCP_PROJECT
            if settings.GCP_LOCATION:
                client_args["location"] = settings.GCP_LOCATION
            return genai.Client(**client_args)
        elif settings.GEMINI_API_KEY:
            logger.info("Initializing GenAI client with GEMINI_API_KEY (Local Dev Fallback)")
            return genai.Client(api_key=settings.GEMINI_API_KEY)
        else:
            logger.warning(
                "Neither GEMINI_API_KEY nor Vertex AI is configured; "
                "the ADK agent is unavailable."
            )
            return None

    def _build_adk_agent(self) -> Any:
        """Build the native ADK agent with the same authenticated Gemini client settings."""
        if self.client is None:
            return None
        try:
            from google.adk.agents import Agent
            from google.adk.models.google_llm import Gemini

            client_kwargs = {}
            if settings.USE_VERTEX_AI or (
                settings.GCP_PROJECT and not settings.GEMINI_API_KEY
            ):
                client_kwargs = {
                    "vertexai": True,
                    "project": settings.GCP_PROJECT,
                    "location": settings.GCP_LOCATION,
                }
            elif settings.GEMINI_API_KEY:
                client_kwargs = {"api_key": settings.GEMINI_API_KEY}

            agent = Agent(
                name="repolens_code_agent",
                model=Gemini(
                    model=self.model_name,
                    client_kwargs=client_kwargs,
                ),
                instruction=AGENT_INSTRUCTIONS,
                tools=self.tools,
                timeout=25,
            )
            logger.info("Successfully created ADK Agent: repolens_code_agent")
            return agent
        except Exception as exc:
            logger.warning("Could not instantiate native google.adk.agents.Agent: %s", exc)
            return None
