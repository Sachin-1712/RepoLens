"""
Code retrieval over in-memory source snapshots.

``EvidenceRetriever`` ranks AST chunks with a code-aware, field-weighted BM25 and
verifies every span it returns. ``BaselineChunkRetriever`` is the deliberately
plain bag-of-words ranking the evaluation compares it against.
"""

import logging
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Dict, Iterable, List, Optional, Sequence, Set, Union

from app.services.chunking import ChunkingService, CodeChunkData
from app.services.evidence import split_source_lines, verify_citation_span
from app.services.ingestion import IngestionService

logger = logging.getLogger(__name__)


@dataclass
class RetrievalCandidate:
    """A ranked span. EvidenceRetriever scores are comparable and lie in [0, 1]."""

    file_path: str
    line_start: int
    line_end: int
    score: float
    chunk_type: str = "block"
    symbol_name: Optional[str] = None
    parent_symbol: Optional[str] = None
    signature: Optional[str] = None
    docstring: Optional[str] = None
    snippet: str = ""
    language: str = "unknown"
    verified: bool = True
    evidence_type: str = "verified_span"


def load_source_files(repo_path: Union[str, Path]) -> Dict[str, str]:
    """Read every supported file under a directory, keyed by POSIX path."""
    root = Path(repo_path)
    if not root.is_dir():
        raise NotADirectoryError(f"Not a directory: {root}")
    sources = {}
    for path in IngestionService.discover_code_files(str(root)):
        content = IngestionService.read_file_safe(path)
        if content is not None:
            sources[path.relative_to(root).as_posix()] = content
    return sources


def chunk_sources(sources: Dict[str, str]) -> List[CodeChunkData]:
    """Chunk every file in a snapshot."""
    return [
        chunk
        for path, content in sources.items()
        for chunk in ChunkingService.chunk_content(
            path, content, ChunkingService.detect_language(path)
        )
    ]


def _candidate(chunk: CodeChunkData, score: float, **evidence) -> RetrievalCandidate:
    return RetrievalCandidate(
        file_path=chunk.file_path,
        line_start=chunk.line_start,
        line_end=chunk.line_end,
        score=round(score, 6),
        chunk_type=chunk.chunk_type,
        symbol_name=chunk.symbol_name,
        parent_symbol=chunk.parent_symbol,
        signature=chunk.signature,
        docstring=chunk.docstring,
        language=chunk.language,
        **evidence,
    )


def _rank(chunks: Sequence[CodeChunkData], scores: Dict[int, float]) -> List[int]:
    """Order chunk indexes by score, breaking ties by position in the repository."""
    return sorted(
        (index for index, score in scores.items() if score > 0),
        key=lambda index: (
            -scores[index], chunks[index].file_path,
            chunks[index].line_start, chunks[index].line_end,
        ),
    )


# ── Baseline ─────────────────────────────────────────────

class BaselineChunkRetriever:
    """
    Cosine similarity between raw term counts of the query and each chunk.

    It knows nothing about symbols, paths, or nesting, and does not check its
    spans against the source, so its results are only retrieval candidates.
    """

    def __init__(self, chunks: Sequence[CodeChunkData]):
        self.chunks = list(chunks)
        self._terms = [self._count(chunk.chunk_text) for chunk in self.chunks]
        self._norms = [
            math.sqrt(sum(count * count for count in terms.values()))
            for terms in self._terms
        ]

    @staticmethod
    def _count(text: str) -> Counter:
        return Counter(re.findall(r"\w+", text.lower()))

    @classmethod
    def from_directory(cls, repo_path: Union[str, Path]) -> "BaselineChunkRetriever":
        return cls(chunk_sources(load_source_files(repo_path)))

    def search(self, query: str, top_k: int = 5) -> List[RetrievalCandidate]:
        terms = self._count(query)
        norm = math.sqrt(sum(count * count for count in terms.values()))
        scores = {}
        for index, chunk_terms in enumerate(self._terms):
            overlap = sum(count * chunk_terms[term] for term, count in terms.items())
            if overlap:
                scores[index] = overlap / (norm * self._norms[index])
        return [
            _candidate(
                self.chunks[index],
                scores[index],
                snippet=self.chunks[index].chunk_text[:500],
                verified=False,
                evidence_type="retrieval_candidate",
            )
            for index in _rank(self.chunks, scores)[:max(0, top_k)]
        ]


# ── Code-aware text processing ───────────────────────────

