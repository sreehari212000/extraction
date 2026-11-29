"""Data models shared across the extraction pipeline."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, PrivateAttr

SourceType = Literal["pdf", "docx"]


class TextBlock(BaseModel):
    """A paragraph-level unit of text as it came out of the loader."""

    text: str
    index: int = Field(description="Position of the block in reading order (0-based)")
    page: int | None = Field(default=None, description="1-based page number (PDF only)")
    paragraph: int | None = Field(default=None, description="1-based paragraph number (DOCX only)")
    style: str | None = Field(default=None, description="Word paragraph style name, if any")
    heading_level: int | None = Field(default=None, description="Heading level from Word styles")
    font_size: float | None = None
    bold: bool = False
    in_table: bool = False
    table_rows: list[list[str]] | None = Field(default=None, description="Cell text per row, for table blocks")
    table_source: Literal["ruled", "aligned_text", "docx"] | None = None
    indent: float | None = Field(
        default=None, description="Horizontal start of the first line in points (PDF x0 / DOCX indent), if known"
    )
    role: Literal["body", "toc", "footnote"] = "body"


class Location(BaseModel):
    page_start: int | None = None
    page_end: int | None = None
    paragraph_start: int | None = None
    paragraph_end: int | None = None

    def describe(self) -> str:
        if self.page_start is not None:
            if self.page_end and self.page_end != self.page_start:
                return f"pp. {self.page_start}-{self.page_end}"
            return f"p. {self.page_start}"
        if self.paragraph_start is not None:
            if self.paragraph_end and self.paragraph_end != self.paragraph_start:
                return f"paras {self.paragraph_start}-{self.paragraph_end}"
            return f"para {self.paragraph_start}"
        return "unknown"


class Clause(BaseModel):
    """A segmented clause (heading plus its body text, sub-paragraphs included).

    This flat view feeds the keyword scorer and the LLM. The full structure is in ContractDocument.
    """

    clause_id: str
    number: str | None = None
    title: str | None = None
    text: str
    level: int = 1
    parent_id: str | None = None
    location: Location = Field(default_factory=Location)
    order: int = 0

    @property
    def full_text(self) -> str:
        head = " ".join(p for p in (self.number, self.title) if p)
        return f"{head}\n{self.text}".strip() if head else self.text


class KeywordHit(BaseModel):
    category: str
    term: str
    count: int
    weight: float


class ExtractedTerms(BaseModel):
    """Economic terms the LLM picked out of a clause (all optional)."""

    underlying: str | None = Field(default=None, description="Index, rate, price, share or currency the feature refers to")
    strike_or_rate: str | None = Field(default=None, description="Strike, conversion price/ratio, cap/floor rate, premium")
    trigger: str | None = Field(default=None, description="Barrier, trigger event or condition")
    exercise_party: str | None = Field(default=None, description="Who can exercise (issuer, holder, automatic)")
    exercise_period: str | None = Field(default=None, description="When it can be exercised")
    currency: str | None = None
    other: str | None = None


class LLMAssessment(BaseModel):
    is_relevant: bool
    categories: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1)
    rationale: str
    extracted_terms: ExtractedTerms = Field(default_factory=ExtractedTerms)


class Definition(BaseModel):
    term: str
    text: str = Field(description="Full definition, including its sub-paragraphs")
    clause_id: str | None = Field(default=None, description="Clause (flat view) that contains the definition")
    node_id: str | None = Field(default=None, description="Document node that holds the definition")
    kind: Literal["block", "inline"] = "block"
    used_in: list[str] = Field(default_factory=list, description="Node ids whose text uses the term")


# --------------------------------------------------------------------------------------
# Full document structure
# --------------------------------------------------------------------------------------

NodeKind = Literal[
    "preamble",
    "table_of_contents",
    "schedule",
    "appendix",
    "part",
    "article",
    "section",
    "clause",
    "heading",
    "subclause",
    "definition",
    "paragraph",
]


class Node(BaseModel):
    """One structural unit of the contract. Nodes form a tree through parent_id / children."""

    id: str
    kind: NodeKind
    number: str | None = Field(default=None, description='Number as printed: "7.2", "(b)", "Schedule 1", "Part A"')
    ref: str | None = Field(default=None, description='Full citation, e.g. "7.2(b)(ii)" or "Schedule 2 > Part A > 3"')
    title: str | None = None
    term: str | None = Field(default=None, description="Defined term, if this node is (or starts with) a definition")
    text: str = Field(description="This node's own text, without its children. Tables are rendered inline.")
    level: int = Field(description="Depth in the tree (0 = top level)")
    parent_id: str | None = None
    children: list[str] = Field(default_factory=list)
    location: Location = Field(default_factory=Location)
    topics: list[str] = Field(default_factory=list, description="Provision topics from headings (inherited)")
    table_ids: list[str] = Field(default_factory=list)


class Table(BaseModel):
    id: str
    node_id: str | None = None
    rows: list[list[str]]
    n_rows: int
    n_cols: int
    source: Literal["ruled", "aligned_text", "docx"]
    location: Location = Field(default_factory=Location)


class CrossReference(BaseModel):
    source_node_id: str
    raw: str = Field(description="The reference as written, e.g. 'Clause 7.2(b)'")
    target: str = Field(description="Normalised target, e.g. 'clause 7.2(b)' or 'schedule 2 > part a'")
    target_node_id: str | None = None
    resolved: bool = False
    external: bool = Field(default=False, description="Refers to another document (an Act, Code, other agreement)")


QuantityType = Literal["percent", "basis_points", "ratio", "multiple", "amount", "date", "period"]


class Quantity(BaseModel):
    node_id: str
    type: QuantityType
    raw: str
    value: float | None = None
    unit: str | None = None
    currency: str | None = None
    date: str | None = Field(default=None, description="ISO date, for type=date")
    comparator: str | None = Field(default=None, description="'>', '>=', '<', '<=' or '=' from nearby wording")
    context: str = Field(description="Surrounding text, for reading the threshold in context")


ConditionType = Literal["proviso", "exception", "condition", "subject_to", "override", "extent"]


class Condition(BaseModel):
    node_id: str
    type: ConditionType
    trigger: str = Field(description="The words that introduce it, e.g. 'provided that', 'unless'")
    text: str = Field(description="From the trigger to the end of that sentence or limb")


class FormulaVariable(BaseModel):
    symbol: str
    meaning: str


class Formula(BaseModel):
    node_id: str
    text: str
    variables: list[FormulaVariable] = Field(default_factory=list)


class Footnote(BaseModel):
    node_id: str | None = None
    page: int | None = None
    text: str


class RemovedText(BaseModel):
    page: int | None = None
    text: str
    reason: Literal["page_number", "running_header_footer"]


class Coverage(BaseModel):
    """Proof that nothing was silently dropped between the loader and the document tree."""

    blocks_total: int
    blocks_assigned: int
    input_chars: int = Field(description="Letters and digits in the extracted text")
    output_chars: int = Field(description="Letters and digits present in the document tree")
    ratio: float
    removed: list[RemovedText] = Field(default_factory=list, description="Page numbers and running headers/footers")


class ContractDocument(BaseModel):
    """Lossless structured representation of the whole contract."""

    nodes: list[Node] = Field(description="Every node in document order")
    root_ids: list[str]
    tables: list[Table] = Field(default_factory=list)
    definitions: list[Definition] = Field(default_factory=list)
    cross_references: list[CrossReference] = Field(default_factory=list)
    quantities: list[Quantity] = Field(default_factory=list)
    conditions: list[Condition] = Field(default_factory=list)
    formulas: list[Formula] = Field(default_factory=list)
    footnotes: list[Footnote] = Field(default_factory=list)
    coverage: Coverage

    _idx: dict[str, Node] | None = PrivateAttr(default=None)

    def node(self, node_id: str) -> Node:
        return self._index()[node_id]

    def _index(self) -> dict[str, Node]:
        if self._idx is None or len(self._idx) != len(self.nodes):
            self._idx = {n.id: n for n in self.nodes}
        return self._idx

    def full_text(self, node_id: str, with_numbers: bool = True) -> str:
        """Text of a node and all its descendants, in order."""
        idx = self._index()
        out: list[str] = []

        def walk(n: Node) -> None:
            head = " ".join(p for p in ((n.number if with_numbers else None), n.title) if p)
            line = " ".join(p for p in (head, n.text) if p) if n.kind == "subclause" else "\n".join(
                p for p in (head, n.text) if p
            )
            if line:
                out.append(line)
            for c in n.children:
                walk(idx[c])

        walk(idx[node_id])
        return "\n".join(out)


class ExtractedClause(BaseModel):
    clause_id: str
    number: str | None
    title: str | None
    text: str
    location: Location
    score: float
    keyword_hits: list[KeywordHit]
    rule_categories: list[str]
    llm_assessment: LLMAssessment | None = None
    related_definitions: list[Definition] = Field(default_factory=list)
    order: int = 0


class SourceInfo(BaseModel):
    file: str
    type: SourceType
    sha256: str
    pages: int | None = None
    paragraphs: int | None = None
    clause_count: int = 0


class ExtractionResult(BaseModel):
    source: SourceInfo
    mode: Literal["hybrid", "rules"]
    model: str | None = None
    warnings: list[str] = Field(default_factory=list)
    document: ContractDocument | None = Field(
        default=None, description="The complete contract: every clause, sub-clause, table, definition and reference"
    )
    definitions: list[Definition] = Field(default_factory=list, description="All defined terms found in the contract")
    host_context: list[ExtractedClause] = Field(default_factory=list)
    embedded_derivative_candidates: list[ExtractedClause] = Field(default_factory=list)
    rejected_by_llm: list[ExtractedClause] = Field(
        default_factory=list,
        description="Rule candidates the LLM judged not relevant, kept for audit and review",
    )
