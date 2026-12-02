# BENNETT ONE: Project Report

*An AI assistant that answers Bennett University questions from official documents, shows the source for every fact, leaves every pass/fail decision to tested code, and drafts replies to student emails for staff to approve.*

**Student:** Chirag Duhoon · B.Tech AI, School of Artificial Intelligence, Bennett University  
**Code:** github.com/chiragduhoon/bennett-one (also in the `Code` folder of this submission)

---

## 1. Concept

BENNETT ONE is a single place to ask anything about the university (admissions, eligibility, fees, scholarships, attendance, exams, hostel rules, the academic calendar) and get **the official answer with its source**. It understands questions the way students actually write them, with typos and Hinglish ("end sem ke liye attendance kitni chahiye?"), and personalises answers for logged-in students (their school, programme and attendance).

The same engine powers the **Mail Desk**: student emails to housekeeping, IT, admissions, examinations, deans and professors are read, sorted and answered as **drafts**, which staff review, edit and approve. The system cannot send email itself.

Three principles run through the whole design:
1. **Official sources only.** Every fact is cited to a Bennett document and page; the student can open it in one click.
2. **The LLM never decides.** The language model reads questions and writes explanations; Python code computes every eligibility, attendance, scholarship and refund verdict.
3. **A human stays in charge** of anything sent in the university's name.

![A Hinglish question answered with the official attendance notice](media/report/hinglish_attendance.jpg)

## 2. Need for the project

**The information exists, but students can't find it.** Bennett's rules are spread over **364 official documents**: attendance notifications, exam manuals, scholarship and refund policies, calendars, school rulebooks, fee tables. Many are scanned images. Several policies exist in three yearly versions at once, and some school rulebooks have been replaced by university-wide rules (SCSET's old 70% attendance rule vs the university's 75%).

**So students ask seniors and WhatsApp groups, and myths spread.** On the university's student subreddit we found confident wrong answers: "50% attendance is enough", "a 5k processing fee", "admissions never close". A wrong answer about attendance or a scholarship can cost a student an exam or lakhs of rupees.

**And the same questions reach university staff every day by email.** Housekeeping, the IT helpdesk, admissions, the examination office and deans' offices answer the same questions repeatedly, often slowly.

**Why existing options don't solve it:**

| Option | Problem |
|---|---|
| The university website / FAQ | Search is by page, not by question; can't answer "am I eligible with *my* marks?"; goes stale |
| A general chatbot (ChatGPT etc.) | Doesn't know Bennett's current rules, invents them confidently, can't cite a page; student data would leave campus |
| Asking seniors / social media | Often outdated or wrong, as the myths above show |

**Who benefits:** prospective students and parents (eligibility, fees, scholarships), enrolled students (attendance, exams, hostel, refunds), and staff and administrators (fewer repetitive emails, a view of which rule is current, an audit trail).

## 3. Methodology

The system has an **offline** part (build the knowledge base once, and again when documents change) and a **live** part (answer each question or email).

```mermaid
flowchart TB
    subgraph OFF["Offline: knowledge base"]
        C["1 Crawl bennett.edu.in<br/>353 pages · 461 PDFs"] --> F["2 Exact facts → tables<br/>fees · criteria · scholarships"]
        C --> S["3 Select & tag files<br/>384 kept"]
        S --> T["4 Extract text (PyMuPDF)<br/>5 OCR scanned pages (RapidOCR)"]
        T --> K["6 Chunk ~1,000 chars<br/>7 Keep current version only"]
        K --> PG[("PostgreSQL<br/>passages + keyword index")]
        K --> V["8 Embed (bge-m3)"] --> QD[("Qdrant<br/>vectors")]
    end
    subgraph LIVE["Live: one question or email"]
        Q["Question / email"] --> SF{"Safety?"}
        SF -- yes --> H["Verified helplines<br/>instantly, no LLM"]
        SF -- no --> U["Understand<br/>LLM → intent + slots (JSON)"]
        U --> R["Retrieve<br/>vector + keyword, fused (RRF)"]
        R --> VA["Validate<br/>rule-engine tools (Python)"]
        VA --> G["Generate<br/>LLM writes with citations"]
        G --> VE["Verify<br/>numbers, claims, citations checked"]
    end
    PG --> R
    QD --> R
```

### 3.1 Building the knowledge base
1. **Collection.** A polite crawler (respects `robots.txt`, 1 request per second) downloaded 353 pages and 461 PDFs from bennett.edu.in, recording each file's URL and fingerprint so answers can cite the exact source and new versions are detected.
2. **Exact facts.** Fees (65 programmes), eligibility criteria (47), scholarship bands and key policy facts were parsed into structured tables, because numbers must never be paraphrased.
3. **Selection and tagging.** 384 useful files were kept (noise such as newsletters dropped) and tagged with school, category, academic year and policy family.
4. **Text extraction and OCR.** PyMuPDF reads text page by page. 62 PDFs (497 pages) were scanned images, including the 75% attendance notice; they were read with RapidOCR and cleaned with wordninja.
5. **Chunking and versioning.** Pages were cut into ~1,000-character passages at paragraph boundaries (8,508 passages). For each policy family only the newest version is marked current; older ones are kept for comparison but never used in answers.
6. **Indexing.** Passages are stored in PostgreSQL with a full-text keyword index, and as 1,024-number bge-m3 vectors in Qdrant with filter fields (school, category, current version).

