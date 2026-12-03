"""Mail Desk workflow: bring emails in (Outlook or the demo inbox), triage + draft them one at a time in the
background (the GPU is shared), and record every human decision. Nothing here can send an email."""
from __future__ import annotations

import queue
import threading
from datetime import datetime
from pathlib import Path

import yaml

from sqlalchemy import text

from app.auth.security import hash_password
from app.config import get_settings
from app.db.models import AuditLog, Base, MailContact, MailDraftVersion, MailItem, MailMessage, MailThread, User
from app.db.session import SessionLocal, engine
from app.agents import safety
from app.mail import drafter, outlook, records, runlog
from app.mail.triage import triage

_q: queue.Queue[int] = queue.Queue()
_worker: threading.Thread | None = None
_ready = False


def ensure_table() -> None:
    global _ready
    if not _ready:
        Base.metadata.create_all(engine(), tables=[MailItem.__table__, MailContact.__table__, MailThread.__table__,
                                                   MailMessage.__table__, MailDraftVersion.__table__])
        with engine().begin() as c:  # tables created before later changes need the new columns
            for col in ("to_email VARCHAR(200)", "conversation_id VARCHAR(400)", "final_body TEXT", "sent_at TIMESTAMP",
                        "edited BOOLEAN", "thread_id INTEGER", "contact_id INTEGER"):
                c.execute(text(f"ALTER TABLE mail_items ADD COLUMN IF NOT EXISTS {col}"))
        ensure_staff_users()
        records.backfill()  # emails from before the record existed
        _ready = True


def ensure_staff_users() -> None:
    """One staff login per department mailbox. Staff see only their own department's emails.
    Not in a mail-only deployment: there the office's login is made by `app.mail.golive` with its own password."""
    if get_settings().mail_only_office:
        return
    db = SessionLocal()
    try:
        only = get_settings().mail_only_office
        for dept, cfg in drafter.routing().items():
            if only and dept != only:
                continue  # mail-only deployment: just this office's login
            box = (cfg.get("mailbox") or "").lower()
            if not box:
                continue
            u = db.query(User).filter_by(email=box).first()
            if u:  # keep the team name in step with the routing file
                if u.name != cfg["team"] or (u.profile or {}).get("team") != cfg["team"]:
                    u.name, u.profile = cfg["team"], {**(u.profile or {}), "team": cfg["team"]}
                continue
            db.add(User(email=box, name=cfg["team"], role="staff", password_hash=hash_password("bennett123"),
                        profile={"department": dept, "mailbox": box, "team": cfg["team"]}))
        db.commit()
    finally:
        db.close()


def as_dict(m: MailItem, full: bool = True) -> dict:
    d = {"id": m.id, "source": m.source, "from_name": m.from_name, "from_email": m.from_email, "to_email": m.to_email,
         "subject": m.subject,
         "received_at": m.received_at, "department": m.department, "request_type": m.request_type, "urgency": m.urgency,
         "summary": m.summary, "status": m.status, "reviewed_at": m.reviewed_at}
    if full:
        d.update({"body_text": m.body_text, "extracted": m.extracted or {}, "draft_body": m.draft_body,
                  "citations": m.citations or [], "warnings": m.warnings or [], "outlook_draft_id": m.outlook_draft_id,
                  "final_body": m.final_body, "sent_at": m.sent_at, "edited": m.edited})
    return d


JUNK_NOTE = "This email was in Outlook's Junk folder: check it is a genuine student email before replying."


