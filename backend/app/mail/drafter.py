"""Write the draft reply for a triaged email. A person always reviews it before it is sent.

- policy questions  -> the existing BENNETT ONE agent (official documents, citations, rule checks)
- service requests / complaints -> a fixed acknowledgement built from the extracted details (no invented promises)
- meetings, letters, dean/faculty requests -> a short holding reply with [placeholders] staff must fill in
- safety -> verified helplines, flagged URGENT for a person to handle immediately
"""
from __future__ import annotations

import html
import re
from functools import lru_cache
from pathlib import Path
from typing import Callable

import yaml

from app.config import get_settings

ANSWERABLE = {"admissions", "academics_exams", "fees_scholarships", "hostel_housekeeping", "placements", "other"}
DEPT_CODE = {"admissions": "ADM", "academics_exams": "ACA", "fees_scholarships": "FIN", "hostel_housekeeping": "HSK",
             "it_helpdesk": "IT", "placements": "PLC", "dean_office": "DEAN", "faculty": "FAC", "safety_urgent": "SOS", "other": "GEN"}
FIELD_LABELS = [("issue", "Issue"), ("room", "Room / hostel"), ("location", "Location"), ("device", "Device"),
                ("student_id", "Student ID"), ("programme", "Programme"), ("deadline", "Deadline"),
                ("requested_action", "Requested")]


@lru_cache
def routing() -> dict:
    return yaml.safe_load((Path(get_settings().seed_dir) / "mail_routing.yaml").read_text(encoding="utf-8"))["departments"]


def team(dept: str) -> dict:
    r = routing()
    return r.get(dept) or r["other"]


def department_for_mailbox(address: str | None) -> str | None:
    """Which department owns this mailbox (the email's To address)? None if it isn't a department mailbox."""
    a = (address or "").strip().lower()
    if not a:
        return _only_office()
    for dept, v in routing().items():  # the department's mailbox, or a real address it also owns (aliases)
        if a in [(x or "").lower() for x in [v.get("mailbox"), *(v.get("aliases") or [])]]:
            return dept
    return _only_office()


def _only_office() -> str | None:
    """In a mail-only deployment for one office, every email in the connected mailbox is that office's."""
    from app.config import get_settings
    return get_settings().mail_only_office or None


def greeting(name: str | None) -> str:
    first = (name or "").strip().split(" ")[0]
    if not first or "@" in first or first.lower() in ("anonymous", "student", "unknown"):
        return "Dear Student,"
    return f"Dear {first},"


def sign_off(dept: str) -> str:
    t = team(dept)
    # ends with the office's own signature only (a person reviews and sends every reply)
    return (t.get("closing") or "Warm regards,") + "\n" + t["signature"]


def reference(dept: str, item_id: int) -> str:
    return f"BU-{DEPT_CODE.get(dept, 'GEN')}-{item_id:05d}"


_STOP = {"the", "and", "for", "official", "bennett", "university", "academic", "year", "with", "this", "that", "from", "you", "your"}


def _words(s: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z]{3,}", (s or "").lower()) if w not in _STOP}


def _numbered_sources(answer: str, citations: list[dict], hint: str = "") -> tuple[str, list[str]]:
    """[S3][DATA] tags -> [1][2] with a numbered list of only the sources the answer actually cites.
    [DATA] can stand for several official tables (fees, criteria, refund policy...): pick the one whose
    title best matches the email, so a refund question doesn't cite the eligibility table."""
    order, lines = {}, []
    by_tag: dict[str, dict] = {}
    data = [c for c in citations or [] if c.get("tag") == "DATA"]
    for c in citations or []:
        by_tag.setdefault(c.get("tag"), c)
    if data:
        hw = _words(hint)
        by_tag["DATA"] = max(data, key=lambda c: len(_words(c.get("title", "")) & hw))

    def add(c: dict) -> int:
        key = (c.get("title"), c.get("page"), c.get("url"))
        if key not in order:
            order[key] = len(order) + 1
            page = f", p. {c['page']}" if c.get("page") else ""
            lines.append(f"[{order[key]}] {c.get('title')}{page}: {c.get('url')}")
        return order[key]

    def num(m: re.Match) -> str:
        c = by_tag.get(m.group(1))
        return f"[{add(c)}]" if c else ""

    body = re.sub(r"\[(S\d+|DATA|RULE)\]", num, answer)
    for c in citations or []:  # the rule engine's own source (e.g. the attendance notification) always counts
        if c.get("tag") == "RULE":
            add(c)
    return re.sub(r"[ \t]+([.,;])", r"\1", body), lines


