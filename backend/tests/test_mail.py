"""Mail Desk: triage, drafting and formatting, without a GPU or Outlook (LLM and agent are faked)."""
from app.mail import drafter
from app.mail.triage import normalise, triage


def fake_llm(result):
    return lambda *a, **k: result


def test_safety_email_never_goes_to_the_llm():
    def boom(*a, **k):
        raise AssertionError("LLM must not be called for a safety email")
    t = triage("Seniors are harassing me", "Some seniors are ragging me every night", llm=boom)
    assert t["department"] == "safety_urgent" and t["urgency"] == "high"


def test_unknown_labels_fall_back_to_safe_defaults():
    t = normalise({"department": "space_agency", "request_type": "poem", "urgency": "panic",
                   "extracted": {"room": "B-204", "device": "null", "issue": ""}})
    assert (t["department"], t["request_type"], t["urgency"]) == ("other", "other", "normal")
    assert t["extracted"] == {"room": "B-204"}


def test_bad_llm_json_still_triages():
    def broken(*a, **k):
        raise ValueError("not json")
    assert triage("hello", "Need help", llm=broken)["department"] == "other"


def test_service_request_acknowledgement_uses_extracted_details():
    tri = {"department": "hostel_housekeeping", "request_type": "service_request", "urgency": "normal",
           "extracted": {"room": "B-204, Boys Hostel B", "issue": "AC not cooling"}}
    out = drafter.draft({"id": 7, "from_name": "Karan Verma", "subject": "AC", "body_text": "AC broken"}, tri)
    body = out["draft_body"]
    assert body.startswith("Dear Karan,")
    assert "B-204, Boys Hostel B" in body and "AC not cooling" in body
    assert "BU-HSK-00007" in body and "Hostel & Housekeeping Office" in body
    assert "please reply with your hostel and room number" not in body  # room was given


def test_service_request_asks_for_missing_room():
    tri = {"department": "hostel_housekeeping", "request_type": "complaint", "urgency": "normal",
           "extracted": {"issue": "washroom not cleaned"}}
    body = drafter.draft({"id": 3, "from_name": "", "subject": "", "body_text": ""}, tri)["draft_body"]
    assert body.startswith("Dear Student,") and "your hostel and room number" in body


def test_policy_reply_numbers_citations_and_lists_sources(monkeypatch):
    def agent(q):
        return {"answer": "You need **75%** attendance [S2].", "intent": "attendance", "warnings": [],
                "citations": [{"tag": "S2", "title": "Notification for Minimum Attendance", "page": 1, "url": "https://x/n.pdf"}]}
    tri = {"department": "academics_exams", "request_type": "policy_question", "urgency": "normal", "extracted": {}}
    body, cites, _ = drafter.policy_reply({"id": 1, "from_name": "Sneha Gupta", "subject": "attendance", "body_text": "?"}, tri, agent=agent)
    assert "attendance [1]." in body
    assert "[1] Notification for Minimum Attendance, p. 1: https://x/n.pdf" in body
    assert cites and cites[0]["tag"] == "S2"


def test_email_cites_only_used_sources_and_picks_the_relevant_data_table():
    cites = [{"tag": "S1", "title": "Fee Refund Policy 26 27", "page": 1, "url": "https://x/refund.pdf"},
             {"tag": "DATA", "title": "Official eligibility criteria", "url": "https://x/elig"},
             {"tag": "DATA", "title": "Official fee structure AY 2026-27", "url": "https://x/fees"}]
    body, src = drafter._numbered_sources("Refund minus ₹1,000 [S1]. Processed in 15 working days [DATA].", cites,
                                          hint="fees_scholarships refund of my fee")
    assert src == ["[1] Fee Refund Policy 26 27, p. 1: https://x/refund.pdf", "[2] Official fee structure AY 2026-27: https://x/fees"]
    assert "eligibility" not in " ".join(src)


def test_bare_verdict_line_is_dropped_from_email():
    def agent(q):
        return {"answer": "**Meets the checked criteria**\n\nYou get a full refund [S1].", "intent": "fees", "warnings": [],
                "citations": [{"tag": "S1", "title": "Refund Policy", "page": 1, "url": "https://x/r.pdf"}]}
    tri = {"department": "fees_scholarships", "request_type": "policy_question", "urgency": "normal", "extracted": {}}
    body, _, _ = drafter.policy_reply({"id": 1, "from_name": "Arjun", "subject": "refund", "body_text": "?"}, tri, agent=agent)
    assert "Meets the checked criteria" not in body and "You get a full refund [1]." in body


