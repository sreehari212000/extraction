import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from sample_contract import build_docx, build_pdf  # noqa: E402,F401


@pytest.fixture(scope="session")
def sample_pdf(tmp_path_factory):
    return build_pdf(tmp_path_factory.mktemp("pdf") / "note.pdf")


@pytest.fixture(scope="session")
def sample_docx(tmp_path_factory):
    return build_docx(tmp_path_factory.mktemp("docx") / "note.docx")