def service_ack(item: dict, tri: dict) -> str:
    t = team(tri["department"])
    ex = tri.get("extracted") or {}
    issue = (ex.get("issue") or "").lower()
    details = [f"- **{label}:** {ex[k]}" for k, label in FIELD_LABELS
               if ex.get(k) and not (k in ("device", "requested_action") and ex[k].lower() in issue)]
    kind = "complaint" if tri["request_type"] == "complaint" else "request"
    parts = [greeting(item.get("from_name")), "",
             f"Thank you for writing to us. We have received your {kind} and passed it to the **{t['team']}**."]
    if details:
        parts += ["", "**Details we noted:**", *details]
    missing = []
    if tri["department"] == "hostel_housekeeping" and not ex.get("room"):
        missing.append("your hostel and room number")
    if tri["department"] == "it_helpdesk" and not ex.get("student_id"):
        missing.append("your enrolment number")
    if missing:
        parts += ["", f"To help us act quickly, please reply with {' and '.join(missing)}."]
    parts += ["", f"Your reference number is **{reference(tri['department'], item['id'])}**. "
                  "Please quote it in any follow-up. A member of the team will get back to you.", "", sign_off(tri["department"])]
    return "\n".join(parts)


def safety_reply(item: dict, tri: dict) -> str:
    from app.agents import safety
    contacts = safety.respond(tri.get("safety_kind") or "ragging", None)["answer"]
    return "\n".join([greeting(item.get("from_name")), "",
                      "Thank you for telling us. You are not at fault, and you are not alone. Your message has been marked "
                      "**urgent** and shared with the people who can help.", "", contacts, "",
                      "A member of our staff will contact you personally. If you are in danger right now, please call **112**.",
                      "", sign_off(tri.get("department") or "safety_urgent")])


DECISION_LINE = "We will get back to you with a decision by [date]."
ANSWER_LINE = "We will get back to you with a reply by [date]."


def holding_reply(item: dict, tri: dict, chat: Callable[..., str] | None = None, decision: bool = False,
                  question: bool = False) -> str:
    """Meetings, letters, approvals: the LLM writes a short polite reply but must not decide anything.
    decision=True (a personal request to an office, e.g. a make-up exam or a permission): no meetings, people,
    rules or conditions at all, and exactly one blank for the office's decision date.
    question=True (a question the office has no standard answer for): acknowledge it, answer nothing, one blank for
    the date staff will reply by."""
    if chat is None:
        from app.llm.llm_client import chat
    t = team(tri["department"])
    if question:
        prompt = (f"Write a short, polite email reply (2 sentences, no greeting line, no signature) on behalf of the "
                  f"{t['team']} at Bennett University to the student's question below. Thank them and acknowledge their "
                  "SPECIFIC question in your own words, and say the office will look into it. Do NOT answer the question "
                  "or give any information, rule, process, document, person, meeting or date. Do NOT end with a "
                  "placeholder: a final line is added separately.\n\n"
                  f"Subject: {item.get('subject')}\n\n{(item.get('body_text') or '')[:2500]}")
        decision = True  # same clean-up and one fixed closing line
    elif decision:
        prompt = (f"Write a short, polite email reply (2-3 sentences, no greeting line, no signature) on behalf of the "
                  f"{t['team']} at Bennett University to the student's request below. Acknowledge their SPECIFIC request "
                  "in your own words, with empathy if they mention illness or difficulty, and say the office will review it. "
                  "Do NOT agree, refuse or decide. Do NOT mention any rule, guideline, condition, criteria, availability, "
                  "document, person, meeting or date. Do NOT end with a placeholder: a final line is added separately.\n\n"
                  f"Subject: {item.get('subject')}\n\n{(item.get('body_text') or '')[:2500]}")
    else:
        prompt = (f"Write a short, polite email reply (3-5 sentences, no greeting line, no signature) on behalf of the "
                  f"{t['team']} at Bennett University to the email below. Acknowledge the request and say it will be looked "
                  "at. Do NOT agree, refuse, promise, or give any date, time, decision or fact yourself. End with ONE sentence "
                  "that contains a placeholder in square brackets for what the staff member must fill in, for example: "
                  "'The Dean will be available to meet you on [proposed date and time].' for a meeting request, or "
                  "'We will get back to you with a decision by [date].' for a letter or approval request.\n\n"
                  f"Subject: {item.get('subject')}\n\n{(item.get('body_text') or '')[:2500]}")
    try:
        text = chat([{"role": "user", "content": prompt}], temperature=0.2, max_tokens=300).strip()
    except Exception:
        text = "Thank you for your email. We have received your request and it will be reviewed."
        if not decision:
            text += " We will get back to you on [proposed date and time / decision]."
    text = re.sub(r"^(dear[^\n]*\n+)", "", text, flags=re.I).strip()
    text = re.sub(r"\[([^\[\]]*\[[^\[\]]*\][^\[\]]*)\]", r"\1", text)  # "[... [date].]" -> "... [date]."
    if decision:
        text = re.sub(r"\s*[^.!?\n]*\[[^\]]*\][^.!?\n]*[.!?]?", "", text).strip()  # any blank it wrote anyway
        text = f"{text} {ANSWER_LINE if question else DECISION_LINE}".strip()
    return "\n".join([greeting(item.get("from_name")), "", text, "", sign_off(tri["department"])])