IDENTIFIER = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
WORD_PARTS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
STOP_WORDS = frozenset(
    "a an and are as at be been but by can do does for from had has have how i if in "
    "into is it its of on or that the their them then there these they this to was "
    "were what when where which while who why will with would you "
    "code codebase file function method class implemented implementation".split()
)


def _stem(word: str) -> str:
    """Fold common English inflections so "redirects" matches "redirect"."""
    for suffix, replacement, minimum in (
        ("ies", "y", 5), ("sses", "ss", 5), ("ing", "", 6), ("ed", "", 5), ("s", "", 4),
    ):
        if word.endswith(suffix) and len(word) >= minimum:
            if suffix == "s" and word.endswith(("ss", "us", "is")):
                return word
            word = word[:-len(suffix)] + replacement
            if suffix in ("ing", "ed") and len(word) > 3 and word[-1] == word[-2] != "s":
                word = word[:-1]  # "dropped" -> "drop"
            break
    return word[:-1] if len(word) > 4 and word.endswith("e") else word


def tokenize_code(text: str) -> List[str]:
    """
    Split identifiers into searchable words.

    camelCase, PascalCase, snake_case and dotted names are broken into stemmed
    parts, and multi-part names are also kept whole.
    """
    tokens = []
    for word in re.findall(r"\w+", text):
        parts = WORD_PARTS.findall(word) or [word]
        if len(parts) > 1:
            tokens.append(word.strip("_").lower())
        tokens.extend(_stem(part.lower()) for part in parts)
    return tokens


def _is_code_like(identifier: str) -> bool:
    """Tell ``iter_lines``, ``HTTPAdapter`` and ``a.b`` from ordinary words."""
    return (
        "." in identifier
        or "_" in identifier.strip("_")
        or identifier.startswith("_")
        or (len(re.findall(r"[A-Z]", identifier)) > 1 and not identifier.isupper())
    )


# ── Evidence retriever ───────────────────────────────────

# BM25F: field -> (weight, length normalisation)
FIELDS = {"symbol": (4.0, 0.3), "path": (1.5, 0.3), "docstring": (2.0, 0.5), "text": (1.0, 0.75)}
K1 = 1.2
RRF_K = 60

ASKS_TESTS = re.compile(r"\btest(?:s|ed)?\s+(?:for|that|which|cases?|files?|suites?|coverage|cover)"
                        r"|\b(?:unit|integration|which|what)\s+tests?\b|\btest_\w+|\btests/", re.I)
ASKS_DOCS = re.compile(r"\b(?:docs?|documentation|documented|readme|changelog|examples?|"
                       r"tutorial|install(?:ation)?|licen[cs]e|contributing)\b", re.I)
ASKS_PACKAGE = re.compile(r"__init__|\b(?:package|exports?|exported|public api)\b", re.I)
ASKS_OVERVIEW = re.compile(
    r"\b(?:overview|responsib\w+|purpose|role)\b|\bwhat\s+(?:is|does|are)\b|\bclass\b", re.I
)
IS_TEST = re.compile(r"(?:^|/)tests?/|(?:^|/)(?:test_[^/]*|[^/]*_test|conftest)\.\w+$")
IS_DOC = re.compile(r"(?:^|/)(?:docs?|examples?)/")
MODULE_NAME = re.compile(r"^([A-Za-z_]\w*)\s*(?::[^=\n]+)?=(?!=)", re.M)
OVERLOAD = re.compile(r"^\s*@(?:\w+\.)?overload\b", re.M)


