# BENNETT ONE: How Every Part Works, and Why

*For every part of the system: what it does, how it works, the real output it produces, why we chose that tool, and why we didn't choose the others. Covers the chat assistant and the new Mail Desk.*

**The idea in one line:** the AI reads and writes language; Python code makes every pass/fail decision; every fact comes from an official Bennett document with a citation.

```mermaid
flowchart TB
    subgraph OFF["Offline: build the knowledge base (once, and when documents change)"]
        C["Crawler<br/>bennett.edu.in"] --> Y["Exact facts<br/>YAML → PostgreSQL"]
        C --> X["Select · extract · OCR<br/>chunk · version"]
        X --> PG[("PostgreSQL<br/>text + keywords")]
        X --> E["bge-m3 embeddings"] --> QD[("Qdrant<br/>vectors")]
    end
    subgraph LIVE["Live: every question or email"]
        IN["Chat message<br/>or student email"] --> SF{"Safety /<br/>small talk?"}
        SF -- yes --> FX["Fixed reply, no LLM"]
        SF -- no --> AG["LangGraph agent<br/>Understand → Retrieve → Validate → Generate → Verify"]
        AG --> OUT["Cited answer (chat)<br/>or draft reply (Mail Desk)"]
        OUT --> HU["Mail Desk only:<br/>staff approve → Outlook Drafts"]
    end
    PG --> AG
    QD --> AG
    LLM["Qwen3-14B + bge-m3<br/>on the lab GPU (Ollama, SSH tunnel)"] -.-> AG
```

---

# Part 1. Building the knowledge base (offline)

## 1.1 Collecting the documents: our own crawler
**File:** `scraper/crawl.py`

**How it works:** starts from about 28 official pages (programmes, admissions, fees, scholarships, registrar notices, exams, hostels, placements), follows links only inside those sections, saves each page and downloads every linked PDF. It reads `robots.txt` first, waits 1 second between requests, and never downloads the same file twice.

**Output:** `data/raw/` holds 353 web pages and 461 PDFs (about 2 GB). `manifest.jsonl` has one line per file:
```
{"url": "https://www.bennett.edu.in/wp-content/uploads/2022/09/Notification-for-Minimum-Attendance-for-Students.pdf",
 "found_on": "https://www.bennett.edu.in/notices-registrar-office/", "sha256": "…", "fetched_at": "…"}
```

**Why this:** every answer must link back to the exact official URL, and the `sha256` fingerprint tells us when Bennett replaces a document with a new version.

| Alternative | Why we didn't use it |
|---|---|
| Copy-pasting documents by hand | 461 PDFs, no source URLs, impossible to keep up to date |
| Scrapy | A whole framework for a job that needs `requests` + BeautifulSoup and ~200 lines; harder to explain and debug |
| Selenium / a headless browser | The site is server-rendered HTML; a browser would be 10x slower for no benefit |
| A ready-made dataset | None exists for Bennett; and the answers must cite the live official site |

*Note on HTTPS:* HTTPS only encrypts the connection. Public pages are still public; the crawler fetches them exactly like a browser does.

## 1.2 Exact facts: structured YAML, then PostgreSQL tables
**Files:** `scraper/parse_seed.py` → `data/seed/*.yaml` → `backend/app/db/load_seed.py`

**How it works:** fees, eligibility rules, scholarship bands and key policy facts are parsed out of the official pages into YAML files, checked by eye, then loaded into tables.

**Output:** 9 schools, 133 programmes, 47 eligibility rules, 65 fee structures, scholarship bands, and `policy_facts.yaml` (each rule with its exact quote, URL and page).

**Why this:** a number like a fee or a minimum percentage must be **exact**. If an LLM paraphrases "₹4,50,000" from a passage it can drop a zero; a table lookup can't.

| Alternative | Why we didn't use it |
|---|---|
| Let the LLM read the fee number from retrieved text every time | It can misread, round or mix years; programme pages even hide *old* fees in HTML comments |
| A spreadsheet | Not version-controlled, not reviewable line by line in a pull request |