def policy_reply(item: dict, tri: dict, agent: Callable[..., dict] | None = None) -> tuple[str, list, list]:
    if agent is None:
        from app.agents.graph import run as agent
    question = f"{item.get('subject', '')}\n{(item.get('body_text') or '')[:1500]}".strip()
    res = agent(question)
    if res.get("intent") == "out_of_scope" or not (res.get("answer") or "").strip() or not res.get("citations"):
        # An email goes out in the university's name: without an official source, staff write the answer.
        return holding_reply(item, tri), [], ["No official document answers this: holding reply drafted, staff must add the answer."]
    answer = re.sub(r"^\s*\*\*(Meets the checked criteria|Does not meet the checked criteria|More information needed)\*\*\s*\n+",
                    "", res["answer"].strip())  # a bare verdict with no details reads oddly in an email
    body, src = _numbered_sources(answer, res.get("citations") or [], hint=f"{tri['department']} {question}")
    parts = [greeting(item.get("from_name")), "", "Thank you for your email.", "", body.strip()]
    if src:
        parts += ["", "**Sources (official Bennett documents):**", *[f"- {s}" for s in src]]
    parts += ["", sign_off(tri["department"])]
    return "\n".join(parts), res.get("citations") or [], list(res.get("warnings") or [])


def draft(item: dict, tri: dict) -> dict:
    """Returns {draft_body, citations, warnings}. `item` needs id, from_name, subject, body_text."""
    dept, rtype = tri["department"], tri["request_type"]
    warnings: list[str] = []
    citations: list = []
    if dept == "safety_urgent" or rtype == "safety":
        body = safety_reply(item, tri)
        warnings.append("URGENT: possible ragging/harassment/self-harm. A staff member must respond personally and immediately.")
    elif rtype in ("service_request", "complaint") or dept == "it_helpdesk":
        body = service_ack(item, tri)
    elif rtype == "policy_question" and dept in ANSWERABLE:
        body, citations, warnings = policy_reply(item, tri)
    elif rtype == "appointment_or_letter" or dept in ("dean_office", "faculty"):
        body = holding_reply(item, tri)
        warnings.append("Needs staff input: fill in the [placeholders] before sending.")
    elif dept in ANSWERABLE:
        body, citations, warnings = policy_reply(item, tri)
    else:
        body = holding_reply(item, tri)
        warnings.append("Needs staff input: fill in the [placeholders] before sending.")
    return {"draft_body": body, "citations": citations, "warnings": warnings}


# ---------------------------------------------------------------- offices with their own standard replies (CoE)
def office_mode(dept: str | None) -> bool:
    """A department whose mailbox gets the 'belongs here? -> FAQ / circular / redirect' treatment."""
    return bool(dept and team(dept).get("faq_file"))


