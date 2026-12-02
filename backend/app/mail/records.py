"""The mail record: every email and every reply, organised by student, conversation and topic.

    mail_contacts   who wrote (email, name, latest enrollment no.)
    mail_threads    one conversation: subject, department, topic, status open -> answered -> closed, reply time
    mail_messages   every email in order: IN from the student, OUT the reply that went out
    mail_draft_versions  the history of each reply: AI draft -> re-drafts / staff edits -> what was sent

`mail_items` stays the Mail Desk's work queue; the hooks below keep the record in step with it. Everything is
written in the same database transaction as the Mail Desk change that caused it.
"""
from __future__ import annotations

import io
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from sqlalchemy import func, or_

from app.db.models import MailContact, MailDraftVersion, MailItem, MailMessage, MailThread
from app.db.session import SessionLocal

TYPE_LABEL = {"policy_question": "Policy question", "service_request": "Service request", "complaint": "Complaint",
              "appointment_or_letter": "Meeting / letter", "safety": "Safety (urgent)", "redirect": "Other department",
              "office_no_match": "No FAQ match", "office_staff_decision": "Decision for staff", "office_staff_answer": "Answer for staff", "other": "Other"}
REPLY_NORM_WORKING_DAYS = 3  # the CoE's own circular: "replies to emails/queries may take a maximum of 3 working days"
REPEAT_WINDOW_DAYS, REPEAT_AT = 14, 3


# ---------------------------------------------------------------- helpers
def working_days(start: datetime | None, end: datetime | None) -> float | None:
    """Working days (Mon-Fri) between two times, as a decimal (0.5 = half a working day)."""
    if not start or not end or end < start:
        return None
    days, t = 0.0, start
    while t.date() < end.date():
        if t.weekday() < 5:
            days += 1
        t += timedelta(days=1)
    if end.weekday() < 5:
        days += (end - datetime.combine(end.date(), datetime.min.time())).seconds / 86400
    if start.weekday() < 5:
        days -= (start - datetime.combine(start.date(), datetime.min.time())).seconds / 86400
    return round(max(days, 0.0), 2)


def topic_of(m: MailItem) -> str:
    ex = m.extracted or {}
    if ex.get("topic"):
        return ex["topic"][:200]
    if m.request_type == "redirect" and ex.get("suggested_department"):
        return f"Other department: {ex['suggested_department']}"[:200]
    return TYPE_LABEL.get(m.request_type or "", (m.request_type or "Not yet read").replace("_", " ").capitalize())


def _details(m: MailItem) -> dict:
    ex = m.extracted or {}
    keys = ("enrollment_no", "student_id", "course_code", "exam_date", "semester", "programme", "room", "issue")
    return {k: ex[k] for k in keys if ex.get(k)}


def _contact(db, email: str | None, name: str | None, at: datetime | None) -> MailContact | None:
    if not email:
        return None
    email = email.strip().lower()
    c = db.query(MailContact).filter_by(email=email).one_or_none()
    if not c:
        c = MailContact(email=email, name=name, first_seen=at, last_seen=at)
        db.add(c)
        db.flush()
    else:
        c.name = c.name or name
        if at and (not c.last_seen or at > c.last_seen):
            c.last_seen = at
        if at and (not c.first_seen or at < c.first_seen):
            c.first_seen = at
    return c


def _next_version(db, item_id: int) -> int:
    return (db.query(func.max(MailDraftVersion.version)).filter_by(mail_item_id=item_id).scalar() or 0) + 1


# ---------------------------------------------------------------- hooks (called by service.py)
def on_incoming(db, m: MailItem) -> None:
    """A new email arrived: contact, conversation (a follow-up re-opens it) and the IN message."""
    at = m.received_at or datetime.now()
    c = _contact(db, m.from_email, m.from_name, at)
    key = m.conversation_id or f"{m.source}-{m.external_id or m.id}"
    t = db.query(MailThread).filter_by(conversation_key=key).one_or_none()
    if not t:
        t = MailThread(conversation_key=key, contact_id=c.id if c else None, subject=m.subject or "", mailbox=m.to_email,
                       department=m.department, status="open", opened_at=at, last_activity_at=at)
        db.add(t)
        db.flush()
    else:
        t.status, t.last_activity_at = "open", max(at, t.last_activity_at or at)
    m.thread_id, m.contact_id = t.id, c.id if c else None
    if not db.query(MailMessage).filter_by(mail_item_id=m.id, direction="in").first():
        db.add(MailMessage(thread_id=t.id, mail_item_id=m.id, direction="in", status="received", from_email=m.from_email,
                           from_name=m.from_name, to_email=m.to_email, subject=m.subject or "", body_text=m.body_text or "",
                           at=at))


