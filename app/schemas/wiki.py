"""
Pydantic schemas for the Code Wiki API.

Field names and types mirror ``web/src/types/api.ts``. A field TypeScript declares
as ``name?: T`` without ``| null`` is left out of the JSON when it is not set.
"""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_serializer

from app.schemas.workspace import ArchEdge


# ── Shared ───────────────────────────────────────────────

class LanguageDetail(BaseModel):
    files: int
    lines: int
    percentage: float


class IndexedScope(BaseModel):
    indexed_files: int
    skipped_files: int
    total_lines: int
    uncommitted_files: Optional[int] = None
    languages: Dict[str, LanguageDetail] = Field(default_factory=dict)

    @model_serializer(mode="wrap")
    def _omit_unknown_uncommitted(self, handler) -> Dict[str, Any]:
        data = handler(self)
        if data.get("uncommitted_files") is None:
            data.pop("uncommitted_files", None)
        return data


class CitationRef(BaseModel):
    file_path: str
    line_start: int
    line_end: int
    symbol_name: Optional[str] = None
    commit_sha: Optional[str] = None
    verified: bool
    snippet: Optional[str] = None
    relevance_score: Optional[float] = None


# ── Wiki ─────────────────────────────────────────────────

class SymbolCallRef(BaseModel):
    """A caller at its call line, or a callee at its definition line."""

    symbol_name: str
    file_path: str
    line_number: int


class WikiSymbolSummary(BaseModel):
    name: str
    qualified_name: str
    kind: str
    file_path: str
    line_start: int
    line_end: int
    signature: Optional[str] = None
    docstring: Optional[str] = None
    parent_symbol: Optional[str] = None
    callers: List[SymbolCallRef] = Field(default_factory=list)
    callees: List[SymbolCallRef] = Field(default_factory=list)


class WikiPageSummary(BaseModel):
    slug: str
    title: str
    category: str
    summary: str
    file_paths: List[str]
    file_count: int
    symbol_count: int
    line_count: int
    primary_file: str


class WikiSubsystem(BaseModel):
    slug: str
    name: str
    description: str
    file_count: int
    symbol_count: int
    line_count: int
    primary_file: str
    pages: List[WikiPageSummary]


class WikiOverviewResponse(BaseModel):
    repository_id: int
    repository_name: str
    commit_sha: Optional[str] = None
    branch: str
    headline: str
    overview_markdown: str
    indexed_scope: IndexedScope
    architecture_mermaid: str
    entry_points: List[WikiSymbolSummary]
    subsystems: List[WikiSubsystem]
    pages: List[WikiPageSummary]


class WikiPageDetail(BaseModel):
    repository_id: int
    repository_name: str
    commit_sha: Optional[str] = None
    slug: str
    title: str
    category: str
    summary: str
    file_paths: List[str]
    narrative_markdown: str
    mermaid_diagram: Optional[str] = None
    key_symbols: List[WikiSymbolSummary]
    imports_from: List[ArchEdge]
    imported_by: List[ArchEdge]
    citations: List[CitationRef]


# ── Diagrams ─────────────────────────────────────────────

class ClassMethodInfo(BaseModel):
    name: str
    signature: str
    line_start: int
    line_end: int
    docstring: Optional[str] = None


class ClassNodeInfo(BaseModel):
    name: str
    qualified_name: str
    file_path: str
    group: str
    line_start: int
    line_end: int
    bases: List[str]
    attributes: List[str]
    methods: List[ClassMethodInfo]
    docstring: Optional[str] = None


class ClassRelation(BaseModel):
    source: str
    target: str
    kind: str


class ClassDiagramResponse(BaseModel):
    repository_id: int
    commit_sha: Optional[str] = None
    mermaid: str
    available_groups: List[str]
    classes: List[ClassNodeInfo]
    relations: List[ClassRelation]


