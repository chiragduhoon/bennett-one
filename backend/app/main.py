"""BENNETT ONE API (FastAPI).   Run:  uv run uvicorn app.main:app --reload --port 8000
Interactive docs at http://localhost:8000/docs
"""
from __future__ import annotations

import asyncio
import json
import queue
import threading
import uuid
from pathlib import Path

import yaml
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy import func, text
from sqlalchemy.orm import Session
from sse_starlette.sse import EventSourceResponse

from app.agents.graph import run as run_agent
from app.auth.security import create_token, decode_token, verify_password
from app.config import get_settings
from app.db.models import (AdmissionCriteria, AuditLog, ChatMessage, Chunk, Conflict, Document, DocumentVersion,
                           FeeStructure, Programme, School, User)
from app.db.session import get_db
from app.rules import engine as R

_MAIL_ONLY = bool(get_settings().mail_only_office)
app = FastAPI(title="BENNETT ONE API", version="0.1.0",
              description="University intelligence platform for Bennett University — grounded, cited answers.",
              **({"docs_url": None, "redoc_url": None, "openapi_url": None} if _MAIL_ONLY else {}))

# Mail-only deployment (one office): only the mail part of the API exists; everything else answers 404.
_MAIL_PATHS = ("/api/mail", "/api/auth/", "/api/me", "/api/health")


@app.middleware("http")
async def mail_only_guard(request, call_next):
    from fastapi.responses import JSONResponse
    path = request.url.path
    if _MAIL_ONLY and path.startswith("/api") and not path.startswith(_MAIL_PATHS):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    resp = await call_next(request)
    # browser safety: no framing (clickjacking), no MIME sniffing, no referrer leaks, no caching of private data
    h = getattr(resp, "headers", None)
    if h is not None:
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("Referrer-Policy", "no-referrer")
        if path.startswith("/api"):
            h.setdefault("Cache-Control", "no-store")
    return resp
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
bearer = HTTPBearer(auto_error=False)


@app.on_event("startup")
def keep_models_warm():
    """Ollama unloads idle models after ~5 min, so the next question pays a 2-4 s reload. Ping both models
    every 4 minutes with keep_alive=30m (only ~10 GB on the GPU while the app is running)."""
    import httpx

    s = get_settings()

    def loop():
        import time as _t
        while True:
            for base, model, path, body in (
                (s.llm_base_url, s.llm_model, "/api/generate", {"prompt": "", "keep_alive": "30m"}),
                (s.embed_base_url or s.llm_base_url, s.embed_model, "/api/embed", {"input": "warm", "keep_alive": "30m"}),
            ):
                try:
                    httpx.post(base.removesuffix("/v1") + path, json={"model": model, **body}, timeout=60)
                except Exception:
                    pass  # tunnel down / GPU busy: try again next round
            _t.sleep(240)

    threading.Thread(target=loop, daemon=True).start()