def test_uncited_answer_becomes_a_holding_reply():
    def agent(q):  # an answer with no official source must not go out in the university's name
        return {"answer": "Contact the Placement Office at someone@made-up.in", "intent": "placement", "warnings": [], "citations": []}

    def chat(*a, **k):
        return "Thank you for your question. We will share details by [date]."
    tri = {"department": "placements", "request_type": "policy_question", "urgency": "low", "extracted": {}}
    item = {"id": 5, "from_name": "Chirag Duhoon", "subject": "placements", "body_text": "?"}
    import app.mail.drafter as d
    orig = d.holding_reply
    d.holding_reply = lambda i, t, chat=chat: orig(i, t, chat=chat)
    try:
        body, cites, warns = d.policy_reply(item, tri, agent=agent)
    finally:
        d.holding_reply = orig
    assert "made-up" not in body and "[date]" in body and "Placement Cell" in body
    assert cites == [] and "staff must add the answer" in warns[0]


def test_holding_reply_keeps_placeholders_and_never_crashes():
    tri = {"department": "dean_office", "request_type": "appointment_or_letter", "urgency": "normal", "extracted": {}}

    def failing_chat(*a, **k):
        raise RuntimeError("GPU busy")
    body = drafter.holding_reply({"id": 2, "from_name": "Vikram Rao", "subject": "Meeting", "body_text": "..."}, tri, chat=failing_chat)
    assert body.startswith("Dear Vikram,") and "[proposed date and time" in body and "Office of the Dean" in body


def test_markdown_to_outlook_html():
    h = drafter.md_to_html("Dear Riya,\n\n**Best of 3** = 61%\n\n- one\n- two\n\nSee https://bennett.edu.in")
    assert "<b>Best of 3</b>" in h and "<ul><li>one</li><li>two</li></ul>" in h
    assert '<a href="https://bennett.edu.in">' in h and "<script" not in drafter.md_to_html("<script>x</script>")


def test_mailbox_decides_the_department():
    assert drafter.department_for_mailbox("housekeeping@bennett.demo") == "hostel_housekeeping"
    assert drafter.department_for_mailbox("Dean.Office@Bennett.demo") == "dean_office"
    assert drafter.department_for_mailbox("someone@gmail.com") is None
    assert drafter.department_for_mailbox(None) is None


def test_safety_email_in_a_department_mailbox_still_gets_the_urgent_reply():
    tri = {"department": "hostel_housekeeping", "request_type": "safety", "urgency": "high", "safety_kind": "ragging", "extracted": {}}
    out = drafter.draft({"id": 9, "from_name": "Anonymous student", "subject": "help", "body_text": "ragging"}, tri)
    assert "urgent" in out["draft_body"].lower() and "Hostel & Housekeeping Office" in out["draft_body"]
    assert out["warnings"] and out["warnings"][0].startswith("URGENT")


def test_a_real_outlook_address_can_belong_to_a_department(monkeypatch):
    monkeypatch.setattr(drafter, "routing", lambda: {"hostel_housekeeping": {"mailbox": "housekeeping@bennett.demo",
                                                                            "aliases": ["Test.Box@outlook.com"]}})
    assert drafter.department_for_mailbox("test.box@outlook.com") == "hostel_housekeeping"
    assert drafter.department_for_mailbox("housekeeping@bennett.demo") == "hostel_housekeeping"


def test_phone_mail_app_footer_is_removed():
    from app.mail.outlook import clean_body
    body = "Hi thus is my room c2 712 ac is not working since morning.\n\nGet Outlook for iOS<https://aka.ms/o0ukef>"
    assert clean_body(body) == "Hi thus is my room c2 712 ac is not working since morning."
    assert clean_body("Fan broken in B-101\n\nSent from my iPhone") == "Fan broken in B-101"