class EvidenceRetriever:
    """Field-weighted, symbol-aware retrieval that returns verified spans."""

    def __init__(
        self,
        chunks: Sequence[CodeChunkData],
        sources: Dict[str, str],
        use_embeddings: bool = False,
    ):
        self.chunks = list(chunks)
        self.sources = sources
        self.use_embeddings = use_embeddings
        self._vectors = None
        self._class_names = {
            chunk.symbol_name for chunk in self.chunks if chunk.chunk_type == "class"
        }
        # Constants and aliases are only named in the text of module-level blocks.
        self._names = [
            [chunk.symbol_name] if chunk.symbol_name
            else MODULE_NAME.findall(chunk.chunk_text) if chunk.language == "python"
            else []
            for chunk in self.chunks
        ]
        self._fields = self._build_fields()
        self._lengths = {
            name: [sum(terms.values()) for terms in column]
            for name, column in self._fields.items()
        }
        self._average_lengths = {
            name: sum(lengths) / len(lengths) if any(lengths) else 1.0
            for name, lengths in self._lengths.items()
        }
        self._document_frequency = Counter(
            term
            for index in range(len(self.chunks))
            for term in set().union(*(column[index] for column in self._fields.values()))
        )

    @classmethod
    def from_sources(
        cls, sources: Dict[str, str], use_embeddings: bool = False
    ) -> "EvidenceRetriever":
        return cls(chunk_sources(sources), sources, use_embeddings)

    @classmethod
    def from_directory(
        cls, repo_path: Union[str, Path], use_embeddings: bool = False
    ) -> "EvidenceRetriever":
        return cls.from_sources(load_source_files(repo_path), use_embeddings)

    # ── Index ────────────────────────────────────────────

    def _build_fields(self) -> Dict[str, List[Counter]]:
        methods: Dict[tuple, List[CodeChunkData]] = {}
        for chunk in self.chunks:
            if chunk.parent_symbol in self._class_names:
                methods.setdefault((chunk.file_path, chunk.parent_symbol), []).append(chunk)

        fields: Dict[str, List[Counter]] = {name: [] for name in FIELDS}
        for chunk, names in zip(self.chunks, self._names):
            text = chunk.chunk_text
            if chunk.chunk_type == "class":
                # Methods are indexed separately; a class matches on its own body.
                text = self._without(
                    chunk, methods.get((chunk.file_path, chunk.symbol_name), [])
                )
            values = {
                "symbol": " ".join([*names, chunk.signature or ""]),
                "path": str(PurePosixPath(chunk.file_path).with_suffix("")),
                "docstring": chunk.docstring or "",
                "text": text,
            }
            for name, value in values.items():
                fields[name].append(Counter(tokenize_code(value)))
        return fields

    @staticmethod
    def _without(chunk: CodeChunkData, nested: Iterable[CodeChunkData]) -> str:
        covered: Set[int] = set()
        for child in nested:
            covered.update(range(child.line_start, child.line_end + 1))
        return "\n".join(
            line
            for number, line in enumerate(split_source_lines(chunk.chunk_text), chunk.line_start)
            if number not in covered
        )

    # ── Scoring ──────────────────────────────────────────

    def _lexical_scores(self, query: str) -> Dict[int, float]:
        """BM25F, divided by the score of a chunk saturated with every query term."""
        terms = {
            term for term in tokenize_code(query)
            if term not in STOP_WORDS and len(term) > 1
        }
        if not terms or not self.chunks:
            return {}
        total = len(self.chunks)
        weights = {
            term: math.log(1 + (total - frequency + 0.5) / (frequency + 0.5))
            for term in terms
            for frequency in [self._document_frequency[term]]
        }
        ideal = sum(weights.values())
        scores: Dict[int, float] = {}
        for index in range(total):
            score = 0.0
            for term, weight in weights.items():
                frequency = 0.0
                for name, (field_weight, b) in FIELDS.items():
                    counts = self._fields[name][index]
                    count = counts.get(term)
                    if count:
                        length = self._lengths[name][index] / self._average_lengths[name]
                        frequency += field_weight * count / (1 - b + b * length)
                if frequency:
                    score += weight * frequency / (K1 + frequency)
            if score:
                scores[index] = score / ideal
        return scores

    def _adjust(self, query: str, scores: Dict[int, float]) -> Dict[int, float]:
        """Apply symbol boosts and scope penalties, keeping scores within [0, 1]."""
        mentioned = [match.lower() for match in IDENTIFIER.findall(query)]
        identifiers = {
            match.lower() for match in IDENTIFIER.findall(query) if _is_code_like(match)
        }
        files = tuple(
            "/" + match.lower() for match in re.findall(r"[\w./-]+\.[A-Za-z]{1,5}\b", query)
        )
        wants_overview = bool(ASKS_OVERVIEW.search(query))
        wants_tests = bool(ASKS_TESTS.search(query))
        wants_docs = bool(ASKS_DOCS.search(query))
        wants_package = bool(ASKS_PACKAGE.search(query))

        adjusted = {}
        for index, score in scores.items():
            chunk = self.chunks[index]
            names = [name.lower() for name in self._names[index]]
            symbol = (chunk.symbol_name or "").lower()
            named_class = (
                chunk.chunk_type == "class" and symbol.rpartition(".")[2] in mentioned
            )

            boost = max(
                (self._symbol_boost(identifier, names) for identifier in identifiers),
                default=0.0,
            )
            if (chunk.parent_symbol or "").lower() in identifiers:
                boost = max(boost, 0.2)
            if named_class and wants_overview:
                boost = max(boost, 0.5)
            if files and f"/{chunk.file_path.lower()}".endswith(files):
                boost = max(boost, 0.4)
            # Move part of the way from the current score towards 1.
            score = 1 - (1 - score) * (1 - boost)

            path = chunk.file_path
            if bool(IS_TEST.search(path)) != wants_tests:
                score *= 0.35
            elif (
                IS_DOC.search(path) or chunk.language in ("markdown", "text")
            ) and not wants_docs:
                score *= 0.5
            if path.endswith("__init__.py") and not wants_package:
                score *= 0.7

            if chunk.chunk_type == "class":
                # A method answers more precisely than the class around it.
                if not (named_class and wants_overview):
                    score *= 0.6
            elif chunk.chunk_type == "block":
                if chunk.language == "python" and not boost:
                    score *= 0.7
            elif OVERLOAD.search(chunk.chunk_text):
                score *= 0.3  # a typing stub has no behaviour to cite
            elif chunk.parent_symbol and chunk.parent_symbol not in self._class_names:
                score *= 0.85  # prefer the function that owns a nested helper
            adjusted[index] = score
        return adjusted

    @staticmethod
    def _symbol_boost(identifier: str, names: Iterable[str]) -> float:
        tail = identifier.rpartition(".")[2]
        best = 0.0
        for name in names:
            if name == identifier:
                return 0.8
            if name.endswith("." + identifier):
                best = max(best, 0.7)
            elif "." in identifier and name.rpartition(".")[2] == tail:
                best = max(best, 0.3)  # e.g. the method is defined on a base class
        return best

    # ── Optional dense retrieval ─────────────────────────

    def _dense_scores(self, query: str) -> Dict[int, float]:
        import numpy as np

        from app.services.embedding import EmbeddingService

        if self._vectors is None:
            vectors = np.asarray(EmbeddingService.generate_embeddings_batch([
                f"{chunk.file_path}\n{chunk.symbol_name or ''}\n{chunk.chunk_text}"
                for chunk in self.chunks
            ]))
            self._vectors = vectors / np.linalg.norm(vectors, axis=1, keepdims=True)
        vector = np.asarray(EmbeddingService.generate_embedding(query))
        similarity = self._vectors @ (vector / np.linalg.norm(vector))
        return {index: float(value) for index, value in enumerate(similarity) if value > 0}

    def _scores(self, query: str) -> Dict[int, float]:
        lexical = self._adjust(query, self._lexical_scores(query))
        if not self.use_embeddings or not self.chunks:
            return lexical
        try:
            dense = self._adjust(query, self._dense_scores(query))
        except Exception as exc:
            logger.warning("Embeddings unavailable; using lexical retrieval only: %s", exc)
            return lexical
        # Reciprocal rank fusion, scaled so first place in both rankings is 1.
        fused: Counter = Counter()
        for scores in (lexical, dense):
            for rank, index in enumerate(_rank(self.chunks, scores), 1):
                fused[index] += (RRF_K + 1) / (RRF_K + rank) / 2
        return dict(fused)

    # ── Search ───────────────────────────────────────────

    def search(self, query: str, top_k: int = 5) -> List[RetrievalCandidate]:
        """Return up to ``top_k`` spans, best first, each checked against its source."""
        scores = self._scores(query) if query.strip() else {}
        selected: List[CodeChunkData] = []
        results: List[RetrievalCandidate] = []
        for index in _rank(self.chunks, scores):
            if len(results) >= top_k:
                break
            chunk = self.chunks[index]
            if any(
                other.chunk_type == "function"
                and other.file_path == chunk.file_path
                and other.line_start <= chunk.line_start
                and chunk.line_end <= other.line_end
                for other in selected
            ):
                continue  # already quoted as part of the enclosing function
            selected.append(chunk)
            citation = verify_citation_span(
                self.sources.get(chunk.file_path),
                chunk.file_path,
                chunk.line_start,
                chunk.line_end,
                symbol_name=chunk.symbol_name,
            )
            results.append(_candidate(
                chunk,
                scores[index],
                snippet=citation.snippet,
                verified=citation.verified,
                evidence_type=citation.evidence_type,
            ))
        return results