def on_drafted(db, m: MailItem) -> list[str]:
    """The AI wrote (or re-wrote) the draft: store the version, the topic and the details found. Returns extra
    warnings for staff (e.g. the student has written several times recently)."""
    if not m.thread_id:
        on_incoming(db, m)
    v = _next_version(db, m.id)
    db.add(MailDraftVersion(mail_item_id=m.id, version=v, source="ai" if v == 1 else "redraft", body=m.draft_body or "",
                            matched=(m.extracted or {}).get("matched"), warnings=list(m.warnings or [])))
    t = db.get(MailThread, m.thread_id)
    t.department, t.topic = m.department, topic_of(m)
    msg = db.query(MailMessage).filter_by(mail_item_id=m.id, direction="in").first()
    if msg:
        msg.details = _details(m)
    ex = m.extracted or {}
    enr = ex.get("enrollment_no") or ex.get("student_id")
    if enr and m.contact_id:
        db.get(MailContact, m.contact_id).enrollment_no = str(enr)[:40]
    warnings = []
    if m.contact_id:
        since = (m.received_at or datetime.now()) - timedelta(days=REPEAT_WINDOW_DAYS)
        n = (db.query(func.count(MailMessage.id)).join(MailThread, MailMessage.thread_id == MailThread.id)
             .filter(MailThread.contact_id == m.contact_id, MailMessage.direction == "in", MailMessage.at >= since).scalar())
        if n >= REPEAT_AT:
            warnings.append(f"This student has written {n} emails in the last {REPEAT_WINDOW_DAYS} days: see their history "
                            "before replying (a repeated question may mean the earlier reply did not solve it).")
    return warnings


def on_staff_edit(db, m: MailItem, body: str, user_id: int | None) -> None:
    db.add(MailDraftVersion(mail_item_id=m.id, version=_next_version(db, m.id), source="staff_edit", body=body,
                            matched=(m.extracted or {}).get("matched"), created_by=user_id))


def on_approved_demo(db, m: MailItem, user_id: int | None) -> None:
    """Demo inbox: no Outlook, so an approved reply is recorded as 'approved, not sent'."""
    _reply(db, m, m.draft_body or "", "approved_not_sent", datetime.now(), edited=bool((m.extracted or {}).get("_ai_draft")))


def on_sent(db, m: MailItem) -> None:
    """Staff sent the reply from Outlook: the OUT message is exactly what was sent."""
    db.add(MailDraftVersion(mail_item_id=m.id, version=_next_version(db, m.id), source="sent", body=m.final_body or "",
                            matched=(m.extracted or {}).get("matched")))
    _reply(db, m, m.final_body or "", "sent", m.sent_at or datetime.now(), edited=m.edited)


def on_rejected(db, m: MailItem) -> None:
    if m.thread_id:
        t = db.get(MailThread, m.thread_id)
        if t and t.status == "open":
            t.status = "closed"


def _reply(db, m: MailItem, body: str, status: str, at: datetime, edited: bool | None) -> None:
    if not m.thread_id:
        on_incoming(db, m)
    t = db.get(MailThread, m.thread_id)
    db.add(MailMessage(thread_id=t.id, mail_item_id=m.id, direction="out", status=status, from_email=m.to_email,
                       to_email=m.from_email, subject=f"Re: {m.subject or ''}"[:500], body_text=body, at=at, edited=edited))
    t.status, t.last_activity_at = "answered", max(at, t.last_activity_at or at)
    t.first_reply_at = t.first_reply_at or at


def purge(db, item_ids: list[int]) -> None:
    """Remove the record of some work items (used by 'Reset demo')."""
    if not item_ids:
        return
    threads = {t for (t,) in db.query(MailMessage.thread_id).filter(MailMessage.mail_item_id.in_(item_ids))}
    db.query(MailDraftVersion).filter(MailDraftVersion.mail_item_id.in_(item_ids)).delete(synchronize_session=False)
    db.query(MailMessage).filter(MailMessage.mail_item_id.in_(item_ids)).delete(synchronize_session=False)
    for tid in threads:
        if not db.query(MailMessage).filter_by(thread_id=tid).first():
            db.query(MailThread).filter_by(id=tid).delete(synchronize_session=False)


def backfill() -> int:
    """Put emails that existed before the record into it (safe to run again: only items without a thread)."""
    db = SessionLocal()
    n = 0
    try:
        for m in db.query(MailItem).filter(MailItem.thread_id.is_(None)).order_by(MailItem.id):
            on_incoming(db, m)
            if m.draft_body:
                on_drafted(db, m)
            if m.status == "sent" and m.final_body:
                on_sent(db, m)
            elif m.status in ("approved", "in_outlook_drafts") and m.source == "demo":
                on_approved_demo(db, m, None)
            elif m.status == "rejected":
                on_rejected(db, m)
            n += 1
        db.commit()
    finally:
        db.close()
    return n


