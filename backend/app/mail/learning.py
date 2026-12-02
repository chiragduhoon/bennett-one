"""Learn from what staff actually send, and keep the office's circulars consistent.

- quality(): per FAQ / circular section, how often the draft was sent unchanged, and the most common change staff
  make (sentences added / removed). Suggestions only: the office's Excel is never changed automatically.
- conflicts(): circular vs academic calendar, circular vs FAQ answer, and old date sheets still marked current in the
  knowledge base. Re-run in the background whenever a circular file changes; cached in data/coe/conflicts.json.
"""
from __future__ import annotations

import json
import re
import threading
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from app.db.models import MailItem
from app.db.session import SessionLocal

_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"


def _sentences(s: str) -> list[str]:
    s = re.sub(r"[*_`#>]", "", s or "")
    s = re.sub(r"This reply was prepared with the help of BENNETT ONE.*", "", s)
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+|\n+", s) if len(x.strip()) > 15]


def quality(department: str | None = None) -> dict:
    db = SessionLocal()
    try:
        q = db.query(MailItem).filter(MailItem.draft_body.isnot(None))
        if department:
            q = q.filter(MailItem.department == department)
        items = q.order_by(MailItem.id.desc()).limit(2000).all()
    finally:
        db.close()
    rows: dict[str, dict] = defaultdict(lambda: {"drafted": 0, "sent": 0, "unedited": 0, "added": Counter(),
                                                 "removed": Counter(), "finals": Counter()})
    for m in items:
        key = (m.extracted or {}).get("matched") or (m.request_type or "other").replace("_", " ")
        r = rows[key]
        r["drafted"] += 1
        if m.status != "sent":
            continue
        r["sent"] += 1
        if not m.edited:
            r["unedited"] += 1
            continue
        ai = set(_sentences((m.extracted or {}).get("_ai_draft") or m.draft_body))
        final = _sentences(m.final_body or "")
        for s in final:
            if s not in ai:
                r["added"][s] += 1
        for s in ai - set(final):
            r["removed"][s] += 1
        r["finals"][" ".join(final)] += 1
    out, sent, unedited = [], 0, 0
    for key, r in sorted(rows.items(), key=lambda kv: -kv[1]["drafted"]):
        sent, unedited = sent + r["sent"], unedited + r["unedited"]
        top_final, n = (r["finals"].most_common(1) or [("", 0)])[0]
        out.append({"key": key, "drafted": r["drafted"], "sent": r["sent"], "sent_unedited": r["unedited"],
                    "pct_unedited": round(100 * r["unedited"] / r["sent"]) if r["sent"] else None,
                    "common_additions": [s for s, _ in r["added"].most_common(3)],
                    "common_removals": [s for s, _ in r["removed"].most_common(3)],
                    "suggested_wording": top_final if n >= 2 else None})
    return {"rows": out, "sent": sent, "sent_unedited": unedited,
            "pct_unedited": round(100 * unedited / sent) if sent else None}


# ---------------------------------------------------------------- conflicts
_lock = threading.Lock()
_running = {"busy": False}


def _cache_file(notices_dir: str) -> Path:
    from app.mail.faq import _path
    return _path(notices_dir).parent / "conflicts.json"


def _signature(faq_file: str, notices_dir: str) -> str:
    from app.mail.faq import _path
    files = [_path(faq_file), *sorted(_path(notices_dir).glob("*.md"))]
    return "|".join(f"{f.name}:{f.stat().st_mtime:.0f}" for f in files if f.exists())


def _calendar_windows(windows: list[tuple[date, date]]) -> list[tuple[str, date, date]]:
    from sqlalchemy import text
    db = SessionLocal()
    out = []
    try:
        for a, b in windows:
            for cal, lo, hi in db.execute(text(
                    "select calendar, min(day), max(day) from calendar_events where is_current and event ilike '%end%sem%' "
                    "and day between :a and :b group by calendar"), {"a": a - timedelta(days=45), "b": b + timedelta(days=45)}):
                out.append((cal, lo, hi))
    except Exception:
        pass
    finally:
        db.close()
    return out


def _stale_documents(today: date) -> list[dict]:
    """Old date sheets that are still the 'current' version in the knowledge base (no newer one was published)."""
    from sqlalchemy import text
    db = SessionLocal()
    out = []
    try:
        rows = db.execute(text("select d.title from documents d join document_versions v on v.document_id=d.id and v.is_current "
                               "where d.category='exam' and d.title ~* '(date ?sheet|datesheet|schedule)'")).all()
    except Exception:
        rows = []
    finally:
        db.close()
    for (title,) in rows:
        m = re.search(rf"({_MONTHS})\s*,?\s*(20\d\d)", title, re.I)
        if m:
            d = datetime.strptime(f"1 {m.group(1)} {m.group(2)}", "%d %B %Y").date()
            if (today - d).days > 60:
                out.append({"kind": "old_document", "notice": title, "detail":
                            f"“{title}” is still the current version in the knowledge base. Chat answers could quote its "
                            "dates; replies to this office use the circulars instead. Upload the newer date sheet in the "
                            "Admin Console."})
    return out


def run_conflicts(faq_file: str, notices_dir: str) -> dict:
    from app.mail import faq as F
    with _lock:
        faqs, notices = F.load_faq(faq_file), F.load_notices(notices_dir)
        wins = [w for n in notices for w in F.notice_exam_windows(n)]
        found = F.conflict_check(faqs, notices, _calendar_windows(wins)) + _stale_documents(date.today())
        data = {"checked_at": datetime.now().isoformat(timespec="seconds"), "signature": _signature(faq_file, notices_dir),
                "conflicts": found}
        _cache_file(notices_dir).write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
        return data


def conflicts(faq_file: str, notices_dir: str, refresh_in_background: bool = True) -> dict:
    """Cached result; if the FAQ or a circular changed since, re-check in the background."""
    f = _cache_file(notices_dir)
    data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"checked_at": None, "signature": "", "conflicts": []}
    if refresh_in_background and data.get("signature") != _signature(faq_file, notices_dir) and not _running["busy"]:
        def job():
            _running["busy"] = True
            try:
                run_conflicts(faq_file, notices_dir)
            except Exception:
                pass
            finally:
                _running["busy"] = False
        threading.Thread(target=job, daemon=True, name="coe-conflicts").start()
        data = {**data, "refreshing": True}
    return data


def open_conflict_faq_ids(faq_file: str, notices_dir: str) -> set[int]:
    try:
        return {c["faq_id"] for c in conflicts(faq_file, notices_dir, refresh_in_background=False)["conflicts"] if c.get("faq_id")}
    except Exception:
        return set()