# ------------------------------------------------------------------------------------------ auth
def current_user(cred: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> User | None:
    if not cred:
        return None
    payload = decode_token(cred.credentials)
    return db.get(User, int(payload["sub"])) if payload else None


def require_admin(user: User | None = Depends(current_user)) -> User:
    if not user or user.role != "admin":
        raise HTTPException(403, "Admin only")
    return user


def require_setup(user: User | None = Depends(current_user)) -> User:
    """Setup & status: the admin, and in the office-only Mail Desk also the office's own staff login."""
    if not user or not (user.role == "admin" or (_MAIL_ONLY and user.role == "staff")):
        raise HTTPException(403, "Not allowed")
    return user


def full_profile(user: User | None) -> dict:
    """Account profile + (for the demo student) private ERP-derived details like attendance."""
    if not user:
        return {"role": "prospective"}
    prof = {"role": user.role, "name": user.name, **(user.profile or {})}
    if user.role == "student":
        p = Path(get_settings().private_dir) / "erp" / "demo_student_profile.yaml"
        if p.exists():
            erp = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            prof.update({"attendance": erp.get("attendance"), "current_courses": erp.get("current_courses"),
                         "progress": erp.get("progress")})
    return prof


class LoginIn(BaseModel):
    email: str
    password: str


_LOGIN_FAILS: dict[str, list[float]] = {}   # key (email or ip) -> times of recent wrong passwords
_LOGIN_MAX, _LOGIN_WINDOW = 5, 15 * 60


def _login_blocked(email: str, ip: str) -> bool:
    import time
    now = time.time()
    for k in (email, "ip:" + ip):
        _LOGIN_FAILS[k] = [t for t in _LOGIN_FAILS.get(k, []) if now - t < _LOGIN_WINDOW]
    return len(_LOGIN_FAILS[email]) >= _LOGIN_MAX or len(_LOGIN_FAILS["ip:" + ip]) >= 4 * _LOGIN_MAX


def _login_failed(email: str, ip: str) -> None:
    import time
    for k in (email, "ip:" + ip):
        _LOGIN_FAILS.setdefault(k, []).append(time.time())
    try:
        from app.mail import runlog
        runlog.log("SIGN-IN", f"wrong password for {email} from {ip}")
    except Exception:
        pass


@app.post("/api/auth/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    email = body.email.lower().strip()
    ip = request.client.host if request.client else "?"
    if _login_blocked(email, ip):
        raise HTTPException(429, "Too many wrong passwords. Try again in 15 minutes.")
    u = db.query(User).filter_by(email=email).one_or_none()
    if not u or not verify_password(body.password, u.password_hash):
        _login_failed(email, ip)
        raise HTTPException(401, "Invalid email or password")
    _LOGIN_FAILS.pop(email, None)
    db.add(AuditLog(user_id=u.id, action="login"))
    db.commit()
    return {"token": create_token(u.id, u.role), "user": {"id": u.id, "name": u.name, "role": u.role, "email": u.email}}


class PasswordIn(BaseModel):
    current: str
    new: str


@app.post("/api/auth/password")
def change_password(body: PasswordIn, user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    """Staff set their own password (at least 10 characters)."""
    from app.auth.security import hash_password
    if not user:
        raise HTTPException(401, "Sign in first")
    if not verify_password(body.current, user.password_hash):
        raise HTTPException(400, "The current password is not right")
    if len(body.new) < 10:
        raise HTTPException(400, "Choose a new password of at least 10 characters")
    u = db.get(User, user.id)
    u.password_hash = hash_password(body.new)
    db.add(AuditLog(user_id=u.id, action="password_changed"))
    db.commit()
    return {"ok": True}


@app.get("/api/me")
def me(user: User | None = Depends(current_user)):
    if not user:
        return {"role": "prospective"}
    return {"id": user.id, "email": user.email, **full_profile(user)}


# ------------------------------------------------------------------------------------------ chat
class ChatIn(BaseModel):
    message: str
    session_id: str | None = None


def _history(db: Session, sid: str) -> list[dict]:
    rows = db.query(ChatMessage).filter_by(session_id=sid).order_by(ChatMessage.id.desc()).limit(8).all()
    return [{"role": r.role, "content": r.content} for r in reversed(rows)]


def _memory(db: Session, sid: str) -> dict:
    """What the user already told us in THIS chat (marks, programme, scores...), saved with the last answer."""
    row = (db.query(ChatMessage).filter_by(session_id=sid, role="assistant")
           .order_by(ChatMessage.id.desc()).first())
    return ((row.meta or {}).get("memory") or {}) if row else {}


@app.post("/api/chat")
def chat_once(body: ChatIn, user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    """Non-streaming chat (useful for tests / evaluation)."""
    sid = body.session_id or uuid.uuid4().hex
    result = run_agent(body.message, full_profile(user), _history(db, sid), memory=_memory(db, sid))
    _save(db, sid, user, body.message, result)
    return {"session_id": sid, **result}


@app.post("/api/chat/stream")
async def chat_stream(body: ChatIn, user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    """Server-Sent Events: `step` (agent progress), `sources`, then `final` (answer + citations + rule result)."""
    sid = body.session_id or uuid.uuid4().hex
    profile, history, memory = full_profile(user), _history(db, sid), _memory(db, sid)
    q: queue.Queue = queue.Queue()

    def worker():
        try:
            res = run_agent(body.message, profile, history, emit=lambda k, d: q.put((k, d)), memory=memory)
            q.put(("final", res))
        except Exception as e:  # surface errors to the UI instead of hanging
            q.put(("error", str(e)))
        q.put(None)

    threading.Thread(target=worker, daemon=True).start()

    async def events():
        yield {"event": "session", "data": json.dumps({"session_id": sid})}
        while True:
            item = await asyncio.get_event_loop().run_in_executor(None, q.get)
            if item is None:
                break
            kind, data = item
            if kind == "final":
                _save(db, sid, user, body.message, data)
            yield {"event": kind, "data": json.dumps(data, default=str, ensure_ascii=False)}

    return EventSourceResponse(events())


def _save(db: Session, sid: str, user: User | None, question: str, result: dict):
    uid = user.id if user else None
    db.add(ChatMessage(session_id=sid, user_id=uid, role="user", content=question))
    db.add(ChatMessage(session_id=sid, user_id=uid, role="assistant", content=result.get("answer", ""),
                       meta={k: result.get(k) for k in ("citations", "status", "intent", "warnings", "memory")}))
    db.commit()


# ------------------------------------------------------------------------------------------ catalogue
@app.get("/api/schools")
def schools(db: Session = Depends(get_db)):
    counts = dict(db.query(Programme.school_id, func.count()).group_by(Programme.school_id).all())
    return [{"id": s.id, "name": s.name, "programme_count": counts.get(s.id, 0)} for s in db.query(School).order_by(School.name)]


@app.get("/api/programmes")
def programmes(school: str | None = None, level: str | None = None, q: str | None = None, db: Session = Depends(get_db)):
    qs = db.query(Programme)
    if school:
        qs = qs.filter(Programme.school_id == school)
    if level:
        qs = qs.filter(Programme.level == level)
    if q:
        qs = qs.filter(Programme.name.ilike(f"%{q}%"))
    return [{"id": p.id, "name": p.name, "school_id": p.school_id, "level": p.level, "duration": p.duration,
             "credits": p.credits, "summary": (p.summary or "")[:300], "url": p.url}
            for p in qs.order_by(Programme.name).all()]


@app.get("/api/programmes/{pid}")
def programme(pid: str, db: Session = Depends(get_db)):
    p = db.get(Programme, pid)
    if not p:
        raise HTTPException(404)
    from app.agents.graph import _best_match
    crit = db.query(AdmissionCriteria).all()
    fees = db.query(FeeStructure).all()
    c_name, cs = _best_match(p.name, [c.programme_name for c in crit])
    f_name, fs = _best_match(p.name, [f.programme_name for f in fees])
    c = next((x for x in crit if x.programme_name == c_name), None) if cs >= 0.75 else None
    f = next((x for x in fees if x.programme_name == f_name), None) if fs >= 0.75 else None
    return {"id": p.id, "name": p.name, "school_id": p.school_id, "level": p.level, "duration": p.duration,
            "credits": p.credits, "specialisations": p.specialisations, "summary": p.summary, "url": p.url,
            "criteria": c and {"eligibility": c.eligibility_text, "selection": c.selection_text, "nri": c.nri_text,
                               "rules": c.rules, "source_url": c.source_url, "programme_name": c.programme_name},
            "fees": f and {"academic_year": f.academic_year, "tuition_by_year": f.tuition_by_year,
                           "total_tuition": f.total_tuition, "tables": f.tables, "other_charges": f.other_charges,
                           "notes": f.notes, "source_url": f.source_url, "programme_name": f.programme_name}}


@app.get("/api/criteria")
def criteria(db: Session = Depends(get_db)):
    return [{"programme": c.programme_name, "programme_id": c.programme_id, "school_id": c.school_id, "rules": c.rules}
            for c in db.query(AdmissionCriteria).order_by(AdmissionCriteria.programme_name)]


class EligibilityIn(BaseModel):
    programme: str
    marks: dict[str, float] = {}
    board: str | None = None
    ib_credits: int | None = None
    graduation_pct: float | None = None


@app.post("/api/eligibility")
def eligibility(body: EligibilityIn, db: Session = Depends(get_db)):
    c = db.query(AdmissionCriteria).filter_by(programme_name=body.programme).one_or_none()
    if not c:
        raise HTTPException(404, "Unknown programme")
    r = R.check_admission(body.model_dump(), c.rules, {"title": "Eligibility and Selection Criteria", "url": c.source_url})
    return {"programme": c.programme_name, "school_id": c.school_id, "eligibility_text": c.eligibility_text,
            "selection_text": c.selection_text, **r.to_dict()}


class AttendanceIn(BaseModel):
    courses: dict[str, float]
    school_id: str | None = None


@app.post("/api/attendance/check")
def attendance(body: AttendanceIn):
    return R.check_attendance(body.courses, body.school_id).to_dict()


# ------------------------------------------------------------------------------------------ documents / sources
@app.get("/api/documents")
def documents(category: str | None = None, school: str | None = None, db: Session = Depends(get_db)):
    qs = db.query(Document)
    if category:
        qs = qs.filter(Document.category == category)
    if school:
        qs = qs.filter((Document.school_id == school) | (Document.school_id.is_(None)))
    out = []
    for d in qs.order_by(Document.category, Document.title).all():
        vs = sorted(d.versions, key=lambda v: v.id)
        if not vs:
            continue  # e.g. scanned PDFs waiting for OCR
        out.append({"id": d.id, "title": d.title, "family": d.family, "category": d.category, "school_id": d.school_id,
                    "status": d.status, "versions": [{"id": v.id, "label": v.version_label, "is_current": v.is_current,
                                                       "url": v.source_url, "pages": v.pages} for v in vs]})
    return out


@app.get("/api/versions/{vid}/file")
def version_file(vid: int, db: Session = Depends(get_db)):
    """Serve the original PDF so the UI can open it at the cited page (#page=N)."""
    v = db.get(DocumentVersion, vid)
    if not v or not v.file_path.lower().endswith(".pdf"):
        raise HTTPException(404)
    return FileResponse(v.file_path, media_type="application/pdf")


@app.get("/api/chunks/{cid}")
def chunk(cid: int, db: Session = Depends(get_db)):
    c = db.get(Chunk, cid)
    if not c:
        raise HTTPException(404)
    v = db.get(DocumentVersion, c.version_id)
    return {"id": c.id, "text": c.text, "page": c.page, "section": c.section, "version_id": v.id,
            "is_pdf": v.file_path.lower().endswith(".pdf"), "url": v.source_url, "title": v.document.title,
            "version": v.version_label, "is_current": v.is_current}


@app.get("/api/stats")
def stats(db: Session = Depends(get_db)):
    return {"schools": db.query(School).count(), "programmes": db.query(Programme).count(),
            "documents": db.query(Document).count(), "versions": db.query(DocumentVersion).count(),
            "chunks": db.query(Chunk).count(), "criteria": db.query(AdmissionCriteria).count(),
            "fee_structures": db.query(FeeStructure).count()}


# ------------------------------------------------------------------------------------------ admin
@app.get("/api/admin/versions/{family_id}/diff")
def diff(family_id: int, a: int, b: int, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    import difflib

    def full(vid):
        return "\n".join(c.text for c in db.query(Chunk).filter_by(version_id=vid).order_by(Chunk.id))
    lines = difflib.unified_diff(full(a).splitlines(), full(b).splitlines(), lineterm="", n=1)
    return {"diff": list(lines)[:2000]}


@app.post("/api/admin/upload")
async def upload(file: UploadFile = File(...), title: str = Form(...), category: str = Form("general"),
                 school_id: str | None = Form(None), academic_year: str | None = Form(None),
                 admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Uploads go in as PENDING: a document never becomes authoritative just because it was uploaded."""
    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(400, "PDF only")
    data = await file.read()
    if not data.startswith(b"%PDF") or len(data) > 30_000_000:
        raise HTTPException(400, "Invalid or too large PDF")
    dest = Path(get_settings().raw_dir) / "uploads" / f"{uuid.uuid4().hex}_{Path(file.filename).name}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    d = Document(family=title.lower(), title=title, category=category, school_id=school_id or None, status="pending")
    db.add(d)
    db.flush()
    db.add(DocumentVersion(document_id=d.id, version_label=academic_year or "upload", academic_year=academic_year,
                           is_current=False, source_url="uploaded", file_path=str(dest)))
    db.add(AuditLog(user_id=admin.id, action="upload", detail={"document_id": d.id, "title": title}))
    db.commit()
    return {"document_id": d.id, "status": "pending"}


@app.post("/api/admin/documents/{doc_id}/{decision}")
def decide(doc_id: int, decision: str, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    if decision not in ("approve", "reject"):
        raise HTTPException(400)
    d = db.get(Document, doc_id)
    if not d:
        raise HTTPException(404)
    d.status = "approved" if decision == "approve" else "rejected"
    db.add(AuditLog(user_id=admin.id, action=f"document_{decision}", detail={"document_id": doc_id}))
    db.commit()
    return {"id": d.id, "status": d.status, "note": "Approved uploads are indexed by the ingestion job."}


@app.get("/api/admin/conflicts")
def conflicts(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    known = R.superseded_rules()
    stored = [{"id": c.id, "topic": c.topic, "explanation": c.explanation, "status": c.status} for c in db.query(Conflict)]
    return {"policy_conflicts": known, "flagged": stored}


@app.get("/api/admin/audit")
def audit(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    return [{"at": a.created_at, "user_id": a.user_id, "action": a.action, "detail": a.detail}
            for a in db.query(AuditLog).order_by(AuditLog.id.desc()).limit(200)]


# ------------------------------------------------------------------------------------------ mail desk
# AI-drafted replies to student emails. A person reviews every draft; approval only saves a reply draft
# in Outlook (the app never has the Mail.Send permission).
from app.mail import outlook as mail_outlook  # noqa: E402
from app.mail import service as mail  # noqa: E402


class ApproveIn(BaseModel):
    body: str


def require_mail_user(user: User | None = Depends(current_user)) -> User:
    """Department staff (only their own mailbox) or the admin (all mailboxes, for set-up)."""
    if not user or user.role not in ("admin", "staff"):
        raise HTTPException(403, "Mail Desk is for university staff")
    return user


def _scope(user: User) -> str | None:
    """The one department this user may see; None = admin (all departments)."""
    if user.role == "admin":
        return None
    dept = (user.profile or {}).get("department")
    if not dept:
        raise HTTPException(403, "No mailbox assigned to this account")
    return dept


def _owned(item_id: int, user: User) -> dict:
    """Fetch an email only if it belongs to the user's department. Another department's email is 'not found'."""
    item = mail.get_item(item_id)
    scope = _scope(user)
    if not item or (scope and item.get("department") != scope):
        raise HTTPException(404, "Email not found")
    return item


@app.on_event("startup")
def mail_desk_resume():
    try:
        mail.resume_pending()
    except Exception:
        pass  # database not ready yet: the Mail Desk will retry when first used
    mail.start_auto_sync()  # checks Outlook every minute while connected; drafts go straight to Outlook Drafts


@app.get("/api/mail/status")
def mail_status(user: User = Depends(require_mail_user)):
    scope = _scope(user)
    s = get_settings()
    return {**mail_outlook.status(), "scope": scope, "mailbox": (user.profile or {}).get("mailbox"),
            "team": (user.profile or {}).get("team"), "auto_sync_seconds": s.mail_auto_sync_seconds,
            "auto_outlook_draft": s.mail_auto_outlook_draft, "auto": mail.auto_state}


@app.get("/api/mail")
def mail_list(department: str | None = None, user: User = Depends(require_mail_user)):
    scope = _scope(user)
    return mail.list_items(scope or department)


def _offices(user: User) -> list[str]:
    """Departments with their own standard replies that this user may look at."""
    from app.mail import drafter
    scope = _scope(user)
    return [d for d in drafter.routing() if drafter.office_mode(d) and (scope is None or d == scope)]


@app.get("/api/mail/quality")
def mail_quality(user: User = Depends(require_mail_user)):
    from app.mail import learning
    return learning.quality(_scope(user))


@app.get("/api/mail/conflicts")
def mail_conflicts(refresh: bool = False, user: User = Depends(require_mail_user)):
    from app.mail import drafter, learning
    out = []
    for d in _offices(user):
        t = drafter.team(d)
        data = (learning.run_conflicts(t["faq_file"], t["notices_dir"]) if refresh
                else learning.conflicts(t["faq_file"], t["notices_dir"]))
        out.append({"department": d, "team": t["team"], **data})
    return out


# ---- circulars: staff upload a photo / PDF / text circular, check the extracted text, publish it for replies
def _office_team(user: User, department: str) -> dict:
    from app.mail import drafter
    offices = _offices(user)
    dept = department or (offices[0] if len(offices) == 1 else "")
    if dept not in offices:
        raise HTTPException(403 if department else 400, "Choose an office with its own circulars")
    t = drafter.team(dept)
    if not t.get("notices_dir"):
        raise HTTPException(400, "This office has no circulars folder")
    return {**t, "department": dept}


@app.get("/api/mail/circulars")
def circulars_list(department: str = "", user: User = Depends(require_mail_user)):
    from app.mail import circulars
    t = _office_team(user, department)
    return {"department": t["department"], "team": t["team"], **circulars.listing(t["notices_dir"])}


@app.post("/api/mail/circulars")
async def circulars_upload(file: UploadFile = File(...), department: str = Form(""), user: User = Depends(require_mail_user),
                           db: Session = Depends(get_db)):
    from app.mail import circulars
    t = _office_team(user, department)
    data = await file.read()
    try:
        rec = circulars.upload(t["notices_dir"], file.filename or "upload", data, t["team"], user.email)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    db.add(AuditLog(user_id=user.id, action="circular_uploaded", detail={"file": file.filename, "id": rec["id"]}))
    db.commit()
    return rec


@app.get("/api/mail/circulars/pending/{pid}")
def circulars_pending(pid: str, department: str = "", user: User = Depends(require_mail_user)):
    from app.mail import circulars
    t = _office_team(user, department)
    try:
        return circulars.get_pending(t["notices_dir"], pid)
    except (KeyError, ValueError) as e:
        raise HTTPException(404, "Upload not found") from e


@app.get("/api/mail/circulars/pending/{pid}/original")
def circulars_original(pid: str, department: str = "", user: User = Depends(require_mail_user)):
    from fastapi.responses import FileResponse
    from app.mail import circulars
    t = _office_team(user, department)
    try:
        rec = circulars.get_pending(t["notices_dir"], pid)
    except (KeyError, ValueError) as e:
        raise HTTPException(404, "Upload not found") from e
    return FileResponse(circulars.original_path(t["notices_dir"], rec), filename=rec["filename"])


class PublishIn(BaseModel):
    title: str
    relates_to: str = ""
    issued: str = ""
    valid_until: str = ""
    after_expiry: str = "skip"
    sections: list[dict]


@app.post("/api/mail/circulars/pending/{pid}/publish")
def circulars_publish(pid: str, body: PublishIn, department: str = "", user: User = Depends(require_mail_user),
                      db: Session = Depends(get_db)):
    from app.mail import circulars
    t = _office_team(user, department)
    try:
        name = circulars.publish(t["notices_dir"], pid, body.model_dump(), user.email)
    except KeyError as e:
        raise HTTPException(404, "Upload not found") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    db.add(AuditLog(user_id=user.id, action="circular_published", detail={"file": name, "title": body.title}))
    db.commit()
    return {"file": name}


@app.delete("/api/mail/circulars/pending/{pid}")
def circulars_discard(pid: str, department: str = "", user: User = Depends(require_mail_user)):
    from app.mail import circulars
    t = _office_team(user, department)
    try:
        circulars.discard(t["notices_dir"], pid)
    except ValueError as e:
        raise HTTPException(404, "Upload not found") from e
    return {"ok": True}


@app.post("/api/mail/circulars/{file}/archive")
def circulars_archive(file: str, department: str = "", user: User = Depends(require_mail_user), db: Session = Depends(get_db)):
    from app.mail import circulars
    t = _office_team(user, department)
    try:
        circulars.archive(t["notices_dir"], file)
    except KeyError as e:
        raise HTTPException(404, "Circular not found") from e
    db.add(AuditLog(user_id=user.id, action="circular_archived", detail={"file": file}))
    db.commit()
    return {"ok": True}


# ---- the office's FAQ: staff edit / add / delete answers or upload a new Excel; the next email uses it
def _faq_team(user: User, department: str) -> dict:
    from app.mail import drafter
    offices = _offices(user)
    dept = department or (offices[0] if len(offices) == 1 else "")
    if dept not in offices or not drafter.team(dept).get("faq_file"):
        raise HTTPException(403 if department else 400, "Choose an office with its own FAQ")
    return {**drafter.team(dept), "department": dept}


class FaqIn(BaseModel):
    id: int | None = None
    topic: str = ""
    question: str
    reply: str
    staff_note: str = ""


def _faq_audit(db: Session, user: User, action: str, detail: dict) -> None:
    from app.mail import runlog
    db.add(AuditLog(user_id=user.id, action=action, detail=detail))
    db.commit()
    runlog.log("FAQ", f"{action.replace('faq_', '').replace('_', ' ')} by {user.email}: {detail}")


@app.get("/api/mail/faq")
def faq_list(department: str = "", user: User = Depends(require_mail_user)):
    from app.mail import faq_admin
    from app.mail import faq_remote
    t = _faq_team(user, department)
    shared = None
    if faq_remote.shared_url(t["department"]):
        st = faq_remote.state(t["faq_file"])
        shared = {k: st.get(k) for k in ("web_url", "name", "synced_at", "checked_at", "modified_by", "modified_at", "error")}
    return {"department": t["department"], "team": t["team"], "shared": shared, **faq_admin.listing(t["faq_file"])}


def _not_shared(t: dict) -> None:
    from app.mail import faq_remote
    if faq_remote.shared_url(t["department"]):
        raise HTTPException(409, "This office's FAQ comes from its shared Excel: edit the Excel (changes are used within a "
                                 "minute). Changes made here would be overwritten.")


@app.post("/api/mail/faq")
def faq_save(body: FaqIn, department: str = "", user: User = Depends(require_mail_user), db: Session = Depends(get_db)):
    from app.mail import faq_admin
    t = _faq_team(user, department)
    _not_shared(t)
    try:
        row = faq_admin.upsert(t["faq_file"], body.model_dump(), user.email)
    except KeyError as e:
        raise HTTPException(404, "FAQ not found") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    _faq_audit(db, user, "faq_edited" if body.id else "faq_added", {"id": row["id"], "topic": row["topic"]})
    return row


@app.delete("/api/mail/faq/{faq_id}")
def faq_delete(faq_id: int, department: str = "", user: User = Depends(require_mail_user), db: Session = Depends(get_db)):
    from app.mail import faq_admin
    t = _faq_team(user, department)
    _not_shared(t)
    try:
        faq_admin.delete(t["faq_file"], faq_id, user.email)
    except KeyError as e:
        raise HTTPException(404, "FAQ not found") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    _faq_audit(db, user, "faq_deleted", {"id": faq_id})
    return {"ok": True}


@app.post("/api/mail/faq/upload")
async def faq_upload(file: UploadFile = File(...), department: str = Form(""), user: User = Depends(require_mail_user),
                     db: Session = Depends(get_db)):
    from app.mail import faq_admin
    t = _faq_team(user, department)
    _not_shared(t)
    try:
        n = faq_admin.replace_file(t["faq_file"], await file.read(), file.filename or "", user.email)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    _faq_audit(db, user, "faq_replaced_by_upload", {"file": file.filename, "faqs": n})
    return {"ok": True, "faqs": n}


@app.get("/api/mail/faq/download")
def faq_download(department: str = "", user: User = Depends(require_mail_user)):
    from fastapi.responses import FileResponse
    from app.mail import faq as F
    t = _faq_team(user, department)
    return FileResponse(F._path(t["faq_file"]), filename="FAQ.xlsx")


@app.post("/api/mail/faq/sync")
def faq_sync_now(department: str = "", user: User = Depends(require_mail_user)):
    """Check the shared FAQ Excel now instead of waiting for the next minute."""
    from app.mail import faq_remote
    t = _faq_team(user, department)
    return {"result": faq_remote.sync(t["department"], t["faq_file"])}


@app.post("/api/mail/faq/restore/{name}")
def faq_restore(name: str, department: str = "", user: User = Depends(require_mail_user), db: Session = Depends(get_db)):
    from app.mail import faq_admin
    t = _faq_team(user, department)
    _not_shared(t)
    try:
        faq_admin.restore(t["faq_file"], name, user.email)
    except KeyError as e:
        raise HTTPException(404, "Backup not found") from e
    _faq_audit(db, user, "faq_restored", {"backup": name})
    return {"ok": True}


class TryIn(BaseModel):
    subject: str = ""
    body: str


@app.post("/api/mail/faq/try")
def faq_try(body: TryIn, department: str = "", user: User = Depends(require_mail_user)):
    """Draft a reply to a sample email with the current FAQ and circulars. Nothing is saved or sent."""
    from app.mail import drafter
    t = _faq_team(user, department)
    item = {"id": 0, "from_name": "Student", "subject": body.subject, "body_text": body.body}
    out = drafter.office_draft(item, t["department"])
    ex = out.get("extracted") or {}
    return {"matched": ex.get("matched") or "", "request_type": out.get("request_type"),
            "suggested_department": ex.get("suggested_department"), "draft_body": out.get("draft_body"),
            "warnings": out.get("warnings") or []}


# ---- setup (admin): connect the office's mailbox from the website, status of every part, today's log
class ConnectIn(BaseModel):
    client_id: str
    tenant_id: str
    mailbox: str
    faq_location: str = ""


@app.get("/api/mail/setup/status")
def setup_status(admin: User = Depends(require_setup)):
    from app.mail import golive
    return {"checks": golive.checks(), "connect": {k: v for k, v in golive.web.items() if k != "password"}}


@app.post("/api/mail/setup/connect")
def setup_connect(body: ConnectIn, admin: User = Depends(require_setup), db: Session = Depends(get_db)):
    from app.mail import golive
    try:
        out = golive.web_start(body.client_id, body.tenant_id, body.mailbox, body.faq_location)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    db.add(AuditLog(user_id=admin.id, action="mailbox_connect_started", detail={"mailbox": body.mailbox}))
    db.commit()
    return out


@app.get("/api/mail/setup/connect")
def setup_connect_progress(admin: User = Depends(require_setup)):
    """Waiting for the code / done (with the office's new login and password) / failed (with the reason)."""
    from app.mail import golive
    return dict(golive.web)


@app.get("/api/mail/setup/log")
def setup_log(lines: int = 300, admin: User = Depends(require_setup)):
    """Today's run log (every email, every step, every restart), newest last."""
    from datetime import date
    from app.mail import runlog
    f = runlog.log_dir() / f"mail-{date.today():%Y-%m-%d}.log"
    text_ = f.read_text(encoding="utf-8", errors="replace").splitlines()[-max(10, min(lines, 2000)):] if f.exists() else []
    return {"file": str(f), "lines": text_}


# ---- the mail record: conversations by student and topic (staff see only their own department)
@app.get("/api/mail/records")
def mail_records(q: str = "", status: str = "", topic: str = "", date_from: str = "", date_to: str = "",
                 overdue: bool = False, department: str = "", user: User = Depends(require_mail_user)):
    from app.mail import records
    return records.search(_scope(user) or department or None, q=q, status=status, topic=topic, date_from=date_from,
                          date_to=date_to, overdue=overdue)


@app.get("/api/mail/stats")
def mail_stats(weeks: int = 8, department: str = "", user: User = Depends(require_mail_user)):
    from app.mail import records
    return records.stats(_scope(user) or department or None, weeks=max(1, min(weeks, 52)))


@app.get("/api/mail/export.xlsx")
def mail_export(q: str = "", status: str = "", topic: str = "", date_from: str = "", date_to: str = "",
                overdue: bool = False, department: str = "", user: User = Depends(require_mail_user)):
    from datetime import datetime
    from fastapi.responses import Response
    from app.mail import records
    data = records.export_xlsx(_scope(user) or department or None, q=q, status=status, topic=topic,
                               date_from=date_from, date_to=date_to, overdue=overdue)
    name = f"mail-records-{datetime.now():%Y-%m-%d}.xlsx"
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


class CorrectIn(BaseModel):
    label: str


@app.get("/api/mail/{item_id}/options")
def mail_options(item_id: int, user: User = Depends(require_mail_user)):
    from app.mail import drafter
    item = _owned(item_id, user)
    if not drafter.office_mode(item.get("department")):
        return {}
    return mail.office_options(item["department"])


@app.post("/api/mail/{item_id}/correct")
def mail_correct(item_id: int, body: CorrectIn, user: User = Depends(require_mail_user)):
    _owned(item_id, user)
    try:
        mail.correct(item_id, body.label, user.id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.get("/api/mail/{item_id}/history")
def mail_history(item_id: int, user: User = Depends(require_mail_user)):
    from app.mail import records
    _owned(item_id, user)
    h = records.history(item_id)
    scope = _scope(user)
    if scope:  # a student's conversations with OTHER departments stay private to those departments
        h["other_threads"] = [o for o in h["other_threads"] if o["department"] == scope]
    return h


@app.get("/api/mail/{item_id}")
def mail_get(item_id: int, user: User = Depends(require_mail_user)):
    return _owned(item_id, user)


@app.post("/api/mail/demo")
def mail_demo(reset: bool = False, admin: User = Depends(require_admin)):
    if _MAIL_ONLY:  # live office mailbox: no sample emails
        raise HTTPException(404, "Not available")
    n =mail.reset_demo(admin.id) if reset else mail.load_demo(admin.id)
    return {"added": n}


@app.post("/api/mail/sync")
def mail_sync(admin: User = Depends(require_admin)):
    try:
        return {"added": mail.sync_outlook(admin.id)}
    except mail_outlook.NotConnected as e:
        raise HTTPException(409, str(e))
    except Exception as e:
        raise HTTPException(502, f"Outlook sync failed: {e}")


@app.post("/api/mail/{item_id}/redraft")
def mail_redraft(item_id: int, user: User = Depends(require_mail_user)):
    _owned(item_id, user)
    mail.redraft(item_id, user.id)
    return {"ok": True}


@app.post("/api/mail/{item_id}/approve")
def mail_approve(item_id: int, body: ApproveIn, user: User = Depends(require_mail_user)):
    _owned(item_id, user)
    try:
        return mail.approve(item_id, body.body, user.id)
    except mail_outlook.NotConnected as e:
        raise HTTPException(409, str(e))
    except Exception as e:
        raise HTTPException(502, f"Could not save the draft in Outlook: {e}")


@app.post("/api/mail/{item_id}/reject")
def mail_reject(item_id: int, user: User = Depends(require_mail_user)):
    _owned(item_id, user)
    return mail.reject(item_id, user.id)


@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    db.execute(text("select 1"))
    return {"ok": True}


# ---- the built website (frontend/dist), served by this same process when present (deployment: one port)
_DIST = Path(get_settings().frontend_dist)
if (_DIST / "index.html").is_file():
    @app.get("/{path:path}", include_in_schema=False)
    def website(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found")
        f = (_DIST / path).resolve()
        if path and f.is_file() and _DIST.resolve() in f.parents:
            return FileResponse(f)
        return FileResponse(_DIST / "index.html")  # the app's own pages (/mail, /login...) are handled in the browser
