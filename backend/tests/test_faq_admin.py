"""Staff update the FAQ from the website: the Excel is rewritten, backed up, and the next lookup uses it."""
import openpyxl
import pytest

from app.mail import faq as F
from app.mail import faq_admin as A


def _excel(path, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["S.No", "Student Queary", "Related to", "Auto-reply", None])
    for r in rows:
        ws.append(r)
    wb.save(path)


@pytest.fixture
def faq_file(tmp_path):
    p = tmp_path / "FAQ.xlsx"
    _excel(p, [[1, "Result shows absent", "Absent Mark", "Submit a query with your exam details.", None],
               [2, "Cannot download admit card", "Admit Card", "Verify your registration and fees.", "check link"]])
    return str(p)


def test_edit_is_used_by_the_next_lookup_and_backed_up(faq_file):
    assert F.load_faq(faq_file)[1].reply == "Verify your registration and fees."
    A.upsert(faq_file, {"id": 2, "topic": "Admit Card", "question": "Cannot download admit card",
                        "reply": "Download it from CAMU > Reports > Hall ticket.", "staff_note": ""}, "coe@x")
    faqs = F.load_faq(faq_file)
    assert [f.id for f in faqs] == [1, 2]
    assert faqs[1].reply == "Download it from CAMU > Reports > Hall ticket." and faqs[1].staff_note == ""
    assert faqs[0].reply == "Submit a query with your exam details."  # other rows untouched
    h = A.history(faq_file)
    assert len(h) == 1 and "edited 2" in h[0]["note"]


def test_add_gets_next_number_and_deleted_numbers_are_not_reused(faq_file):
    new = A.upsert(faq_file, {"question": "Revaluation fee?", "topic": "Revaluation", "reply": "Rs 1000 per course."}, "s")
    assert new["id"] == 3
    A.delete(faq_file, 3, "s")
    assert [f.id for f in F.load_faq(faq_file)] == [1, 2]
    again = A.upsert(faq_file, {"question": "Migration?", "topic": "Migration", "reply": "Apply at the Registrar."}, "s")
    assert again["id"] == 4  # 3 belonged to a different question


def test_restore_undoes_a_change(faq_file):
    A.delete(faq_file, 1, "s")
    assert [f.id for f in F.load_faq(faq_file)] == [2]
    A.restore(faq_file, A.history(faq_file)[0]["name"], "s")
    assert [f.id for f in F.load_faq(faq_file)] == [1, 2]
    with pytest.raises(KeyError):
        A.restore(faq_file, "../FAQ.xlsx", "s")


def test_bad_rows_and_bad_uploads_are_refused_and_change_nothing(faq_file, tmp_path):
    with pytest.raises(ValueError):
        A.upsert(faq_file, {"question": "No reply", "reply": "  "}, "s")
    with pytest.raises(KeyError):
        A.upsert(faq_file, {"id": 99, "question": "q", "reply": "r"}, "s")
    with pytest.raises(ValueError):
        A.replace_file(faq_file, b"not excel", "x.pdf", "s")
    bad = tmp_path / "bad.xlsx"
    _excel(bad, [])
    with pytest.raises(ValueError):
        A.replace_file(faq_file, bad.read_bytes(), "bad.xlsx", "s")
    assert [f.id for f in F.load_faq(faq_file)] == [1, 2]


def test_upload_replaces_the_faq(faq_file, tmp_path):
    new = tmp_path / "new.xlsx"
    _excel(new, [[1, "Q1", "T1", "R1", None], [2, "Q2", "T2", "R2", None], [3, "Q3", "T3", "R3", None]])
    assert A.replace_file(faq_file, new.read_bytes(), "FAQ new.xlsx", "s") == 3
    assert [f.reply for f in F.load_faq(faq_file)] == ["R1", "R2", "R3"]
    assert len(A.history(faq_file)) == 1


# ---- shared Excel (OneDrive / SharePoint): the office edits it there; the server follows it
def _bytes(tmp_path, name, rows):
    p = tmp_path / name
    _excel(p, rows)
    return p.read_bytes()


def test_shared_excel_change_is_used_bad_file_is_refused_and_unchanged_is_skipped(faq_file, tmp_path, monkeypatch):
    from app.config import get_settings
    from app.mail import faq_remote as R
    monkeypatch.setattr(get_settings(), "faq_shared_urls", {"academics_exams": "https://example/share"})
    files = {"v1": _bytes(tmp_path, "a.xlsx", [[1, "Q1", "T1", "New reply 1", None], [2, "Q2", "T2", "R2", None],
                                                [3, "Q3", "T3", "R3", None]]),
             "v2": b"this is not an excel file",
             "v3": _bytes(tmp_path, "b.xlsx", [[1, "Q1", "T1", "Third reply", None]])}
    cur = {"v": "v1"}
    info = lambda url: {"name": "FAQ.xlsx", "version": cur["v"], "modified_by": "CoE Staff", "web_url": url}
    content = lambda url: files[cur["v"]]
    calls = []
    counted = lambda url: calls.append(1) or content(url)

    assert R.sync("academics_exams", faq_file, info, counted) == "updated"
    assert [f.reply for f in F.load_faq(faq_file)][0] == "New reply 1" and len(F.load_faq(faq_file)) == 3
    assert R.sync("academics_exams", faq_file, info, counted) == "unchanged" and len(calls) == 1  # not downloaded again

    cur["v"] = "v2"  # someone saves a broken file: the last good FAQ stays and the problem is shown
    assert R.sync("academics_exams", faq_file, info, counted) == "rejected"
    assert len(F.load_faq(faq_file)) == 3 and "was not used" in R.state(faq_file)["error"]
    assert R.sync("academics_exams", faq_file, info, counted) == "unchanged" and R.state(faq_file)["error"]

    cur["v"] = "v3"
    assert R.sync("academics_exams", faq_file, info, counted) == "updated"
    assert [f.reply for f in F.load_faq(faq_file)] == ["Third reply"] and R.state(faq_file)["error"] is None
    assert len(A.history(faq_file)) == 2  # each change backed up


def test_shared_excel_off_or_unreachable(faq_file, monkeypatch):
    from app.config import get_settings
    from app.mail import faq_remote as R
    monkeypatch.setattr(get_settings(), "faq_shared_urls", {})
    assert R.sync("academics_exams", faq_file) == "off"
    monkeypatch.setattr(get_settings(), "faq_shared_urls", {"academics_exams": "https://example/share"})

    def down(url):
        raise RuntimeError("network down")
    assert R.sync("academics_exams", faq_file, down, down) == "error"
    assert [f.id for f in F.load_faq(faq_file)] == [1, 2]  # nothing changed


def test_share_link_id_is_graph_format():
    from app.mail import outlook
    assert outlook._share_id("https://1drv.ms/x/s!abc") == "u!aHR0cHM6Ly8xZHJ2Lm1zL3gvcyFhYmM"


def test_shared_file_can_be_a_link_or_a_path_in_own_onedrive():
    from app.mail import outlook
    assert outlook._item("https://1drv.ms/x/s!abc").startswith("/shares/u!")
    assert outlook._item("BENNETT ONE FAQ/FAQ.xlsx") == "/me/drive/root:/BENNETT%20ONE%20FAQ/FAQ.xlsx:"
