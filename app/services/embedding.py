"""
Embedding service – generates vector embeddings for code chunks.

Uses the free `sentence-transformers/all-MiniLM-L6-v2` model by default via fastembed
(384-dimensional vectors).
"""

import logging
from typing import List

from app.config import settings

logger = logging.getLogger(__name__)


class EmbeddingService:
    """Generate vector embeddings using a free HuggingFace model."""

    _model = None  # lazy-loaded singleton

    @classmethod
    def _get_model(cls):
        """Lazy-load the fastembed model."""
        if cls._model is None:
            from fastembed import TextEmbedding

            logger.info(
                "Loading embedding model: %s", settings.EMBEDDING_MODEL
            )
            cls._model = TextEmbedding(model_name=settings.EMBEDDING_MODEL)
            logger.info("Embedding model loaded successfully")
        return cls._model

    @classmethod
    def generate_embedding(cls, text: str) -> List[float]:
        """Generate a single embedding vector."""
        model = cls._get_model()
        # fastembed returns a generator of numpy arrays
        embeddings = list(model.embed([text]))
        return embeddings[0].tolist()

    @classmethod
    def generate_embeddings_batch(
        cls,
        texts: List[str],
        batch_size: int = 64,
    ) -> List[List[float]]:
        """Generate embeddings for a batch of texts."""
        model = cls._get_model()
        logger.info("Generating embeddings for %d texts", len(texts))

        all_embeddings: List[List[float]] = []

        for i in range(0, len(texts), batch_size):
            batch = texts[i : i + batch_size]
            embeddings = list(model.embed(batch))
            all_embeddings.extend([e.tolist() for e in embeddings])

            logger.debug(
                "Embedded batch %d/%d",
                i // batch_size + 1,
                (len(texts) + batch_size - 1) // batch_size,
            )

        return all_embeddings

    @classmethod
    def dimension(cls) -> int:
        """Return the embedding dimension."""
        return settings.EMBEDDING_DIMENSION