# ---------------------------------------------------------------- CoE office mode
def _coe_fixtures(tmp_path):
    import openpyxl
    from app.mail import faq as F
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["S.No", "Student Queary", "Related to", "Auto-reply", None])
    ws.append([1, "My result shows absent", "Absent Mark in Examination",
               "Submit a query with your examination details(course code, date of exam).", None])
    ws.append([6, "How can I apply for a duplicate marksheet?", "Duplicate Marksheet", "Submit a request as per guidelines.",
               "under which section"])
    x = tmp_path / "FAQ.xlsx"
    wb.save(x)
    nd = tmp_path / "notices"
    nd.mkdir()
    (nd / "a.md").write_text("---\ntitle: Date sheet\nrelates_to: End-sem Dec 2099\nissued: ''\nvalid_until: 2099-12-24\n"
                             "after_expiry: skip\n---\n## Exam Timings\n- Shift A: 9:30AM\n\n## Examination Dates\n"
                             "From 07-12-2099 to 24-12-2099 for all batches.\n", encoding="utf-8")
    (nd / "hours.md").write_text("---\ntitle: Hours\nnot_for_replies: [Unnecessary Emails]\n---\n## Office Working Hours\n"
                                 "9 to 5.\n\n## Unnecessary Emails\nDisciplinary action.\n", encoding="utf-8")
    (nd / "old.md").write_text("---\ntitle: Old\nrelates_to: May 2020\nissued: ''\nvalid_until: 2020-05-22\nafter_expiry: skip\n"
                               "---\n## Old Rule\nGone.\n", encoding="utf-8")
    return F, str(x), str(nd)


def test_faq_excel_is_read_with_its_notes(tmp_path):
    F, x, _ = _coe_fixtures(tmp_path)
    faqs = F.load_faq(x)
    assert [f.id for f in faqs] == [1, 6] and faqs[1].staff_note == "under which section"
    assert F.needed_details(faqs[0]) == ["course_code", "exam_date"]
    assert F.load_faq(str(tmp_path / "missing.xlsx")) == []


def test_expired_circulars_are_not_offered_and_dates_are_found(tmp_path):
    F, _, nd = _coe_fixtures(tmp_path)
    notices = F.load_notices(nd)
    secs = F.sections_for_prompt(notices)
    # the 2020 circular is skipped; office-internal sections are never offered for replies
    assert [h for _, _, h, _ in secs] == ["Exam Timings", "Examination Dates", "Office Working Hours"]
    from datetime import date
    assert F.notice_exam_windows(notices[0]) == [(date(2099, 12, 7), date(2099, 12, 24))]


def test_classifier_output_is_validated(tmp_path):
    F, x, nd = _coe_fixtures(tmp_path)
    faqs, secs = F.load_faq(x), F.sections_for_prompt(F.load_notices(nd))
    m = F.normalise({"belongs": True, "faq": ["F99", "F6", "6"], "notice": ["N7", "n1"], "details": {"course_code": "null"},
                     "missing_details": ["course_code", "shoe_size"]}, faqs, secs)
    assert m["faq_ids"] == [6] and m["notice_keys"] == ["N1"] and m["details"] == {} and m["missing"] == ["course_code"]
    assert F.normalise("garbage", faqs, secs)["belongs"] is True  # unreadable -> stays with the office, flagged
    other = F.normalise({"belongs": False, "other_department": "space"}, faqs, secs)
    assert other["other_department"] == "other" and other["faq_ids"] == []


def _office(monkeypatch, F, x, nd, **extra):
    import app.mail.drafter as d
    base = d.routing()
    cfg = dict(base["academics_exams"], faq_file=x, notices_dir=nd, **extra)
    monkeypatch.setattr(d, "routing", lambda: {**base, "academics_exams": cfg})
    return d


def test_office_reply_uses_the_faq_verbatim_and_asks_for_missing_details(tmp_path, monkeypatch):
    F, x, nd = _coe_fixtures(tmp_path)
    d = _office(monkeypatch, F, x, nd)
    out = d.office_draft({"id": 1, "from_name": "Riya Sharma", "subject": "absent", "body_text": "result shows absent"},
                         "academics_exams", llm=fake_llm({"belongs": True, "faq": ["F1"], "details": {"exam_date": "12 May"}}))
    body = out["draft_body"]
    assert "Submit a query with your examination details(course code, date of exam)." in body  # verbatim
    assert "please share the course code in your reply" in body and "date of the examination" not in body
    assert body.startswith("Dear Riya,") and "With Regards," in body and out["request_type"] == "office_faq"


