"""Rule-based scoring of clauses against the embedded-derivative taxonomy."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from pathlib import Path

import yaml

from .models import Clause, KeywordHit

MAX_COUNT = 3  # cap repeated hits so one long clause doesn't dominate


@dataclass(frozen=True)
class Term:
    category: str
    term: str
    regex: re.Pattern[str]
    weight: float


@dataclass(frozen=True)
class Category:
    key: str
    kind: str  # "embedded_derivative" | "host"
    label: str
    description: str


@dataclass(frozen=True)
class Taxonomy:
    categories: dict[str, Category]
    terms: tuple[Term, ...]

    def ed_categories(self) -> list[Category]:
        return [c for c in self.categories.values() if c.kind == "embedded_derivative"]


def _keyword_regex(term: str) -> re.Pattern[str]:
    parts = [re.escape(p) for p in re.split(r"[\s\-]+", term.strip())]
    body = r"[\s\-]+".join(parts)
    return re.compile(rf"(?<![\w&]){body}(?![\w&])", re.I)


def load_taxonomy(path: str | Path | None = None) -> Taxonomy:
    if path is None:
        text = resources.files("contract_extractor").joinpath("taxonomy.yaml").read_text(encoding="utf-8")
    else:
        text = Path(path).read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    cats: dict[str, Category] = {}
    terms: list[Term] = []
    for key, spec in data["categories"].items():
        cats[key] = Category(key, spec["kind"], spec.get("label", key), spec.get("description", ""))
        for kw in spec.get("keywords", []):
            terms.append(Term(key, kw["term"], _keyword_regex(kw["term"]), float(kw["weight"])))
        for pat in spec.get("patterns", []):
            terms.append(Term(key, pat["term"], re.compile(pat["pattern"], re.I), float(pat["weight"])))
    return Taxonomy(cats, tuple(terms))


@lru_cache(maxsize=1)
def default_taxonomy() -> Taxonomy:
    return load_taxonomy()


@dataclass
class ClauseScore:
    hits: list[KeywordHit]
    category_scores: dict[str, float]
    ed_score: float
    host_score: float
    ed_categories: list[str]  # highest score first
    host_categories: list[str]


def score_clause(clause: Clause, taxonomy: Taxonomy | None = None) -> ClauseScore:
    taxonomy = taxonomy or default_taxonomy()
    text = clause.full_text
    hits: list[KeywordHit] = []
    cat_scores: dict[str, float] = {}
    for t in taxonomy.terms:
        n = len(t.regex.findall(text))
        if not n:
            continue
        hits.append(KeywordHit(category=t.category, term=t.term, count=n, weight=t.weight))
        cat_scores[t.category] = cat_scores.get(t.category, 0.0) + t.weight * min(n, MAX_COUNT)
    ranked = sorted(cat_scores.items(), key=lambda kv: -kv[1])
    ed_cats = [k for k, _ in ranked if taxonomy.categories[k].kind == "embedded_derivative"]
    host_cats = [k for k, _ in ranked if taxonomy.categories[k].kind == "host"]
    hits.sort(key=lambda h: -h.weight * min(h.count, MAX_COUNT))
    return ClauseScore(
        hits,
        cat_scores,
        sum(cat_scores[k] for k in ed_cats),
        sum(cat_scores[k] for k in host_cats),
        ed_cats,
        host_cats,
    )