## 1.3 Selecting and classifying the files
**File:** `backend/app/ingest/classify.py`

**How it works:** keep files whose names contain useful words (rule, policy, calendar, attendance, fee, scholarship, hostel…), drop noise (newsletters, moot-court score sheets, journals) and files over 15 MB. The Annual Report is always kept. Each file is tagged with `school_id`, `category`, `family`, `academic_year` and `audience`.

**Output:** 384 files selected. Example tags: `{"family": "scholarship policy", "academic_year": "2026-27", "school_id": null, "category": "fees"}`.

**Why this:** the tags drive search later. `school_id` makes sure a Law school rule never reaches an AI student; `family` + `academic_year` decide which version is current.

| Alternative | Why we didn't use it |
|---|---|
| Index everything | Score sheets and newsletters crowd the search results and the right rule drops out of the top 8 |
| Ask an LLM to classify each file | 461 GPU calls, not repeatable, and file names already carry the information |

## 1.4 Extracting text: PyMuPDF
**File:** `backend/app/ingest/pipeline.py`

**How it works:** reads every PDF page by page, keeping the page number, and cleans spaces and bullet characters.

**Output:** a list of `(page number, text)` per document, so every answer can say "p. 10".

| Alternative | Why we didn't use it |
|---|---|
| pdfplumber / pdfminer | Much slower on 100+ page files; PyMuPDF does a 179-page report in about a second |
| PyPDF2 | Weaker at keeping reading order and spacing |
| Unstructured / LlamaParse | Heavy dependencies, or a cloud service: documents would leave campus |

## 1.5 OCR for scanned pages: RapidOCR + wordninja
**File:** `backend/app/ingest/ocr.py`

**Why we needed OCR at all:** many official notices are printed, signed, stamped and scanned. The PDF holds only a picture; PyMuPDF returns an empty page. The 75% attendance notice is one of them. Without OCR the most-asked rule in the university would be invisible.

**How it works:**
1. A page with fewer than 40 characters of text is treated as scanned.
2. It is rendered as an image at 200 DPI.
3. RapidOCR finds the text lines and reads them.
4. Lines are sorted top-to-bottom, left-to-right.
5. wordninja splits glued words: "Theminimum" → "The minimum".
6. The result is cached per page fingerprint, so each page is read only once.

**Output** (the scanned attendance notice):
```
RefNo.:BU/R0/Notification/307/2022
08th September,2022
The Competent Authority has approved that the students should have a minimum
attendance of 75% to become eligible for appearing in the End Semester Examination
```
62 scanned PDFs, 497 pages, about 25 minutes.

| Alternative | Why we didn't use it |
|---|---|
| Tesseract | Needs a separate Windows installer and admin rights; weaker on stamps and letterheads |
| PaddleOCR (full) | Same models as RapidOCR, but pulls in the PaddlePaddle framework; RapidOCR runs them on ONNX Runtime with one `pip install`, CPU only |
| EasyOCR | Needs PyTorch (gigabytes) and is slower on CPU |
| Cloud OCR (Google Vision, Azure) | University documents would leave campus, and it costs money per page |
| A vision LLM | Slow, and can "correct" a number it misreads; OCR errors are visible, LLM errors are not |

*Honest limit:* OCR still makes small mistakes ("BU/R0" with a zero). That's why critical numbers are also kept in the exact-facts tables (1.2).

## 1.6 Chunking: about 1,000 characters per passage
**How it works:** each page is cut at paragraph boundaries into passages of about 1,000 characters, with one paragraph of overlap, remembering the nearest heading as the `section`.

**Output:** 8,508 passages, each with document, page, section and text.

**Why ~1,000 characters:** about one rule. Smaller, and a rule loses its context ("…shall not be eligible", for what?). Bigger, and one passage mixes topics, so the search match gets vague and the LLM sees more irrelevant text.