def process(item_id: int) -> None:
    """Triage + draft one email (runs in the background worker)."""
    db = SessionLocal()
    try:
        m = db.get(MailItem, item_id)
        if not m:
            return
        m.status = "drafting"
        db.commit()
        t0 = datetime.now()
        runlog.log("DRAFTING", f'"{m.subject or "(no subject)"}" from {m.from_name or "unknown sender"}', m.id)
        item = {"id": m.id, "from_name": m.from_name, "subject": m.subject, "body_text": m.body_text}
        owner = drafter.department_for_mailbox(m.to_email)
        if drafter.office_mode(owner) and not safety.detect(f"{m.subject}\n{m.body_text}"):
            # an office with its own standard replies (the CoE): is it ours? -> FAQ / circular / redirect
            forced = (m.extracted or {}).get("_corrected")  # a staff correction: use it instead of the AI's choice
            match = None
            if forced:
                from app.mail import faq as F
                t = drafter.team(owner)
                match = F.match_from_label(forced, F.load_faq(t["faq_file"]),
                                           F.sections_for_prompt(F.load_notices(t.get("notices_dir") or "")))
            out = drafter.office_draft(item, owner, match=match)
            if forced:
                out["extracted"] = {**out["extracted"], "_corrected": forced}
                out["warnings"] = [f"Handled as corrected by staff ({forced})."] + out["warnings"]
            m.department, m.request_type, m.urgency = owner, out["request_type"], "normal"
            m.summary, m.extracted = out["summary"], out["extracted"]
        else:
            tri = triage(m.subject, m.body_text)
            if owner:  # the mailbox the student wrote to decides the department; safety still flags it urgent
                if tri["department"] == "safety_urgent":
                    tri["request_type"], tri["urgency"] = "safety", "high"
                tri["department"] = owner
            m.department, m.request_type, m.urgency = tri["department"], tri["request_type"], tri["urgency"]
            m.summary, m.extracted = tri.get("summary"), tri.get("extracted") or {}
            db.commit()
            out = drafter.draft(item, tri)
        kept = [w for w in (m.warnings or []) if w == JUNK_NOTE]  # where it came from survives re-drafting
        m.draft_body, m.citations, m.warnings = out["draft_body"], out["citations"], kept + out["warnings"]
        m.status = "drafted"
        m.warnings = m.warnings + records.on_drafted(db, m)  # version history, topic, details; repeat-contact note
        db.commit()
        ex = m.extracted or {}
        how = ex.get("matched") or ex.get("topic") or ""
        runlog.log("READ AS", f"{m.request_type or '?'} · department {m.department or '?'}"
                   + (f" · used: {how}" if how else "") + (f" · suggested office: {ex['suggested_department']}"
                                                            if ex.get("suggested_department") else ""), m.id)
        runlog.log("DRAFTED", f"in {(datetime.now() - t0).total_seconds():.0f} s · {len(m.warnings or [])} note(s) for staff", m.id)
        if m.source == "outlook" and get_settings().mail_auto_outlook_draft:
            _save_to_outlook(db, m, user_id=None)  # straight into Outlook Drafts; a person still sends it
    except Exception as e:  # keep the email visible for manual handling
        db.rollback()
        m = db.get(MailItem, item_id)
        if m:
            m.status, m.warnings = "error", [f"Drafting failed: {e}"[:400]]
            db.commit()
        runlog.log("ERROR", f"drafting failed: {e}"[:400], item_id)
    finally:
        db.close()


OUTLOOK_FAIL = "Could not save this draft in Outlook automatically: use Approve to save it."


def _save_to_outlook(db, m: MailItem, user_id: int | None) -> bool:
    """Save the current draft as a threaded reply in Outlook Drafts, replacing our earlier draft for this email
    (never two drafts for one email). Never sends. Failure is recorded as a warning, not an error."""
    try:
        if m.outlook_draft_id:
            outlook.delete_draft(m.outlook_draft_id)
        m.outlook_draft_id = outlook.create_reply_draft(m.external_id, drafter.md_to_html(m.draft_body or ""))
        m.status = "in_outlook_drafts"
        m.warnings = [w for w in (m.warnings or []) if w != OUTLOOK_FAIL]
        _audit(db, user_id, "mail_saved_to_outlook" if user_id else "mail_auto_drafted_to_outlook", {"id": m.id})
        db.commit()
        runlog.log("OUTLOOK", "draft saved in Outlook Drafts" + (" (after staff review)" if user_id else " (automatic)"), m.id)
        return True
    except Exception as e:
        runlog.log("ERROR", f"could not save the draft in Outlook: {e}"[:400], m.id)
        db.rollback()
        m = db.get(MailItem, m.id)
        m.warnings = [w for w in (m.warnings or []) if w != OUTLOOK_FAIL] + [OUTLOOK_FAIL]
        db.commit()
        return False


def _run_worker() -> None:
    while True:
        item_id = _q.get()
        try:
            process(item_id)
        finally:
            _q.task_done()