def coe_reply(item: dict, dept: str, match: dict, faqs: list, secs: list) -> tuple[str, list[str]]:
    """The office's own wording: matched FAQ Auto-reply(s) verbatim and/or circular sections quoted verbatim."""
    from app.mail import faq as F
    t = team(dept)
    chosen = [f for i in match["faq_ids"] for f in faqs if f.id == i]
    quoted = [(n, h, txt) for k in match["notice_keys"] for kk, n, h, txt in secs if kk == k]
    warnings = [f"Matched {t['team']} FAQ #{f.id}: {f.topic}" for f in chosen]
    warnings += [f"Office note on FAQ #{f.id}: “{f.staff_note}”. Complete this before sending." for f in chosen if f.staff_note]
    parts = [greeting(item.get("from_name")), "", f"Thank you for writing to the {t['team']}."]
    if len(chosen) == 1 and not quoted:
        parts += ["", chosen[0].reply]
    else:
        parts += ["", "Please note the following:"]
        parts += [f"\n**{f.topic.strip()}:** {f.reply}" for f in chosen]
        notices: list = []
        for n, _, _ in quoted:  # each circular once, in the order chosen
            if not any(n is x for x in notices):
                notices.append(n)
        for n in notices:
            parts += ["", f"As per the examination circular ({n.relates_to or n.title}):"]
            parts += [f"\n**{h}:**\n{txt}" if ("\n" in txt or txt.startswith("- ")) else f"\n**{h}:** {txt}"
                      for nn, h, txt in quoted if nn is n]
            warn = F.freshness(n)[1]
            if warn:
                warnings.append(warn)
    # ask only for what the office's own answer needs (e.g. FAQ #1: course code and exam date), nothing generic
    need = list(dict.fromkeys(k for f in chosen for k in F.needed_details(f)))
    need = [k for k in need if k not in (match.get("details") or {})]
    if need:
        asks = [F.DETAIL_LABELS[k] for k in need]
        parts += ["", "To help us look into this, please share " + (", ".join(asks[:-1]) + " and " + asks[-1] if len(asks) > 1 else asks[0])
                  + " in your reply."]
    parts += ["", sign_off(dept)]
    return "\n".join(parts), warnings


_FACT = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|https?://\S+|₹\s?[\d,]+|\d[\d,./:-]*\d|\d")


def _facts(text: str) -> set[str]:
    """Numbers, dates, amounts, times, emails and links: the details a rewrite must never invent or change."""
    out = set()
    for f in _FACT.findall(text or ""):
        f = f.rstrip(".,;:)").lower().replace("₹ ", "₹").replace(",", "")
        if f and not (f.isdigit() and len(f) == 1):  # single digits ("1 subject") carry no risk
            out.add(f)
    return out


# phrases the checker sometimes lists as "new" although they carry no information a student could act on
_COURTESY = re.compile(r"(question|request|email|query) (has been|is) (noted|received)|happy to help|glad to help|good news|"
                       r"let us know|feel free|reach out|write (to us )?again|wish you|best of luck|all the best|thank|"
                       r"you asked|you (have )?(wrote|written)|further (help|assistance|questions)|here to (help|support)|"
                       r"hope this helps|don't hesitate|do not hesitate|stay tuned", re.I)


STYLE = """Reword this reply from the Office of the Controller of Examinations, Bennett University, so it reads warm,
clear and personal. Write exactly three parts:
1. ONE short sentence that shows you understood the student's question (e.g. "Thank you for asking about your
   revaluation."). No "Dear ..." line: it is added separately.
2. The OFFICE ANSWER in plain, friendly words: the SAME information, sentence by sentence, nothing more. You may use
   **bold** for the key rule and split it into short points only if the office answer itself lists several points.
3. ONE short courtesy line, exactly one of: "We wish you the very best." / "We are happy to help." /
   "We hope this helps."
Never add anything the OFFICE ANSWER does not say: no steps, menus, portals, notice boards, forms, documents,
offices, people, timelines, outcomes ("will be updated", "you will receive"), and no request for details unless the
office answer asks for them. If the office answer is general, your part 2 stays just as general.
Keep every number, date, amount, time, email and link exactly as written. No signature. 40-130 words.
"""


