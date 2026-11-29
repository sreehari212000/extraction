"""Extract clauses relevant to IFRS 9 embedded-derivative assessment from PDF and Word contracts."""

from .models import ExtractedClause, ExtractionResult, LLMAssessment
from .pipeline import extract

__all__ = ["extract", "ExtractionResult", "ExtractedClause", "LLMAssessment"]
__version__ = "0.1.0"