# ---------------------------------------------------------------- reading
def _thread_row(t: MailThread, c: MailContact | None, n_msgs: int, now: datetime) -> dict:
    open_days = working_days(t.opened_at, now) if t.status == "open" else None
    reply_days = working_days(t.opened_at, t.first_reply_at)
    return {"thread_id": t.id, "subject": t.subject, "student_email": c.email if c else None, "student_name": c.name if c else None,
            "enrollment_no": c.enrollment_no if c else None, "department": t.department, "topic": t.topic, "status": t.status,
            "mailbox": t.mailbox, "opened_at": t.opened_at, "last_activity_at": t.last_activity_at, "messages": n_msgs,
            "reply_working_days": reply_days,
            "overdue": bool(open_days is not None and open_days > REPLY_NORM_WORKING_DAYS)}


def history(item_id: int) -> dict:
    """For one email: its conversation in order, the reply's version history, and the student's other conversations."""
    db = SessionLocal()
    try:
        m = db.get(MailItem, item_id)
        if not m or not m.thread_id:
            return {"thread": None, "messages": [], "versions": [], "other_threads": [], "contact": None}
        t = db.get(MailThread, m.thread_id)
        c = db.get(MailContact, t.contact_id) if t.contact_id else None
        msgs = db.query(MailMessage).filter_by(thread_id=t.id).order_by(MailMessage.at, MailMessage.id).all()
        vers = db.query(MailDraftVersion).filter_by(mail_item_id=m.id).order_by(MailDraftVersion.version).all()
        others = []
        if c:
            for o in db.query(MailThread).filter(MailThread.contact_id == c.id, MailThread.id != t.id).order_by(MailThread.opened_at.desc()).limit(20):
                last_in = db.query(MailMessage).filter_by(thread_id=o.id, direction="in").order_by(MailMessage.at.desc()).first()
                last_out = db.query(MailMessage).filter_by(thread_id=o.id, direction="out").order_by(MailMessage.at.desc()).first()
                others.append({"thread_id": o.id, "subject": o.subject, "topic": o.topic, "status": o.status, "department": o.department,
                               "opened_at": o.opened_at, "question": (last_in.body_text[:400] if last_in else ""),
                               "reply": (last_out.body_text[:600] if last_out else None),
                               "mail_item_id": last_in.mail_item_id if last_in else None})
        return {"thread": _thread_row(t, c, len(msgs), datetime.now()),
                "contact": {"email": c.email, "name": c.name, "enrollment_no": c.enrollment_no, "first_seen": c.first_seen,
                            "last_seen": c.last_seen} if c else None,
                "messages": [{"direction": x.direction, "status": x.status, "from": x.from_email, "to": x.to_email, "at": x.at,
                              "subject": x.subject, "body": x.body_text, "details": x.details or {}, "edited": x.edited}
                             for x in msgs],
                "versions": [{"version": v.version, "source": v.source, "at": v.created_at, "matched": v.matched,
                              "body": v.body} for v in vers],
                "other_threads": others}
    finally:
        db.close()


def search(department: str | None = None, q: str = "", status: str = "", topic: str = "", date_from: str = "",
           date_to: str = "", overdue: bool = False, limit: int = 500) -> list[dict]:
    db = SessionLocal()
    try:
        qy = db.query(MailThread, MailContact).outerjoin(MailContact, MailThread.contact_id == MailContact.id)
        if department:
            qy = qy.filter(MailThread.department == department)
        if status:
            qy = qy.filter(MailThread.status == status)
        if topic:
            qy = qy.filter(MailThread.topic.ilike(f"%{topic}%"))
        if date_from:
            qy = qy.filter(MailThread.opened_at >= datetime.fromisoformat(date_from))
        if date_to:
            qy = qy.filter(MailThread.opened_at < datetime.fromisoformat(date_to) + timedelta(days=1))
        if q:
            like = f"%{q.strip()}%"
            in_body = db.query(MailMessage.thread_id).filter(MailMessage.body_text.ilike(like))
            qy = qy.filter(or_(MailThread.subject.ilike(like), MailContact.email.ilike(like), MailContact.name.ilike(like),
                               MailContact.enrollment_no.ilike(like), MailThread.topic.ilike(like), MailThread.id.in_(in_body)))
        rows = qy.order_by(MailThread.last_activity_at.desc().nullslast()).limit(limit).all()
        counts = dict(db.query(MailMessage.thread_id, func.count(MailMessage.id))
                      .filter(MailMessage.thread_id.in_([t.id for t, _ in rows] or [0])).group_by(MailMessage.thread_id).all())
        now = datetime.now()
        out = [_thread_row(t, c, counts.get(t.id, 0), now) for t, c in rows]
        for r, (t, _) in zip(out, rows):  # the latest email in the conversation, to open it in the Mail Desk
            last = (db.query(MailMessage.mail_item_id).filter_by(thread_id=t.id, direction="in")
                    .order_by(MailMessage.at.desc()).first())
            r["mail_item_id"] = last[0] if last else None
        return [r for r in out if r["overdue"]] if overdue else out
    finally:
        db.close()


