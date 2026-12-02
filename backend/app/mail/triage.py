"""Triage an incoming email: which team should answer it, what kind of request it is, how urgent it is,
and the details staff need (room, issue, student id, programme...).

Safety comes first and is deterministic (the same regex as the chat's safety fast path): an email about
ragging or self-harm is never left to the LLM to classify.
"""
from __future__ import annotations

from typing import Callable

from app.agents import safety

DEPARTMENTS = ("admissions", "academics_exams", "fees_scholarships", "hostel_housekeeping", "it_helpdesk",
               "placements", "dean_office", "faculty", "other")
REQUEST_TYPES = ("policy_question", "service_request", "complaint", "appointment_or_letter", "other")
URGENCY = ("low", "normal", "high")

SCHEMA = (
    '{"department": "' + "|".join(DEPARTMENTS) + '", '
    '"request_type": "' + "|".join(REQUEST_TYPES) + '", '
    '"urgency": "low|normal|high", '
    '"summary": "one short sentence describing what the sender wants", '
    '"extracted": {"student_id": "or null", "programme": "or null", "room": "room/hostel/block or null", '
    '"location": "or null", "issue": "short description of the problem or null", "device": "or null", '
    '"deadline": "or null", "requested_action": "or null"}}'
)

GUIDE = """You route student emails at Bennett University to the right team.
Departments:
- admissions: eligibility, applying, admission documents/deadlines (prospective students)
- academics_exams: attendance, exams, grades, academic calendar, academic rules, course registration rules
- fees_scholarships: fee amounts, payments, refunds, scholarships
- hostel_housekeeping: hostel rooms, maintenance (AC, plumbing, electrical), cleaning, mess, hostel rules
- it_helpdesk: ERP/portal login, Wi-Fi, email accounts, ID cards, software, devices
- placements: placements, recruiting companies, internships, packages, placement eligibility and training
- dean_office: anything addressed to a Dean or the Dean's office (meetings, approvals, proposals)
- faculty: requests addressed to a professor (recommendation letters, project/meeting requests)
- other: anything else
Request types:
- policy_question: asks what a university rule, fee, criterion or date is (answerable from official documents)
- service_request: asks staff to fix or do something (repair, reset, issue a card...)
- complaint: reports a problem with a service
- appointment_or_letter: asks for a meeting, a letter, an approval or a personal decision
- other
urgency: high only if safety, health, or a deadline today/tomorrow; low for general information."""


def normalise(raw: dict) -> dict:
    """Validate the LLM's labels so downstream code can trust them (unknown -> safe default)."""
    out = {
        "department": raw.get("department") if raw.get("department") in DEPARTMENTS else "other",
        "request_type": raw.get("request_type") if raw.get("request_type") in REQUEST_TYPES else "other",
        "urgency": raw.get("urgency") if raw.get("urgency") in URGENCY else "normal",
        "summary": str(raw.get("summary") or "").strip()[:400],
    }
    ex = raw.get("extracted") if isinstance(raw.get("extracted"), dict) else {}
    out["extracted"] = {k: str(v).strip() for k, v in ex.items()
                        if v not in (None, "", "null", "None") and str(v).strip().lower() not in ("null", "none", "n/a")}
    return out


def triage(subject: str, body: str, llm: Callable[..., dict] | None = None) -> dict:
    text = f"{subject}\n{body}"
    kind = safety.detect(text)
    if kind:
        return {"department": "safety_urgent", "request_type": "safety", "urgency": "high", "safety_kind": kind,
                "summary": "Possible ragging / harassment / self-harm: needs a person to respond immediately.",
                "extracted": {}}
    if llm is None:
        from app.llm.llm_client import chat_json as llm
    try:
        raw = llm([{"role": "user", "content": f"{GUIDE}\n\nEMAIL\nSubject: {subject}\n\n{body[:3000]}"}], SCHEMA, max_tokens=400)
    except Exception:
        raw = {}
    return normalise(raw)
