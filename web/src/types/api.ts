export interface LanguageDetail {
  files: number;
  lines: number;
  percentage: number;
}

export interface IndexedScope {
  indexed_files: number;
  skipped_files: number;
  total_lines: number;
  uncommitted_files?: number;
  languages: Record<string, LanguageDetail>;
}

export interface RepositoryItem {
  id: number;
  name: string;
  repo_url: string;
  branch: string;
  status: string;
  description?: string | null;
  commit_sha?: string | null;
  indexed_scope?: IndexedScope | null;
  total_files: number;
  total_lines: number;
  languages: Record<string, LanguageDetail>;
  analyzed_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface RepositoryListResponse {
  total: number;
  limit: number;
  offset: number;
  repositories: RepositoryItem[];
}

export interface CapabilitiesResponse {
  classic_rag: {
    available: boolean;
    generative_configured: boolean;
    fallback: string;
  };
  adk_agent: {
    available: boolean;
    enabled: boolean;
    runtime_installed: boolean;
    experimental: boolean;
  };
  workspace?: {
    docs: boolean;
    architecture: boolean;
    exact_source: boolean;
    mcp: boolean;
    wiki?: boolean;
    diagrams?: boolean;
    diff?: boolean;
    streaming_chat?: boolean;
  };
  storage_mode?: string;
  deployment: {
    read_only: boolean;
  };
}

export interface HealthResponse {
  status: string;
  timestamp: string;
  services: Record<string, string>;
  version: string;
}

export interface DocSymbol {
  name: string;
  qualified_name: string;
  kind: string;
  signature?: string | null;
  docstring?: string | null;
  line_start: number;
  line_end: number;
  parent_symbol?: string | null;
}

export interface FileEntry {
  file_path: string;
  language: string;
  line_count: number;
  symbol_count: number;
  sha256?: string | null;
}

export interface RepositoryFilesResponse {
  repository_id: number;
  commit_sha?: string | null;
  total_files: number;
  files: FileEntry[];
}

export interface SourceLine {
  line_number: number;
  text: string;
}

export interface FileContentResponse {
  repository_id: number;
  file_path: string;
  language: string;
  commit_sha?: string | null;
  total_lines: number;
  start_line: number;
  end_line: number;
  lines: SourceLine[];
  symbols: DocSymbol[];
  verified: boolean;
}

export interface ArchNode {
  id: string;
  label: string;
  group: string;
  language: string;
  line_count: number;
  symbol_count: number;
  in_degree: number;
  out_degree: number;
}

export interface ArchEdge {
  source: string;
  target: string;
  line_number: number;
  statement: string;
}

export interface ArchSummary {
  node_count: number;
  edge_count: number;
  groups: string[];
}

export interface ArchitectureResponse {
  repository_id: number;
  repository_name: string;
  commit_sha?: string | null;
  nodes: ArchNode[];
  edges: ArchEdge[];
  summary: ArchSummary;
}

export interface SyncResponse {
  repository_id: number;
  status: string;
  commit_sha?: string | null;
  previous_commit_sha?: string | null;
  changed_files: number;
  added_files: number;
  deleted_files: number;
  unchanged_files: number;
  reindexed: boolean;
  message: string;
  job_id?: string | null;
}

export interface SourceReference {
  file: string;
  line_start: number;
  line_end: number;
  relevance_score: number;
  snippet?: string | null;
  symbol_name?: string | null;
  commit_sha?: string | null;
  verified: boolean;
  evidence_type: string;
}

export interface QuestionResponse {
  question_id: number;
  repository_id: number;
  question: string;
  answer?: string | null;
  confidence_score?: number | null;
  commit_sha?: string | null;
  sources: SourceReference[];
  model_used?: string | null;
  processing_time_ms?: number | null;
  created_at: string;
}

export interface QuestionListResponse {
  total: number;
  limit: number;
  offset: number;
  questions: QuestionResponse[];
}

/* ── Code Wiki v2 API Types ──────────────────────────────── */

export interface CitationRef {
  file_path: string;
  line_start: number;
  line_end: number;
  symbol_name?: string | null;
  commit_sha?: string | null;
  verified: boolean;
  snippet?: string | null;
  relevance_score?: number | null;
}

export interface SymbolCallRef {
  symbol_name: string;
  file_path: string;
  line_number: number;
}

export interface WikiSymbolSummary {
  name: string;
  qualified_name: string;
  kind: 'function' | 'class' | 'method' | string;
  file_path: string;
  line_start: number;
  line_end: number;
  signature?: string | null;
  docstring?: string | null;
  parent_symbol?: string | null;
  callers: SymbolCallRef[];
  callees: SymbolCallRef[];
}

export interface WikiPageSummary {
  slug: string;
  title: string;
  category: 'core' | 'tests' | 'docs' | 'config' | string;
  summary: string;
  file_paths: string[];
  file_count: number;
  symbol_count: number;
  line_count: number;
  primary_file: string;
}

export interface WikiSubsystem {
  slug: string;
  name: string;
  description: string;
  file_count: number;
  symbol_count: number;
  line_count: number;
  primary_file: string;
  pages: WikiPageSummary[];
}

export interface WikiOverviewResponse {
  repository_id: number;
  repository_name: string;
  commit_sha?: string | null;
  branch: string;
  headline: string;
  overview_markdown: string;
  indexed_scope: IndexedScope;
  architecture_mermaid: string;
  entry_points: WikiSymbolSummary[];
  subsystems: WikiSubsystem[];
  pages: WikiPageSummary[];
}

export interface WikiPageDetail {
  repository_id: number;
  repository_name: string;
  commit_sha?: string | null;
  slug: string;
  title: string;
  category: string;
  summary: string;
  file_paths: string[];
  narrative_markdown: string;
  mermaid_diagram?: string | null;
  key_symbols: WikiSymbolSummary[];
  imports_from: ArchEdge[];
  imported_by: ArchEdge[];
  citations: CitationRef[];
}

export interface ClassMethodInfo {
  name: string;
  signature: string;
  line_start: number;
  line_end: number;
  docstring?: string | null;
}

export interface ClassNodeInfo {
  name: string;
  qualified_name: string;
  file_path: string;
  group: string;
  line_start: number;
  line_end: number;
  bases: string[];
  attributes: string[];
  methods: ClassMethodInfo[];
  docstring?: string | null;
}

export interface ClassRelation {
  source: string;
  target: string;
  kind: 'inherits' | 'composes' | string;
}

export interface ClassDiagramResponse {
  repository_id: number;
  commit_sha?: string | null;
  mermaid: string;
  available_groups: string[];
  classes: ClassNodeInfo[];
  relations: ClassRelation[];
}

export interface SequenceStep {
  order: number;
  caller_symbol: string;
  caller_file: string;
  call_line: number;
  callee_symbol: string;
  callee_file: string;
  callee_line_start: number;
  callee_line_end: number;
  label: string;
}

export interface SequenceDiagramResponse {
  repository_id: number;
  commit_sha?: string | null;
  selected_symbol: string;
  available_entrypoints: string[];
  mermaid: string;
  steps: SequenceStep[];
}

export interface CommitInfo {
  sha: string;
  short_sha: string;
  message: string;
  author: string;
  date: string;
  files_changed: number;
}

export interface CommitListResponse {
  repository_id: number;
  has_uncommitted_changes: boolean;
  commits: CommitInfo[];
}

export interface SymbolChange {
  symbol_name: string;
  kind: string;
  file_path: string;
  change_type: 'added' | 'removed' | 'modified' | string;
  old_signature?: string | null;
  new_signature?: string | null;
  line_start?: number | null;
  line_end?: number | null;
}

export interface EdgeChange {
  source: string;
  target: string;
  line_number: number;
  statement: string;
  change_type: 'added' | 'removed' | string;
}

export interface SemanticDiffResponse {
  repository_id: number;
  base_ref: string;
  head_ref: string;
  files_changed: number;
  changed_files: string[];
  added_symbols: SymbolChange[];
  removed_symbols: SymbolChange[];
  modified_symbols: SymbolChange[];
  added_edges: EdgeChange[];
  removed_edges: EdgeChange[];
  affected_pages: WikiPageSummary[];
  pr_markdown: string;
}

export interface GlobalSearchHit {
  kind: 'page' | 'symbol' | 'file' | 'code' | string;
  title: string;
  subtitle: string;
  file_path?: string | null;
  line_start?: number | null;
  line_end?: number | null;
  page_slug?: string | null;
  score: number;
  snippet?: string | null;
}

export interface GlobalSearchResponse {
  repository_id: number;
  query: string;
  total: number;
  hits: GlobalSearchHit[];
}

export interface ChatHistoryMessage {
  role: 'user' | 'assistant';
  content: string;
}

export interface ChatStreamRequest {
  question: string;
  history?: ChatHistoryMessage[];
  context_file?: string | null;
  context_symbol?: string | null;
  context_page?: string | null;
}

export interface EvalMetricBlock {
  total_questions: number;
  file_at_1: number;
  span_hit_at_1: number;
  exact_span_at_1: number;
  mean_line_iou_at_1: number;
  mrr: number;
  recall_at_5: number;
  citation_validity_rate: number;
  miss_rate: number;
}

export interface EvalFailureCase {
  id: string;
  repo: string;
  type: string;
  question: string;
  expected: string;
  top1_prediction: string;
}

export interface EvalModeResult {
  mode: string;
  overall: EvalMetricBlock;
  per_repo: Record<string, EvalMetricBlock>;
  sample_failures?: EvalFailureCase[];
  timing_seconds?: {
    indexing: number;
    querying: number;
    total: number;
  };
}

export interface EvalResultsPayload {
  generated_at: string;
  dataset: string;
  top_k: number;
  repositories: Record<string, { repo_url: string; tag: string; commit_sha: string }>;
  thresholds?: {
    min_file_at_1: number;
    min_span_at_1: number;
    min_validity: number;
  };
  modes: Record<string, EvalModeResult>;
}
