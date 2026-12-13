"""Span slicing, citation verification, and the retrieval built on them."""

import pytest

from app.services.evidence import slice_source_lines, verify_citation_span
from app.services.retrieval import (
    BaselineChunkRetriever,
    EvidenceRetriever,
    tokenize_code,
)

SOURCE = "def a():\n    return 1\n\n\ndef b():\n    return 2\n"

SESSIONS = '''"""Sessions."""

DEFAULT_REDIRECT_LIMIT = 30


class BaseSession:
    """Shared behaviour."""

    def mergeSettings(self, request):
        """Combine request and session settings."""
        return {**self.settings, **request.settings}


class Session(BaseSession):
    """Sends requests and keeps cookies between them."""

    def __init__(self):
        self.adapters = {}

    def mount_adapter(self, prefix, adapter):
        """Register a connection adapter for a URL prefix."""
        self.adapters[prefix] = adapter

    def send_request(self, request):
        """Send a prepared request through its adapter."""
        adapter = self.adapters[request.prefix]
        return adapter.send(request)
'''
TEST_SESSIONS = '''def test_mount_adapter():
    """Register a connection adapter for a URL prefix."""
    session.mount_adapter("https://", adapter)
'''


# ── Slicing ──────────────────────────────────────────────

def test_slice_returns_exact_inclusive_lines():
    assert slice_source_lines(SOURCE, 5, 6) == {
        "total_lines": 6,
        "start_line": 5,
        "end_line": 6,
        "lines": [
            {"line_number": 5, "text": "def b():"},
            {"line_number": 6, "text": "    return 2"},
        ],
        "content": "def b():\n    return 2",
    }


@pytest.mark.parametrize("arguments, expected", [
    ((), (1, 6, 6)),
    ((-3, 2), (1, 2, 2)),
    ((5, 99), (5, 6, 2)),
    ((1, None, 4), (1, 4, 4)),
    ((50, 60), (50, 49, 0)),
])
def test_slice_clamps_to_the_file_and_limit(arguments, expected):
    result = slice_source_lines(SOURCE, *arguments)
    assert (result["start_line"], result["end_line"], len(result["lines"])) == expected


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_slice_counts_every_newline_style(newline):
    result = slice_source_lines(SOURCE.replace("\n", newline), 5, 5)
    assert (result["total_lines"], result["content"]) == (6, "def b():")


def test_slice_of_empty_source():
    result = slice_source_lines("")
    assert (result["total_lines"], result["lines"], result["content"]) == (0, [], "")


# ── Verification ─────────────────────────────────────────

def test_verified_citation_quotes_the_source():
    citation = verify_citation_span(
        SOURCE, "pkg\\m.py", 5, 6, commit_sha="abc", symbol_name="b", relevance_score=0.5
    )
    assert (citation.file_path, citation.verified, citation.evidence_type) == (
        "pkg/m.py", True, "verified_span"
    )
    assert citation.snippet == "def b():\n    return 2"
    assert (citation.commit_sha, citation.symbol_name, citation.relevance_score) == (
        "abc", "b", 0.5
    )
    assert verify_citation_span(SOURCE, "m.py", 1, 6, max_snippet_chars=5).snippet == "def a"


@pytest.mark.parametrize("source, start, end", [
    (SOURCE, 0, 2), (SOURCE, 3, 2), (SOURCE, 1, 7), (None, 1, 1), ("", 1, 1),
])
def test_ranges_that_do_not_exist_are_not_verified(source, start, end):
    citation = verify_citation_span(source, "m.py", start, end)
    assert (citation.verified, citation.evidence_type, citation.snippet) == (
        False, "retrieval_candidate", ""
    )


# ── Tokenizer ────────────────────────────────────────────

@pytest.mark.parametrize("text, parts", [
    ("mergeEnvironmentSettings", {"merg", "environment", "setting"}),
    ("HTTPAdapter", {"http", "adapter"}),
    ("resolve_redirects", {"resolv", "redirect", "resolve_redirects"}),
    ("Session.send", {"session", "send"}),
])
def test_identifiers_are_split_into_words(text, parts):
    assert parts <= set(tokenize_code(text))


@pytest.mark.parametrize("words", [
    "close closes closed closing",
    "redirect redirects redirected",
    "drop drops dropped dropping",
    "query queries",
])
def test_inflections_share_a_token(words):
    assert len(set(tokenize_code(words))) == 1


