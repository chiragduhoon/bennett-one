"""Circular upload: text extraction, splitting into sections, staff check, publish, archive."""
from datetime import date

import pymupdf as fitz

from app.mail import circulars as C, faq as F

TEXT = ("Examination Notice\nReporting Time: Students must report 30 minutes before the exam.\n"
        "Prohibited Items: Mobile phones and smart watches are not allowed in the exam hall.")


def fake_llm(_prompt):
    return {"title": "Examination Notice", "relates_to": "End-semester exams", "issued": "2026-12-01",
            "valid_until": "2026-12-24", "sections": [
                {"heading": "Reporting Time:", "text": "Students must report 30 minutes before the exam."},
                {"heading": "Prohibited Items", "text": "Mobile phones and smart watches are not allowed in the exam hall."}]}


def test_extract_text_file_and_pdf():
    assert C.extract_text("a.txt", TEXT.encode()) == (TEXT, "text")
    doc = fitz.open()
    doc.new_page().insert_text((50, 72), TEXT.replace("\n", " ") * 2)
    text, how = C.extract_text("c.pdf", doc.tobytes())
    assert how == "pdf text" and "Reporting Time" in text


def test_photo_and_scanned_pdf_use_ocr():
    seen = []
    ocr = lambda b: seen.append(b) or "OCR TEXT"  # noqa: E731
    assert C.extract_text("p.JPG", b"img", ocr=ocr) == ("OCR TEXT", "OCR (photo)")
    doc = fitz.open()
    doc.new_page()  # no text layer: a scan
    assert C.extract_text("s.pdf", doc.tobytes(), ocr=ocr) == ("OCR TEXT", "OCR (scanned PDF)")
    assert len(seen) == 2


def test_unsupported_type_rejected(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        C.upload(str(tmp_path), "x.exe", b"MZ", "CoE", "s@x", background=False)


def test_structure_flags_words_not_in_the_source():
    out = C.structure(TEXT, "CoE", "text", llm=fake_llm)
    assert [s["heading"] for s in out["sections"]] == ["Reporting Time", "Prohibited Items"]
    assert out["issued"] == "2026-12-01" and not out["warnings"]
    bad = lambda p: {"title": "T", "sections": [{"heading": "Fees", "text": "A late fee of Rs 5000 applies to everyone"}]}  # noqa: E731
    assert any("not in the original" in w for w in C.structure(TEXT, "CoE", "text", llm=bad)["warnings"])


def test_structure_falls_back_to_one_section():
    def boom(_p):
        raise RuntimeError("GPU down")
    out = C.structure(TEXT, "CoE", "OCR (photo)", llm=boom)
    assert out["sections"] == [{"heading": "Circular", "text": TEXT}]
    assert any("OCR" in w for w in out["warnings"]) and any("GPU down" in w for w in out["warnings"])


def test_nothing_is_used_until_published_then_archive(tmp_path):
    d = str(tmp_path)
    rec = C.upload(d, "notice.txt", TEXT.encode(), "CoE", "staff@x", background=False, llm=fake_llm)
    assert rec["status"] == "ready" and F.load_notices(d) == []  # pending: not quoted in replies
    name = C.publish(d, rec["id"], {**rec, "title": "Examination Notice (Dec 2026)"}, "staff@x")
    assert name == "2026-12-01-examination-notice-dec-2026.md"
    [n] = F.load_notices(d)
    assert n.title == "Examination Notice (Dec 2026)" and n.valid_until == date(2026, 12, 24)
    secs = F.sections_for_prompt([n], today=date(2026, 12, 2))
    assert [h for _, _, h, _ in secs] == ["Reporting Time", "Prohibited Items"]
    assert F.sections_for_prompt([n], today=date(2027, 1, 5)) == []  # expired circulars are skipped by default
    listing = C.listing(d)
    assert listing["pending"] == [] and listing["published"][0]["file"] == name
    C.archive(d, name)
    assert F.load_notices(d) == [] and (tmp_path / "archived" / name).exists()


def test_failed_extraction_is_reported(tmp_path):
    rec = C.upload(str(tmp_path), "blank.png", b"x", "CoE", "s@x", background=False, ocr=lambda b: "", llm=fake_llm)
    assert rec["status"] == "failed" and "No readable text" in rec["error"]
    import pytest
    with pytest.raises(ValueError):
        C.publish(str(tmp_path), rec["id"], {}, "s@x")


def test_ocr_joined_words_are_not_flagged():
    ocr_text = "Sharing Not Permitted: Studentsmay not borrowor share calculators."
    llm = lambda p: {"title": "T", "sections": [{"heading": "Sharing", "text": "Students may not borrow or share calculators."}]}  # noqa: E731
    assert not [w for w in C.structure(ocr_text, "CoE", "text", llm=llm)["warnings"] if "not in the original" in w]
