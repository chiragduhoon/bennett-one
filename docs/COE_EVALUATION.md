# CoE Mail Desk: how it was tested and improved

*What we tested, the results of each round, what failed, what was fixed, and how the system keeps learning.*

## What is being measured
Every test email goes through the **full pipeline**, exactly as a real email to the CoE inbox would:
1. **Classify:** is it a CoE email? Which CoE FAQ or circular section answers it? If it isn't the CoE's, which office?
2. **Draft:** the reply (the CoE's answer reworded in a friendlier tone, with its facts checked), a redirect, a holding
   reply for staff, or an answer from official university documents.
3. **Judge:** an AI judge rates the draft for **relevance** (1–5), **faithfulness** (only the CoE's facts), **right
   handling** (e.g. redirected to the right office, or left for staff to decide) and **tone** (1–5).

**Accuracy** = the right handling was chosen (right FAQ / circular section / office / "staff decide").

## Test data
| Set | Emails | What it is | Used for |
|---|---|---|---|
| Generated (dev half) | 137 | written by the AI from the CoE's 37 FAQs and 4 circulars in 5 styles (formal, casual with typos, Hinglish, one-liner, detailed), plus other-office emails, requests with no standard answer, two-question emails | tuning and learning |
| Generated (test half) | 164 | the same kind, never learned from | measuring |
| **Fresh** | 154 | new emails written **after** all tuning (different seed): fully unseen | the honest final measure |
| **Real wording** | 19 | real student questions from public posts on the Bennett subreddit (names removed) | measuring only |
| Hand-written | 45 | written by the developer | first checks |

| **Fresh 2** | 154 | another new set (seed 2027) after fixes 12–15 | the final measure |

Total: **628 different emails drafted and judged** (plus the 49-email baseline run and the 45 hand-written emails).

**Labels:** the correct answer of every generated email is known by construction. Where the system's choice was right
and the generated label was wrong (e.g. the generator labelled an exam-schedule question with the "office contact"
section it started from), a person read the email and recorded it in `data/coe/eval/label_review.yaml` with the
reason. Reports show both the **strict** score and the score **after label review**. Reviewed cases are never learned
from.

## Results by round

| Round | Code | Emails | Right handling | Faithful drafts | Relevance | Tone | Friendlier rewrite used |
|---|---|---|---|---|---|---|---|
| 1 (baseline) | first version | 49 (FAQ) | 85% | 95% | 4.69 | 4.76 | 53% |
| 2 | fixes 1–4 | 137 (dev) | 91% strict · **97%** reviewed | **100%** | 4.80 | 4.87 | 2% (checker too strict) |
| 3 | fixes 1–8 | 164 (test) | 91% strict · **95%** reviewed | **99%** | **4.82** | **4.89** | **73%** |
| 3 | fixes 1–8 | 19 (real wording) | **94%** | 92% | 4.58 | 4.68 | 10% |
| 4 | fixes 1–11 | 154 (**fresh, unseen**) | 89% strict · **92%** reviewed | 96% | **4.81** | **4.89** | 58% |
| 5 | fixes 1–15 | 154 (**new fresh set**) | **91%** strict | 95% | **4.77** | **4.87** | 57% |

Rounds 4 and 5 were written **after** the system was tuned and never seen before; they agree with each other (89–92%),
so the improvements generalise rather than fit the tuning emails. Other offices were recognised correctly 96% of the
time in round 5 (up from 85–90%); personal requests are now left for staff (17 in round 5).
After round 5: exam clashes, backlog-paper scheduling and requests for other students' results go to staff (fix 16).

By kind of email (round 3, test half): **FAQ questions 97%**, circular questions 80%, other offices 85%, two-question
emails 77%, no standard answer 83%. By writing style: casual 92%, detailed 91%, formal 90%, Hinglish 90%, one-liner 93%.

## What failed, and what was fixed
| # | Problem found | Fix |
|---|---|---|
| 1 | FAQ #3 ("details wrong on admit card") rejected because its answer text talks about a missing course | the second check now sees what each FAQ is **for** (its question), not only its answer |
| 2 | Degree / PDC questions ("when will I get it?") got no answer: the CoE's answer explains *when it is issued*, not a date | the check accepts the office's answer to the same request even if it is general |
| 3 | Friendlier rewrites added steps, forms, ID proofs and promises the CoE never stated ("you will receive the duplicate marksheet") | stricter writing rules; a sentence-by-sentence check; FAQ rows the CoE marked incomplete are never rewritten |
| 4 | Then the checker rejected pure courtesy ("We are happy to help") and repetitions of the question: 64% of drafts fell back to the exact wording | courtesy and restatements are ignored; real additions are still caught. Rewrite use went from 2% to 73%, fallback to 2% |
| 5 | The rewriter kept elaborating on vague answers (invented ERP menu steps, asked for details the FAQ doesn't need) | a fixed 3-part structure: acknowledge, the CoE's answer in plain words, one courtesy line |
| 6 | Calculator questions answered from the circular although FAQ #37 is more precise; several generated labels wrong | scoring treats equally-right answers as equal; wrong labels reviewed and recorded |
| 7 | Learning step briefly learned from stale marks (3 wrong examples) | it always re-scores with the current rules before learning; only genuine mistakes are learned |
| 8 | "ID card" confused with "admit card"; result dates with exam dates; coursework sent to the CoE | three explicit distinctions in the classifier's instructions |
| 9 | **A real student said "below 75" and the draft said "your attendance is 74.99%"**: a number the student never gave (also in the chat assistant) | the rule engine reports approximate values in the student's own words; 74.99 never reaches the AI |
| 10 | CoE replies told students to "contact the Controller of Examinations" | self-references become "write to us" |
| 11 | Personal requests with no standard answer (laptop in an open-book exam, make-up after hospitalisation, condonation, answer-sheet copy) got an AI-made decision from documents | the classifier separates **questions** from **personal requests**; personal requests get a holding reply with blanks for the CoE's decision |
| 12 | Those holding replies copied a "Dean will meet you on [date]" example into unrelated requests, added conditions ("subject to availability") and nested brackets | separate instructions for decision requests: acknowledge with empathy, no rules / people / meetings / conditions, exactly one "We will get back to you with a decision by [date]." |
| 13 | Other offices: club-event permissions and recommendation letters went to "General" instead of the Dean's office / faculty | each office described with typical requests (events and approvals → Dean; letters, assignments, coursework → faculty) |
| 14 | With no FAQ, a re-test request got an *irrelevant* answer from documents (the attendance rule and calendar dates) | a final check: does the documents' answer address the email? If not, a holding reply for staff instead |
| 15 | Hostel-rule questions sent to the CoE were answered instead of redirected | "what students may keep or bring into the hostel" added to Hostel & Housekeeping |
| 17 | Live test (2 Dec): "How does the university ensure transparency and fairness in evaluation?" was answered from the 2018 M.Tech regulations plus an *admissions* page, stretched to "all evaluations are conducted fairly" (the search found no real answer, only loosely related pages) | CoE questions that no FAQ or circular answers now get a holding reply ("We will get back to you with a reply by [date]"), never an answer from general university documents (`answer_from_documents: false` in the routing file) |

## How the system keeps learning
- **From staff:** in the Mail Desk, *Wrong? It should be: …* → **Re-draft this way**. The email is re-drafted and
  remembered (`data/coe/learned_examples.yaml`); the 3 most similar remembered emails are shown to the AI for every new
  email. No retraining.
- **From the dev half of the tests:** `eval_coe --set generated --split dev --learn` stores genuine mistakes only (never
  the test or fresh sets, never reviewed label errors). Learned so far: "supp reg" → supplementary registration FAQ;
  document verification → FAQ #32.
- **From what staff send:** the *Reply quality* tab shows how often drafts go out unchanged and what staff usually change.
- **Feedback for the CoE office:** the evaluation lists the CoE answers students find least helpful. Weakest so far:
  **FAQ #32 (document verification), 3.0 / 5**: its answer ("mail should be receive from valid consultancy") does not
  tell students what to do. Suggest the office rewrites it.

## Honest limits
- The generated emails and the judge come from the **same model family** as the system, so these numbers are
  optimistic. The real-wording set (19) is small. **The number to report to the Dean should come from 30–50 real past
  CoE emails** (`eval_coe --make-template`, then `--set real`).
- Faithfulness is not judged for answers taken from official university documents (their sources are cited in the
  draft for staff to check).
- Every draft is reviewed by a person before it is sent; the system cannot send email.

## Reproduce
```
cd backend
uv run python -m app.mail.gen_coe_tests            # 301 generated emails (dev / test)
uv run python -m app.mail.gen_coe_tests --fresh    # 154 fresh held-out emails
uv run python -m app.mail.eval_coe --set generated --split test --full
uv run python -m app.mail.eval_coe --set fresh --full
uv run python -m app.mail.eval_coe --set reddit_real --full
```
Reports: `data/coe/eval/report_*.md`; every email, draft and judge score: `data/coe/eval/runs/*.jsonl`.
