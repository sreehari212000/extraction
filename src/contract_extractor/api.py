"""FastAPI service: upload a PDF or DOCX contract, get the extraction result as JSON.

Run:  uvicorn contract_extractor.api:app --host 0.0.0.0 --port 8000
Docs: http://localhost:8000/docs
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, status

from . import __version__
from .config import AzureSettings
from .loaders import UnsupportedDocumentError
from .models import ExtractionResult
from .pipeline import DEFAULT_MIN_SCORE, extract

ALLOWED_SUFFIXES = {".pdf", ".docx"}
_CHUNK = 1 << 20  # 1 MB


def _max_upload_bytes() -> int:
    try:
        mb = float(os.environ.get("MAX_UPLOAD_MB", "25"))
    except ValueError:
        mb = 25.0
    return int(mb * 1024 * 1024)


def _safe_filename(name: str | None) -> str:
    """Keep only the base name and safe characters, so it can't escape the temp dir."""
    base = Path(name or "upload").name
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip(" .") or "upload"
    return base[:200]


app = FastAPI(
    title="Contract Clause Extractor",
    version=__version__,
    description=(
        "Upload a PDF or Word (.docx) contract and get back (1) the complete contract as a structured "
        "document: every clause, sub-clause, definition, table, schedule, cross-reference, threshold and "
        "condition, and (2) the clauses relevant to an IFRS 9 embedded-derivative assessment. This service "
        "identifies and describes features; it does not decide whether bifurcation is required."
    ),
)


@app.get("/health", summary="Service status")
def health() -> dict:
    missing = AzureSettings.missing_vars()
    return {
        "status": "ok",
        "version": __version__,
        "azure_openai_configured": not missing,
        "missing_env_vars": missing,
    }


@app.post(
    "/extract",
    response_model=ExtractionResult,
    summary="Extract the full contract structure and embedded-derivative clauses",
    responses={
        400: {"description": "Unreadable document (unsupported type, legacy .doc, scanned PDF, corrupt file)"},
        413: {"description": "File larger than MAX_UPLOAD_MB"},
    },
)
def extract_endpoint(
    file: UploadFile = File(..., description="The contract, as .pdf or .docx"),
    mode: Literal["hybrid", "rules"] = Form(
        "hybrid", description="hybrid = keyword filter + Azure OpenAI; rules = keyword filter only (no LLM call)"
    ),
    min_score: float = Form(DEFAULT_MIN_SCORE, ge=0, description="Keyword-score threshold for a candidate"),
    llm_sweep: bool = Form(False, description="Also send weak-signal clauses to the LLM (hybrid mode)"),
    deployment: str | None = Form(None, description="Override AZURE_OPENAI_DEPLOYMENT"),
    batch_size: int | None = Form(None, ge=1, le=50, description="Clauses per LLM request (default 15)"),
    include_document: bool = Form(
        True, description="Include the full structured document (`document`). Set false for a smaller response."
    ),
) -> ExtractionResult:
    # Declared as a plain `def`: FastAPI runs it in a worker thread, so slow parsing and
    # LLM calls don't block other requests.
    filename = _safe_filename(file.filename)
    if Path(filename).suffix.lower() not in ALLOWED_SUFFIXES:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Unsupported file type '{Path(filename).suffix or filename}'. Upload a .pdf or .docx file.",
        )

    limit = _max_upload_bytes()
    with tempfile.TemporaryDirectory(prefix="contract-extract-") as tmp:
        path = Path(tmp) / filename
        size = 0
        with open(path, "wb") as out:
            while chunk := file.file.read(_CHUNK):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(
                        status.HTTP_413_CONTENT_TOO_LARGE,
                        f"File exceeds the {limit // (1024 * 1024)} MB upload limit (MAX_UPLOAD_MB).",
                    )
                out.write(chunk)
        if size == 0:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "The uploaded file is empty.")

        try:
            return extract(
                path,
                mode=mode,
                min_score=min_score,
                llm_sweep=llm_sweep,
                deployment=deployment,
                batch_size=batch_size,
                include_document=include_document,
            )
        except (UnsupportedDocumentError, ValueError) as exc:
            # unsupported type, legacy .doc, scanned / password-protected PDF, corrupt file
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
        finally:
            file.file.close()