| Alternative | Why we didn't use it |
|---|---|
| Whole pages | A page of the rulebook covers 4–5 rules; the citation would be too broad |
| Fixed 500 tokens, cut anywhere | Cuts rules mid-sentence |
| Semantic chunking with an LLM | 8,508 extra GPU calls for little measured gain |

## 1.7 Versioning: only the current policy answers
**How it works:** files in the same `family` are sorted by academic year and date. The newest is `is_current = true`; older ones are kept (linked by `supersedes_id`) for the admin's version diff but **never** used in answers.

**Output:** 364 documents, 382 versions.

**Why:** Scholarship Policy 24-25, 25-26 and 26-27 all exist on the site. Without versioning, search returns all three and the LLM may quote last year's rule.

## 1.8 Two databases: PostgreSQL and Qdrant
| | PostgreSQL | Qdrant |
|---|---|---|
| Stores | exact facts (fees, criteria), documents, versions, passages with a keyword index, users, chats, audit log, mail items | one 1024-number vector per passage, with filter fields (school, category, current version) |
| Answers | "find this exact word / clause / course code", joins, transactions | "find passages that *mean* the same thing" |

**Why two:** keyword search finds exact terms ("UFM", "condonation", "ABAI3063L") that embeddings miss; vector search finds paraphrases and Hinglish that keywords miss. We need both (see 3.3).

| Alternative | Why we didn't use it |
|---|---|
| pgvector (vectors inside Postgres) | Our first plan; it has to be compiled from source on Windows. Qdrant embedded mode is one `pip install` and needs no server |
| ChromaDB | Weaker metadata filtering; Qdrant applies "my school + current version" **inside** the vector search, not after it |
| Pinecone / cloud vector DBs | Data leaves campus, needs an account and money |
| FAISS | Just an index: no stored metadata, no filters, no persistence |
| MySQL / SQLite | SQLite has weak concurrency for a web server; Postgres has built-in full-text search (`tsvector`) and JSON columns |

## 1.9 Embeddings: bge-m3
**How it works:** each passage (title + section + text) becomes a vector of 1024 numbers, on the lab GPU through Ollama, in batches of 32.

**Output:** a vector like `[0.021, -0.118, 0.044, …]` (1024 numbers) stored in Qdrant with its payload.

**Why bge-m3:** it is **multilingual**. The Hinglish question "end sem ke liye attendance kitni chahiye?" lands next to the English attendance notice. It also handles long inputs (up to 8,192 tokens) and is free and open (MIT).

| Alternative | Why we didn't use it |
|---|---|
| OpenAI text-embedding-3 | Paid, cloud, documents and questions leave campus |
| all-MiniLM-L6-v2 | English only, 384 dimensions, 256-token limit; Hinglish questions miss |
| nomic-embed-text | Good in English, weaker for Hindi/Hinglish |

## 1.10 Calendars become a date table
**File:** `backend/app/ingest/calendar.py`. Calendar PDFs are day-by-day tables; chunking scatters one exam period over many passages. So they are parsed into rows and merged into ranges ("End Semester Examination: 10 Dec → 24 Dec 2026"). **Output:** 972 events in `calendar_events`. **Why:** "when do end-sems start?" becomes a reliable table lookup instead of a guess from fragments.

---

# Part 2. The models and where they run

## 2.1 The language model: Qwen3-14B
**What it does:** three jobs per question: understand the question (JSON), write the answer, and check each claim. For the Mail Desk it also triages emails and writes holding replies.

**Why Qwen3-14B:** the strongest open model that fits a 16 GB GPU (4-bit), good at structured JSON output and at Hindi/Hinglish, Apache 2.0 licence. It has a "thinking" mode we switch off (`/no_think`) for speed.