def enqueue(ids: list[int]) -> None:
    global _worker
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_run_worker, daemon=True, name="mail-desk")
        _worker.start()
    for i in ids:
        _q.put(i)


def _audit(db, user_id, action, detail):
    db.add(AuditLog(user_id=user_id, action=action, detail=detail))


def load_demo(user_id: int | None = None) -> int:
    ensure_table()
    emails = yaml.safe_load((Path(get_settings().seed_dir) / "demo_inbox.yaml").read_text(encoding="utf-8"))["emails"]
    db = SessionLocal()
    new = []
    try:
        for i, e in enumerate(emails, 1):
            ext = f"demo-{i}"
            if db.query(MailItem).filter_by(external_id=ext).first():
                continue
            to = (e.get("to_email") or "").lower() or None
            m = MailItem(source="demo", external_id=ext, from_name=e.get("from_name"), from_email=e.get("from_email"),
                         to_email=to, department=drafter.department_for_mailbox(to),
                         subject=e.get("subject", ""), body_text=(e.get("body") or "").strip(), received_at=datetime.now())
            db.add(m)
            db.flush()
            records.on_incoming(db, m)  # student, conversation (follow-ups join it), the IN message
            new.append(m.id)
        _audit(db, user_id, "mail_demo_loaded", {"count": len(new)})
        db.commit()
    finally:
        db.close()
    enqueue(new)
    return len(new)


def reset_demo(user_id: int | None = None) -> int:
    ensure_table()
    db = SessionLocal()
    try:
        records.purge(db, [i for (i,) in db.query(MailItem.id).filter_by(source="demo")])
        n = db.query(MailItem).filter_by(source="demo").delete()
        _audit(db, user_id, "mail_demo_reset", {"deleted": n})
        db.commit()
    finally:
        db.close()
    return load_demo(user_id)


def after_golive(msgs: list[dict]) -> list[dict]:
    """Only emails that arrived after go-live (MAIL_START_AFTER), so connecting a mailbox never drafts its old inbox.
    Graph times are ISO UTC ("...Z"), so comparing the text compares the times."""
    start = get_settings().mail_start_after.strip()
    return [m for m in msgs if (m.get("received_at") or "") >= start] if start else msgs


def sync_outlook(user_id: int | None = None) -> int:
    ensure_table()
    msgs = after_golive(outlook.list_unread())
    db = SessionLocal()
    new = []
    try:
        for msg in msgs:
            if db.query(MailItem).filter_by(external_id=msg["id"]).first():
                continue
            rec = None
            if msg.get("received_at"):
                try:
                    rec = datetime.fromisoformat(msg["received_at"].replace("Z", "+00:00")).replace(tzinfo=None)
                except ValueError:
                    rec = None
            rcpts = [a.lower() for a in msg.get("to") or []]
            to = next((a for a in rcpts if drafter.department_for_mailbox(a)), rcpts[0] if rcpts else None)
            m = MailItem(source="outlook", external_id=msg["id"], from_name=msg["from_name"], from_email=msg["from_email"],
                         to_email=to, department=drafter.department_for_mailbox(to),
                         subject=msg["subject"], body_text=msg["body_text"][:20000], received_at=rec,
                         conversation_id=msg.get("conversation_id"),
                         warnings=[JUNK_NOTE] if msg.get("folder") == "junkemail" else [])
            db.add(m)
            db.flush()
            records.on_incoming(db, m)  # student, conversation (follow-ups join it), the IN message
            new.append(m.id)
            runlog.log("RECEIVED", f'"{m.subject or "(no subject)"}" from {m.from_name or "unknown sender"} to {to or "?"}'
                       + (" (in Junk)" if msg.get("folder") == "junkemail" else ""), m.id)
        _audit(db, user_id, "mail_outlook_sync", {"new": len(new)})
        db.commit()
    finally:
        db.close()
    enqueue(sorted(new))
    return len(new)