def expressive_rewrite(item: dict, dept: str, verbatim_answer: str, chat=None, check=None) -> tuple[str | None, str | None]:
    """A friendlier version of the office's answer, or (None, reason) if it added or changed any fact.
    Guards: (1) every number/date/amount/email/link must already be in the office's answer or the student's email;
    (2) a second model check that no new rule, step, deadline or promise was added."""
    if chat is None:
        from app.llm.llm_client import chat
    if check is None:
        from app.llm.llm_client import chat_json as check
    t = team(dept)
    prompt = (f"{STYLE}\nSTUDENT'S EMAIL\nSubject: {item.get('subject') or ''}\n{(item.get('body_text') or '')[:1500]}\n\n"
              f"OFFICE ANSWER (the only source of facts)\n{verbatim_answer}")
    allowed = _facts(verbatim_answer) | _facts(item.get("subject") or "") | _facts(item.get("body_text") or "") | _facts(t["signature"])
    last_reason = "the friendlier version changed or added a detail"
    for temperature in (0.2, 0.0):  # one retry, more literal, if the first try invents a detail
        try:
            text = chat([{"role": "user", "content": prompt}], temperature=temperature, max_tokens=450).strip()
        except Exception as e:
            return None, f"rewrite failed ({str(e)[:80]})"
        text = re.sub(r"^(dear[^\n]*\n+)", "", text, flags=re.I)
        text = re.sub(r"\n+(with regards|warm regards|regards|best regards|sincerely)[\s\S]*$", "", text, flags=re.I).strip()
        new = _facts(text) - allowed
        if new or len(text) < 40:
            last_reason = f"the friendlier version changed a detail ({', '.join(sorted(new))[:80]})" if new else last_reason
            continue
        try:
            v = check([{"role": "user", "content":
                        "Go through the REWRITE sentence by sentence. List every piece of information a student could act on "
                        "or rely on that the OFFICE ANSWER does not state: a fact, rule, step, form, document, ID proof, deadline, fee, office, person, "
                        "place, channel (notice board, website, portal), contact, outcome or promise (\"you will receive...\"), "
                        "or a request for details the office answer does not ask for. Do NOT list greetings, thanks, "
                        "encouragement (\"we wish you the best\") or the same facts in other words.\n\n"
                        f"OFFICE ANSWER\n{verbatim_answer}\n\nREWRITE\n{text}"}],
                      '{"new_info": ["each piece of information not in the office answer"], "adds_something": true|false}',
                      max_tokens=250)
        except Exception:
            v = {}
        added = [str(x).strip() for x in (v.get("new_info") or []) if str(x).strip()] if isinstance(v, dict) else []
        added = [x for x in added if not _COURTESY.search(x)]  # politeness is not information
        known = _words(verbatim_answer + " " + (item.get("subject") or "") + " " + (item.get("body_text") or ""))
        added = [x for x in added if len(_words(x) - known) > 1]  # restating the question / answer is not new
        flagged_without_list = isinstance(v, dict) and v.get("adds_something") is True and not v.get("new_info")
        if added or flagged_without_list:
            last_reason = f"the friendlier version added: {'; '.join(added)[:160] or 'a detail'}"
            continue
        return text, None
    return None, last_reason


def redirect_reply(item: dict, dept: str, other: str | None) -> tuple[str, list[str]]:
    """Not this office's query: point the student to the right one (its verified contact, or a placeholder)."""
    t, o = team(dept), team(other or "other")
    contact = o.get("public_contact")
    where = contact or f"[contact email of the {o['team']}]"
    body = "\n".join([greeting(item.get("from_name")), "", f"Thank you for writing to the {t['team']}.", "",
                      f"Your query is handled by the **{o['team']}**, not this office. Kindly write to them at {where} "
                      "so that it can be attended to.", "", sign_off(dept)])
    warnings = [f"Not a query for this office: suggested department {o['team']}. Check before sending."]
    if not contact:
        warnings.append(f"Fill in the contact email of the {o['team']} before sending.")
    return body, warnings


def _split_frame(body: str, dept: str) -> str:
    """The answer part of a verbatim office reply (without greeting, thank-you line and sign-off)."""
    t = team(dept)
    s = body.split("\n", 1)[1] if body.startswith("Dear ") else body
    s = s.replace(f"Thank you for writing to the {t['team']}.", "", 1)
    return s.split("\n" + (t.get("closing") or "Warm regards,"), 1)[0].strip()