def test_office_quotes_circular_sections_and_staff_notes(tmp_path, monkeypatch):
    F, x, nd = _coe_fixtures(tmp_path)
    d = _office(monkeypatch, F, x, nd)
    out = d.office_draft({"id": 2, "from_name": "", "subject": "q", "body_text": "q"}, "academics_exams",
                         llm=fake_llm({"belongs": True, "faq": ["F6"], "notice": ["N1"]}))
    assert "**Exam Timings:**\n- Shift A: 9:30AM" in out["draft_body"] and "As per the examination circular (End-sem Dec 2099)" in out["draft_body"]
    assert any("under which section" in w for w in out["warnings"])


def test_not_this_office_gets_a_redirect(tmp_path, monkeypatch):
    F, x, nd = _coe_fixtures(tmp_path)
    d = _office(monkeypatch, F, x, nd)
    out = d.office_draft({"id": 3, "from_name": "Karan", "subject": "AC", "body_text": "hostel AC broken"}, "academics_exams",
                         llm=fake_llm({"belongs": False, "other_department": "hostel_housekeeping"}))
    assert "Hostel & Housekeeping Office" in out["draft_body"] and "[contact email of the Hostel & Housekeeping Office]" in out["draft_body"]
    assert out["request_type"] == "redirect" and out["extracted"]["suggested_department"] == "Hostel & Housekeeping Office"


def test_eval_scoring():
    from app.mail.eval_coe import score
    assert score("faq:2 | notice:How to Download", {"notice:how to download"}) == (True, True)
    assert score("notice:A + notice:B", {"notice:a"}) == (False, True)
    assert score("not_coe:it_helpdesk", {"faq:1"}) == (False, False)


def test_learning_counts_unedited_and_common_changes():
    from app.mail import learning
    assert learning._sentences("**Dear Riya,** thanks.\nSubmit a query with your examination details.") == \
        ["Dear Riya, thanks.", "Submit a query with your examination details."]


# ---------------------------------------------------------------- the mail record
def test_reply_time_counts_working_days_only():
    from datetime import datetime
    from app.mail.records import working_days
    fri, mon = datetime(2026, 11, 27, 12, 0), datetime(2026, 11, 30, 12, 0)  # Friday noon -> Monday noon
    assert working_days(fri, mon) == 1.0  # the weekend does not count against the 3-working-day norm
    assert working_days(mon, fri) is None and working_days(None, mon) is None


def test_topic_labels_for_the_record():
    from types import SimpleNamespace
    from app.mail.records import topic_of
    assert topic_of(SimpleNamespace(extracted={"topic": "FAQ #15 · Rechecking/Re-revaluation"}, request_type="office_faq")) \
        == "FAQ #15 · Rechecking/Re-revaluation"
    assert topic_of(SimpleNamespace(extracted={"suggested_department": "IT Helpdesk"}, request_type="redirect")) \
        == "Other department: IT Helpdesk"
    assert topic_of(SimpleNamespace(extracted={}, request_type="service_request")) == "Service request"


# ---------------------------------------------------------------- friendlier wording, same facts
_OFFICE = "Submit a query with your examination details(course code, date of exam). The Examination Department will verify and revert you."
_ITEM = {"id": 1, "from_name": "Riya", "subject": "absent", "body_text": "my result shows absent for CSET301"}


def _no_additions(*a, **k):
    return {"adds_something": False}


def test_friendly_rewrite_is_accepted_when_facts_are_unchanged():
    def chat(*a, **k):
        return ("Thanks for letting us know about your result. The good news is this can be checked: please submit a query "
                "with your examination details (course code and date of exam), and the Examination Department will verify "
                "it and get back to you. Feel free to reply with those details.")
    text, why = drafter.expressive_rewrite(_ITEM, "academics_exams", _OFFICE, chat=chat, check=_no_additions)
    assert text and why is None and "good news" in text


def test_rewrite_that_invents_a_number_or_contact_is_rejected():
    calls = []

    def chat(*a, **k):
        calls.append(k.get("temperature"))
        return "Please email results@bennett.edu.in within 7 days and we will fix it."
    text, why = drafter.expressive_rewrite(_ITEM, "academics_exams", _OFFICE, chat=chat, check=_no_additions)
    assert text is None and "results@bennett.edu.in" in why and calls == [0.2, 0.0]  # retried once, then gave up


