import json
from types import SimpleNamespace

import pytest

from contract_extractor import extract
from contract_extractor.llm import ClassificationResult, ClauseClassifier, _BatchVerdict, _ClauseVerdict
from contract_extractor.pipeline import score_clause
from contract_extractor.models import ExtractedTerms, LLMAssessment

EXPECTED = {"3", "4", "5.1", "6", "7.1", "7.2", "8"}


@pytest.mark.parametrize("fixture", ["sample_pdf", "sample_docx"])
def test_rules_mode_finds_features(fixture, request):
    r = extract(request.getfixturevalue(fixture), mode="rules")
    numbers = {c.number for c in r.embedded_derivative_candidates}
    assert EXPECTED <= numbers
    assert not numbers & {"1", "9", "10"}  # definitions, notices, governing law
    assert any(c.number == "2" for c in r.host_context)
    conv = next(c for c in r.embedded_derivative_candidates if c.number == "5.1")
    assert conv.rule_categories[0] == "conversion_equity"
    assert {"Conversion Price", "Maturity Date"} <= {d.term for d in conv.related_definitions}
    assert r.mode == "rules" and r.model is None and len(r.source.sha256) == 64


def test_pdf_locations_span_pages(sample_pdf):
    r = extract(sample_pdf, mode="rules")
    pages = {c.number: c.location.page_start for c in r.embedded_derivative_candidates}
    assert pages["5.1"] == 1 and pages["7.1"] == 2


class FakeClassifier:
    model = "fake"

    def __init__(self):
        self.sent = []

    def classify(self, items):
        self.sent = [c.clause_id for c, _ in items]
        out = {}
        for c, _ in items:
            relevant = c.number != "6"  # pretend the LLM rejects clause 6
            out[c.clause_id] = LLMAssessment(
                is_relevant=relevant, categories=["conversion_equity"] if relevant else [], confidence=0.9, rationale="x"
            )
        return ClassificationResult(out, ["one batch retried"])


def test_hybrid_mode_moves_rejected_clauses(sample_docx):
    fake = FakeClassifier()
    r = extract(sample_docx, mode="hybrid", classifier=fake)
    nums = {c.number for c in r.embedded_derivative_candidates}
    assert "6" not in nums and {c.number for c in r.rejected_by_llm} == {"6"}
    assert all(c.llm_assessment for c in r.embedded_derivative_candidates)
    assert r.model == "fake" and "one batch retried" in r.warnings


def test_hybrid_without_azure_config_falls_back(sample_docx, monkeypatch, tmp_path):
    for v in ("AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_DEPLOYMENT"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.chdir(tmp_path)  # no .env here
    r = extract(sample_docx, mode="hybrid")
    assert r.embedded_derivative_candidates
    assert "Azure OpenAI is not configured" in r.warnings[0] and "AZURE_OPENAI_API_KEY" in r.warnings[0]


def _completion(parsed=None, refusal=None, finish="stop"):
    msg = SimpleNamespace(parsed=parsed, refusal=refusal)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason=finish)])


def _fake_client(handler):
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(parse=handler)))


def _clauses(path, numbers):
    from contract_extractor.pipeline import load, segment

    _, blocks, _ = load(path)
    return [c for c in segment(blocks) if c.number in numbers]


def test_classifier_request_and_parsing(sample_docx):
    clauses = _clauses(sample_docx, {"5.1", "9"})
    calls = []

    def parse(**kw):
        calls.append(kw)
        verdicts = [
            _ClauseVerdict(
                clause_id=clauses[0].clause_id, is_relevant=True, categories=["conversion_equity", "bogus"],
                confidence=1.4, rationale="right to convert", extracted_terms=ExtractedTerms(strike_or_rate="USD 2.50"),
            )
        ]
        return _completion(_BatchVerdict(verdicts=verdicts))

    clf = ClauseClassifier(client=_fake_client(parse), deployment="my-gpt4o")
    res = clf.classify([(c, score_clause(c)) for c in clauses])
    kw = calls[0]
    assert kw["model"] == "my-gpt4o" and kw["response_format"] is _BatchVerdict
    assert kw["messages"][0]["role"] == "system" and "<clauses>" in kw["messages"][1]["content"]
    assert "reasoning_effort" not in kw
    a = res.assessments[clauses[0].clause_id]
    assert a.categories == ["conversion_equity"] and a.confidence == 1.0  # unknown category dropped, confidence clamped
    assert any("no verdict" in w for w in res.warnings)