def _make_expressive(item: dict, dept: str, body: str, warnings: list[str], extracted: dict, rewrite=None):
    """Swap the verbatim answer for the checked, friendlier version. The office's exact wording is kept with the
    email (shown to staff) and used whenever the friendlier version fails a check."""
    answer = _split_frame(body, dept)
    text, why = (rewrite or expressive_rewrite)(item, dept, answer)
    extracted = {**extracted, "_verbatim": body}
    if not text:
        return body, warnings + [f"Office's exact wording used: {why}."], extracted
    new_body = "\n".join([greeting(item.get("from_name")), "", text, "", sign_off(dept)])
    return new_body, warnings + ["Reworded in a friendlier tone from the office's answer; every number, date and contact "
                                 "was checked against it (the exact wording is shown below the draft)."], extracted


_SELF = {"academics_exams": r"(the )?(office of the )?controller of examinations?( \(coe\))?( office)?|(the )?coe office|"
                            r"(the )?examination department"}


def _self_reference(body: str, dept: str) -> str:
    """A reply sent BY the office must not tell the student to 'contact the Controller of Examinations'."""
    pat = _SELF.get(dept)
    if not pat:
        return body
    out = re.sub(rf"\b(contact|reach out to|write to|approach|email)\s+(?:{pat})", r"\1 us", body, flags=re.I)
    return re.sub(r"\b(contact|reach out to|write to|approach|email) us or\b", r"\1 us or", out)


def answers_the_email(item: dict, draft: str, check=None) -> bool:
    """Does an answer drawn from university documents actually address what the student asked? (A request for a
    re-test once got the attendance rule and a list of calendar dates.) If the check itself fails, keep the answer:
    a person reviews every draft anyway."""
    if check is None:
        from app.llm.llm_client import chat_json as check
    try:
        v = check([{"role": "user", "content":
                    "Does the DRAFT REPLY directly address what the student asks or requests in the EMAIL? Answering a "
                    "different question, or listing general rules and dates that do not respond to the request, is NO.\n\n"
                    f"EMAIL\nSubject: {item.get('subject') or ''}\n{(item.get('body_text') or '')[:1500]}\n\n"
                    f"DRAFT REPLY\n{draft[:2500]}"}], '{"addresses_it": true|false}', max_tokens=40)
    except Exception:
        return True
    return not (isinstance(v, dict) and v.get("addresses_it") is False)