def test_rewrite_that_adds_a_rule_is_rejected_by_the_second_check():
    def chat(*a, **k):
        return "Thanks for writing. Please submit a query with your course code and exam date; a fee applies for this."
    text, _ = drafter.expressive_rewrite(_ITEM, "academics_exams", _OFFICE, chat=chat,
                                         check=lambda *a, **k: {"adds_something": True, "what": "a fee"})
    assert text is None


def test_expressive_draft_keeps_the_exact_wording_and_falls_back(tmp_path, monkeypatch):
    F, x, nd = _coe_fixtures(tmp_path)
    d = _office(monkeypatch, F, x, nd)
    base = d.routing()
    monkeypatch.setattr(d, "routing", lambda: {**base, "academics_exams": {**base["academics_exams"], "reply_style": "expressive"}})
    llm = fake_llm({"belongs": True, "faq": ["F1"]})
    ok = d.office_draft(_ITEM, "academics_exams", llm=llm, rewrite=lambda *a: ("Thanks for writing! Please share the course code.", None))
    assert "Thanks for writing!" in ok["draft_body"] and ok["draft_body"].startswith("Dear Riya,") and "With Regards," in ok["draft_body"]
    assert "Submit a query" in ok["extracted"]["_verbatim"] and any("friendlier tone" in w for w in ok["warnings"])
    bad = d.office_draft(_ITEM, "academics_exams", llm=llm, rewrite=lambda *a: (None, "the friendlier version changed or added a detail"))
    assert "Submit a query with your examination details" in bad["draft_body"]  # the office's exact words
    assert any("exact wording used" in w for w in bad["warnings"])


# ---------------------------------------------------------------- learning from corrections
def test_corrections_are_remembered_and_shown_for_similar_emails(tmp_path):
    F, x, nd = _coe_fixtures(tmp_path)
    store = str(tmp_path / "learned.yaml")
    F.add_learned("bonafide", "I need a bonafide certificate for my bank loan", "faq:6", "staff", path=store)
    F.add_learned("bonafide", "I need a bonafide certificate for my bank loan", "faq:6", "staff", path=store)  # no duplicate
    import app.mail.faq as FF
    orig = FF.LEARNED
    FF.LEARNED = store
    try:
        FF._load_learned.cache_clear()
        ex = F.similar_examples("certificate", "can I get a bonafide certificate for loan?")
        assert len(F.load_learned(store)) == 1 and ex and ex[0]["label"] == "faq:6"
        assert F.similar_examples("hostel", "my AC is broken") == []
        faqs, secs = F.load_faq(x), F.sections_for_prompt(F.load_notices(nd))
        seen = []

        def llm(msgs, schema, **k):
            seen.append(msgs[0]["content"])
            return {"belongs": True, "faq": ["F6"]}
        F.classify("certificate", "can I get a bonafide certificate for loan?", faqs, secs, "CoE", llm=llm)
        assert 'PAST EMAILS' in seen[0] and 'faq ["F6"]' in seen[0]
    finally:
        FF.LEARNED = orig


def test_staff_correction_labels_become_matches(tmp_path):
    F, x, nd = _coe_fixtures(tmp_path)
    faqs, secs = F.load_faq(x), F.sections_for_prompt(F.load_notices(nd))
    assert F.match_from_label("faq:6", faqs, secs)["faq_ids"] == [6]
    assert F.match_from_label("notice:Exam Timings", faqs, secs)["notice_keys"] == ["N1"]
    m = F.match_from_label("not_coe:it_helpdesk", faqs, secs)
    assert m["belongs"] is False and m["other_department"] == "it_helpdesk"
    assert F.match_from_label("none", faqs, secs)["faq_ids"] == []
    import pytest
    with pytest.raises(ValueError):
        F.match_from_label("faq:999", faqs, secs)


def test_courtesy_is_not_counted_as_new_information():
    def chat(*a, **k):
        return "Your question has been noted. Please submit a query with your course code and date of exam. We are happy to help."
    check = lambda *a, **k: {"new_info": ["Your question has been noted", "We are happy to help", "Let us know if you need help"]}
    text, why = drafter.expressive_rewrite(_ITEM, "academics_exams", _OFFICE, chat=chat, check=check)
    assert text and why is None
    check2 = lambda *a, **k: {"new_info": ["We are happy to help", "check the university portal"]}
    assert drafter.expressive_rewrite(_ITEM, "academics_exams", _OFFICE, chat=chat, check=check2)[0] is None