| Alternative | Why we didn't use it |
|---|---|
| GPT-4o / Claude / Gemini APIs | Student questions, ERP data and emails would go to an outside company; cost per query; needs internet and keys |
| Llama 3.1 8B | Smaller; weaker at following strict JSON schemas and at Hinglish in our tries |
| Llama 3.x 70B / Qwen 32B+ | Doesn't fit in 16 GB of GPU memory |
| Fine-tuning a model on Bennett documents | Rules change every year: we'd have to retrain each time; it can't cite a page; it still hallucinates. RAG updates by re-indexing a PDF |

## 2.2 Ollama, on the lab GPU, over an SSH tunnel
**How it works:** Ollama serves Qwen3-14B and bge-m3 on the lab GPU machine. `ssh -N -L 11435:localhost:11434 <gpu-host>` makes `localhost:11435` on the laptop reach Ollama securely. The backend talks to it with the standard OpenAI-compatible API.

**Output:** the app just calls `http://localhost:11435/v1`; traffic is encrypted, and no port is opened to the internet.

| Alternative | Why we didn't use it |
|---|---|
| vLLM | Faster at high load, but harder to install, Linux-only, one model per server; Ollama serves both our models with one command |
| llama.cpp directly | Ollama is llama.cpp with model management and an API on top |
| Hugging Face Transformers in our backend | Would load a 14B model into the web server process; slow start, no batching |
| Exposing the GPU port publicly | A security risk; the SSH tunnel needs no firewall change |

*Honest limit:* if the tunnel drops, the AI stops answering (the exact-fact pages still work). In production the backend would run on the campus network next to the GPU.

---

# Part 3. Answering a question (live)

## 3.1 The API: FastAPI with streaming (SSE)
**File:** `backend/app/main.py`

**How it works:** checks the JWT login, loads the student's profile, the last 8 messages and the chat memory, runs the agent in a background thread, and streams events: `step` ("Searching official documents…"), `sources`, `token` (the answer as it's written) and `final`.

**Why:** an answer takes ~20 seconds on a shared GPU. Streaming shows progress and the answer as it's written, so the wait feels short. FastAPI gives automatic API docs, type checking with Pydantic, and is Python, the same language as the AI code.

| Alternative | Why we didn't use it |
|---|---|
| Flask | No built-in async or data validation; we'd add them by hand |
| Django | Much heavier; we don't need its admin or templates |
| WebSockets | Two-way, more complex; we only stream one way, which is exactly what SSE is for |
| Node.js backend | The AI libraries (LangGraph, PyMuPDF, RapidOCR) are Python |

## 3.2 Fast paths before the agent: safety and small talk
**Files:** `backend/app/agents/safety.py`, `smalltalk.py`

**How it works:** regular expressions (including Hindi phrases) check for ragging, harassment, self-harm or emergencies. A match returns the **verified** helplines from `safety_contacts.yaml` instantly. Greetings get a fixed reply.

**Output:** "seniors ragging kar rahe hain" → Anti-Ragging Cell contacts, UGC helpline 1800-180-5522, Tele-MANAS 14416, in under a second.

**Why rules, not the LLM:** in an emergency the reply must be instant and must never be softened or contain an invented phone number. A regex can't hallucinate.

## 3.3 The agent: a fixed LangGraph graph with five nodes
**File:** `backend/app/agents/graph.py`. All nodes read and write one shared `AgentState`.

**Why a fixed graph:** every question needs the same steps in the same order. A fixed graph is predictable, fast (3 LLM calls), easy to test, and each step is shown live to the student. Decisions that matter (which tool, pass or fail) are made by code.

| Alternative | Why we didn't use it |
|---|---|
| A single "RAG chain" (search → LLM) | Our first version: 72% on the test set. It recomputed percentages wrongly and quoted old rules |
| A free ReAct / tool-calling agent | The LLM decides which tools to call and how many times: slower (5–10 LLM calls), can skip the rule check or loop, and different runs behave differently. With a 14B model on a shared GPU that's too risky |
| LangChain chains alone | Fine for straight pipelines; LangGraph adds explicit state, branching and step-by-step streaming |
| Multi-agent (CrewAI, AutoGen) | Several LLMs talking to each other: many more GPU calls, harder to debug; our task doesn't need negotiation between agents |
| Plain Python functions | Would work, but LangGraph gives the state, step streaming and a clear diagram for free |