def correct(item_id: int, label: str, user_id: int | None = None) -> None:
    """Staff say how this email should have been handled (faq:<n> / notice:<heading> / not_coe:<dept> / none).
    The email is re-drafted that way, and the example is remembered so similar emails are handled right next time."""
    from app.mail import faq as F
    ensure_table()
    db = SessionLocal()
    try:
        m = db.get(MailItem, item_id)
        if not m:
            raise KeyError(item_id)
        t = drafter.team(m.department or "")
        if not drafter.office_mode(m.department):
            raise ValueError("Corrections apply to offices with their own FAQ (the CoE mailbox).")
        F.match_from_label(label, F.load_faq(t["faq_file"]), F.sections_for_prompt(F.load_notices(t.get("notices_dir") or "")))
        F.add_learned(m.subject or "", m.body_text or "", label, source="staff", note=f"mail #{item_id}")
        m.extracted = {**(m.extracted or {}), "_corrected": label}
        m.status = "new"
        _audit(db, user_id, "mail_corrected", {"id": item_id, "label": label})
        runlog.log("STAFF", f"corrected to {label}: re-drafting", item_id)
        db.commit()
    finally:
        db.close()
    enqueue([item_id])


def office_options(dept: str) -> dict:
    """What staff can choose from when correcting: the office's FAQs, circular sections and other departments."""
    from app.mail import faq as F
    t = drafter.team(dept)
    secs = F.sections_for_prompt(F.load_notices(t.get("notices_dir") or ""))
    return {"faqs": [{"label": f"faq:{f.id}", "text": f"FAQ #{f.id} · {f.topic}"} for f in F.load_faq(t["faq_file"])],
            "circulars": [{"label": f"notice:{h}", "text": f"{h} ({n.relates_to or n.title})"[:120]} for _, n, h, _ in secs],
            "departments": [{"label": f"not_coe:{d}", "text": v["team"]} for d, v in drafter.routing().items()
                            if d not in (dept, "safety_urgent")],
            "none": {"label": "none", "text": "No standard answer: staff decide"}}


def redraft(item_id: int, user_id: int | None = None) -> None:
    ensure_table()
    db = SessionLocal()
    try:
        m = db.get(MailItem, item_id)
        if not m:
            raise KeyError(item_id)
        m.status = "new"
        _audit(db, user_id, "mail_redraft", {"id": item_id})
        runlog.log("STAFF", "asked for a re-draft", item_id)
        db.commit()
    finally:
        db.close()
    enqueue([item_id])


def approve(item_id: int, body: str, user_id: int | None = None) -> dict:
    """Staff approved (and maybe edited) the draft. Outlook emails get a reply draft saved in Outlook's Drafts
    folder for staff to send; demo emails are just marked approved. Never sends."""
    ensure_table()
    db = SessionLocal()
    try:
        m = db.get(MailItem, item_id)
        if not m:
            raise KeyError(item_id)
        edited = body.strip() != (m.draft_body or "").strip()
        if edited:  # learning from edits: keep what the AI wrote, so the change can be measured later
            m.extracted = {**(m.extracted or {}), "_ai_draft": (m.extracted or {}).get("_ai_draft") or m.draft_body}
            records.on_staff_edit(db, m, body, user_id)
        m.draft_body = body
        m.reviewed_by, m.reviewed_at = user_id, datetime.now()
        _audit(db, user_id, "mail_approved", {"id": item_id, "edited": edited})
        runlog.log("STAFF", "approved" + (" with edits" if edited else " unchanged"), item_id)
        db.commit()
        if m.source == "outlook":
            if not _save_to_outlook(db, m, user_id):  # replaces the automatic draft if there was one
                raise RuntimeError("Could not save the draft in Outlook. Check the Outlook connection and try again.")
        else:
            m.status = "approved"
            records.on_approved_demo(db, m, user_id)
            db.commit()
        return as_dict(db.get(MailItem, item_id))
    finally:
        db.close()


def reject(item_id: int, user_id: int | None = None) -> dict:
    ensure_table()
    db = SessionLocal()
    try:
        m = db.get(MailItem, item_id)
        if not m:
            raise KeyError(item_id)
        m.status, m.reviewed_by, m.reviewed_at = "rejected", user_id, datetime.now()
        records.on_rejected(db, m)
        _audit(db, user_id, "mail_rejected", {"id": item_id})
        runlog.log("STAFF", "rejected the draft", item_id)
        db.commit()
        return as_dict(m)
    finally:
        db.close()


def list_items(department: str | None = None) -> list[dict]:
    ensure_table()
    db = SessionLocal()
    try:
        q = db.query(MailItem)
        if department:
            q = q.filter(MailItem.department == department)
        return [as_dict(m, full=False) for m in q.order_by(MailItem.id.desc()).limit(200)]
    finally:
        db.close()