def office_draft(item: dict, dept: str, llm=None, agent=None, rewrite=None, match: dict | None = None,
                 relevance_check=None) -> dict:
    """Belongs to this office? -> its FAQ / circular wording, a cited fallback, or a redirect. Returns draft()'s
    fields plus request_type, summary and extracted for the Mail Desk card. `match` = an already computed classify()."""
    from app.mail import faq as F
    t = team(dept)
    faqs = F.load_faq(t["faq_file"])
    secs = F.sections_for_prompt(F.load_notices(t.get("notices_dir") or ""))
    if match is None:
        match = F.classify(item.get("subject") or "", item.get("body_text") or "", faqs, secs, t["team"], llm=llm)
    extracted = dict(match["details"])
    citations: list = []
    if not match["belongs"]:
        body, warnings = redirect_reply(item, dept, match["other_department"])
        rtype = "redirect"
        extracted["suggested_department"] = team(match["other_department"] or "other")["team"]
    elif match["faq_ids"] or match["notice_keys"]:
        body, warnings = coe_reply(item, dept, match, faqs, secs)
        incomplete = any(f.staff_note for i in match["faq_ids"] for f in faqs if f.id == i)
        if incomplete:  # the office marked this answer as needing staff input: keep its exact words for staff to complete
            extracted["_verbatim"] = body
        elif t.get("reply_style") == "expressive" and (rewrite or llm is None):  # tests with a fake model pass `rewrite`
            body, warnings, extracted = _make_expressive(item, dept, body, warnings, extracted, rewrite)
        from app.mail.learning import open_conflict_faq_ids
        clash = set(match["faq_ids"]) & open_conflict_faq_ids(t["faq_file"], t.get("notices_dir") or "")
        warnings += [f"FAQ #{i} conflicts with a circular (see Conflicts in the Mail Desk): check before sending." for i in sorted(clash)]
        rtype = "office_faq" if match["faq_ids"] else "office_circular"
        labels = [f"FAQ #{i}" for i in match["faq_ids"]] + [h for k in match["notice_keys"] for kk, _, h, _ in secs if kk == k]
        extracted["matched"] = ", ".join(labels)
        # the topic the record groups by: the FAQ's own "Related to" label, or the circular section
        extracted["topic"] = "; ".join([f"FAQ #{f.id} · {f.topic.strip()}" for i in match["faq_ids"] for f in faqs if f.id == i]
                                       + [f"Circular · {h}" for k in match["notice_keys"] for kk, _, h, _ in secs if kk == k])
    elif match.get("personal_request"):
        # the student asks the office to decide or allow something (exception, make-up exam, permission...):
        # never let the AI decide; a polite holding reply with blanks for the office's decision
        tri = {"department": dept, "request_type": "appointment_or_letter", "urgency": "normal", "extracted": {}}
        body = _self_reference(holding_reply(item, tri, decision=True), dept)
        warnings = [f"A decision for the {t['team']}: the AI has not decided anything; fill in the [placeholders] before sending."]
        rtype = "office_staff_decision"
    elif not t.get("answer_from_documents"):
        # The office's replies come only from its own FAQ and circulars: a question neither covers is acknowledged,
        # and staff write the answer (general university documents gave loosely related, stretched answers).
        tri = {"department": dept, "request_type": "policy_question", "urgency": "normal", "extracted": {}}
        body = _self_reference(holding_reply(item, tri, question=True), dept)
        warnings = [f"No {t['team']} FAQ or circular answers this question: holding reply drafted. Write the answer "
                    "(or fill in the [date]) before sending."]
        rtype = "office_staff_answer"
    else:
        tri = {"department": dept, "request_type": "policy_question", "urgency": "normal", "extracted": {}}
        body, citations, warnings = policy_reply(item, tri, agent=agent)
        body = _self_reference(body, dept)
        warnings = [f"No {t['team']} FAQ or circular matches this email: check the reply carefully."] + warnings
        rtype = "office_no_match"
        checked = relevance_check is not None or llm is None  # tests with a fake model pass `relevance_check`
        if checked and not answers_the_email(item, body, check=relevance_check):
            # the documents gave an answer, but not to THIS question: better a holding reply than an irrelevant one
            tri = {"department": dept, "request_type": "appointment_or_letter", "urgency": "normal", "extracted": {}}
            body = _self_reference(holding_reply(item, tri, decision=True), dept)
            citations = []
            warnings = [f"No {t['team']} FAQ, circular or official document answers this directly: holding reply drafted, "
                        "staff must add the answer."]
            rtype = "office_staff_decision"
    if match.get("unreadable"):
        warnings.insert(0, "The AI could not read this email reliably: check it carefully.")
    return {"draft_body": body, "citations": citations, "warnings": warnings, "request_type": rtype,
            "summary": match["summary"], "extracted": extracted}


def md_to_html(md: str) -> str:
    """Small markdown -> HTML for Outlook: paragraphs, bullet lists, **bold**, _italic_, links, line breaks."""
    def inline(s: str) -> str:
        s = html.escape(s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        s = re.sub(r"(?<![\w*])_(.+?)_(?![\w*])", r"<i>\1</i>", s)
        s = re.sub(r"(https?://[^\s<]+)", r'<a href="\1">\1</a>', s)
        return s
    out, para, items = [], [], []

    def flush():
        if para:
            out.append("<p>" + "<br>".join(inline(p) for p in para) + "</p>")
            para.clear()
        if items:
            out.append("<ul>" + "".join(f"<li>{inline(i)}</li>" for i in items) + "</ul>")
            items.clear()
    for line in md.splitlines():
        s = line.rstrip()
        if not s.strip():
            flush()
        elif re.match(r"^\s*[-*•]\s+", s):
            if para:
                flush()
            items.append(re.sub(r"^\s*[-*•]\s+", "", s))
        else:
            if items:
                flush()
            para.append(s.strip())
    flush()
    return '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px">' + "\n".join(out) + "</div>"