### 3.2 Answering a question: a five-step agent
The agent is a fixed **LangGraph** graph; all steps share one state:
1. **Understand** (LLM, Qwen3-14B, temperature 0): turns the message into JSON: intent (14 types), slots such as marks, CGPA, JEE percentile, programme, and a search query. Typos and Hinglish are handled here ("PJYSICS 65" → Physics 65). Earlier messages in the chat are remembered.
2. **Retrieve:** vector search (meaning) and keyword search (exact terms) run in parallel, filtered to the student's school and current documents, and are merged by Reciprocal Rank Fusion; the top 8 passages are kept.
3. **Validate:** Python tools compute the verdict: admission eligibility (Best of 3, compulsory subjects), scholarship bands and continuation, attendance per course against 75%, refund by withdrawal date, fees, hostel rules, calendar dates.
4. **Generate** (LLM, streamed): writes the answer from the passages and the verdict, citing every fact. Every number must appear in the evidence, and a second check removes any sentence the sources don't support.
5. **Verify:** removes citations that point nowhere, turns real ones into clickable sources, adds warnings, and never returns an empty answer.

Emergencies (ragging, harassment, self-harm) skip the agent: fixed rules detect them and return verified helplines instantly.

### 3.3 The Mail Desk
1. Emails come from **Outlook** (Microsoft Graph, read and draft permissions only) or a demo inbox.
2. The **mailbox an email was sent to decides the department** (housekeeping@, dean.office@, it.helpdesk@…). Each department has its own login and sees only its own mailbox; the server enforces this.
3. **Safety rules** run first; a ragging report is marked URGENT in whichever mailbox it lands.
4. **Triage** (LLM → JSON): request type, urgency, summary and details such as room, student ID and device.
5. **Drafting by type:** policy questions go through the five-step agent with numbered sources; service requests and complaints get a template acknowledgement with the extracted details and a reference number; meeting and letter requests get a holding reply with placeholders for staff to decide. An answer with no official source is never drafted as a reply.
6. **Staff review**, edit and approve; the reply is saved in Outlook Drafts, and a person clicks Send.

![Housekeeping staff view: the email, what was extracted, and the drafted reply](media/report/md_hk_ac.jpg)

### 3.4 Technology
| Layer | Tools |
|---|---|
| Models | Qwen3-14B (language), bge-m3 (embeddings), served by Ollama on the lab GPU, reached over an SSH tunnel |
| Agent and rules | LangGraph, Python rule engine |
| Data | PostgreSQL (facts, passages, keyword search, users, chats, mail), Qdrant (vectors) |
| Documents | requests + BeautifulSoup crawler, PyMuPDF, RapidOCR, wordninja |
| Backend | Python 3.12, FastAPI, Server-Sent Events, JWT login |
| Email | Microsoft Graph, MSAL device-code sign-in |
| Frontend | React 19, TypeScript, Vite, Tailwind |
| Testing | pytest, GitHub Actions, a 31-question evaluation harness |

## 4. Justification for the methods used

**RAG + a rule engine, not fine-tuning or prompting alone.**

| Option | Why not / why |
|---|---|
| Prompting a model alone | It doesn't know Bennett's rules and invents them |
| Fine-tuning on Bennett documents | Rules change every semester (retrain each time), it can't cite a page, and it still invents numbers |
| **RAG** | Knowledge stays current by re-indexing a PDF; every fact can be cited |
| **+ rule engine** | LLMs are unreliable at arithmetic and thresholds; Python gives the same, tested verdict every time |

**A fixed five-step agent, not a free-roaming one.** A tool-calling (ReAct) agent lets the LLM decide which tools to use; it can skip the eligibility check, loop, or take 5–10 model calls. Our questions always need the same steps, so a fixed graph is predictable, uses 3 LLM calls, can be unit-tested, and shows its progress live. Measured: the single RAG chain scored 72% on our test set; the agent scores 100% on the same questions.

**Hybrid search.** Vector search alone misses exact terms ("UFM", course codes, clause numbers); keyword search alone misses paraphrases and Hinglish. Fusing them by rank (RRF) needs no tuning.

**An open model on the campus GPU.** Student questions, ERP attendance and emails never leave the university; there's no cost per query. Qwen3-14B is the strongest open model that fits a 16 GB GPU and handles JSON output and Hinglish well. bge-m3 is multilingual, so a Hinglish question finds the English notice.

**OCR.** Without it, the most-asked rule (the scanned 75% attendance notice) would be invisible. RapidOCR runs on CPU with one install and no admin rights; cloud OCR would send documents off campus.

