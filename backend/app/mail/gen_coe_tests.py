"""Generate a large synthetic test set for the CoE mailbox (labels known by construction).

    uv run python -m app.mail.gen_coe_tests          # writes data/coe/eval/generated.yaml (~290 emails)

Every email is written by the LLM from ONE known source (an FAQ row, a circular section, another department's topic,
or a CoE request no FAQ covers), so its correct answer is known. Each email gets a split: "dev" (may be used to tune
and to learn from) or "test" (held out: only for measuring). Synthetic emails written by the same model family are
easier than real ones; real past CoE emails remain the gold standard (eval_coe --set real).
"""
from __future__ import annotations

import hashlib
import json
import random
import re

import yaml

from app.config import REPO_ROOT
from app.mail import drafter, faq as F

OUT = REPO_ROOT / "data" / "coe" / "eval" / "generated.yaml"
STYLES = {
    "formal": "formal and polite, full sentences, 'Respected Sir/Madam'",
    "casual": "casual and short, lowercase, a couple of spelling mistakes, no greeting",
    "hinglish": "Hinglish (Hindi words in Latin script mixed with English), informal",
    "oneliner": "a single short line, like a quick question from a phone",
    "detailed": "longer, with personal context (programme, semester) and an enrollment number like E22CSEU0xxx, slightly worried",
}
OTHER = {
    "hostel_housekeeping": ["AC or fan not working in hostel room", "room cleaning not done", "hostel room change request",
                            "mess food quality complaint", "water leakage in washroom"],
    "fees_scholarships": ["fee payment receipt not generated", "refund after withdrawing admission", "scholarship amount not credited",
                          "late fee fine waiver", "hostel fee installment"],
    "it_helpdesk": ["ERP/CAMU password reset", "campus Wi-Fi not connecting", "university email account locked",
                    "ID card not working at the gate", "Microsoft Teams licence not activated"],
    "admissions": ["eligibility for B.Tech admission with marks", "admission last date", "documents required for admission",
                   "lateral entry admission process", "change of programme before joining"],
    "placements": ["which companies are coming for placements", "internship NOC from placement cell", "placement eligibility criteria",
                   "resume review session dates"],
    "dean_office": ["meeting request with the Dean to present a project", "permission to organise a club event",
                    "letter of support from the Dean"],
    "faculty": ["recommendation letter request from a professor", "request to join a professor's research project",
                "doubt about an assignment deadline"],
}
NO_FAQ = ["missed an exam because of hospitalisation, has a medical certificate, wants a make-up exam",
          "wants the exam date changed because of a family wedding", "attendance shortage, asking for condonation to sit the exam",
          "complaint about an invigilator's rude behaviour during the exam", "needs a scribe / extra time because of a fractured hand",
          "asks for a photocopy of the evaluated answer sheet", "asks for grace marks to pass one subject",
          "two exams scheduled at the same time (clash) in the date sheet", "wants to change the exam centre/room",
          "asks how many marks were deducted in a UFM case and the exact penalty", "lost the answer booklet number slip, worried",
          "requests a certificate of exam attendance for a visa interview", "asks whether a re-exam is possible after a power cut "
          "during an online exam", "asks the CoE to share topper list / rank of the batch", "complains that the question paper "
          "had questions from outside the syllabus and asks for re-test", "asks for internal-assessment re-test after missing a quiz",
          "asks whether a backlog paper can be taken in the same slot as a regular paper", "wants to withdraw from a supplementary "
          "registration and get the fee back", "asks for permission to use a laptop during an open-book exam",
          "asks for the result of a friend"]
# answers that are equally right for each other (asked in different words they mean the same thing)
ALT = [{4, 19, 20}, {16, 25}, {12, 15}, {9, 18}, {7, 8}, {30, 14}]
NOTICE_ALT = [{"reporting time", "exam timings"}, {"permitted items", "prohibited items", "faq:37"},
              {"how to download the admit card", "faq:2"}, {"office working hours", "coe office contact"},
              {"download deadline and duplicate admit card", "duplicate admit card fee"},
              {"paper missing on the admit card", "faq:3"}, {"timelines", "registration after the deadline"},
              {"unfair means", "faq:27"}]


def _alts_faq(i: int) -> str:
    for g in ALT:
        if i in g:
            return " | ".join(f"faq:{x}" for x in sorted(g))
    return f"faq:{i}"


def _alts_notice(h: str) -> str:
    h = h.lower()
    for g in NOTICE_ALT:
        if h in g:
            return " | ".join(x if x.startswith("faq:") else f"notice:{x}" for x in sorted(g))
    return f"notice:{h}"