class SequenceStep(BaseModel):
    order: int
    caller_symbol: str
    caller_file: str
    call_line: int
    callee_symbol: str
    callee_file: str
    callee_line_start: int
    callee_line_end: int
    label: str


class SequenceDiagramResponse(BaseModel):
    repository_id: int
    commit_sha: Optional[str] = None
    selected_symbol: str
    available_entrypoints: List[str]
    mermaid: str
    steps: List[SequenceStep]


# ── History ──────────────────────────────────────────────

class CommitInfo(BaseModel):
    sha: str
    short_sha: str
    message: str
    author: str
    date: str
    files_changed: int


class CommitListResponse(BaseModel):
    repository_id: int
    has_uncommitted_changes: bool
    commits: List[CommitInfo]


class SymbolChange(BaseModel):
    symbol_name: str
    kind: str
    file_path: str
    change_type: str
    old_signature: Optional[str] = None
    new_signature: Optional[str] = None
    line_start: Optional[int] = None
    line_end: Optional[int] = None


class EdgeChange(BaseModel):
    source: str
    target: str
    line_number: int
    statement: str
    change_type: str


class SemanticDiffResponse(BaseModel):
    repository_id: int
    base_ref: str
    head_ref: str
    files_changed: int
    changed_files: List[str]
    added_symbols: List[SymbolChange]
    removed_symbols: List[SymbolChange]
    modified_symbols: List[SymbolChange]
    added_edges: List[EdgeChange]
    removed_edges: List[EdgeChange]
    affected_pages: List[WikiPageSummary]
    pr_markdown: str


# ── Search ───────────────────────────────────────────────

class GlobalSearchHit(BaseModel):
    kind: str
    title: str
    subtitle: str
    file_path: Optional[str] = None
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    page_slug: Optional[str] = None
    score: float
    snippet: Optional[str] = None


class GlobalSearchResponse(BaseModel):
    repository_id: int
    query: str
    total: int
    hits: List[GlobalSearchHit]


# ── Chat ─────────────────────────────────────────────────

class ChatHistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatStreamRequest(BaseModel):
    question: str = Field(..., max_length=8000)
    history: List[ChatHistoryMessage] = Field(default_factory=list)
    context_file: Optional[str] = None
    context_symbol: Optional[str] = None
    context_page: Optional[str] = None

    @field_validator("question")
    @classmethod
    def _require_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("The question is empty")
        return value


# ── Evaluation ───────────────────────────────────────────

class EvalMetricBlock(BaseModel):
    total_questions: int
    file_at_1: float
    span_hit_at_1: float
    exact_span_at_1: float
    mean_line_iou_at_1: float
    mrr: float
    recall_at_5: float
    citation_validity_rate: float
    miss_rate: float


class EvalFailureCase(BaseModel):
    id: str
    repo: str
    type: str
    question: str
    expected: str
    top1_prediction: str


class EvalTiming(BaseModel):
    indexing: float
    querying: float
    total: float


class EvalModeResult(BaseModel):
    mode: str
    overall: EvalMetricBlock
    per_repo: Dict[str, EvalMetricBlock]
    sample_failures: Optional[List[EvalFailureCase]] = None
    timing_seconds: Optional[EvalTiming] = None


class EvalRepository(BaseModel):
    repo_url: str
    tag: str
    commit_sha: str


class EvalThresholds(BaseModel):
    min_file_at_1: float
    min_span_at_1: float
    min_validity: float


class EvalDatasetInfo(BaseModel):
    """What the benchmark asks, counted from the dataset file itself."""

    total_questions: int
    questions_per_repo: Dict[str, int]
    categories: Dict[str, int]
    difficulties: Dict[str, int]


class EvalResultsPayload(BaseModel):
    generated_at: str
    dataset: str
    top_k: int
    repositories: Dict[str, EvalRepository]
    thresholds: Optional[EvalThresholds] = None
    modes: Dict[str, EvalModeResult]
    dataset_info: Optional[EvalDatasetInfo] = None
