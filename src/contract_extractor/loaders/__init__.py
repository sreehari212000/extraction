"""Document loaders: turn a PDF or DOCX file into ordered TextBlocks."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..models import RemovedText, SourceType, TextBlock


class UnsupportedDocumentError(ValueError):
    pass


@dataclass
class LoadedDocument:
    kind: SourceType
    blocks: list[TextBlock]
    count: int  # pages (PDF) or paragraphs (DOCX)
    removed: list[RemovedText] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def detect_type(path: Path) -> SourceType:
    with open(path, "rb") as fh:
        magic = fh.read(8)
    if magic.startswith(b"%PDF"):
        return "pdf"
    if magic.startswith(b"PK\x03\x04"):
        return "docx"
    if magic.startswith(b"\xd0\xcf\x11\xe0"):
        raise UnsupportedDocumentError(
            f"{path.name} is a legacy .doc file; convert it to .docx first "
            "(e.g. `libreoffice --headless --convert-to docx file.doc`)."
        )
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return "pdf"
    if suffix == ".docx":
        return "docx"
    raise UnsupportedDocumentError(f"Unsupported file type: {path.name} (expected .pdf or .docx)")


def load_document(path: str | Path) -> LoadedDocument:
    """Load a document with everything the structure builder needs."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    kind = detect_type(path)
    try:
        if kind == "pdf":
            from .pdf_loader import load_pdf_document

            return load_pdf_document(path)
        from .word import load_docx_document

        return load_docx_document(path)
    except (UnsupportedDocumentError, ValueError):
        raise
    except Exception as exc:
        # Corrupt or mislabelled files raise assorted library errors (pymupdf.FileDataError,
        # docx PackageNotFoundError, zipfile.BadZipFile, ...). Report them uniformly.
        if not _is_corrupt_file_error(exc):
            raise
        raise UnsupportedDocumentError(
            f"Could not read {path.name} as a {kind.upper()} file; it may be corrupt or not really a {kind.upper()}."
        ) from exc


def load(path: str | Path) -> tuple[SourceType, list[TextBlock], int]:
    """Load a document. Returns (type, blocks, page_or_paragraph_count)."""
    doc = load_document(path)
    return doc.kind, doc.blocks, doc.count


def _is_corrupt_file_error(exc: Exception) -> bool:
    import zipfile

    import pymupdf
    from docx.opc.exceptions import OpcError

    return isinstance(exc, (pymupdf.FileDataError, OpcError, zipfile.BadZipFile, KeyError))


__all__ = ["load", "load_document", "detect_type", "LoadedDocument", "UnsupportedDocumentError"]
