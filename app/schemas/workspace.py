from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class IndexedScope(BaseModel):
    indexed_files: int = 0
    skipped_files: int = 0
    total_lines: int = 0
    languages: Dict[str, Any] = Field(default_factory=dict)


class DocSymbol(BaseModel):
    name: str
    qualified_name: str
    kind: str
    signature: Optional[str] = None
    docstring: Optional[str] = None
    line_start: int
    line_end: int
    parent_symbol: Optional[str] = None


class ModuleDoc(BaseModel):
    file_path: str
    language: str
    line_count: int
    module_docstring: Optional[str] = None
    symbols: List[DocSymbol] = Field(default_factory=list)


class RepositoryDocsResponse(BaseModel):
    repository_id: int
    repository_name: str
    commit_sha: Optional[str] = None
    indexed_scope: IndexedScope
    modules: List[ModuleDoc] = Field(default_factory=list)


class ArchNode(BaseModel):
    id: str
    label: str
    group: str
    language: str
    line_count: int
    symbol_count: int
    in_degree: int = 0
    out_degree: int = 0


class ArchEdge(BaseModel):
    source: str
    target: str
    line_number: int
    statement: str


class ArchSummary(BaseModel):
    node_count: int
    edge_count: int
    groups: List[str] = Field(default_factory=list)


class ArchitectureResponse(BaseModel):
    repository_id: int
    repository_name: str
    commit_sha: Optional[str] = None
    nodes: List[ArchNode] = Field(default_factory=list)
    edges: List[ArchEdge] = Field(default_factory=list)
    summary: ArchSummary


class FileEntry(BaseModel):
    file_path: str
    language: str
    line_count: int
    symbol_count: int = 0
    sha256: Optional[str] = None


class RepositoryFilesResponse(BaseModel):
    repository_id: int
    commit_sha: Optional[str] = None
    total_files: int
    files: List[FileEntry] = Field(default_factory=list)


class SourceLine(BaseModel):
    line_number: int
    text: str


class FileContentResponse(BaseModel):
    repository_id: int
    file_path: str
    language: str
    commit_sha: Optional[str] = None
    total_lines: int
    start_line: int
    end_line: int
    lines: List[SourceLine] = Field(default_factory=list)
    symbols: List[DocSymbol] = Field(default_factory=list)
    verified: bool = True


class SyncResponse(BaseModel):
    repository_id: int
    status: str
    commit_sha: Optional[str] = None
    previous_commit_sha: Optional[str] = None
    changed_files: int = 0
    added_files: int = 0
    deleted_files: int = 0
    unchanged_files: int = 0
    reindexed: bool = False
    message: str = ""
    job_id: Optional[str] = None
