"""End-to-end extraction: load -> structure tree -> analyse -> score -> (classify) -> link definitions."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Literal

from .analysis import analyse
from .config import AzureConfigError, AzureSettings
from .definitions import is_definitions_clause, related_definitions
from .loaders import load, load_document  # noqa: F401  (load is re-exported for callers and tests)
from .models import Clause, ExtractedClause, ExtractionResult, SourceInfo
from .segmenter import build_tree, segment  # noqa: F401
from .taxonomy import ClauseScore, Taxonomy, default_taxonomy, score_clause

DEFAULT_MIN_SCORE = 3.0
HOST_MIN_SCORE = 3.0


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _to_extracted(clause: Clause, score: ClauseScore, categories: list[str], value: float) -> ExtractedClause:
    return ExtractedClause(
        clause_id=clause.clause_id,
        number=clause.number,
        title=clause.title,
        text=clause.text,
        location=clause.location,
        score=round(value, 2),
        keyword_hits=score.hits,
        rule_categories=categories,
        order=clause.order,
    )


def _build_classifier(deployment: str | None, taxonomy: Taxonomy, result: ExtractionResult, batch_size: int | None):
    """Create the Azure OpenAI classifier, or record a warning and return None (rules-only fallback)."""
    missing = AzureSettings.missing_vars()
    if deployment:
        missing = [m for m in missing if m != "AZURE_OPENAI_DEPLOYMENT"]
    if missing:
        result.warnings.append(
            "Azure OpenAI is not configured (missing: " + ", ".join(missing) + "); "
            "returned rules-only results. See .env.example."
        )
        return None
    from .llm import ClauseClassifier

    try:
        return ClauseClassifier(deployment=deployment, taxonomy=taxonomy, **({"batch_size": batch_size} if batch_size else {}))
    except AzureConfigError as exc:
        result.warnings.append(f"{exc}; returned rules-only results.")
        return None


def extract(
    path: str | Path,
    mode: Literal["hybrid", "rules"] = "hybrid",
    *,
    min_score: float = DEFAULT_MIN_SCORE,
    llm_sweep: bool = False,
    deployment: str | None = None,
    batch_size: int | None = None,
    classifier=None,
    taxonomy: Taxonomy | None = None,
    include_document: bool = True,
) -> ExtractionResult:
    """Extract clauses relevant to embedded-derivative assessment from a PDF or DOCX.

    mode="rules": keyword/pattern taxonomy only (offline, deterministic).
    mode="hybrid": rules pre-filter, then the LLM confirms, tags and explains each candidate.
    llm_sweep: in hybrid mode, also send weak-signal clauses (0 < score < min_score) to the LLM.
    deployment: Azure OpenAI deployment name (default: AZURE_OPENAI_DEPLOYMENT).
    classifier: optional object with .classify(items) (used for tests / custom models).
    include_document: return the full structured document (every clause, table, definition, ...).
    """
    path = Path(path)
    taxonomy = taxonomy or default_taxonomy()
    loaded = load_document(path)
    kind, count = loaded.kind, loaded.count
    tree = build_tree(loaded.blocks)
    clauses = tree.legacy_clauses()
    clause_ids = {c.clause_id for c in clauses}
    legacy_of = {}
    for n in tree.nodes:
        anc = tree.heading_ancestor(n)
        legacy_of[n.id] = anc.id if anc.id in clause_ids else (n.id if n.id in clause_ids else None)
    document = analyse(tree, loaded, legacy_of)
    scores = {c.clause_id: score_clause(c, taxonomy) for c in clauses}
    defs = {}
    for d in document.definitions:
        defs.setdefault(d.term, d)

    result = ExtractionResult(
        source=SourceInfo(
            file=path.name,
            type=kind,
            sha256=_sha256(path),
            pages=count if kind == "pdf" else None,
            paragraphs=count if kind == "docx" else None,
            clause_count=len(clauses),
        ),
        mode=mode,
        document=document if include_document else None,
    )
    result.warnings.extend(loaded.warnings)
    cov = document.coverage
    if cov.blocks_assigned != cov.blocks_total or cov.ratio < 0.995:
        result.warnings.append(
            f"Coverage check: {cov.output_chars} of {cov.input_chars} characters are in the document tree "
            f"({cov.ratio:.1%}); some text may be missing."
        )
    if not clauses:
        result.warnings.append("No text could be extracted from the document.")
        return result

    result.definitions = document.definitions
    # Definitions sections are not features in themselves; their terms are attached to the
    # clauses that use them via related_definitions.
    operative = [c for c in clauses if not is_definitions_clause(c)]
    candidates = [c for c in operative if scores[c.clause_id].ed_score >= min_score]
    weak = [c for c in operative if 0 < scores[c.clause_id].ed_score < min_score]

    assessments = {}
    if mode == "hybrid":
        if classifier is None:
            classifier = _build_classifier(deployment, taxonomy, result, batch_size)
        if classifier is not None:
            result.model = getattr(classifier, "model", None)
            to_send = candidates + (weak if llm_sweep else [])
            outcome = classifier.classify([(c, scores[c.clause_id]) for c in to_send])
            assessments = outcome.assessments
            result.warnings.extend(outcome.warnings)
            if llm_sweep:
                # Weak clauses become candidates only when the LLM confirms them.
                candidates += [c for c in weak if assessments.get(c.clause_id) and assessments[c.clause_id].is_relevant]

    candidate_ids = set()
    for clause in sorted(candidates, key=lambda c: c.order):
        s = scores[clause.clause_id]
        item = _to_extracted(clause, s, s.ed_categories, s.ed_score)
        item.llm_assessment = assessments.get(clause.clause_id)
        item.related_definitions = [d.model_copy(update={"used_in": []}) for d in related_definitions(clause, defs)]
        if item.llm_assessment is not None and not item.llm_assessment.is_relevant:
            result.rejected_by_llm.append(item)
        else:
            result.embedded_derivative_candidates.append(item)
            candidate_ids.add(clause.clause_id)

    for clause in operative:
        s = scores[clause.clause_id]
        if clause.clause_id not in candidate_ids and s.host_score >= HOST_MIN_SCORE:
            item = _to_extracted(clause, s, s.host_categories, s.host_score)
            item.related_definitions = [d.model_copy(update={"used_in": []}) for d in related_definitions(clause, defs)]
            result.host_context.append(item)
    return result
