"""Departments with their own standard replies (first: the Controller of Examinations).

- FAQ: the office's own Excel (question, topic, Auto-reply, staff note), read directly so the office can edit it and
  the next email uses the new wording. Replies are used verbatim, never rewritten by the model.
- Circulars: text files with a small header (title, relates_to, issued, valid_until, after_expiry) and `## ` sections
  in the office's own words. A reply can quote a section verbatim. Expired circulars are skipped or quoted only
  with a staff warning, so an old date is never presented as current.
- classify(): one LLM call decides whether the email belongs to this office, which FAQ/circular section answers it,
  or which other department should handle it. Code validates every label.
- conflict_check(): flags circulars that contradict an FAQ answer or the academic calendar.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Callable

import yaml

from app.config import REPO_ROOT
from app.mail.triage import DEPARTMENTS

DETAIL_KEYS = ("enrollment_no", "course_code", "exam_date", "semester", "programme")
DETAIL_LABELS = {"enrollment_no": "your enrollment number", "course_code": "the course code",
                 "exam_date": "the date of the examination", "semester": "your semester", "programme": "your programme"}
# words in an Auto-reply that mean the office needs this detail to act
NEEDS = {"enrollment_no": ("enrollment", "enrolment"), "course_code": ("course code",), "exam_date": ("date of exam",)}
STALE_DAYS = 90


@dataclass
class Faq:
    id: int
    question: str
    topic: str
    reply: str
    staff_note: str = ""


@dataclass
class Notice:
    file: str
    title: str
    relates_to: str
    issued: date | None
    valid_until: date | None
    after_expiry: str  # "skip" | "warn"
    sections: list[tuple[str, str]] = field(default_factory=list)
    not_for_replies: tuple[str, ...] = ()  # office-internal sections (e.g. "disciplinary action for unnecessary emails")


def _path(p: str) -> Path:
    q = Path(p)
    return q if q.is_absolute() else REPO_ROOT / q


# ---------------------------------------------------------------- loading (cached by file modification time)
def load_faq(path: str) -> list[Faq]:
    p = _path(path)
    if not p.exists():
        return []
    return list(_load_faq(str(p), p.stat().st_mtime))


@lru_cache(maxsize=8)
def _load_faq(path: str, _mtime: float) -> tuple[Faq, ...]:
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:  # read-only workbooks keep the file open until closed (on Windows that blocks saving a new version)
        rows = [[("" if v is None else str(v).strip()) for v in r] for r in wb.worksheets[0].iter_rows(values_only=True)]
    finally:
        wb.close()
    rows = [r for r in rows if any(r)]
    if not rows:
        return ()
    head = [h.lower() for h in rows[0]]

    def col(*words: str) -> int | None:
        return next((i for i, h in enumerate(head) if any(w in h for w in words)), None)
    q, t, a = col("query", "queary", "question"), col("related", "topic"), col("reply", "answer", "response")
    if q is None or a is None:
        raise ValueError(f"{path}: needs columns for the student query and the reply")
    used = {i for i in (col("s.no", "sno", "sr"), q, t, a) if i is not None}
    out = []
    for n, r in enumerate(rows[1:], 1):
        r = r + [""] * (len(head) - len(r))
        if not r[q] or not r[a]:
            continue
        note = " ".join(v for i, v in enumerate(r) if i not in used and v)
        num = r[col("s.no", "sno", "sr")] if col("s.no", "sno", "sr") is not None else ""
        out.append(Faq(id=int(float(num)) if re.fullmatch(r"\d+(\.0)?", num or "") else n, question=r[q],
                       topic=r[t] if t is not None else "", reply=r[a], staff_note=note))
    return tuple(out)


def _date(v) -> date | None:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)) if v else None
    except ValueError:
        return None


def load_notices(folder: str) -> list[Notice]:
    d = _path(folder)
    if not d.is_dir():
        return []
    files = sorted(d.glob("*.md"))
    return list(_load_notices(tuple((str(f), f.stat().st_mtime) for f in files)))


@lru_cache(maxsize=8)
def _load_notices(files: tuple[tuple[str, float], ...]) -> tuple[Notice, ...]:
    out = []
    for f, _ in files:
        text = Path(f).read_text(encoding="utf-8")
        m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
        meta, body = (yaml.safe_load(m.group(1)) or {}, m.group(2)) if m else ({}, text)
        secs = [(h.strip(), t.strip()) for h, t in re.findall(r"^## (.+?)\n(.*?)(?=^## |\Z)", body, re.S | re.M)]
        out.append(Notice(file=Path(f).name, title=meta.get("title") or Path(f).stem, relates_to=meta.get("relates_to") or "",
                          issued=_date(meta.get("issued")), valid_until=_date(meta.get("valid_until")),
                          after_expiry=meta.get("after_expiry") or "warn", sections=secs,
                          not_for_replies=tuple(h.lower() for h in meta.get("not_for_replies") or [])))
    return tuple(out)


def freshness(n: Notice, today: date | None = None) -> tuple[str, str | None]:
    """("ok"|"warn"|"skip", staff warning). Old circulars are never presented as current."""
    today = today or date.today()
    label = n.relates_to or n.title
    if n.valid_until and today > n.valid_until:
        if n.after_expiry == "skip":
            return "skip", None
        return "warn", f"Quoted circular ({label}) was valid until {n.valid_until:%d %b %Y}: check it still applies."
    if n.issued and (today - n.issued).days > STALE_DAYS:
        return "warn", f"Quoted circular is dated {n.issued:%d %b %Y}: check it still applies."
    if not n.issued and not n.valid_until:
        return "warn", f"Quoted circular ({n.title}) has no issue date: check it is current."
    return "ok", None


def sections_for_prompt(notices: list[Notice], today: date | None = None) -> list[tuple[str, Notice, str, str]]:
    """Usable circular sections as (key, notice, heading, text); expired 'skip' circulars are left out."""
    out = []
    for n in notices:
        if freshness(n, today)[0] == "skip":
            continue
        for h, t in n.sections:
            if h.lower() not in n.not_for_replies:
                out.append((f"N{len(out) + 1}", n, h, t))
    return out


# ---------------------------------------------------------------- classify
OFFICE_SCOPE = ("(NOT coursework, assignments or class tests set by faculty) examinations and their conduct, eligibility to sit exams (including attendance shortage and debarment), "
                "date sheets and exam timings, admit cards/hall tickets, results, marks and "
                "grades, absent marks, revaluation/rechecking, supplementary, backlog, make-up and summer examinations, "
                "grade sheets and transcripts, provisional and final degree certificates, migration, CGPA/SGPA and their "
                "certificates, no-backlog certificates, UFM (unfair means) cases, document verification, and grievances "
                "about exams or results")
DEPT_HINT = ("admissions (applying, eligibility), academics_exams (exams, results: this office), fees_scholarships (fees, "
             "refunds, scholarships), hostel_housekeeping (hostel rooms, repairs, cleaning, mess, what students may keep or bring into the hostel), it_helpdesk (ERP login, "
             "Wi-Fi, email, ID cards), placements (companies, internships, NOCs), dean_office (permissions for events and "
             "clubs, meetings with or letters from the Dean, approvals), faculty (a professor or course instructor: "
             "recommendation letters, assignments, coursework, class tests, project guidance), other (anything else that is "
             "not in the FAQ below)")


# ---------------------------------------------------------------- learning from corrections
LEARNED = "data/coe/learned_examples.yaml"


def load_learned(path: str | None = None) -> list[dict]:
    p = _path(path or LEARNED)
    if not p.exists():
        return []
    return list(_load_learned(str(p), p.stat().st_mtime))


@lru_cache(maxsize=4)
def _load_learned(path: str, _mtime: float) -> tuple[dict, ...]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return tuple(e for e in data.get("examples", []) if e.get("body") and e.get("label"))


def add_learned(subject: str, body: str, label: str, source: str, note: str = "", path: str | None = None) -> None:
    """Remember how an email should have been handled (a staff correction, or a dev-set mistake)."""
    p = _path(path or LEARNED)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else None
    data = data or {"examples": []}
    if any(e.get("body") == body[:1200] and e.get("label") == label for e in data["examples"]):
        return
    data["examples"].append({"subject": subject[:150], "body": body[:1200], "label": label, "source": source,
                             "note": note, "added": date.today().isoformat()})
    p.write_text("# How past emails should have been handled. Shown to the AI as examples for similar new emails.\n"
                 "# label: faq:<n> | notice:<section heading> | not_coe:<department> | none\n"
                 + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=140), encoding="utf-8")


def _tokens(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", (s or "").lower())} - {"the", "and", "for", "sir", "mam", "please", "you",
                                                                         "regards", "dear", "thank", "thanks", "with", "this"}


def similar_examples(subject: str, body: str, k: int = 3, min_sim: float = 0.12) -> list[dict]:
    q = _tokens(subject + " " + body)
    scored = []
    for e in load_learned():
        t = _tokens(e.get("subject", "") + " " + e["body"])
        sim = len(q & t) / (len(q | t) or 1)
        if sim >= min_sim:
            scored.append((sim, e))
    return [e for _, e in sorted(scored, key=lambda x: -x[0])[:k]]


def _label_to_prompt(label: str, faqs: list[Faq], secs: list) -> str | None:
    """faq:6 -> 'faq [F6]'; notice:<heading> -> 'notice [N12]'; not_coe:it_helpdesk -> 'belongs false, other_department it_helpdesk'."""
    label = label.strip()
    if label.startswith("faq:") and any(f.id == int(label[4:]) for f in faqs if label[4:].isdigit()):
        return f'faq ["F{label[4:]}"], notice []'
    if label.startswith("notice:"):
        k = next((kk for kk, _, h, _ in secs if h.lower() == label[7:].strip().lower()), None)
        return f'faq [], notice ["{k}"]' if k else None
    if label.startswith("not_coe:"):
        return f'belongs false, other_department "{label[8:]}"'
    if label == "none":
        return "belongs true, faq [], notice [] (no standard answer: staff decide)"
    return None


def match_from_label(label: str, faqs: list[Faq], secs: list, details: dict | None = None) -> dict:
    """A staff correction ('this is FAQ #6' / 'this belongs to IT' / 'no standard answer') as a classify() result."""
    base = {"belongs": True, "faq_ids": [], "notice_keys": [], "other_department": None, "summary": "", "details": details or {},
            "missing": [], "corrected": label}
    label = label.strip()
    if label.startswith("faq:") and label[4:].isdigit() and any(f.id == int(label[4:]) for f in faqs):
        base["faq_ids"] = [int(label[4:])]
    elif label.startswith("notice:"):
        k = next((kk for kk, _, h, _ in secs if h.lower() == label[7:].strip().lower()), None)
        if not k:
            raise ValueError(f"unknown circular section: {label[7:]}")
        base["notice_keys"] = [k]
    elif label.startswith("not_coe:") and label[8:] in DEPARTMENTS:
        base.update(belongs=False, other_department=label[8:])
    elif label != "none":
        raise ValueError(f"unknown label: {label}")
    return base


def classify(subject: str, body: str, faqs: list[Faq], secs: list[tuple[str, Notice, str, str]], office: str,
             llm: Callable[..., dict] | None = None, learned: bool = True) -> dict:
    if llm is None:
        from app.llm.llm_client import chat_json as llm
    examples = ""
    if learned:
        shown = [(e, _label_to_prompt(e["label"], faqs, secs)) for e in similar_examples(subject, body)]
        shown = [(e, lab) for e, lab in shown if lab]
        if shown:
            examples = ("\n\nPAST EMAILS AND HOW THE OFFICE SAYS THEY SHOULD BE HANDLED (follow these where the new email is "
                        "really the same kind of request):\n" + "\n".join(
                            f"- \"{(e.get('subject') or '')[:80]}: {e['body'][:220]}\" -> {lab}" for e, lab in shown))
    faq_list = "\n".join(f"F{f.id}. [{f.topic}] {f.question}" for f in faqs)
    sec_list = "\n".join(f"{k}. [{n.relates_to or n.title}] {h}" for k, n, h, _ in secs)
    schema = ('{"faq": ["F<n>", ...at most 2], "notice": ["N<n>", ...at most 3], "belongs": true|false, '
              '"other_department": "' + "|".join(DEPARTMENTS) + '|null", '
              '"summary": "one short sentence: what the sender wants", '
              '"details": {"enrollment_no": "or null", "course_code": "or null", "exam_date": "or null", '
              '"semester": "or null", "programme": "or null"}, '
              '"missing_details": ["enrollment_no|course_code|exam_date|semester|programme" the office needs but the email lacks], '
              '"request_kind": "question (asks what a rule, date, fee or process is) | personal_request (asks the office to '
              'decide, allow, approve, change or do something for them: an exception, permission, make-up or re-test, '
              'date change, condonation, correction, a copy of their answer sheet, a certificate)"}')
    prompt = (f"You sort emails sent to the {office} at Bennett University.\n"
              f"This office handles: {OFFICE_SCOPE}.\n"
              "belongs = true if the email is about something this office handles (even if no FAQ fits), AND ALWAYS true "
              "when one of the FAQs below answers it (the office answers those itself, even when the answer points to "
              f"another office). If belongs = false, set other_department to the team that should handle it: {DEPT_HINT}.\n"
              "faq: the FAQ whose answer DIRECTLY answers what is asked. Do not pick an FAQ that is only on a related topic. "
              "If the email asks for an exception, a personal decision, or a make-up/special exam (e.g. missed an exam due to "
              "illness), return faq [] and notice [] so staff answer it.\n"
              "notice: circular section(s) that answer a specific question about dates, timings, rules, fees or steps.\n"
              "Pick the FEWEST items: ONE per question or problem the email raises. A second item only if the email clearly "
              "raises a second, different point (e.g. 'when does it start, and can I leave early?' = the dates section + "
              "the leaving-the-hall section). Prefer an FAQ over a circular when both answer the same question.\n"
              "Cover EVERY point the student raises, before adding a second item for the same point: if they say they "
              "cannot find, locate, download or access something, include the section with the STEPS to do it (e.g. 'How "
              "to Download...'), even if they also ask about a deadline or a fee.\n"
              "If a section you chose leads to a charge, fine or fee that ANOTHER section states (e.g. a duplicate admit "
              "card and the 'Duplicate ... Fee' section), include that fee section too: the student needs the cost.\n"
              "Do not confuse: the university IDENTITY CARD (lost ID card -> duplicate ID from the Registrar office) is not "
              "the exam ADMIT CARD / hall ticket; RESULT declaration dates are not EXAM dates; coursework and assignment "
              "deadlines belong to the faculty, not this office.\n"
              "These are for staff to handle (belongs true, faq [], notice [], request_kind personal_request): an exam "
              "CLASH (two papers at the same time: 'the date sheet is final' is NOT an answer to a clash), when or how a "
              "backlog paper is scheduled, and requests for OTHER students' results, marks or rank / topper lists "
              "(privacy). Writing on hands, desks or the question paper is answered by the Unfair Means section.\n"
              "If NO FAQ or section answers the specific question (e.g. 'how much attendance do I need?' is not answered "
              "by office hours), return faq [] and notice [] but keep belongs = true if it is this office's topic.\n\n"
              f"FAQ\n{faq_list}\n\nCIRCULAR SECTIONS\n{sec_list}{examples}\n\n"
              f"EMAIL\nSubject: {subject}\n\n{(body or '')[:3000]}")
    try:
        raw = llm([{"role": "user", "content": prompt}], schema, max_tokens=500)
    except Exception:
        raw = None
    match = normalise(raw, faqs, secs)
    return verify_choice(subject, body, match, faqs, secs, llm)


def verify_choice(subject: str, body: str, match: dict, faqs: list[Faq], secs: list, llm: Callable[..., dict]) -> dict:
    """Second look: show the model the actual answer text of each pick and keep only those that really answer the
    email (a first pick is chosen from short titles and can be merely on a related topic). If nothing survives, the
    email still belongs to the office but gets the fallback reply instead of an irrelevant quote."""
    # each candidate with WHAT IT IS FOR (the FAQ's own question / the circular's heading) and its answer text: the
    # answer alone can look off-topic (FAQ #3 'details incorrect on admit card' answers about missing courses)
    items = [(f"F{f.id}", f"[the office's answer to: {f.question}] {f.reply}") for i in match["faq_ids"] for f in faqs if f.id == i]
    items += [(k, f"[circular section: {h}] {t}") for kk in match["notice_keys"] for k, _, h, t in secs if k == kk]
    if not items:
        return match
    listing = "\n\n".join(f"{k}: {t[:800]}" for k, t in items)
    try:
        r = llm([{"role": "user", "content":
                  "A student emailed the examination office. For each candidate answer below, decide whether it is the "
                  "office's answer to the kind of question the student asks (it may be general, as long as it is about "
                  "the same request; reject it only if it is about a different matter or just the same broad topic).\n\n"
                  f"EMAIL\nSubject: {subject}\n\n{(body or '')[:2000]}\n\nCANDIDATE ANSWERS\n{listing}"}],
                '{"keep": ["ids of the candidates that directly answer the email"]}', max_tokens=120)
    except Exception:
        return match  # the check itself failed: keep the picks (a person reviews every draft anyway)
    if not isinstance(r, dict) or not isinstance(r.get("keep"), list):
        return match
    keep = {str(k).strip().upper() for k in r["keep"]}
    out = dict(match, faq_ids=[i for i in match["faq_ids"] if f"F{i}" in keep],
               notice_keys=[k for k in match["notice_keys"] if k in keep])
    if len(out["faq_ids"]) + len(out["notice_keys"]) < len(items):
        out["dropped"] = len(items) - len(out["faq_ids"]) - len(out["notice_keys"])
    return out


def normalise(raw, faqs: list[Faq], secs: list[tuple[str, Notice, str, str]]) -> dict:
    """Trust nothing from the model: unknown ids dropped, unknown department -> other. Unreadable output ->
    'belongs, no match' so the office still sees the email (flagged) rather than it being sent elsewhere."""
    if not isinstance(raw, dict):
        return {"belongs": True, "faq_ids": [], "notice_keys": [], "other_department": None, "summary": "",
                "details": {}, "missing": [], "unreadable": True}
    ids = {f.id for f in faqs}
    keys = {k for k, *_ in secs}
    faq_ids = []
    for v in raw.get("faq") or []:
        m = re.search(r"\d+", str(v))
        if m and int(m.group()) in ids and int(m.group()) not in faq_ids:
            faq_ids.append(int(m.group()))
    notice_keys = [str(v).strip().upper() for v in raw.get("notice") or [] if str(v).strip().upper() in keys]
    # one of the office's own FAQs or circulars answers it -> it is the office's email, whatever "belongs" says
    belongs = raw.get("belongs") is not False or bool(faq_ids or notice_keys)
    other = raw.get("other_department")
    other = (other if other in DEPARTMENTS else "other") if not belongs else None
    if other == "academics_exams":  # "not ours, it's ours" is a contradiction: treat as ours
        belongs, other = True, None
    det = raw.get("details") if isinstance(raw.get("details"), dict) else {}
    details = {k: str(det[k]).strip() for k in DETAIL_KEYS
               if det.get(k) not in (None, "") and str(det[k]).strip().lower() not in ("null", "none", "n/a")}
    missing = [k for k in raw.get("missing_details") or [] if k in DETAIL_KEYS and k not in details]
    return {"belongs": belongs, "faq_ids": faq_ids[:2] if belongs else [], "notice_keys": list(dict.fromkeys(notice_keys))[:3] if belongs else [],
            "other_department": other, "summary": str(raw.get("summary") or "").strip()[:300],
            "details": details, "missing": missing,
            "personal_request": str(raw.get("request_kind") or "").strip().lower().startswith("personal")}


def needed_details(faq: Faq) -> list[str]:
    r = faq.reply.lower()
    return [k for k, words in NEEDS.items() if any(w in r for w in words)]


# ---------------------------------------------------------------- conflicts
_DMY = r"(\d{1,2})[-/.](\d{1,2})[-/.](20\d{2})"


def notice_exam_windows(n: Notice) -> list[tuple[date, date]]:
    text = " ".join(t for _, t in n.sections)
    out = []
    for m in re.finditer(_DMY + r"\s*(?:to|-|–)\s*" + _DMY, text):
        d1, m1, y1, d2, m2, y2 = map(int, m.groups())
        try:
            out.append((date(y1, m1, d1), date(y2, m2, d2)))
        except ValueError:
            pass
    return out


def _words(s: str) -> set[str]:
    stop = {"the", "and", "for", "will", "students", "student", "examination", "university", "with", "from", "this", "that", "are", "can"}
    return {w.rstrip("s") for w in re.findall(r"[a-z]{4,}", (s or "").lower()) if w not in stop}


def conflict_check(faqs: list[Faq], notices: list[Notice], calendar_windows: list[tuple[str, date, date]] | None = None,
                   llm: Callable[..., dict] | None = None, max_pairs: int = 12) -> list[dict]:
    """Circular vs academic calendar (exam windows) and circular vs FAQ answers (LLM, only overlapping topics)."""
    found = []
    for n in notices:
        for a, b in notice_exam_windows(n):
            for cal, ca, cb in calendar_windows or []:
                overlap = ca <= b and a <= cb
                if overlap and (ca, cb) != (a, b):
                    found.append({"kind": "calendar", "notice": n.title, "detail":
                                  f"Circular says {a:%d %b %Y} to {b:%d %b %Y}; {cal} lists end-semester entries "
                                  f"{ca:%d %b %Y} to {cb:%d %b %Y}. Replies quote the circular."})
    if llm is None:
        from app.llm.llm_client import chat_json as llm
    pairs = []
    for f in faqs:
        fw = _words(f.question + " " + f.topic + " " + f.reply)
        for n in notices:
            for h, t in n.sections:
                score = len(fw & _words(h + " " + t))
                if score >= 3:
                    pairs.append((score, f, n, h, t))
    for _, f, n, h, t in sorted(pairs, key=lambda p: -p[0])[:max_pairs]:
        try:
            r = llm([{"role": "user", "content":
                      "Does the CIRCULAR contradict the FAQ ANSWER (different dates, amounts, steps or rules for the same "
                      f"thing)? Different topics or extra detail are not contradictions.\n\nFAQ ANSWER ({f.topic}): {f.reply}\n\n"
                      f"CIRCULAR ({n.title}, section {h}): {t}"}],
                    '{"contradicts": true|false, "faq_quote": "...", "circular_quote": "..."}', max_tokens=250)
        except Exception:
            continue
        if isinstance(r, dict) and r.get("contradicts") is True:
            found.append({"kind": "faq", "faq_id": f.id, "notice": n.title, "section": h,
                          "detail": f"FAQ #{f.id} ({f.topic}): “{r.get('faq_quote', '')}” vs circular: “{r.get('circular_quote', '')}”"})
    return found
