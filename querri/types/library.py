"""Response types for the Data Library SDK resource.

Phase 1 — minimal envelopes; will be regenerated from OpenAPI in a later
SDK-codegen pass (Task 1.16). For now these are hand-maintained and
deliberately permissive (extra fields ignored on validation).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class _LibraryBase(BaseModel):
    model_config = ConfigDict(extra="ignore")


class LibraryNodeSummary(_LibraryBase):
    id: str
    name: str
    node_kind: str
    library_id: str
    summary: str = ""


class Provenance(_LibraryBase):
    path: list[str] = []


class SearchHit(_LibraryBase):
    node_id: str
    score: float
    # SPEC §5.2: adjacency_score == score for flat ANN, decays for graph
    # traversal. confidence_tier is the display-side bucket.
    adjacency_score: float | None = None
    confidence_tier: str | None = None
    provenance: Provenance | None = None
    name: str | None = None
    node_kind: str | None = None


class SearchResponse(_LibraryBase):
    query: str
    embedding_model: str
    surface: str
    results: list[SearchHit]


class HealthResponse(_LibraryBase):
    status: str
    tenant_id: str
    library_graph_doc_count: int
    embedding_model: str


class BackfillResponse(_LibraryBase):
    library_id: str
    tenant_id: str
    counts: dict[str, int]


class IntakeResponse(_LibraryBase):
    library_id: str
    tenant_id: str
    structure: dict[str, int] = {}
    link: dict[str, int] = {}


class EvalResponse(_LibraryBase):
    library_id: str
    tenant_id: str
    routing: dict[str, Any] = {}


class AskResponse(_LibraryBase):
    library_id: str
    tenant_id: str
    question: str
    declined: bool
    answer: str
    outcome: str = ""
    #: How the work ended: ``done``, ``partial`` or ``blocked`` (empty from an
    #: older server). A ``partial`` answer covers only part of the question.
    status: str = ""
    #: On a decline: the answer says why the data cannot answer.
    explained: bool = False
    # Per-cluster (one entry per contributing source cluster): each carries
    # {cluster, tables, generated_sql, total_rows, rows}. None on decline.
    provenance: list[dict[str, Any]] | None = None
    # On decline: one entry per attempted cluster — {cluster, tables, sql, ...}.
    attempted: list[dict[str, Any]] | None = None
    sources_used: list[str] = []
    #: The workspace the answer was produced FROM, or None for the whole
    #: organization. An answer that silently came from a wider set than you
    #: asked for is the failure this field exists to make visible — check it
    #: rather than assuming the scope you set was honoured (an API key's is
    #: not: the server has no membership to validate it against).
    workspace_id: str | None = None
    rounds: int = 0
    llm_calls: int = 0
    total_ms: int = 0


class ConsolidateResponse(_LibraryBase):
    library_id: str
    tenant_id: str
    dry_run: bool
    candidate_count: int = 0
    skipped_handled: int = 0  # questions already answered by a live view
    # Each candidate: {question, systems, n_systems, frequency, score, clusters, ...}
    candidates: list[dict[str, Any]] = []
    # On commit: each outcome {question, systems, status, view_uuid, name, fact_id, ...}
    commissioned: list[dict[str, Any]] = []


class SeedFixtureResponse(_LibraryBase):
    library_id: str
    tenant_id: str
    fixture: str
    counts: dict[str, int]


class StatusResponse(_LibraryBase):
    library_id: str
    tenant_id: str
    counts_by_kind: dict[str, int]
    total_nodes: int


class NodeListItem(_LibraryBase):
    id: str
    name: str
    node_kind: str
    summary: str = ""


class NodeListResponse(_LibraryBase):
    # library_id + node_kind are present on /nodes + /collections responses
    # but absent on /libraries (which lists across the tenant, not within a
    # specific library). Optional so the same model serves all three.
    library_id: str | None = None
    node_kind: str | None = None
    tenant_id: str | None = None
    results: list[NodeListItem]


class LinkResponse(_LibraryBase):
    a_id: str
    b_id: str
    relation: str
    tenant_id: str


class ZoomFocalNode(_LibraryBase):
    node_id: str
    score: float
    name: str = ""
    node_kind: str = ""
    summary: str = ""
    confidence_tier: str = ""


class EdgeStrengthFactors(_LibraryBase):
    semantic_affinity: float = 0.0
    base_confidence: float = 1.0
    distance_decay: float = 1.0


class ZoomSubgraphNode(_LibraryBase):
    node_id: str
    name: str = ""
    node_kind: str = ""
    summary: str = ""
    from_focal: str = ""
    edge_path: list[str] = []
    hops: int = 0
    edge_strength: float = 0.0
    edge_strength_factors: EdgeStrengthFactors | None = None


class ZoomSubgraphEdge(_LibraryBase):
    from_: str = ""
    to: str = ""
    relation: str = ""
    weight: float = 1.0
    confidence: float = 1.0
    source: str = ""
    frequency_count: int = 0
    salience_score: float = 0.0
    created_at: str = ""

    # JSON key is `from` (Python reserved word) — alias the field.
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class ZoomStats(_LibraryBase):
    embed_ms: int = 0
    qdrant_ann_ms: int = 0
    mongo_traverse_ms: int = 0
    total_ms: int = 0
    focal_count: int = 0
    subgraph_node_count: int = 0
    candidates_considered: int = 0
    budget_used_chars: int = 0
    budget_used_pct: int = 0
    kind_diversity_rebalance_applied: bool = False
    confidence_floor: float = 0.0
    zoom: int = 0


class ChatToolCall(_LibraryBase):
    name: str
    input: Any = None
    result: Any = None
    duration_ms: int


class ChatResponse(_LibraryBase):
    chat_id: str
    library_id: str
    #: The server's text for the agent's LAST turn only. A run that writes its
    #: findings, calls a tool, then closes with one sentence holds only that
    #: sentence here — read :attr:`narrative` for what a person should see.
    assistant_message: str
    #: Every text segment the agent streamed this run, in order, separated by
    #: blank lines. Falls back to ``assistant_message`` when nothing streamed.
    narrative: str = ""
    #: The ``ask_choices`` card the agent ended on, if any: ``question``,
    #: ``options`` (each with a ``label``), ``multi_select``, ``allow_other``,
    #: and for a creation review ``review`` + ``confirm_label``. Answer it by
    #: sending the chosen option's ``label`` as the next message in the chat.
    choices: dict[str, Any] | None = None
    #: How the turn ended: ``done``, ``failed``, ``cut_off``, ``needs_answer``,
    #: ``needs_approval``, ``working`` or ``partial``. Only ``done`` means the
    #: work is finished.
    outcome: str = "cut_off"
    message: str = ""  #: Why it is not done, in plain words.
    code: str = ""  #: A machine-readable reason, e.g. ``credit_refused``.
    #: The actions waiting for a yes, each with ``tool_call_id``, ``tool_name``
    #: and ``plan`` (``title``, ``effects``, ``warnings``). They are approved in
    #: Querri. Until then the chat refuses other messages, unless you send one
    #: with ``cancel_pending=True``.
    approvals: list[dict[str, Any]] = []
    tool_calls: list[ChatToolCall] = []
    turns_used: int = 0
    stop_reason: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    total_ms: int = 0


class FactResponse(_LibraryBase):
    id: str
    name: str
    statement: str
    fact_kind: str
    source_node_ids: list[str] = []
    evidence_refs: list[str] = []
    confidence: float = 1.0
    node_kind: str = "Fact"
    library_id: str
    workspace_id: str | None = None  #: Home workspace.
    #: Non-fatal problems, e.g. ``{"code": "targets_not_visible",
    #: "node_ids": [...], "message": ...}`` when an ABOUT target cannot be
    #: seen from the Fact's home workspace.
    warnings: list[dict[str, Any]] = []


class ZoomResponse(_LibraryBase):
    query: str = ""
    library_id: str
    tenant_id: str
    embedding_model: str = ""
    focal_nodes: list[ZoomFocalNode] = []
    subgraph_nodes: list[ZoomSubgraphNode] = []
    subgraph_edges: list[dict[str, Any]] = []  # raw — `from` is reserved
    stats: ZoomStats


class LibraryNodeEdge(_LibraryBase):
    """Outbound edge on a LibraryNode. Mirrors the server-side `Edge`
    model. `from` is implicitly the node carrying this edge."""
    to: str
    relation: str
    weight: float = 1.0
    confidence: float = 1.0
    source: str = ""
    frequency_count: int = 0
    salience_score: float = 0.0
    created_at: str = ""


class LibraryNode(_LibraryBase):
    # Permissive — we don't enforce every kind-specific field server-side
    # carries; callers who need typed access to (e.g.) KPI.measurement
    # should reach into `extra` until the codegen pass lands.
    id: str
    name: str
    node_kind: str
    library_id: str
    tenant_id: str
    summary: str = ""
    # Edges are first-class — canvas + agents both need them on every
    # get_node hit without rummaging through `extra`.
    edges: list[LibraryNodeEdge] = []

    # Holds ONLY the fields that aren't already on this model — kind-
    # specific stuff like Fact.statement, KPI.measurement, ViewStub.
    # output_schema. Populated by `_node_from_get` via set-difference so
    # we don't duplicate the typed fields on the wire.
    extra: dict[str, Any] = {}


# ── Collection contents (P3c — backs GET /collections/{id}/contents) ────────
# Hand-maintained mirror of server `collection_contents.CollectionContents`
# (see module docstring — types are NOT codegen). Permissive (_LibraryBase
# ignores extra) so server-side field additions don't break the SDK.


class CollectionContentsSummary(_LibraryBase):
    id: str
    name: str
    summary: str = ""
    created_at: str = ""
    updated_at: str = ""


class CCKPIRef(_LibraryBase):
    id: str
    name: str
    canonical_name: str = ""
    categories: list[str] = []
    state: str = ""
    # Present only on the deduped library-level rollup entries (KPIRollup).
    bound_via: list[str] = []


class CCAnsweringView(_LibraryBase):
    id: str
    name: str
    status: str = ""
    confidence: float = 0.0


class CCQuestionDetail(_LibraryBase):
    id: str
    question_text: str = ""
    answerable: bool = False
    # Tri-state: "answered" (live ANSWERS edge / real View) | "answerable"
    # (intake stamp, no view yet → build-a-view CTA) | "unanswered".
    answer_state: str = "unanswered"
    kpis: list[CCKPIRef] = []
    answering_views: list[CCAnsweringView] = []


class CCViewAnswer(_LibraryBase):
    question_id: str
    question_text: str = ""
    confidence: float = 0.0


class CCViewDetail(_LibraryBase):
    id: str
    name: str
    summary: str = ""
    status: str = ""
    answers: list[CCViewAnswer] = []


class CCFactSummary(_LibraryBase):
    id: str
    statement: str
    fact_kind: str = ""
    confidence: float = 1.0


class CCNodeRef(_LibraryBase):
    id: str
    name: str


class CollectionContents(_LibraryBase):
    """Batched, name-resolved contents of a Collection. `library_id` is lifted
    from the SPEC §5.1 envelope by `_unwrap_envelope`."""
    library_id: str = ""
    collection: CollectionContentsSummary
    anchor: CCQuestionDetail | None = None
    refining_questions: list[CCQuestionDetail] = []
    kpis: list[CCKPIRef] = []
    facts: list[CCFactSummary] = []
    views: list[CCViewDetail] = []
    sources: list[CCNodeRef] = []