# ── Retrieval ────────────────────────────────────────────

@pytest.fixture
def retriever():
    return EvidenceRetriever.from_sources({
        "src/pkg/sessions.py": SESSIONS,
        "src/pkg/__init__.py": "from .sessions import Session\n",
        "tests/test_sessions.py": TEST_SESSIONS,
    })


@pytest.mark.parametrize("query, symbol", [
    ("How is a connection adapter registered for a prefix?", "Session.mount_adapter"),
    ("Session.send_request", "Session.send_request"),
    ("where are merged settings computed", "BaseSession.mergeSettings"),
    ("What is the Session class responsible for?", "Session"),
    ("which tests cover mount_adapter", "test_mount_adapter"),
])
def test_best_span_matches_the_question(retriever, query, symbol):
    assert retriever.search(query)[0].symbol_name == symbol


def test_module_constants_are_found_by_name(retriever):
    best = retriever.search("DEFAULT_REDIRECT_LIMIT")[0]
    assert (best.chunk_type, best.line_start, best.line_end) == ("block", 1, 3)


def test_results_are_verified_ranked_and_bounded(retriever):
    results = retriever.search("session adapter request settings", top_k=3)
    assert len(results) == 3
    scores = [result.score for result in results]
    assert scores == sorted(scores, reverse=True)
    assert all(0 < score <= 1 for score in scores)
    for result in results:
        assert result.verified and result.evidence_type == "verified_span"
        lines = retriever.sources[result.file_path].splitlines()
        text = "\n".join(lines[result.line_start - 1:result.line_end])
        assert result.snippet == text[:500]


def test_stale_chunks_are_not_reported_as_verified():
    fresh = EvidenceRetriever.from_sources({"a.py": "\n\n\ndef lookup():\n    return 1\n"})
    stale = EvidenceRetriever(fresh.chunks, {"a.py": "x = 1\n"})
    result = stale.search("lookup")[0]
    assert (result.verified, result.snippet) == (False, "")


@pytest.mark.parametrize("query", ["", "   ", "?!", "zzzqqq", "how is the"])
def test_queries_without_evidence_return_nothing(retriever, query):
    assert retriever.search(query) == []


def test_empty_repository():
    assert EvidenceRetriever.from_sources({}).search("anything") == []


def test_embeddings_add_matches_and_are_optional(monkeypatch):
    from app.services.embedding import EmbeddingService

    sources = {
        "a.py": "def alpha():\n    return 'shared'\n",
        "b.py": "def beta():\n    return 'shared'\n",
    }
    monkeypatch.setattr(
        EmbeddingService, "generate_embeddings_batch",
        lambda texts: [[0.1, 1.0] if "alpha" in text else [1.0, 0.1] for text in texts],
    )
    monkeypatch.setattr(EmbeddingService, "generate_embedding", lambda text: [1.0, 0.0])
    lexical = EvidenceRetriever.from_sources(sources)
    hybrid = EvidenceRetriever.from_sources(sources, use_embeddings=True)

    # No word overlaps, so only the dense ranking can answer.
    assert lexical.search("unrelated words") == []
    assert [hit.symbol_name for hit in hybrid.search("unrelated words")] == ["beta", "alpha"]

    def unavailable(text):
        raise RuntimeError("no model")

    monkeypatch.setattr(EmbeddingService, "generate_embedding", unavailable)
    assert hybrid.search("shared") == lexical.search("shared") != []


def test_both_retrievers_index_a_directory(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "sessions.py").write_text(SESSIONS, encoding="utf-8")
    for retriever_class in (BaselineChunkRetriever, EvidenceRetriever):
        results = retriever_class.from_directory(tmp_path).search("connection adapter", top_k=2)
        assert len(results) == 2
        assert {result.file_path for result in results} == {"pkg/sessions.py"}
        with pytest.raises(NotADirectoryError):
            retriever_class.from_directory(tmp_path / "missing")


def test_baseline_only_compares_raw_words():
    evidence = EvidenceRetriever.from_sources({
        "pkg/widget.py": "def load_widget():\n    return None\n"
    })
    baseline = BaselineChunkRetriever(evidence.chunks)
    # The word appears in the path and inside an identifier, but not on its own.
    assert baseline.search("widget") == []
    assert evidence.search("widget")[0].symbol_name == "load_widget"
    result = baseline.search("return")[0]
    assert (result.verified, result.evidence_type) == (False, "retrieval_candidate")
