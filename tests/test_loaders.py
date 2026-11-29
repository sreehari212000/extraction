import pytest

from contract_extractor.loaders import UnsupportedDocumentError, detect_type, load


def test_pdf_loader_drops_headers_and_page_numbers(sample_pdf):
    kind, blocks, pages = load(sample_pdf)
    assert kind == "pdf" and pages == 2
    texts = [b.text for b in blocks]
    assert not any("Confidential" in t or t.startswith("Page ") for t in texts)
    assert texts[0] == "CONVERTIBLE LOAN NOTE INSTRUMENT"
    assert {b.page for b in blocks} == {1, 2}


def test_docx_loader_reads_headings_and_tables(sample_docx):
    kind, blocks, _ = load(sample_docx)
    assert kind == "docx"
    heads = [b for b in blocks if b.heading_level == 1]
    assert heads[0].text == "1. Definitions and Interpretation"
    assert any(b.in_table and "Signed for the Company" in b.text for b in blocks)
    assert all(b.paragraph for b in blocks)


def test_rejects_legacy_doc_and_unknown(tmp_path):
    doc = tmp_path / "old.doc"
    doc.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100)
    with pytest.raises(UnsupportedDocumentError, match="convert it to .docx"):
        detect_type(doc)
    txt = tmp_path / "a.txt"
    txt.write_text("hello")
    with pytest.raises(UnsupportedDocumentError):
        detect_type(txt)


def test_scanned_pdf_without_text_layer(tmp_path):
    import pymupdf

    doc = pymupdf.open()
    doc.new_page()
    p = tmp_path / "scan.pdf"
    doc.save(str(p))
    with pytest.raises(ValueError, match="No text layer"):
        load(p)


def test_password_protected_pdf(tmp_path):
    import pymupdf

    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "secret terms")
    p = tmp_path / "locked.pdf"
    doc.save(str(p), encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw")
    with pytest.raises(ValueError, match="password-protected"):
        load(p)
