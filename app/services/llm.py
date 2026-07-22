"""
LLM Provider interface and implementations.
"""

import abc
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
            logger.warning("Neither GEMINI_API_KEY nor Vertex AI settings configured; falling back to default genai.Client()")
            self.client = genai.Client()

    async def generate_answer(self, prompt: str) -> Optional[str]:
        """Call Gemini API for text generation."""
        try:
            # We use synchronous generate_content in a background thread or async wrapper if SDK provides it.
            # Using the genai SDK, `generate_content` is synchronous by default unless we use `aio`.
            # We'll use the async version: `client.aio.models.generate_content`
            response = await self.client.aio.models.generate_content(
                model=self.model_name,
                contents=prompt,
                config=genai.types.GenerateContentConfig(
                    temperature=0.2,
                    max_output_tokens=512,
                )
            )
            return response.text
        except Exception as exc:
            logger.error("LLM generation failed: %s", exc)
            return None


def get_llm_provider() -> LLMProvider:
    """Factory to get the configured LLM provider."""
    # For now we always return Gemini.
    return GeminiLLMProvider()