**Fixed rules for emergencies.** A regex can't hallucinate a phone number or soften the message, and it answers in under a second.

**Mail Desk: the mailbox routes, the human sends.** Routing by the "To" address is 100% accurate and mirrors how the university already works. Draft-only permissions mean one wrong answer can never be sent automatically.

*A full step-by-step account, with the alternatives considered for every tool, is in the companion document "How It Works and Why".*

## 5. Results

### 5.1 Knowledge base
| | |
|---|---|
| Official documents indexed (current versions) | **364** (382 versions) |
| Searchable passages | **8,508** |
| Scanned pages read by OCR | **497** (62 PDFs) |
| Programmes / eligibility rules / fee structures | 133 / 47 / 65 |
| Calendar events | 972 |

### 5.2 How we tested it
**Test data:** `data/eval/gold.yaml`: **31 real student questions** taken from the Bennett student subreddit, in the students' own wording (typos and Hinglish included). The expected facts come **only from official documents**, and the common wrong answers from those threads ("50% attendance is enough") are listed as myths that must not appear. Topics: scholarships 7, admissions 6, attendance 4, fees and refunds 4, hostel 4, out of scope 2, exams, calendar, campus life and a multi-turn conversation. 22 expect an answer, 4 should ask for missing marks, 5 should refuse or redirect (another university, "guarantee me admission", "how to sneak a kettle in").

**Scoring (automatic, `backend/app/eval/run.py`):** each answer must (1) contain the key facts, (2) contain no myth, (3) cite an official source, and (4) behave correctly (answer, ask, or refuse). All four must pass.

**Unit tests:** 54 automated tests (`backend/tests/`): 33 for the rule engine, 13 for the Mail Desk, 5 for chat memory, 3 for document selection. They run without a GPU, on every push.

The full test set, the scoring rules and every run are in the companion document **"Testing and Results"** and in the `Testing data` folder of this submission.

### 5.3 Accuracy
```mermaid
xychart-beta
    title "Evaluation pass rate (31 real student questions)"
    x-axis ["Single RAG chain", "Agent, first fixes", "Agent, fixed", "After Annual Report", "Latest run"]
    y-axis "Pass rate %" 0 --> 100
    bar [72, 90, 100, 100, 94]
```

| System | Result |
|---|---|
| Single RAG chain (baseline, same model) | 21 / 29 (72%) |
| Agent + rule engine, first fixes | 28 / 31 (90%) |
| Agent, after fixing those failures | **31 / 31 (100%)**, repeated on 3 runs |
| After adding the 179-page Annual Report | **31 / 31** |
| Latest run (19 Nov) | 29 / 31: one refund answer changed because the 31 Oct refund deadline has passed (the test's expected keywords were written before it); one wording mismatch ("Biotechnology" vs the expected "Biotech") |

Other results:
- **0 wrong eligibility / attendance / scholarship verdicts** on the test set since the rule engine was added.
- **~20 s** median answer time on a shared 16 GB GPU (3 model calls, streamed so text appears within seconds); emergencies answered in **under 1 s**.
- **54 / 54** unit tests pass.
- **Mail Desk:** all 13 test emails, sent to 10 department mailboxes, received the right kind of draft (policy answers with sources, templates with reference numbers, holding replies with placeholders, an URGENT reply for ragging). Each department login sees only its own mailbox; opening another department's email returns "not found".

![Examinations office: a Hinglish attendance email answered with the official notice](media/report/md_exam_attendance.jpg)

### 5.4 Limitations
- The 31 questions guided development, so 100% is **not a held-out score**. A separate labelled test set is the next step, including measuring the understanding step (intent accuracy) on its own.
- The claim checker is the same model as the writer and can agree with its own mistake.
- OCR is imperfect on noisy letterheads; critical numbers are therefore also kept in exact tables.
- The Mail Desk runs on a demo inbox today; connecting the university's Microsoft 365 needs Bennett IT to register the app (no code change).
- The GPU is reached over an SSH tunnel from a laptop; production would run next to the GPU on the campus network.

## 6. Conclusion

BENNETT ONE shows that a university assistant can be **useful and trustworthy at the same time**: it understands how students really write, answers from 364 official documents with a citation for every fact, and never lets the language model make a decision that tested code can make. On 31 real student questions it went from 72% (a standard RAG chain) to 100%, with no wrong verdicts, while keeping all student data on campus at no cost per query.

The Mail Desk extends the same engine to the university's inbox: every department gets AI-drafted, source-cited replies to review, each department sees only its own mail, emergencies are flagged immediately, and nothing is sent without a person clicking Send.

**What we learned:** the biggest accuracy gains came not from a bigger model but from **putting each job in the right place**: retrieval for knowledge, code for decisions, the LLM for language, and checks after the LLM. Each guardrail exists because of a real failure we saw in testing.

**Next steps:** a held-out evaluation set with intent labels; a separate, smaller verifier model; connecting the Mail Desk to Bennett's Microsoft 365 mailboxes; and automatic re-indexing when a new circular is published.