def _gen(chat, instruction: str, n: int, styles: list[str]) -> list[dict]:
    if n <= 0:
        return []
    want = "\n".join(f"{i + 1}. style: {STYLES[s]}" for i, s in enumerate(styles[:n]))
    prompt = (f"Write {n} different, realistic emails that students at Bennett University (India) might send to the "
              f"Controller of Examinations office.\n{instruction}\nOne email per style:\n{want}\n"
              "Use varied Indian student names, or none. Do not answer the question. Return ONLY JSON: "
              '{"emails": [{"subject": "...", "body": "..."}]}')
    for _ in range(3):
        try:
            out = chat([{"role": "user", "content": prompt}], temperature=0.9, max_tokens=1600)
            data = json.loads(re.search(r"\{.*\}", out, re.S).group(0))
            emails = [e for e in data.get("emails", []) if isinstance(e, dict) and e.get("body")]
            if emails:
                return [{"subject": str(e.get("subject") or "")[:150], "body": str(e["body"])[:1500],
                         "style": styles[i] if i < len(styles) else "mixed"} for i, e in enumerate(emails[:n])]
        except Exception:
            continue
    return []


def _split(key: str) -> str:
    return "dev" if int(hashlib.md5(key.encode()).hexdigest(), 16) % 2 == 0 else "test"


def main(out=None, seed: int = 7, per_faq: int = 5, n_multi: int = 15, fresh: bool = False) -> None:
    """fresh=True: a new, fully held-out set (all split=test) with a different seed and wording."""
    from app.llm.llm_client import chat
    random.seed(seed)
    out = out or OUT
    t = drafter.team("academics_exams")
    faqs = F.load_faq(t["faq_file"])
    secs = F.sections_for_prompt(F.load_notices(t["notices_dir"]))
    cases: list[dict] = []

    def add(emails, expected, source):
        for e in emails:
            key = f"{source}|{e['style']}|{e['subject']}|{e['body'][:60]}"
            cases.append({**e, "expected": expected, "source": source, "split": _split(key)})

    styles = list(STYLES)
    for f in faqs:
        add(_gen(chat, f"Each email asks about this (in its own words): {f.question}  [topic: {f.topic}]", per_faq,
                 random.sample(styles, per_faq) if fresh else styles),
            _alts_faq(f.id), f"faq:{f.id}")
        print(f"FAQ {f.id}: {len(cases)} emails so far", flush=True)
    natural = {"exam timings", "reporting time", "permitted items", "prohibited items", "exam duration and marks",
               "examination dates", "leaving the hall", "washroom use", "late entry not permitted", "mandatory documents",
               "how to download the admit card", "duplicate admit card fee", "download deadline and duplicate admit card",
               "photo id required", "photograph on the admit card", "paper missing on the admit card",
               "credit limit for supplementary examinations", "registration after the deadline", "missed supplementary examination",
               "office working hours", "reply time", "coe office contact", "changes to the date sheet", "unfair means"}
    for k, n, h, txt in secs:
        many = h.lower() in natural
        add(_gen(chat, f"Each email asks something answered by this rule of the {n.relates_to or n.title} (do not quote it):\n"
                 f"{h}: {txt[:600]}", (1 if fresh else 2) if many else (0 if fresh else 1), random.sample(styles, 2)), _alts_notice(h), f"notice:{h}")
    print(f"circulars done: {len(cases)}", flush=True)
    for dept, topics in OTHER.items():
        for tp in topics:
            add(_gen(chat, f"Each email is really about: {tp} (a matter for another office, but the student wrote to the CoE).",
                     1, random.sample(styles, 1)), f"not_coe:{dept}", f"not_coe:{dept}")
    print(f"other departments done: {len(cases)}", flush=True)
    for tp in NO_FAQ:
        add(_gen(chat, f"Each email is about: {tp}.", 1, random.sample(styles, 1)), "none", "none")
    print(f"no-FAQ cases done: {len(cases)}", flush=True)
    pool = [(f"faq:{f.id}", f.question, _alts_faq(f.id)) for f in faqs] + \
           [(f"notice:{h}", f"{h}: {txt[:200]}", _alts_notice(h)) for _, _, h, txt in secs if h.lower() in natural]
    for _ in range(n_multi):
        a, b = random.sample(pool, 2)
        add(_gen(chat, f"Each email asks TWO different things in one email: (1) {a[1]} and (2) {b[1]}", 1, ["formal"]),
            f"{a[2]} + {b[2]}", f"multi:{a[0]}+{b[0]}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    header = ("# GENERATED synthetic CoE test emails (labels known by construction). split: dev = may be used to tune / learn;\n"
              "# test = held out, only for measuring. Real past CoE emails are the gold standard.\n")
    if fresh:
        for c in cases:
            c["split"] = "test"
        header = "# FRESH held-out set (new seed, written after the system was tuned): measure only.\n" + header
    out.write_text(header + yaml.safe_dump({"emails": cases}, allow_unicode=True, sort_keys=False, width=140), encoding="utf-8")
    print(f"wrote {len(cases)} emails to {out} ({sum(c['split'] == 'dev' for c in cases)} dev / "
          f"{sum(c['split'] == 'test' for c in cases)} test)")


if __name__ == "__main__":
    import sys
    if "--fresh" in sys.argv:  # a new held-out set: 2 emails per FAQ, 1 per common circular question, fewer extras
        seed = int(sys.argv[sys.argv.index("--seed") + 1]) if "--seed" in sys.argv else 2026
        name = "fresh.yaml" if seed == 2026 else f"fresh_{seed}.yaml"
        main(out=OUT.parent / name, seed=seed, per_faq=2, n_multi=6, fresh=True)
    else:
        main()
