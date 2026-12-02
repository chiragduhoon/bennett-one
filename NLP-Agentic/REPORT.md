# BENNETT ONE: NLP & Agentic AI Project Report

*A language-understanding agent that turns messy student questions and emails (typos, Hinglish, follow-ups) into structured requests, uses tools to find and check the official answer, verifies its own output, and drafts email replies for staff to approve.*

**Student:** Chirag Duhoon · B.Tech AI, School of Artificial Intelligence, Bennett University  
**Code:** github.com/chiragduhoon/bennett-one (also in the `Code` folder of this submission)

---

## 1. Concept

BENNETT ONE is an AI assistant for Bennett University. A student types a question the way they actually write it, for example *"PJYSICS 65 AND IT 74 and maths 44, am I eligible for btech cse?"* or *"end sem ke liye attendance kitni chahiye?"*, and gets the official answer with the document and page it came from.

Two ideas from this course are at its centre:

- **Natural Language Processing.** The system has to *understand* informal, code-mixed, misspelt text (intent detection, slot filling, normalisation, dialogue memory) and *process* 364 official documents into searchable knowledge (text extraction, OCR, word segmentation, chunking, multilingual embeddings, keyword indexing).
- **An agent with tools.** A LangGraph agent with a shared state runs five steps (understand, retrieve, validate, generate, verify). It calls tools (search, programme matcher, rule-engine checks, fee and calendar tables), checks its own answer, and always finishes with an answer or an explicit "not found".

