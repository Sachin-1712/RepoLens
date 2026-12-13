"""
QA Engine – Retrieval-Augmented Generation for code questions.

1. Embed the user's question
2. Find similar code chunks via pgvector cosine similarity
3. Build a prompt with retrieved context
4. Generate an answer using Gemini, or an extractive summary without it
5. Verify each cited span against the stored source snapshot
"""

import logging
import time
from typing import Dict, List, Optional

from app.services.llm import get_llm_provider
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.repository import Repository
from app.models.source_file import SourceFile
from app.services.embedding import EmbeddingService
from app.services.evidence import normalize_repo_path, verify_citation_span

logger = logging.getLogger(__name__)


class QAEngine:
    """RAG-based question answering over code repositories."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def answer(
        self, repo_id: int, question: str
    ) -> Dict:
        """
        Full RAG pipeline:
        question → embedding → retrieval → prompt → LLM → answer
        """
        start = time.perf_counter()

        # 1. Embed the question
        q_embedding = EmbeddingService.generate_embedding(question)

        # 2. Retrieve similar code chunks using pgvector
        relevant_chunks = await self._retrieve_chunks(
            repo_id, q_embedding, top_k=5
        )

        if not relevant_chunks:
            return {
                "answer": (
                    "I couldn't find relevant code in this repository "
                    "to answer your question."
                ),
                "confidence_score": 0.0,
                "sources": [],
                "model_used": "none",
                "processing_time_ms": int(
                    (time.perf_counter() - start) * 1000
                ),
                "error": False,
            }

        # 3. Build the context prompt
        context = self._build_context(relevant_chunks)
        prompt = self._build_prompt(question, context)

        # 4. Generate answer via LLM
        answer_text, model_used = await self._generate_answer(prompt)

        # 5. Build sources list
        sources = await self._build_sources(repo_id, relevant_chunks)

        return {
            "answer": answer_text,
            "confidence_score": round(
                max(c["similarity"] for c in relevant_chunks), 3
            ),
            "sources": sources,
            "model_used": model_used,
            "processing_time_ms": int((time.perf_counter() - start) * 1000),
            "error": answer_text is None,
        }

    # ── Retrieval via pgvector ───────────────────────────

    async def _retrieve_chunks(
        self, repo_id: int, query_embedding: List[float], top_k: int = 5
    ) -> List[Dict]:
        """Find the most similar code chunks using cosine distance."""
        embedding_str = "[" + ",".join(str(x) for x in query_embedding) + "]"

        sql = text(
            """
            SELECT
                id, file_path, chunk_text, chunk_type,
                line_start, line_end, language, symbol_name,
                1 - (embedding <=> CAST(:embedding AS vector)) AS similarity
            FROM code_chunks
            WHERE repository_id = :repo_id
              AND embedding IS NOT NULL
            ORDER BY embedding <=> CAST(:embedding AS vector)
            LIMIT :top_k
            """
        )

        result = await self.db.execute(
            sql,
            {
                "repo_id": repo_id,
                "embedding": embedding_str,
                "top_k": top_k,
            },
        )
        rows = result.fetchall()

        return [
            {
                "id": row.id,
                "file_path": normalize_repo_path(row.file_path),
                "chunk_text": row.chunk_text,
                "chunk_type": row.chunk_type,
                "line_start": row.line_start,
                "line_end": row.line_end,
                "language": row.language,
                "symbol_name": row.symbol_name,
                "similarity": float(row.similarity),
            }
            for row in rows
        ]

    # ── Evidence ─────────────────────────────────────────

    async def _build_sources(self, repo_id: int, chunks: List[Dict]) -> List[Dict]:
        """
        Cite each chunk, checking its lines against the stored source snapshot.

        Repositories indexed before snapshots existed have nothing to check
        against, so their sources are reported as unverified candidates.
        """
        paths = {chunk["file_path"] for chunk in chunks}
        rows = await self.db.execute(
            select(SourceFile.file_path, SourceFile.content).where(
                SourceFile.repository_id == repo_id, SourceFile.file_path.in_(paths)
            )
        )
        contents = {row.file_path: row.content for row in rows.all()}
        commit_sha = await self.db.scalar(
            select(Repository.commit_sha).where(Repository.id == repo_id)
        )

        sources = []
        for chunk in chunks:
            citation = verify_citation_span(
                contents.get(chunk["file_path"]),
                chunk["file_path"],
                chunk["line_start"] or 0,
                chunk["line_end"] or 0,
                commit_sha=commit_sha,
                symbol_name=chunk.get("symbol_name"),
                relevance_score=round(chunk["similarity"], 3),
            )
            sources.append({
                "file": citation.file_path,
                "line_start": citation.line_start,
                "line_end": citation.line_end,
                "relevance_score": citation.relevance_score,
                "snippet": citation.snippet or chunk["chunk_text"][:500],
                "symbol_name": citation.symbol_name,
                "commit_sha": citation.commit_sha,
                "verified": citation.verified,
                "evidence_type": citation.evidence_type,
            })
        return sources

    # ── Prompt construction ──────────────────────────────

    @staticmethod
    def _build_context(chunks: List[Dict]) -> str:
        parts: List[str] = []
        for i, chunk in enumerate(chunks, 1):
            parts.append(
                f"--- Source {i}: {chunk['file_path']} "
                f"(lines {chunk['line_start']}-{chunk['line_end']}) ---\n"
                f"{chunk['chunk_text']}\n"
            )
        return "\n".join(parts)

    @staticmethod
    def _build_prompt(question: str, context: str) -> str:
        return f"""You are an expert code analyst. Answer the following question 
about a codebase using ONLY the provided source code context. 
Be specific, reference file names and line numbers when relevant.

CONTEXT:
{context}

QUESTION: {question}

ANSWER:"""

    # ── LLM call (Gemini API) ─────────────────────────────

    async def _generate_answer(self, prompt: str) -> tuple[str, str]:
        """Call Gemini API for text generation."""
        llm = get_llm_provider()
        answer = await llm.generate_answer(prompt)
        return answer or "", getattr(llm, "model_used", settings.LLM_MODEL)
