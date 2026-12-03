"""Staff update the office's FAQ from the website: edit, add or delete an answer, or upload a whole new Excel.

The Excel file stays the single source (the office can still edit it in Excel); this module rewrites it. Drafting
reads it by modification time, so the very next email uses the new wording. Every change first copies the current
file to `faq_history/` next to it, so any change can be undone. FAQ numbers never change: a new FAQ gets the next
free number and a deleted number is not reused (learned examples and reports refer to FAQs by number)."""
from __future__ import annotations

import os
import shutil
from datetime import datetime
from pathlib import Path

from app.mail import faq as F

HEADER = ["S.No", "Student Query", "Related to", "Auto-reply", "Note for staff"]
MAX_BYTES = 5 * 1024 * 1024
KEEP = 50  # backups kept


def _file(path: str) -> Path:
    return F._path(path)


def _history(path: str) -> Path:
    return _file(path).parent / "faq_history"


def listing(path: str) -> dict:
    p = _file(path)
    faqs = F.load_faq(path)
    return {"faqs": [{"id": f.id, "topic": f.topic, "question": f.question, "reply": f.reply, "staff_note": f.staff_note}
                     for f in faqs],
            "file": p.name, "updated_at": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds") if p.exists() else None,
            "history": history(path)[:10]}


def history(path: str) -> list[dict]:
    h = _history(path)
    if not h.is_dir():
        return []
    out = []
    for f in sorted(h.glob("FAQ-*.xlsx"), reverse=True):
        who = f.stem.split("__", 1)[1] if "__" in f.stem else ""
        out.append({"name": f.name, "saved_at": datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="seconds"),
                    "note": who.replace("_", " ")})
    return out


def _backup(path: str, note: str) -> None:
    p = _file(path)
    if not p.exists():
        return
    h = _history(path)
    h.mkdir(parents=True, exist_ok=True)
    tag = "".join(c if c.isalnum() else "_" for c in note)[:60]
    shutil.copy2(p, h / f"FAQ-{datetime.now():%Y%m%d-%H%M%S-%f}__{tag}.xlsx")
    for old in sorted(h.glob("FAQ-*.xlsx"), reverse=True)[KEEP:]:
        old.unlink(missing_ok=True)


def _clean(rows: list[dict]) -> list[dict]:
    out, seen = [], set()
    for r in rows:
        q, a = (r.get("question") or "").strip(), (r.get("reply") or "").strip()
        if not q or not a:
            raise ValueError("Every FAQ needs the student's question and the reply.")
        i = int(r["id"])
        if i in seen:
            raise ValueError(f"FAQ number {i} is used twice.")
        seen.add(i)
        out.append({"id": i, "question": q, "topic": (r.get("topic") or "").strip(), "reply": a,
                    "staff_note": (r.get("staff_note") or "").strip()})
    return sorted(out, key=lambda r: r["id"])


def _write(path: str, rows: list[dict], note: str) -> None:
    import openpyxl
    from openpyxl.styles import Alignment, Font
    rows = _clean(rows)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(HEADER)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append([r["id"], r["question"], r["topic"], r["reply"], r["staff_note"] or None])
    for col, w in zip("ABCDE", (7, 50, 22, 70, 28)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    p = _file(path)
    tmp = p.with_suffix(".saving.xlsx")
    wb.save(tmp)
    _backup(path, note)
    try:
        os.replace(tmp, p)
    except PermissionError as e:
        tmp.unlink(missing_ok=True)
        raise ValueError("The FAQ Excel is open in another program (e.g. Excel). Close it and try again.") from e


def _rows(path: str) -> list[dict]:
    return [r for r in listing(path)["faqs"]]


def upsert(path: str, row: dict, user: str) -> dict:
    """Edit an FAQ (row has an id that exists) or add one (no id: the next free number)."""
    rows = _rows(path)
    used = [r["id"] for r in rows] + [_max_ever(path)]
    if row.get("id") in (None, "", 0):
        row = {**row, "id": max(used, default=0) + 1}
        rows.append(row)
        note = f"added {row['id']} by {user}"
    else:
        i = int(row["id"])
        if not any(r["id"] == i for r in rows):
            raise KeyError(i)
        rows = [({**row, "id": i} if r["id"] == i else r) for r in rows]
        note = f"edited {i} by {user}"
    _write(path, rows, note)
    return next(r for r in _rows(path) if r["id"] == int(row["id"]))


def _max_ever(path: str) -> int:
    """Highest FAQ number in any backup too, so a deleted number is never given to a different question."""
    best = 0
    for h in history(path):
        try:
            best = max([best] + [f.id for f in F._load_faq(str(_history(path) / h["name"]), 0.0)])
        except Exception:
            continue
    return best


def delete(path: str, faq_id: int, user: str) -> None:
    rows = _rows(path)
    if not any(r["id"] == faq_id for r in rows):
        raise KeyError(faq_id)
    _write(path, [r for r in rows if r["id"] != faq_id], f"deleted {faq_id} by {user}")


def replace_file(path: str, data: bytes, filename: str, user: str) -> int:
    """A whole new Excel from the office. It is checked before it replaces the current one."""
    if not filename.lower().endswith(".xlsx"):
        raise ValueError("Upload an Excel file (.xlsx).")
    if len(data) > MAX_BYTES:
        raise ValueError("The file is too large (over 5 MB).")
    p = _file(path)
    tmp = p.with_suffix(".upload.xlsx")
    tmp.write_bytes(data)
    try:
        faqs = F._load_faq(str(tmp), datetime.now().timestamp())
    except Exception as e:
        tmp.unlink(missing_ok=True)
        raise ValueError(f"Could not read this Excel: {e}. It needs columns for the student query and the reply "
                         "(e.g. 'Student Query' and 'Auto-reply').") from e
    if not faqs:
        tmp.unlink(missing_ok=True)
        raise ValueError("No FAQs found in this Excel (each row needs a question and a reply).")
    _backup(path, f"replaced by upload from {user}")
    try:
        os.replace(tmp, p)
    except PermissionError as e:
        tmp.unlink(missing_ok=True)
        raise ValueError("The FAQ Excel is open in another program. Close it and try again.") from e
    return len(faqs)


def restore(path: str, name: str, user: str) -> None:
    h = _history(path)
    src = h / name
    if "/" in name or "\\" in name or not name.startswith("FAQ-") or not src.is_file():
        raise KeyError(name)
    _backup(path, f"before restore by {user}")
    tmp = _file(path).with_suffix(".saving.xlsx")
    shutil.copy2(src, tmp)
    os.replace(tmp, _file(path))
    os.utime(_file(path))  # new modification time: drafting reloads it