def test_office_reply_does_not_send_students_to_itself():
    s = drafter._self_reference("You should contact the Controller of Examinations or your School Office. "
                                "Please reach out to the CoE office.", "academics_exams")
    assert s == "You should contact us or your School Office. Please reach out to us."
    assert drafter._self_reference("Contact the Hostel office.", "academics_exams") == "Contact the Hostel office."


def test_personal_requests_are_left_to_staff(tmp_path, monkeypatch):
    F, x, nd = _coe_fixtures(tmp_path)
    d = _office(monkeypatch, F, x, nd)
    held = []
    monkeypatch.setattr(d, "holding_reply",
                        lambda item, tri, chat=None, decision=False: held.append(decision) or "Dear Riya,\n\nWe will decide by [date].")
    out = d.office_draft(_ITEM, "academics_exams", llm=fake_llm({"belongs": True, "faq": [], "notice": [],
                                                                 "request_kind": "personal_request"}))
    assert out["request_type"] == "office_staff_decision" and held == [True] and "[date]" in out["draft_body"]
    assert "has not decided anything" in out["warnings"][0]


def test_decision_holding_reply_has_one_clean_blank_and_no_meeting():
    def chat(*a, **k):  # what the model did wrong in testing: a Dean meeting and nested brackets
        return "We acknowledge your request for a re-test. [The Dean will be available to meet you on [proposed date and time]]."
    tri = {"department": "academics_exams", "request_type": "appointment_or_letter", "urgency": "normal", "extracted": {}}
    body = drafter.holding_reply({"id": 1, "from_name": "Riya", "subject": "re-test", "body_text": "re-test please"}, tri,
                                 chat=chat, decision=True)
    assert "Dean will be available" not in body and body.count("[") == 1 and drafter.DECISION_LINE in body
    assert "We acknowledge your request for a re-test." in body


def test_irrelevant_document_answer_becomes_a_holding_reply(tmp_path, monkeypatch):
    F, x, nd = _coe_fixtures(tmp_path)
    d = _office(monkeypatch, F, x, nd, answer_from_documents=True)
    monkeypatch.setattr(d, "holding_reply", lambda item, tri, chat=None, decision=False: "Dear Riya,\n\nWe will review it. "
                        + d.DECISION_LINE)

    def agent(q):  # answers a different question (what happened in testing: a re-test request got the attendance rule)
        return {"answer": "The minimum attendance is 75% [S1].", "intent": "attendance", "warnings": [],
                "citations": [{"tag": "S1", "title": "Attendance notification", "page": 1, "url": "https://x/a.pdf"}]}
    out = d.office_draft(_ITEM, "academics_exams", llm=fake_llm({"belongs": True, "request_kind": "question"}), agent=agent,
                         relevance_check=lambda *a, **k: {"addresses_it": False})
    assert out["request_type"] == "office_staff_decision" and "75%" not in out["draft_body"] and out["citations"] == []
    kept = d.office_draft(_ITEM, "academics_exams", llm=fake_llm({"belongs": True, "request_kind": "question"}), agent=agent,
                          relevance_check=lambda *a, **k: {"addresses_it": True})
    assert kept["request_type"] == "office_no_match" and "75%" in kept["draft_body"]


def test_office_question_without_faq_gets_holding_reply_not_documents(tmp_path, monkeypatch):
    """A CoE question no FAQ / circular answers: no answer from general documents (they gave stretched answers)."""
    F, x, nd = _coe_fixtures(tmp_path)
    d = _office(monkeypatch, F, x, nd)
    real_holding = d.holding_reply
    monkeypatch.setattr(d, "holding_reply", lambda item, tri, chat=None, decision=False, question=False:
                        real_holding(item, tri, chat=lambda *a, **k: "Thanks, we will look into it.", question=question))
    called = []
    out = d.office_draft(_ITEM, "academics_exams", llm=fake_llm({"belongs": True, "request_kind": "question"}),
                         agent=lambda q: called.append(q) or {})
    assert called == [] and out["request_type"] == "office_staff_answer" and out["citations"] == []
    chat = lambda *a, **k: "Thank you for your question about evaluation. Our office will look into it. Contact us on [phone]."  # noqa: E731
    assert d.ANSWER_LINE in out["draft_body"]
    body = real_holding({"from_name": "Riya", "subject": "q", "body_text": "q"}, {"department": "academics_exams"},
                           chat=chat, question=True)
    assert body.count("[") == 1 and d.ANSWER_LINE in body and d.DECISION_LINE not in body


