"""
LLM Provider interface and implementations.
"""

import abc
import asyncio
import logging
from typing import Optional

from google import genai
from app.config import settings

logger = logging.getLogger(__name__)


class LLMProvider(abc.ABC):
    """Abstract base class for LLM providers."""

    @abc.abstractmethod
    async def generate_answer(self, prompt: str) -> Optional[str]:
        """Generate an answer based on the prompt."""
        pass


class GeminiLLMProvider(LLMProvider):
    """LLM Provider using Google Gemini API."""

    def __init__(self):
        self.model_name = settings.LLM_MODEL
        self.model_used = "extractive-fallback"
        self.client = None
        if settings.USE_VERTEX_AI or (settings.GCP_PROJECT and not settings.GEMINI_API_KEY):
            logger.info("Initializing GenAI client with Vertex AI ADC (project=%s, location=%s)", settings.GCP_PROJECT, settings.GCP_LOCATION)
            client_args = {"vertexai": True}
            if settings.GCP_PROJECT:
                client_args["project"] = settings.GCP_PROJECT
            if settings.GCP_LOCATION:
                client_args["location"] = settings.GCP_LOCATION
            self.client = genai.Client(**client_args)
        elif settings.GEMINI_API_KEY:
            logger.info("Initializing GenAI client with GEMINI_API_KEY")
            self.client = genai.Client(api_key=settings.GEMINI_API_KEY)
        else:
            logger.warning(
                "Neither GEMINI_API_KEY nor Vertex AI is configured; "
                "Classic RAG will use extractive fallback mode."
            )

    async def generate_answer(self, prompt: str) -> Optional[str]:
        """Call Gemini API for text generation with candidate model fallback and local context synthesis backup."""
        if self.client is None:
            return self._generate_extractive_fallback(prompt)

        unique_models = self._candidate_models()

        for model in unique_models:
            try:
                response = await asyncio.wait_for(
                    self.client.aio.models.generate_content(
                        model=model,
                        contents=prompt,
                        config=genai.types.GenerateContentConfig(
                            temperature=0.2,
                            max_output_tokens=1024,
                        ),
                    ),
                    timeout=settings.LLM_REQUEST_TIMEOUT_SECONDS,
                )
                if response and response.text:
                    self.model_used = model
                    return response.text
            except asyncio.TimeoutError:
                logger.warning(
                    "LLM generation timed out after %.1fs with model %s",
                    settings.LLM_REQUEST_TIMEOUT_SECONDS,
                    model,
                )
            except Exception as exc:
                logger.warning("LLM generation failed with model %s: %s", model, exc)
                error_text = str(exc).upper()
                # Authentication failures apply to every model. Availability,
                # permission, and quota failures can be model-specific, so keep
                # walking the quality-first fallback ladder for those cases.
                if any(marker in error_text for marker in ("UNAUTHENTICATED", "API_KEY_INVALID")):
                    break

        # Smart Extractive Synthesis Fallback when cloud LLM API quota/key is limited
        self.model_used = "extractive-fallback"
        logger.info("Falling back to RAG context extraction engine.")
        return self._generate_extractive_fallback(prompt)

    def _candidate_models(self) -> list[str]:
        """Return strongest-to-cheapest Gemini candidates without duplicates."""
        candidates = [
            self.model_name,
            "gemini-3.5-flash",
            "gemini-3.5-flash-lite",
        ]
        return list(dict.fromkeys(model for model in candidates if model))

    def _generate_extractive_fallback(self, prompt: str) -> str:
        """Construct a clean, formatted synthesis directly from retrieved context."""
        context_marker = "CONTEXT:\n"
        question_marker = "\n\nQUESTION: "
        
        context_str = ""
        question_str = "Codebase Investigation"
        
        if context_marker in prompt and question_marker in prompt:
            parts = prompt.split(context_marker, 1)[1].split(question_marker, 1)
            context_str = parts[0]
            question_str = parts[1].split("\n\nANSWER:")[0].strip()

        header = f"### Code Analysis: {question_str}\n\n"
        header += "Based on vector search over indexed repository files, here are the key findings:\n\n"
        
        if not context_str:
            return header + "No detailed source snippets were retrieved for this query."

        sources_blocks = context_str.strip().split("--- Source ")
        findings = []
        for block in sources_blocks:
            if not block.strip():
                continue
            lines = block.strip().split("\n")
            header_line = lines[0]  # e.g., "1: app/main.py (lines 1-20) ---"
            file_info = header_line.split("---")[0].strip()
            code_body = "\n".join(lines[1:8])  # top lines snippet
            
            findings.append(
                f"#### `{file_info}`\n"
                f"```python\n{code_body}\n```"
            )

        summary = "\n\n".join(findings)
        summary += (
            "\n\n> *RepoLens used extractive RAG because the generative model "
            "was unavailable. Source citations remain grounded in the index.*"
        )
        return header + summary


def get_llm_provider() -> LLMProvider:
    """Factory to get the configured LLM provider."""
    # For now we always return Gemini.
    return GeminiLLMProvider()