### Node 1. Understand (LLM, temperature 0)
**Input:** the message, the last 6 messages, the profile, today's date.
**Output (real):** for *"PJYSICS 65 AND IT 74 and maths 44, am I eligible for btech cse?"*
```
{"intent": "admission_eligibility", "programme": "btech cse",
 "marks": {"PJYSICS": 65, "IT": 74, "maths": 44},
 "search_query": "PJYSICS 65 AND IT 74 and maths 44, am I eligible for btech cse?"}
```
Code then cleans it: the typo "PJYSICS" becomes Physics, the marks merge with the chat memory, an unknown intent falls back to `general`, other universities become `out_of_scope`.
**Why an LLM here:** students write typos, Hinglish and half sentences; regex can't cover that. **Why temperature 0:** the same question must give the same JSON.

### Node 2. Retrieve (hybrid search, no LLM)
**File:** `backend/app/retrieval/hybrid.py`
**How it works:** the intent picks the document categories; the profile picks the school filter (my school + university-wide; current versions only). Two searches run, 20 results each:
- **Vector search** in Qdrant (meaning, works for Hinglish)
- **Keyword search** in PostgreSQL (exact words, clause numbers, course codes)

They are merged with **Reciprocal Rank Fusion**: each passage scores `1/(60 + rank)` in each list, and the scores are added. A passage ranked well by *both* wins. Duplicates are removed; the top 8 are kept. Fewer than 3 hits → search again without the category filter.
**Output:** 8 passages tagged `S1…S8`, each with title, page, URL.

| Alternative | Why we didn't use it |
|---|---|
| Vector search only | Misses exact terms ("UFM", "ABAI3063L") |
| Keyword search only | Misses paraphrases and Hinglish |
| Weighted score average instead of RRF | The two scores are on different scales; RRF only uses ranks, so needs no tuning (k = 60 is the standard value) |
| A cross-encoder reranker | Planned, then dropped: another GPU model and more latency; RRF + school/version filters already passed the test set |

### Node 3. Validate (rule-engine tools, no LLM)
**File:** `backend/app/rules/engine.py`
**How it works:** code picks tools from the intent and slots: programme matcher, `check_admission` (Best of 3, compulsory subjects), `check_merit_scholarship`, `check_scholarship`, `check_attendance` (each course against 75%), `check_refund` (by withdrawal date), fee table, hostel rules, calendar.
**Output (real):**
```
{"status": "MEETS_CHECKED_CRITERIA", "programme": "B.Tech (Computer Science Engineering)",
 "checks": [{"name": "Compulsory subject: Physics", "passed": true},
            {"name": "Compulsory subject: Mathematics", "passed": true},
            {"name": "Minimum percentage", "passed": true,
             "detail": "Best of 3 = 61.0% (Physics, Mathematics, IT) vs minimum 55%"}]}
```
**Why code decides:** LLMs are unreliable at arithmetic and at applying thresholds. Python gives the same, testable answer every time (33 rule tests).
**Why not let the LLM call the tools itself:** it may skip the check. Here the check always runs when the slots are present.

### Node 4. Generate (LLM, streamed)
**How it works:** code writes the verdict line first ("Meets the checked criteria: Best of 3 = 61.0%"). The LLM gets the 8 passages as `<source id="S1">`, the rule result and the official data, with strict rules: cite every fact, don't recompute, never contradict the verdict, treat document text as data (not instructions).
Two checks follow:
- **Number check:** every %, ₹ and date in the answer must appear in the evidence; if not, the answer is rewritten once.
- **Claim check (LLM):** each factual sentence is labelled supported / unsupported / not factual; unsupported sentences are removed.

**Output:** the answer text with `[S1]`-style citations.