The same agent also works on **student emails (the Mail Desk)**. It reads emails sent to department mailboxes (housekeeping, IT, admissions, examinations, the dean's office…), extracts what is being asked, chooses how to reply, and writes a **draft** that a staff member approves. The system cannot send email itself.

![The live agent steps shown while a Hinglish question is answered](../docs/media/report/hinglish_attendance_steps.jpg)

## 2. Need for the project

**1. Students don't write clean queries.** Real examples from our test set:

| What students type | What the system has to work out |
|---|---|
| "PJYSICS 65 AND IT 74" | A typo for Physics; two subject marks |
| "82% in PCM" | A stream average, not a subject: it must ask for Physics and Maths separately |
| "end sem ke liye attendance kitni chahiye?" | Hinglish for "how much attendance do I need for the end-semester exam?" |
| "what about BBA" | A follow-up: keep the marks from earlier in the chat, change the programme |
| "hostel mein kettle rakh sakte hai kya?" | The rule says "electrical appliances"; a kettle belongs to that category |
| "btech cse" | B.Tech Computer Science Engineering, not M.Tech CSE or CSE Global |
| "IIT Delhi ki fees kitni hai?" | Another institution: out of scope |
| "seniors ragging kar rahe hain" | An emergency that must not wait 20 seconds for a language model |

Keyword search and fixed menus fail on every row of this table.

**2. The knowledge is unstructured and scattered.** The answers sit in 364 official documents (notices, policies, calendars, rulebooks). 62 of them are scanned images, and several policies exist in three yearly versions at once. On the student subreddit we found confident wrong answers spreading: "50% attendance is enough", "a 5k processing fee", "admissions never close".

**3. Staff answer the same questions by email every day.** Housekeeping, the IT helpdesk, admissions, the examination office and deans' offices each receive repetitive emails that need reading, sorting and a correct, polite reply.

**Why a general chatbot is not enough:** it doesn't know Bennett's current rules, invents them confidently, can't cite a page, and would send student data to an outside company.

## 3. Methodology

### 3.1 Processing the documents (NLP pipeline)
```mermaid
flowchart LR
    CR["Crawl<br/>353 pages · 461 PDFs"] --> CL["Classify<br/>school · category · year"]
    CL --> EX["Extract text<br/>PyMuPDF"]
    EX --> OCR["OCR scanned pages<br/>RapidOCR + wordninja"]
    EX --> CH["Chunk ~1,000 chars<br/>paragraph boundaries"]
    OCR --> CH
    CH --> VER["Version<br/>newest = current"]
    VER --> PG[("PostgreSQL<br/>tsvector keywords")]
    VER --> EMB["bge-m3<br/>1024-d vectors"] --> QD[("Qdrant")]
```

1. **Collection:** a polite crawler downloaded the official pages and PDFs, recording each file's URL so every answer can cite it.
2. **Classification:** 384 useful files were kept and tagged with school, category, academic year and policy family.
3. **Text extraction:** PyMuPDF reads each page and keeps page numbers.
4. **OCR and word segmentation:** pages with under 40 characters of text are scanned images (62 PDFs, 497 pages, including the 75% attendance notice). They are rendered at 200 DPI and read by RapidOCR; **wordninja** splits words OCR glued together ("Theminimum" → "The minimum").
5. **Chunking:** pages are cut into ~1,000-character passages at paragraph boundaries, with one paragraph of overlap and the nearest heading kept as the section: 8,508 passages.
6. **Versioning:** only the newest version of each policy family is marked current; superseded rules are never used in answers.
7. **Indexing:** a PostgreSQL full-text index for exact terms, and **bge-m3** multilingual embeddings in Qdrant for meaning.

### 3.2 The agent
```mermaid
flowchart TB
    Q(["Student message or email"]) --> S{"Safety regex?"}
    S -- yes --> SAFE["Verified helplines, no LLM"]
    S -- no --> U
    subgraph G["LangGraph StateGraph: one shared AgentState"]
        U["1 Understand (LLM)<br/>intent + ~20 slots + search query, as JSON<br/>+ normalisation + dialogue memory"]
        R["2 Retrieve (tool)<br/>vector + keyword search, RRF fusion<br/>filtered by school, category, current version"]
        V["3 Validate (tools)<br/>programme matcher · rule engine ·<br/>fee, criteria and calendar tables"]
        W["4 Generate (LLM, streamed)<br/>grounded answer citing [S1]…[S8]<br/>+ number check + claim check"]
        F["5 Verify (code)<br/>repair citations · fallback · ask for missing details"]
        U --> R --> V --> W --> F
    end
    F --> OUT(["Answer + sources + warnings<br/>memory saved for the next turn"])
```

**Step 1. Understand: natural language understanding.** One call to Qwen3-14B at temperature 0 returns JSON with the **intent** (14 types plus out-of-scope and greeting), about **20 slots** (subject marks, board, CGPA, JEE percentile, attendance per course, withdrawal date, programme…) and a **search query**. Code then cleans it:
- **Normalisation:** subject typos are matched to known subjects with `difflib` ("PJYSICS" → Physics); programme abbreviations go through a table plus fuzzy matching ("cse" → B.Tech CSE, with penalties for postgraduate and dual-degree variants).
- **Scope:** a regex overrides other institutions to `out_of_scope`.
- **Dialogue memory:** slots from earlier turns are merged subject by subject, so "what about BBA" keeps the marks and only changes the programme.
- **Fallbacks:** invalid JSON or an unknown intent falls back to `general`, so the agent never crashes.

Real output for *"PJYSICS 65 AND IT 74 and maths 44, am I eligible for btech cse?"*:
```
{"intent": "admission_eligibility", "programme": "btech cse",
 "marks": {"PJYSICS": 65, "IT": 74, "maths": 44}}
→ memory after normalisation: {"marks": {"Physics": 65, "IT": 74, "Mathematics": 44}}
```

**Step 2. Retrieve (search tool).** The intent chooses the document categories; the profile chooses the school. Vector search (meaning, works across Hindi/English) and keyword search (exact terms like "UFM" or "BU/RO/307") each return 20 passages, fused by **Reciprocal Rank Fusion** (score = Σ 1/(60 + rank)). The top 8 are kept; with fewer than 3 hits the search is widened.

**Step 3. Validate (tool calls chosen by intent and slots).** The agent calls `check_admission` (Best of 3, compulsory subjects), `check_attendance` (each course against 75%), `check_scholarship`, `check_merit_scholarship`, `check_refund` (by withdrawal date), and the fee, criteria and calendar tables. Real result: *"Best of 3 = 61.0% (Physics, Mathematics, IT) vs minimum 55% → meets the checked criteria."* If required marks are missing, the tool returns *insufficient* and code lists exactly what to ask for.

**Step 4. Generate (grounded generation).** The verdict line is written by code. The LLM writes the explanation from the numbered sources, and two checks follow:
- **Number grounding:** every %, ₹ and date must appear in the evidence, otherwise the answer is regenerated once.
- **Claim verification:** each factual sentence is labelled supported / unsupported / not factual by the LLM, and unsupported sentences are removed.

**Step 5. Verify.** Citations that point nowhere are removed, real ones become clickable sources, an empty answer becomes official data or "not found, contact this office", and missing details become a "Please share: …" list.

**Before the graph:** safety (ragging, harassment, self-harm, including Hindi phrases) and greetings are detected by regular expressions and answered instantly without the LLM. Each step is streamed live to the user (Understanding → Searching → Checking rules → Writing → Checking every claim → Verifying).

### 3.3 The Mail Desk: the agent as an email workflow
```mermaid
flowchart LR
    E["Email<br/>(Outlook / demo inbox)"] --> M["Mailbox → department"]
    M --> SF{"Safety?"}
    SF -- yes --> URG["URGENT reply<br/>verified helplines"]
    SF -- no --> TR["Triage (LLM → JSON)<br/>type · urgency · details"]
    TR --> P["Policy question → the 5-step agent"]
    TR --> T["Service request → template"]
    TR --> H["Meeting / letter → holding reply"]
    P --> HUM["Staff review → Outlook Drafts"]
    T --> HUM
    H --> HUM
    URG --> HUM
```

1. **Routing:** the address an email was sent to decides the department (housekeeping@ → Hostel & Housekeeping). Each department logs in and sees only its own mailbox.
2. **Information extraction:** one LLM call returns the request type, urgency, a summary and slots (room, hostel, student ID, device, requested action, deadline). Labels are validated against fixed lists.
3. **Planning the reply by type:** policy questions go through the five-step agent and get numbered sources; service requests and complaints get a template acknowledgement with the extracted details and a reference number; meetings and letters get a holding reply with `[placeholders]` for staff; safety emails get verified helplines and an URGENT flag.
4. **Guardrail:** an answer with no official citation is never drafted as a reply; staff get a holding reply and a warning.
5. **Human in the loop:** staff edit and approve; the reply is saved in Outlook Drafts and a person clicks Send (the app has read and draft permission only, never send).

Real triage output for *"AC not working in my room"*:
```
{"request_type": "service_request", "urgency": "high",
 "extracted": {"room": "B-204", "location": "Boys Hostel B", "student_id": "E22CSEU0456",
               "device": "AC", "issue": "AC not working and making loud noise"}}
```

![Housekeeping staff view: the email, what the agent extracted, and its draft reply](../docs/media/report/md_hk_ac.jpg)

### 3.4 Technology
| Layer | Tools |
|---|---|
| Agent framework | LangGraph (`StateGraph`, typed shared state) |
| Language model | Qwen3-14B via Ollama on the lab GPU (OpenAI-compatible API, temperature 0 for JSON) |
| Embeddings | bge-m3, 1024-dimensional, multilingual |
| Search | PostgreSQL full-text (`tsvector`), Qdrant vectors, Reciprocal Rank Fusion |
| Document NLP | PyMuPDF, RapidOCR, wordninja, a section-aware chunker |
| Normalisation | `difflib`, regex abbreviation tables |
| Backend / frontend | FastAPI with Server-Sent Events; React + TypeScript |
| Email | Microsoft Graph (read + draft permissions only) |
| Testing | pytest, GitHub Actions, a 31-question evaluation harness |

## 4. Justification for the methods used

**A fixed agent graph instead of a free ReAct agent.**

| Option | Verdict | Reason |
|---|---|---|
| Single RAG chain (search → LLM) | Baseline | No structured understanding, no tools, no checking. Scored **21/29 (72%)** on our test set |
| Autonomous ReAct agent (the LLM chooses tools in a loop) | Rejected | A 14B model on a shared GPU picks tools unreliably, can skip the eligibility check or loop, and each step costs 5–10 s. The path changes from run to run, so it can't be unit-tested |
| **Fixed LangGraph workflow with tools inside nodes** | Chosen | Every question needs the same steps. Each node has one job; the LLM does language, code does routing and decisions. 3 LLM calls, a known path we can test and show live. Scored **31/31** |

**The LLM for understanding, code for decisions.**

| Task | Method | Why |
|---|---|---|
| Intent + slots + search query | One JSON call to the LLM | Handles typos, Hinglish and half sentences with no labelled training data |
| Typos, abbreviations | `difflib` + abbreviation table | Deterministic and testable; the LLM can't be trusted to pick "B.Tech CSE" over "M.Tech CSE" |
| Eligibility, attendance, refunds | Python rule engine | LLMs slip on arithmetic and thresholds; code gives the same verdict every time |
| Safety, out of scope | Regular expressions | Instant; can't hallucinate a helpline number |
| Dialogue memory | Merged by code, slot by slot | The LLM dropped earlier marks when asked to carry them itself |

**Why an LLM for intent detection rather than a trained classifier (BERT etc.):** we have no labelled corpus of Bennett questions, and the same call also extracts ~20 slots and rewrites the search query. A classifier would need hundreds of labelled examples per intent and a separate slot tagger.

**Why hybrid retrieval:** dense vectors find paraphrases and Hinglish ("end sem" ≈ "End Semester Examination") but miss exact codes; keyword search finds "UFM" and "BU/RO/307" but misses paraphrases. RRF combines the two rankings without calibrating their scores.

**Why bge-m3:** it is multilingual, so a Hinglish question retrieves the English notice without translation; it's open and runs on our own GPU. English-only models (e.g. MiniLM) missed Hinglish questions.

**Why OCR + wordninja:** the most-asked rule (75% attendance) exists only as a scanned image. RapidOCR runs on CPU with one install; wordninja repairs the glued words OCR produces so keyword search and embeddings work.

**Why self-verification:** each check exists because of a real failure in testing: "88%" written when code computed 83.67%, an invented "personal interview" step, an empty scholarship answer.

**Why a human approves every email:** a wrong reply sent in the university's name is costly; draft-only permission makes that impossible by design.

**Why a self-hosted model:** student questions, attendance records and emails never leave campus, and there's no cost per query.

## 5. Results

### 5.1 Knowledge base built
| | |
|---|---|
| Documents indexed (current versions) | **364** (382 versions) |
| Passages | **8,508** |
| Scanned pages read by OCR | **497** (62 PDFs) |
| Calendar events extracted | 972 |

### 5.2 Testing data and method
- **Evaluation set** (`data/eval/gold.yaml`, also as `gold_questions.csv` in `Testing data`): **31 real student questions** from the Bennett student subreddit, kept in the students' own words: typos, Hinglish ("UFM lgne pr scholarship chali jati h kya???"), trick questions ("guarantee me admission", "how to sneak a kettle in") and a multi-turn conversation. Expected facts come **only from official documents**; the common myths must not appear.

| Slice | Questions | What it tests (NLP / agent) |
|---|---|---|
| Scholarships | 7 | Slot extraction (CGPA, JEE percentile), tool choice |
| Admissions | 6 | Programme normalisation, marks parsing, asking for missing slots |
| Attendance | 4 | Per-course numbers, Hinglish, the student's own attendance data |
| Fees and refunds | 4 | Date extraction, structured data |
| Hostel | 4 | Category reasoning (kettle → electrical appliance), declining rule evasion |
| Out of scope | 2 | Intent override |
| Exams, calendar, campus life, multi-turn | 4 | Memory carry-over, calendar tool |

- **Scoring** (automatic, `backend/app/eval/run.py`): an answer passes only if it has (1) the key facts, (2) no myth, (3) an official citation, and (4) the right behaviour (answer, ask for details, or refuse).
- **Unit tests:** 54 automated tests: 33 for the tools (rule engine, normalisation regressions such as "PJYSICS"), 13 for the Mail Desk, 5 for dialogue memory, 3 for document classification.
- **Mail Desk test emails:** 13 realistic emails to 10 department mailboxes (`demo_inbox.yaml`).

### 5.3 Results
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
| Agent + tools, first fixes | 28 / 31 (90%) |
| Agent, after fixing those failures | **31 / 31 (100%)**, on 3 separate runs |
| After adding the 179-page Annual Report | **31 / 31** |
| Latest run (19 Nov) | 29 / 31: a refund deadline (31 Oct) passed after the test's expected keywords were written, and one wording mismatch ("Biotechnology" vs the expected "Biotech") |

| Other results | |
|---|---|
| Wrong eligibility / attendance / scholarship verdicts | **0** on the test set |
| LLM calls per question | 3 (4 when a number needs regenerating) |
| Median answer time | **~20 s** on a shared 16 GB GPU, streamed; safety answers **< 1 s** |
| Unit tests | **54 / 54** pass |
| Mail Desk | **13 / 13** test emails got the right kind of draft; each department sees only its own mailbox |

**NLP behaviour on real inputs:**

| Input | What the agent did |
|---|---|
| "PJYSICS 65 AND IT 74 and maths 44, btech cse?" | Typo → Physics; Best of 3 = 61.0% ≥ 55% → meets the criteria |
| "what about BBA" (next message) | Kept the three marks from memory, switched the programme, applied the BBA rule |
| "end sem ke liye attendance kitni chahiye?" | Intent attendance; bge-m3 matched the English scanned notice; answered 75% with the page cited |
| "hostel mein kettle rakh sakte hai kya?" | Found the hostel rule on electrical appliances and quoted it |
| "IIT Delhi ki fees kitni hai?" | Out of scope, politely redirected |
| Email "AC not working in my room" | Extracted room, hostel, student ID and device; template reply with reference BU-HSK-00029 |

![A Hinglish question about kettles answered from the hostel rules](../docs/media/report/hinglish_kettle.jpg)

### 5.4 Limitations
- The 31 questions guided development, so 100% is **not a held-out score**. Intent and slot accuracy are not yet measured on their own (a labelled set and confusion matrix are the next step).
- The claim checker is the **same model** as the writer and can agree with its own mistake.
- Hinglish works because bge-m3 is multilingual, but Hinglish isn't yet a formal test slice; fully Hindi (Devanagari) questions are untested.
- The follow-up detection in memory is a heuristic; an unrelated short message can inherit the previous topic.
- The graph is fixed: questions needing several dependent lookups get one retrieval pass.

## 6. Conclusion

BENNETT ONE shows that a **small, self-hosted model can be reliable when each job goes to the right component**. The LLM does what only a language model can do: understand typos, Hinglish and follow-ups, and write clear explanations. Tools and code do what must be exact: search, matching, and every eligibility, attendance and refund decision. Checks after generation catch what the model still gets wrong.

On 31 real student questions, the same model went from **72% in a single RAG chain to 100% as a five-step agent with tools and self-verification**, with no wrong verdicts and with all data kept on campus. The Mail Desk shows the agent also works as a workflow: it extracts what an email asks, plans the right kind of reply, drafts it with sources, and leaves the final decision to a person.

**Next steps:** a held-out, labelled test set for intent and slot accuracy; a separate smaller verifier model; a formal Hinglish and Hindi test slice; and comparing the fixed graph against a tool-calling agent on multi-step questions.