def test_run_log_writes_one_line_per_step_and_repeated_errors_once(tmp_path, monkeypatch):
    from app.config import get_settings
    from app.mail import runlog
    monkeypatch.setattr(get_settings(), "mail_log_dir", str(tmp_path))
    monkeypatch.setattr(runlog, "_last_error", None)
    runlog.log("RECEIVED", '"Admit card" from A Student', 7)
    for _ in range(3):
        runlog.error_once("Outlook check", "network down")
    runlog.recovered("Outlook check")
    lines = next(tmp_path.glob("mail-*.log")).read_text(encoding="utf-8").splitlines()
    assert "#7" in lines[0] and "RECEIVED" in lines[0]
    assert sum("network down" in x for x in lines) == 1
    assert "working again" in lines[-1]


def test_run_log_never_breaks_drafting_when_folder_is_unwritable(monkeypatch, tmp_path):
    from app.config import get_settings
    from app.mail import runlog
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setattr(get_settings(), "mail_log_dir", str(blocker / "sub"))
    runlog.log("DRAFTED", "in 3 s", 1)  # no exception


def test_mail_only_every_email_in_the_mailbox_is_the_offices(monkeypatch):
    from app.config import get_settings
    from app.mail import drafter
    monkeypatch.setattr(get_settings(), "mail_only_office", "")
    assert drafter.department_for_mailbox("coeoffice@bennett.edu.in") is None
    monkeypatch.setattr(get_settings(), "mail_only_office", "academics_exams")
    assert drafter.department_for_mailbox("coeoffice@bennett.edu.in") == "academics_exams"
    assert drafter.department_for_mailbox(None) == "academics_exams"
    assert drafter.department_for_mailbox("housekeeping@bennett.demo") == "hostel_housekeeping"  # a known mailbox keeps its own


def test_mail_only_guard_blocks_everything_but_mail(monkeypatch):
    import asyncio
    from app import main
    monkeypatch.setattr(main, "_MAIL_ONLY", True)

    class Req:
        def __init__(self, path):
            self.url = type("U", (), {"path": path})()

    async def nxt(_):
        return "passed"
    run = lambda p: asyncio.run(main.mail_only_guard(Req(p), nxt))
    assert run("/api/chat").status_code == 404 and run("/api/admin/conflicts").status_code == 404
    assert run("/api/mail/faq") == "passed" and run("/api/auth/login") == "passed" and run("/api/me") == "passed"
    assert run("/mail") == "passed"  # the website itself


def test_drafts_end_with_the_office_signature_only():
    from app.mail import drafter
    assert "BENNETT ONE" not in drafter.sign_off("academics_exams")
    assert drafter.sign_off("academics_exams").rstrip().endswith("(Mon–Fri, 9:00 AM–5:30 PM)")


def test_login_locks_after_five_wrong_passwords():
    from app import main as M
    M._LOGIN_FAILS.clear()
    for _ in range(5):
        assert not M._login_blocked("coe@x.in", "1.2.3.4")
        M._login_failed("coe@x.in", "1.2.3.4")
    assert M._login_blocked("coe@x.in", "1.2.3.4")          # this account is locked for 15 minutes
    assert not M._login_blocked("admin@x.in", "5.6.7.8")    # others are not
    M._LOGIN_FAILS.clear()


def test_setup_page_open_to_office_login_only_in_mail_only(monkeypatch):
    import pytest
    from fastapi import HTTPException
    from app import main as M
    staff, admin, student = (type("U", (), {"role": r})() for r in ("staff", "admin", "student"))
    monkeypatch.setattr(M, "_MAIL_ONLY", True)
    assert M.require_setup(staff) is staff and M.require_setup(admin) is admin
    with pytest.raises(HTTPException):
        M.require_setup(student)
    monkeypatch.setattr(M, "_MAIL_ONLY", False)
    with pytest.raises(HTTPException):
        M.require_setup(staff)