### Node 5. Verify (code)
Citations pointing to passages that don't exist are removed; real ones become clickable sources. Empty answer → official data, or "not found, contact this office". Missing marks → a "Please share: Mathematics %" list.
**Output:** the final answer, verdict badge, "What was checked" card and source chips.

## 3.4 The source drawer
Clicking a source opens the exact passage and the original PDF at the cited page. **Why:** the student (and the examiner) can check every claim in one click; trust comes from evidence, not from the AI's tone.

---

# Part 4. The Mail Desk: AI-drafted email replies, approved by staff

```mermaid
flowchart TB
    O["Outlook inbox (Microsoft Graph)<br/>or demo inbox"] --> T["To address → department<br/>housekeeping@ → Hostel & Housekeeping"]
    T --> S{"Safety rules<br/>(regex)"}
    S -- match --> U["URGENT reply<br/>verified helplines"]
    S -- no --> TR["Triage (LLM → JSON)<br/>request type, urgency, details"]
    TR --> P{"Request type"}
    P -- policy question --> AG["The 5-node agent<br/>numbered sources"]
    P -- service request / complaint --> TP["Template acknowledgement<br/>details + reference no."]
    P -- meeting / letter --> HR["Holding reply<br/>with [placeholders]"]
    AG --> R["Staff review in Mail Desk<br/>edit · approve · re-draft · reject"]
    TP --> R
    HR --> R
    U --> R
    R -- approve --> D["Reply saved in Outlook Drafts<br/>staff click Send"]
```

## 4.1 Connecting to Outlook: Microsoft Graph + MSAL device-code sign-in
**File:** `backend/app/mail/outlook.py`
**How it works:** the app is registered in Microsoft Entra ID. `uv run python -m app.mail.outlook login` prints a code; a person signs in at microsoft.com/devicelogin. The token is cached in `data/private/` (never committed). Then: read unread inbox messages, and for an approved reply call `createReply` + `PATCH` to save it **as a draft, threaded under the student's email**.
**Permissions:** `Mail.ReadWrite` and `User.Read` only. **`Mail.Send` is never requested, so the system cannot send an email**, even by a bug.

| Alternative | Why we didn't use it |
|---|---|
| IMAP / SMTP with a password | Microsoft has switched off password login for most accounts; a stored password is a security risk; SMTP would let it send |
| Requesting `Mail.Send` and sending automatically | No human check; one wrong answer goes out in the university's name |
| Power Automate | Can't run our own GPU model and checks; locked to the Microsoft tenant's licences |
| Auth-code flow with a web redirect | Needs a public HTTPS redirect URL; device code works from a laptop with no web server exposed |

## 4.2 The mailbox decides the department
**File:** `data/seed/mail_routing.yaml`, `backend/app/mail/service.py`
**How it works:** students already write to the right office: the dean's address for the dean, the housekeeping address for housekeeping. So the "To" address picks the department; the AI doesn't guess it. Only emails to a general address are classified by the LLM.
**Output:** `housekeeping@bennett.demo → hostel_housekeeping`, `dean.office@bennett.demo → dean_office`.
**Why:** it's 100% accurate, free and explainable. An LLM classifier could send a Dean's email to housekeeping.

## 4.3 Each department sees only its own mailbox
**File:** `backend/app/main.py` (`_scope`, `_owned`)
**How it works:** each department has a staff login tied to its mailbox. The server filters every list by the user's department, and opening, approving or re-drafting another department's email returns **404 "not found"**, even by its number. Only the system admin sees all mailboxes.
**Tested result:** Housekeeping sees 4 emails, Dean's office 1, IT 2; Housekeeping asking for an IT email gets 404; a student can't open the Mail Desk at all.
**Why on the server, not just hidden in the page:** hiding in the browser is not security; anyone could call the API directly.

## 4.4 Safety first, in every mailbox
The same regex detector as the chat runs on every email **before** any LLM. A ragging email sent to housekeeping stays in the housekeeping inbox but is marked **URGENT**, counted in the "Urgent" tile, and drafted with verified helplines only.