@pytest.mark.parametrize(
    "response,expected",
    [
        (_completion(None, refusal="I can't help with that"), "refused"),
        (_completion(None, finish="length"), "cut off"),
        (_completion(None), "parseable"),
    ],
)
def test_classifier_failures_become_warnings(sample_docx, response, expected):
    c = _clauses(sample_docx, {"5.1"})[0]
    clf = ClauseClassifier(client=_fake_client(lambda **kw: response), deployment="d")
    res = clf.classify([(c, score_clause(c))])
    assert not res.assessments and expected in res.warnings[0]


def test_classifier_azure_http_request(sample_docx, monkeypatch):
    """Drive the real openai AzureOpenAI client through a mock transport and inspect the HTTP request."""
    import json

    import httpx2 as httpx

    from contract_extractor.config import AzureSettings

    c = _clauses(sample_docx, {"5.1"})[0]
    seen = {}

    def handler(req):
        seen["url"], seen["headers"], seen["body"] = str(req.url), dict(req.headers), json.loads(req.content)
        out = {"verdicts": [{"clause_id": c.clause_id, "is_relevant": True, "categories": ["conversion_equity"],
                             "confidence": 0.9, "rationale": "right to convert",
                             "extracted_terms": {"underlying": "Ordinary Shares", "strike_or_rate": "USD 2.50", "trigger": None,
                                                 "exercise_party": "Noteholder", "exercise_period": None, "currency": "USD", "other": None}}]}
        return httpx.Response(200, json={"id": "x", "object": "chat.completion", "created": 1, "model": "gpt-4o",
                                         "choices": [{"index": 0, "finish_reason": "stop",
                                                      "message": {"role": "assistant", "content": json.dumps(out)}}]})

    from openai import AzureOpenAI

    client = AzureOpenAI(api_key="k", azure_endpoint="https://res.openai.azure.com", api_version="2024-10-21",
                         http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    res = ClauseClassifier(client=client, deployment="my-gpt4o").classify([(c, score_clause(c))])
    assert seen["url"].startswith("https://res.openai.azure.com/openai/deployments/my-gpt4o/chat/completions")
    assert "api-version=2024-10-21" in seen["url"] and seen["headers"]["api-key"] == "k"
    assert seen["body"]["response_format"]["type"] == "json_schema"
    assert seen["body"]["response_format"]["json_schema"]["strict"] is True
    assert res.assessments[c.clause_id].extracted_terms.strike_or_rate == "USD 2.50"


def test_settings_from_env(monkeypatch, tmp_path):
    from contract_extractor.config import AzureConfigError, AzureSettings

    monkeypatch.chdir(tmp_path)
    for v in ("AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_DEPLOYMENT", "AZURE_OPENAI_API_VERSION"):
        monkeypatch.delenv(v, raising=False)
    with pytest.raises(AzureConfigError, match="AZURE_OPENAI_API_KEY"):
        AzureSettings.from_env()
    (tmp_path / ".env").write_text("AZURE_OPENAI_API_KEY=abc\nAZURE_OPENAI_ENDPOINT=https://r.openai.azure.com/\nAZURE_OPENAI_DEPLOYMENT=dep\n")
    s = AzureSettings.from_env()
    assert (s.api_key, s.deployment, s.api_version) == ("abc", "dep", "2024-10-21")
    assert AzureSettings.from_env("override").deployment == "override"
