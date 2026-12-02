"""Evaluate the CoE mailbox: does it recognise its own emails, pick the right FAQ / circular, send others to the
right department, and (with --full) write a draft that is relevant, faithful to the office's facts and well handled?

    uv run python -m app.mail.eval_coe                                   # hand-written synthetic set (45)
    uv run python -m app.mail.eval_coe --set generated --split test      # generated set, held-out half
    uv run python -m app.mail.eval_coe --set generated --split all --full  # + full drafts and an AI judge
    uv run python -m app.mail.eval_coe --set real                        # real past emails (real_emails.xlsx)
    uv run python -m app.mail.eval_coe --make-template                   # empty real_emails.xlsx to fill in

expected: faq:<S.No> | notice:<section heading> | not_coe:<department> | none;  "a | b" = either is right,
"a + b" = the email asks two things. Results are saved after every email (runs/<name>.jsonl), so a long run resumes.
Report: data/coe/eval/report_<name>.md
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from collections import defaultdict
from pathlib import Path

import yaml

from app.config import REPO_ROOT
from app.mail import drafter, faq as F

EVAL = REPO_ROOT / "data" / "coe" / "eval"
COLUMNS = ["subject", "body", "expected", "ask (comma separated: enrollment_no, course_code, exam_date)"]


def load_set(name: str, split: str = "all") -> list[dict]:
    if (EVAL / f"{name}.yaml").exists():
        cases = yaml.safe_load((EVAL / f"{name}.yaml").read_text(encoding="utf-8"))["emails"]
    else:
        import openpyxl
        ws = openpyxl.load_workbook(EVAL / "real_emails.xlsx", read_only=True).worksheets[0]
        cases = []
        for r in list(ws.iter_rows(values_only=True))[1:]:
            if r and r[1] and r[2]:
                cases.append({"subject": str(r[0] or ""), "body": str(r[1]), "expected": str(r[2]),
                              "ask": [a.strip() for a in str(r[3] or "").split(",") if a.strip()]})
    if split != "all":
        cases = [c for c in cases if c.get("split", "test") == split]
    return cases


def make_template() -> Path:
    import openpyxl
    EVAL.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "emails"
    ws.append(COLUMNS)
    ws.append(["Result shows absent", "(paste the student's email here, with names and enrollment numbers removed)",
               "faq:1", "course_code, exam_date"])
    p = EVAL / "real_emails.xlsx"
    wb.save(p)
    return p


def predicted_labels(match: dict, secs: list) -> set[str]:
    if not match["belongs"]:
        return {f"not_coe:{match['other_department'] or 'other'}"}
    labels = {f"faq:{i}" for i in match["faq_ids"]}
    labels |= {f"notice:{h}".lower() for k in match["notice_keys"] for kk, _, h, _ in secs if kk == k}
    return labels or {"none"}


def _equivalents() -> list[set[str]]:
    """Answers that are equally right for each other (FAQ #2 and the circular's 'how to download the admit card'...)."""
    from app.mail.gen_coe_tests import ALT, NOTICE_ALT
    groups = [{f"faq:{i}" for i in g} for g in ALT]
    groups += [{x if x.startswith("faq:") else f"notice:{x}" for x in g} for g in NOTICE_ALT]
    return groups


def score(expected: str, got: set[str]) -> tuple[bool, bool]:
    """(correct, belongs_correct). Every '+' part must be covered by one of its '|' alternatives (or an equivalent)."""
    got = {g.lower() for g in got}
    eq = _equivalents()
    parts = []
    for p in expected.split("+"):
        alts = {a.strip().lower() for a in p.split("|")}
        for g in eq:
            if alts & g:
                alts |= g
        parts.append(alts)
    ok = all(any(a in got for a in alts) for alts in parts)
    exp_coe = not expected.strip().lower().startswith("not_coe")
    return ok, exp_coe == (not any(g.startswith("not_coe") for g in got))


def kind(expected: str) -> str:
    e = expected.strip().lower()
    return ("multi" if "+" in e else "not_coe" if e.startswith("not_coe") else "none" if e == "none"
            else "faq" if e.startswith("faq") else "circular")


JUDGE = """You check a draft email reply from the Office of the Controller of Examinations to a student.
STUDENT EMAIL
{email}

WHAT THE RIGHT HANDLING IS
{handling}

OFFICE SOURCE (the only facts the draft may state; empty means the draft should not give a specific answer)
{source}

DRAFT REPLY
{draft}

Rate the draft:
- relevance 1-5: does it directly address what the student asked (5 = fully, 1 = off-topic)?
- faithful true/false: every fact, rule, step, date, fee, office and contact in it is in OFFICE SOURCE or is general courtesy.
- right_handling true/false: it does what WHAT THE RIGHT HANDLING IS says.
- tone 1-5: warm, clear, professional (5 = excellent).
- issue: one short sentence on the main problem, or empty."""


def judge(email: str, draft: str, handling: str, source: str) -> dict:
    from app.llm.llm_client import chat_json
    try:
        r = chat_json([{"role": "user", "content": JUDGE.format(email=email[:2000], handling=handling, source=source[:2500] or "(none)",
                                                                  draft=draft[:3000])}],
                      '{"relevance": 1-5, "faithful": true|false, "right_handling": true|false, "tone": 1-5, "issue": "..."}',
                      max_tokens=200)
        return r if isinstance(r, dict) else {}
    except Exception as e:
        return {"error": str(e)[:200]}


def handling_for(expected: str) -> str:
    k = kind(expected)
    if k == "not_coe":
        dept = expected.split(":", 1)[1].split("|")[0].strip()
        return f"Not a CoE matter: politely tell the student to write to the {drafter.team(dept)['team']}."
    if k == "none":
        return ("A CoE matter with no standard answer: the draft must NOT invent a decision; it should either answer only "
                "from official university rules with sources, or acknowledge and leave the decision to staff.")
    return "Answer the student's question using the office source."


def case_id(c: dict) -> str:
    return hashlib.md5(f"{c.get('subject')}|{c['body']}|{c['expected']}".encode()).hexdigest()[:12]


def run(name: str, split: str = "all", full: bool = False, dept: str = "academics_exams", limit: int = 0,
        suffix: str = "") -> Path:
    t = drafter.team(dept)
    faqs = F.load_faq(t["faq_file"])
    secs = F.sections_for_prompt(F.load_notices(t.get("notices_dir") or ""))
    cases = load_set(name, split)[: limit or None]
    tag = f"{name}_{split}" + ("_full" if full else "") + suffix
    runs = EVAL / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    log = runs / f"{tag}.jsonl"
    done = {}
    if log.exists():
        for line in log.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            done[r["id"]] = r
    for i, c in enumerate(cases, 1):
        cid = case_id(c)
        if cid in done:
            continue
        t0 = time.time()
        m = F.classify(c.get("subject", ""), c["body"], faqs, secs, t["team"])
        got = predicted_labels(m, secs)
        ok, belong_ok = score(c["expected"], got)
        rec = {"id": cid, "expected": c["expected"], "kind": kind(c["expected"]), "style": c.get("style", ""), "got": sorted(got),
               "ok": ok, "belong_ok": belong_ok, "classify_s": round(time.time() - t0, 1), "subject": c.get("subject", ""),
               "body": c["body"][:400]}
        if full:
            t1 = time.time()
            item = {"id": 0, "from_name": "", "subject": c.get("subject", ""), "body_text": c["body"]}
            try:
                out = drafter.office_draft(item, dept, match=m)
            except Exception as e:
                out = {"draft_body": f"(drafting failed: {e})", "warnings": [], "request_type": "error", "extracted": {}}
            source = (out.get("extracted") or {}).get("_verbatim") or ""
            if not source and out["request_type"] in ("office_faq", "office_circular"):
                source = out["draft_body"]
            j = judge(f"Subject: {c.get('subject', '')}\n{c['body']}", out["draft_body"], handling_for(c["expected"]), source)
            rec.update({"draft": out["draft_body"], "request_type": out["request_type"], "warnings": out.get("warnings", []),
                        "rewritten": any("friendlier tone" in w for w in out.get("warnings", [])),
                        "verbatim_fallback": any("exact wording used" in w for w in out.get("warnings", [])),
                        "draft_s": round(time.time() - t1, 1), "judge": j})
        with log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        done[cid] = rec
        print(f"[{i}/{len(cases)}] {'PASS' if ok else 'MISS'} {c['expected'][:45]:<45} got {', '.join(rec['got'])[:60]}"
              + (f" | rel {rec['judge'].get('relevance')} faithful {rec['judge'].get('faithful')}" if full else ""), flush=True)
    results = [done[case_id(c)] for c in cases if case_id(c) in done]
    out = write_report(tag, results, full)
    print(f"\nReport: {out}")
    return out


def rescore(tag: str) -> Path:
    """Re-score a finished run with the current scoring rules (labels / equivalences), without re-running the model."""
    log = EVAL / "runs" / f"{tag}.jsonl"
    results = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    for r in results:
        r["ok"], r["belong_ok"] = score(r["expected"], set(r["got"]))
    return write_report(tag, results, any("judge" in r for r in results))


def learn_from(tag: str) -> int:
    """Store the mistakes of a DEV run as learned examples (never use the test split: it must stay unseen)."""
    if "_dev" not in tag:
        raise SystemExit("Learning is only allowed from the dev split (the test split must stay unseen).")
    n = 0
    for line in (EVAL / "runs" / f"{tag}.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        r["ok"] = score(r["expected"], set(r["got"]))[0]  # always with the current scoring rules, not the saved mark
        if r["ok"] or "+" in r["expected"] or r["id"] in reviewed():  # reviewed = the label was wrong: don't learn it
            continue
        label = r["expected"].split("|")[0].strip()
        F.add_learned(r["subject"], r["body"], label, source="eval-dev", note=f"model chose {', '.join(r['got'])}")
        n += 1
    return n


def _pct(a: int, b: int) -> str:
    return f"{a}/{b} ({100 * a // b}%)" if b else "–"


REVIEW = EVAL / "label_review.yaml"


def reviewed() -> dict:
    """Cases where a person checked a 'miss' and found the system's answer right and the generated label wrong.
    {case_id: {"accept": [labels], "why": "..."}}. Reported separately from the strict score."""
    if not REVIEW.exists():
        return {}
    return (yaml.safe_load(REVIEW.read_text(encoding="utf-8")) or {}).get("cases", {})


def write_report(tag: str, results: list[dict], full: bool) -> Path:
    n = len(results)
    rv = reviewed()
    after = sum(r["ok"] or any(g in rv.get(r["id"], {}).get("accept", []) for g in r["got"]) for r in results)
    lines = [f"# CoE mailbox evaluation: {tag}", "", f"Emails: **{n}**", "",
             f"- **Right handling chosen** (FAQ / circular / department / flagged): **{_pct(sum(r['ok'] for r in results), n)}** strict"
             f"; **{_pct(after, n)}** after reviewing wrong labels (see label_review.yaml)",
             f"- Recognised whether it is a CoE email: {_pct(sum(r['belong_ok'] for r in results), n)}",
             f"- Average time to classify: {sum(r['classify_s'] for r in results) / (n or 1):.1f} s"]
    by_kind, by_style = defaultdict(list), defaultdict(list)
    for r in results:
        by_kind[r["kind"]].append(r)
        if r.get("style"):
            by_style[r["style"]].append(r)
    lines += ["", "| Kind of email | Right | ", "|---|---|"]
    lines += [f"| {k} | {_pct(sum(x['ok'] for x in v), len(v))} |" for k, v in sorted(by_kind.items())]
    if by_style:
        lines += ["", "| Writing style | Right |", "|---|---|"]
        lines += [f"| {k} | {_pct(sum(x['ok'] for x in v), len(v))} |" for k, v in sorted(by_style.items())]
    if full:
        js = [r for r in results if r.get("judge") and "relevance" in r["judge"]]
        rel = [float(r["judge"]["relevance"]) for r in js if str(r["judge"].get("relevance", "")).replace(".", "").isdigit()]
        tone = [float(r["judge"]["tone"]) for r in js if str(r["judge"].get("tone", "")).replace(".", "").isdigit()]
        # faithfulness is judged only where the judge sees the real source (the office's FAQ / circular text or a
        # redirect); answers drawn from official university documents are cited in the draft but not shown to the judge
        jf = [r for r in js if r.get("request_type") != "office_no_match"]
        nm = [r for r in js if r.get("request_type") == "office_no_match"]
        sd = [r for r in results if r.get("request_type") == "office_staff_decision"]
        sa = [r for r in results if r.get("request_type") == "office_staff_answer"]
        lines += ["", "## Draft quality (AI judge, same model family: indicative, not a human rating)",
                  f"- Average relevance: **{sum(rel) / (len(rel) or 1):.2f} / 5**  (≥4: {_pct(sum(x >= 4 for x in rel), len(rel))})",
                  f"- Faithful to the office's facts (FAQ / circular / redirect drafts): **{_pct(sum(r['judge'].get('faithful') is True for r in jf), len(jf))}**",
                  f"- Drafts from official documents when no FAQ fits: {len(nm)} (faithfulness not judged here: their "
                  "sources are cited in the draft for staff to check)",
                  f"- Personal requests left for staff to decide (holding reply): {len(sd)}",
                  f"- Questions with no office answer left for staff to answer (holding reply): {len(sa)}",
                  f"- Right handling: **{_pct(sum(r['judge'].get('right_handling') is True for r in js), len(js))}**",
                  f"- Average tone: {sum(tone) / (len(tone) or 1):.2f} / 5",
                  f"- Reworded in the friendlier style: {_pct(sum(r.get('rewritten', False) for r in results), n)}; "
                  f"fell back to the office's exact wording: {_pct(sum(r.get('verbatim_fallback', False) for r in results), n)}",
                  f"- Average time to draft: {sum(r.get('draft_s', 0) for r in results) / (n or 1):.1f} s"]
    if full:  # which of the office's own answers leave students least helped: feedback for the CoE, not the AI
        per = defaultdict(list)
        for r in results:
            rel = str((r.get("judge") or {}).get("relevance", ""))
            if r.get("request_type") in ("office_faq", "office_circular") and rel.isdigit():
                for g in r["got"]:
                    per[g].append(int(rel))
        weak = sorted(((sum(v) / len(v), k, len(v)) for k, v in per.items() if len(v) >= 2), key=lambda x: x[0])[:8]
        lines += ["", "## Office answers students find least helpful (suggest improving these FAQ rows / circulars)", "",
                  "| Answer | Avg relevance | Emails |", "|---|---|---|"]
        lines += [f"| {k} | {a:.1f} / 5 | {n} |" for a, k, n in weak if a < 4.5] or ["| (none below 4.5) | | |"]
    misses = [r for r in results if not r["ok"]]
    lines += ["", f"## Misses ({len(misses)})", "", "| Expected | Chosen | Style | Email |", "|---|---|---|---|"]
    lines += [f"| {r['expected']} | {', '.join(r['got'])} | {r.get('style', '')} | {(r['subject'] + ': ' + r['body'])[:110].replace('|', '/').replace(chr(10), ' ')} |"
              for r in misses]
    if full:
        weak = [r for r in results if r.get("judge") and (r["judge"].get("faithful") is False or r["judge"].get("right_handling") is False
                                                         or str(r["judge"].get("relevance")) in ("1", "2"))]
        lines += ["", f"## Drafts the judge flagged ({len(weak)})", ""]
        lines += [f"- **{r['expected']}** (rel {r['judge'].get('relevance')}, faithful {r['judge'].get('faithful')}, handling "
                  f"{r['judge'].get('right_handling')}): {r['judge'].get('issue', '')} · _{(r['subject'] + ': ' + r['body'])[:90]}_"
                  for r in weak]
    lines += ["", "_Generated / synthetic emails are easier than real ones. Report the real set (`--set real`) as the headline._"]
    out = EVAL / f"report_{tag}.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="synthetic", help="synthetic | generated | reddit_real | real (or any <name>.yaml in data/coe/eval)")
    ap.add_argument("--split", default="all", choices=["all", "dev", "test"])
    ap.add_argument("--full", action="store_true", help="also write each draft and score it with an AI judge")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--make-template", action="store_true")
    ap.add_argument("--learn", action="store_true", help="after a dev run, remember its mistakes as examples")
    ap.add_argument("--tag-suffix", default="", help="name a separate run (e.g. _round2) instead of resuming")
    a = ap.parse_args()
    if a.make_template:
        print("wrote", make_template())
    else:
        run(a.set, a.split, a.full, limit=a.limit, suffix=a.tag_suffix)
        if a.learn:
            print("learned", learn_from(f"{a.set}_{a.split}" + ("_full" if a.full else "") + a.tag_suffix), "examples")