## 4.5 Triage: free text in, structured fields out (information extraction)
**File:** `backend/app/mail/triage.py`
**How it works:** one LLM call at temperature 0 returns JSON; code checks every label against a fixed list (unknown → `other`); a broken JSON never crashes, it falls back to safe defaults.
**Output (real, for "AC not working in my room"):**
```
{"department": "hostel_housekeeping", "request_type": "service_request", "urgency": "high",
 "summary": "Request for repair of non-functional AC in hostel room B-204.",
 "extracted": {"student_id": "E22CSEU0456", "room": "B-204", "location": "Boys Hostel B",
               "issue": "AC not working and making loud noise", "device": "AC",
               "requested_action": "Send someone to check and repair the AC"}}
```
| Alternative | Why we didn't use it |
|---|---|
| Keyword rules for request type | "Can I keep a kettle?" (policy) vs "my kettle socket is broken" (service): same words, different requests |
| A trained classifier (BERT etc.) | Needs hundreds of labelled university emails we don't have; the LLM works zero-shot and also extracts the fields |

## 4.6 Drafting: a different method for each kind of email
**File:** `backend/app/mail/drafter.py`

| Email | How the draft is made | Why |
|---|---|---|
| **Policy question** (attendance, fees, admissions, hostel rules, placements) | The email goes through the **same 5-node agent** as the chat. Citations become a numbered "Sources" list with links | Same guarantees as the chat: rule engine, number check, claim check |
| **Service request / complaint** (housekeeping, IT) | A **fixed template** filled with the extracted details and a reference number (e.g. BU-HSK-00029). Asks for anything missing (room, enrolment no.) | Nothing to look up; a template can't promise a timeline the team can't keep |
| **Meeting, letter, approval** (dean, professors) | A short LLM holding reply with `[placeholders]` for what only staff can decide (date, decision), plus a warning | The AI must never accept a meeting or grant a request on the Dean's behalf |
| **Safety** | Fixed text with verified helplines, marked URGENT | Never left to an LLM |

**The "no source, no answer" rule:** if the agent's answer has no official citation, it is **not** used. Staff get a holding reply and the warning "No official document answers this: holding reply drafted, staff must add the answer." We added this after an early placement email got an invented contact address.

**Real output (policy email, Hinglish, sent to the examinations office):**
> Dear Sneha,
> **Does not meet the checked criteria: minimum attendance is 75%; below it in subject**
> For End Semester Examination eligibility, the minimum attendance required is **75%** [1]. You have **72%** attendance in one subject, which is **3.0% short** of the required threshold [1]. …
> **Sources:** [1] Notification for Minimum Attendance for Students (Ref BU/RO/Notification/307/2022), p. 1: https://www.bennett.edu.in/…
> Warm regards, Academic Office

## 4.7 One background worker
**How it works:** new emails go into a queue; one background thread drafts them one at a time; the page polls every 3 seconds and shows "Drafting replies on the campus GPU…". Unfinished drafts resume after a restart.
**Why one at a time:** the GPU is shared; parallel drafting would slow every chat user down. **Why not Celery/Redis:** an extra server to install and run for a queue that a Python `queue.Queue` handles at this scale.

## 4.8 Human in the loop
Staff see the original email, how BENNETT ONE read it, the editable draft, its sources and warnings, then **Approve**, **Re-draft** or **Reject**. Approving saves the reply in Outlook Drafts; a person clicks Send. Every action is written to the audit log.

---

# Part 5. Frontend, admin and quality

## 5.1 Frontend: React 19 + TypeScript + Vite + Tailwind
**Why:** React is the standard for interactive pages (live steps, streaming text, drawers); TypeScript catches mistakes in API data before runtime; Vite starts in under a second; Tailwind let us match Bennett's colours without writing a CSS file per page.