def stats(department: str | None = None, weeks: int = 8) -> dict:
    db = SessionLocal()
    try:
        since = datetime.now() - timedelta(weeks=weeks)
        qy = db.query(MailThread).filter(MailThread.opened_at >= since)
        if department:
            qy = qy.filter(MailThread.department == department)
        threads = qy.all()
        now = datetime.now()
        by_status = Counter(t.status for t in threads)
        by_topic = Counter(t.topic or "Not yet read" for t in threads)
        weekly: dict[str, Counter] = defaultdict(Counter)
        for t in threads:
            wk = (t.opened_at - timedelta(days=t.opened_at.weekday())).strftime("%Y-%m-%d")
            weekly[wk][t.topic or "Not yet read"] += 1
        replies = [d for d in (working_days(t.opened_at, t.first_reply_at) for t in threads) if d is not None]
        overdue = [t for t in threads if t.status == "open" and (working_days(t.opened_at, now) or 0) > REPLY_NORM_WORKING_DAYS]
        q2 = db.query(MailItem).filter(MailItem.created_at >= since, MailItem.status == "sent")
        if department:
            q2 = q2.filter(MailItem.department == department)
        sent = q2.all()
        return {"weeks": weeks, "total": len(threads), "by_status": dict(by_status),
                "by_topic": [{"topic": k, "count": v} for k, v in by_topic.most_common(20)],
                "weekly": [{"week": w, "total": sum(c.values()), "top": c.most_common(3)} for w, c in sorted(weekly.items())],
                "avg_reply_working_days": round(sum(replies) / len(replies), 2) if replies else None,
                "within_norm_pct": round(100 * sum(d <= REPLY_NORM_WORKING_DAYS for d in replies) / len(replies)) if replies else None,
                "reply_norm_working_days": REPLY_NORM_WORKING_DAYS,
                "overdue": len(overdue),
                "sent": len(sent), "sent_unedited": sum(1 for s in sent if s.edited is False)}
    finally:
        db.close()


def export_xlsx(department: str | None = None, **filters) -> bytes:
    """Conversations + every message, as a workbook for the office's records."""
    import openpyxl
    from openpyxl.styles import Alignment, Font
    rows = search(department, **filters, limit=5000)
    ids = [r["thread_id"] for r in rows]
    db = SessionLocal()
    try:
        msgs = (db.query(MailMessage).filter(MailMessage.thread_id.in_(ids or [0]))
                .order_by(MailMessage.thread_id, MailMessage.at, MailMessage.id).all())
    finally:
        db.close()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Conversations"
    cols = ["thread_id", "opened_at", "student_email", "student_name", "enrollment_no", "subject", "department", "topic",
            "status", "messages", "reply_working_days", "overdue", "last_activity_at"]
    ws.append(["Conversation", "Opened", "Student email", "Name", "Enrollment no.", "Subject", "Department", "Topic", "Status",
               "Messages", "Reply time (working days)", "Overdue", "Last activity"])
    for r in rows:
        ws.append([r[c] if not isinstance(r[c], bool) else ("yes" if r[c] else "") for c in cols])
    ws2 = wb.create_sheet("Messages")
    ws2.append(["Conversation", "Date", "Direction", "Status", "From", "To", "Subject", "Text", "Edited by staff"])
    for x in msgs:
        ws2.append([x.thread_id, x.at, "Student → office" if x.direction == "in" else "Office → student", x.status,
                    x.from_email, x.to_email, x.subject, x.body_text, "" if x.edited is None else ("yes" if x.edited else "no")])
    for sheet in (ws, ws2):
        for c in sheet[1]:
            c.font = Font(bold=True)
        for col in sheet.columns:
            width = min(60, max(len(str(c.value or "")) for c in col[:200]) + 2)
            sheet.column_dimensions[col[0].column_letter].width = width
        sheet.freeze_panes = "A2"
    for row in ws2.iter_rows(min_row=2, min_col=8, max_col=8):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
