import pytest
from fastapi.testclient import TestClient

from contract_extractor.api import app

AZURE_VARS = ("AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_DEPLOYMENT")


@pytest.fixture
def client(monkeypatch, tmp_path):
    for v in AZURE_VARS:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.chdir(tmp_path)  # make sure no real .env is picked up
    return TestClient(app)


def _upload(client, path, name=None, content_type="application/octet-stream", **form):
    with open(path, "rb") as fh:
        return client.post("/extract", files={"file": (name or path.name, fh, content_type)}, data=form)


@pytest.mark.parametrize("fixture", ["sample_pdf", "sample_docx"])
def test_extract_rules_mode_returns_json(client, request, fixture):
    path = request.getfixturevalue(fixture)
    r = _upload(client, path, mode="rules")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mode"] == "rules"
    assert body["source"]["file"] == path.name  # original file name, not the temp path
    numbers = {c["number"] for c in body["embedded_derivative_candidates"]}
    assert {"3", "4", "5.1", "7.1", "7.2", "8"} <= numbers
    assert body["definitions"] and body["host_context"]


def test_hybrid_without_azure_config_still_returns_results(client, sample_docx):
    r = _upload(client, sample_docx)  # default mode = hybrid
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "hybrid" and body["embedded_derivative_candidates"]
    assert "Azure OpenAI is not configured" in body["warnings"][0]


def test_form_options_are_applied(client, sample_docx):
    strict = _upload(client, sample_docx, mode="rules", min_score="12").json()
    assert {c["number"] for c in strict["embedded_derivative_candidates"]} == {"4", "5.1"}


def test_rejects_wrong_extension(client, tmp_path):
    p = tmp_path / "notes.txt"
    p.write_text("hello")
    r = _upload(client, p)
    assert r.status_code == 400 and ".pdf or .docx" in r.json()["detail"]


def test_rejects_empty_file(client, tmp_path):
    p = tmp_path / "empty.pdf"
    p.write_bytes(b"")
    r = _upload(client, p)
    assert r.status_code == 400 and "empty" in r.json()["detail"]


def test_rejects_corrupt_file_without_leaking_paths(client, tmp_path):
    p = tmp_path / "broken.pdf"
    p.write_bytes(b"%PDF-1.4 this is not really a pdf")
    r = _upload(client, p)
    assert r.status_code == 400
    assert "broken.pdf" in r.json()["detail"] and "contract-extract-" not in r.json()["detail"]


def test_rejects_legacy_doc(client, tmp_path):
    p = tmp_path / "old.docx"  # right extension, but legacy .doc contents
    p.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 200)
    r = _upload(client, p)
    assert r.status_code == 400 and "convert it to .docx" in r.json()["detail"]


def test_upload_size_limit(client, monkeypatch, sample_pdf):
    monkeypatch.setenv("MAX_UPLOAD_MB", "0.001")  # ~1 KB
    r = _upload(client, sample_pdf)
    assert r.status_code == 413


def test_invalid_mode_is_422(client, sample_pdf):
    r = _upload(client, sample_pdf, mode="magic")
    assert r.status_code == 422


def test_path_traversal_filename_is_neutralised(client, sample_docx):
    r = _upload(client, sample_docx, name="../../etc/evil.docx", mode="rules")
    assert r.status_code == 200
    assert r.json()["source"]["file"] == "evil.docx"


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["azure_openai_configured"] is False
    assert set(body["missing_env_vars"]) == set(AZURE_VARS)


def test_response_contains_full_document(client, sample_pdf):
    body = _upload(client, sample_pdf, mode="rules").json()
    doc = body["document"]
    assert {"nodes", "tables", "definitions", "cross_references", "quantities", "conditions", "coverage"} <= set(doc)
    assert doc["coverage"]["ratio"] == 1.0
    assert any(n["ref"] == "9" and "writing" in n["text"] for n in doc["nodes"])  # Notices: not an ED feature
    small = _upload(client, sample_pdf, mode="rules", include_document="false").json()
    assert small["document"] is None and small["embedded_derivative_candidates"]