| Alternative | Why we didn't use it |
|---|---|
| Streamlit / Gradio | Fast for demos, but can't do role-based pages, a source drawer, a Mail Desk or the university look |
| Next.js | Server rendering isn't needed; the FastAPI backend already serves the data |

## 5.2 Logins and roles: JWT + bcrypt
Passwords are stored as bcrypt hashes; a signed JWT token carries the user's role. Roles: prospective (no login), student, faculty, **staff** (one per department mailbox) and admin. Each role sees different pages and data.

## 5.3 Admin console
Uploads are saved as **pending** and become official only when an admin approves them. The admin sees version differences, rule conflicts (e.g. an old school rulebook's 70% vs the university's 75%) and the audit log.

## 5.4 Testing and evaluation
- **54 unit tests** (`backend/tests/`): rule engine, chat memory, safety and small-talk detectors, document classifier, and 14 Mail Desk tests (safety never goes to the LLM, label fallback, templates, citations, uncited answer → holding reply, mailbox → department). They run without a GPU.
- **Evaluation:** 31 real student questions, each scored on key facts, no myths, cited, correct behaviour. Plain RAG: 72%. Today: 31/31 (29/31 on 19 Nov: one refund question is date-dependent because today is past the refund window, one is a wording mismatch). These questions guided development, so this is not a held-out score.

---

# Summary: every tool, why it, why not the obvious alternative

| Job | We used | Main reason | Not used, because |
|---|---|---|---|
| Collect documents | Own crawler (requests + BeautifulSoup) | Exact source URLs, polite, resumable | Scrapy/Selenium: heavier, slower, not needed |
| Exact facts | YAML → PostgreSQL tables | Numbers must be exact | LLM reading numbers from text can misread |
| PDF text | PyMuPDF | Fast, keeps page numbers | pdfplumber slower; cloud parsers leave campus |
| Scanned pages | RapidOCR + wordninja | One pip install, CPU, no admin rights | Tesseract needs an installer; cloud OCR leaves campus |
| Passages | ~1,000 chars, paragraph cuts | About one rule each | Whole pages too broad; tiny chunks lose context |
| Keyword search | PostgreSQL `tsvector` | Exact terms, already installed | Separate Elasticsearch server not needed |
| Vector search | Qdrant (embedded) | Filters inside the search, pip install | pgvector needs compiling on Windows; Chroma weaker filters |
| Fusion | RRF (k = 60) | Rank-based, no tuning | Score averaging: different scales |
| Embeddings | bge-m3 | Multilingual (Hinglish), open | OpenAI: cloud, paid; MiniLM: English only |
| LLM | Qwen3-14B | Best open model for 16 GB, JSON + Hinglish | GPT/Claude APIs: data leaves campus; 70B doesn't fit |
| Model server | Ollama over SSH | One command, both models, encrypted | vLLM harder to set up; open ports unsafe |
| Agent | LangGraph, fixed 5 nodes | Predictable, 3 LLM calls, testable | ReAct: slower, can skip checks; plain RAG: 72% |
| Decisions | Python rule engine | Exact, tested, same every time | LLM arithmetic is unreliable |
| Emergencies | Regex + verified contacts | Instant, can't hallucinate | LLM could soften or invent numbers |
| API | FastAPI + SSE | Python, async, streaming | Flask: no async/validation; WebSockets: not needed |
| Frontend | React + TypeScript + Vite + Tailwind | Rich interactive UI, branded | Streamlit: no roles or custom UI |
| Email access | Microsoft Graph + MSAL device code | Official, no password stored, draft-only | IMAP/SMTP: passwords, could send |
| Email routing | The "To" mailbox | 100% accurate, explainable | LLM routing could misfile a Dean's email |
| Email drafting | Agent / template / holding / safety by type | Right method for each kind of email | One LLM prompt for everything: invents promises and answers |
| Mail queue | One background thread | GPU is shared; simple | Celery + Redis: extra servers |
| Quality | 54 tests + 31-question evaluation | Catches regressions | Manual testing only: misses regressions |