def get_item(item_id: int) -> dict | None:
    ensure_table()
    db = SessionLocal()
    try:
        m = db.get(MailItem, item_id)
        return as_dict(m) if m else None
    finally:
        db.close()


# ---------------------------------------------------------------- automatic: sync every minute, learn what was sent
_sync_thread: threading.Thread | None = None
auto_state: dict = {"last_run": None, "last_error": None, "last_new": 0, "paused": False}


def check_sent() -> int:
    """For drafts we saved in Outlook: once staff sent the reply, record what was sent and whether it was edited."""
    import difflib
    db = SessionLocal()
    done = 0
    try:
        for m in db.query(MailItem).filter(MailItem.status == "in_outlook_drafts", MailItem.outlook_draft_id.isnot(None)).limit(50):
            if outlook.message_exists(m.outlook_draft_id):
                continue  # still a draft
            since = f"{m.received_at:%Y-%m-%dT%H:%M:%S}Z" if m.received_at else None
            sent = outlook.sent_reply(m.conversation_id, since)
            if not sent:  # the draft was deleted without sending
                m.status, m.outlook_draft_id = "drafted", None
                runlog.log("STAFF", "deleted the Outlook draft without sending", m.id)
                m.warnings = (m.warnings or []) + ["The Outlook draft was deleted without sending."]
            else:
                ai = (m.extracted or {}).get("_ai_draft") or m.draft_body or ""
                m.final_body, m.status = sent["text"], "sent"
                m.sent_at = datetime.fromisoformat(sent["sent_at"].replace("Z", "+00:00")).replace(tzinfo=None) if sent.get("sent_at") else datetime.now()
                m.edited = difflib.SequenceMatcher(None, _plain(ai), _plain(sent["text"])).ratio() < 0.97
                records.on_sent(db, m)
                _audit(db, None, "mail_sent_by_staff", {"id": m.id, "edited": m.edited})
                runlog.log("SENT", "staff sent the reply from Outlook" + (" (edited)" if m.edited else " (unchanged)"), m.id)
            done += 1
        db.commit()
    finally:
        db.close()
    return done


def _plain(s: str) -> str:
    import re
    s = re.sub(r"[*_`#>]", "", s or "")
    s = re.sub(r"This reply was prepared with the help of BENNETT ONE.*", "", s)
    return " ".join(s.split()).lower()


def _auto_sync_loop(every: int) -> None:
    import time
    while True:
        if auto_state.get("paused"):  # a mailbox is being connected (go-live): wait
            time.sleep(5)
            continue
        try:
            if outlook.status().get("connected"):
                auto_state["last_new"] = sync_outlook(None)
                check_sent()
                try:  # the office's shared FAQ Excel, if it has one (its own errors are logged and shown on the FAQ page)
                    from app.mail import faq_remote
                    faq_remote.sync_all()
                except Exception as e:
                    runlog.error_once("Shared FAQ Excel", e)
                auto_state["last_error"] = None
                runlog.recovered("Outlook check")
            auto_state["last_run"] = datetime.now().isoformat(timespec="seconds")
        except Exception as e:  # network blip, expired sign-in: try again next minute
            auto_state["last_error"] = str(e)[:300]
            runlog.error_once("Outlook check", e)
        time.sleep(every)


def start_auto_sync() -> None:
    global _sync_thread
    every = get_settings().mail_auto_sync_seconds
    if every <= 0 or (_sync_thread and _sync_thread.is_alive()):
        return
    runlog.log("STARTED", f"Mail Desk started · checking Outlook every {every} s · log folder: {runlog.log_dir()}")
    _sync_thread = threading.Thread(target=_auto_sync_loop, args=(every,), daemon=True, name="mail-auto-sync")
    _sync_thread.start()


def resume_pending() -> None:
    """After a restart, finish emails that were waiting or half-drafted."""
    ensure_table()
    db = SessionLocal()
    try:
        ids = [m.id for m in db.query(MailItem).filter(MailItem.status.in_(("new", "drafting"))).order_by(MailItem.id)]
    finally:
        db.close()
    if ids:
        enqueue(ids)
