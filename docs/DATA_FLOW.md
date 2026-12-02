# BENNETT ONE: How Data Flows Through the System

*Every step, from a PDF on bennett.edu.in to a cited answer on the student's screen: what each step does, what goes in, what comes out, and where it lives in the code.*

The system works in two phases:

- **Part A: Offline (done once, re-run when documents change).** Collect the official documents and turn them into a searchable knowledge base.
- **Part B: Live (every question).** Understand the question, find the right passages, apply the rules, write the answer, and check it.

```mermaid
flowchart TB
    subgraph A["Part A: Offline, build the knowledge base"]
        A1["1 Crawl bennett.edu.in<br/>353 pages · 461 PDFs"] --> A2["2 Parse structured data<br/>fees · criteria · policies → YAML"]
        A1 --> A3["3 Select & classify<br/>384 useful files"]
        A3 --> A4["4 Extract text<br/>PyMuPDF, page by page"]
        A4 --> A5["5 OCR scanned pages<br/>RapidOCR + wordninja"]
        A4 --> A6["6 Chunk<br/>~1000-char passages"]
        A5 --> A6
        A6 --> A7["7 Version<br/>newest = current"]
        A7 --> A8["8 Store in PostgreSQL<br/>text + keyword index"]
        A7 --> A9["9 Embed with bge-m3<br/>store in Qdrant"]
        A2 --> PG
        A8 --> PG[("PostgreSQL")]
        A9 --> QD[("Qdrant")]
    end
    PG --> B4["Part B: the live agent answers questions<br/>from these two databases (diagram on the Part B page)"]
    QD --> B4
```

---

# Part A: Building the knowledge base (offline)

## Step 1. Crawling the website
**File:** `scraper/crawl.py` (plus `scraper/fetch_page_pdfs.py` for pages full of PDF links)

**What it does:** visits the public bennett.edu.in site page by page, saves each page, and downloads every linked PDF.

| | |
|---|---|
| **Starts from** | ~28 seed pages: programmes, schools, admissions, fee structure, scholarships, registrar notices, examination department, ordinances, hostels, placements |
| **Follows** | only links inside those sections |
| **Politeness** | reads `robots.txt` first and skips anything it disallows; waits **1 second** between requests; identifies itself as a student research crawler |
| **Caching** | a file already on disk is never downloaded again, so the crawl can stop and resume safely |
| **HTTPS** | pages are fetched over HTTPS like a browser does; HTTPS only encrypts the connection, it doesn't block public pages |

**Output:**
- `data/raw/html/*.html`: the raw web pages
- `data/raw/text/*.txt`: cleaned page text
- `data/raw/pdf/YYYY/MM/*.pdf`: the PDFs, kept in the site's own upload-date folders
- `data/raw/manifest.jsonl`: one line per file with its `url`, the page it was `found_on`, a `sha256` fingerprint, its size and `fetched_at` time

**Totals:** 353 web pages and 461 PDFs, about 2 GB.

**Why the manifest matters:** every answer can point back to the exact official URL. If Bennett changes a document, the same URL gets a new fingerprint, which tells us there's a new version.

## Step 2. Structured data (exact facts)
**Files:** `scraper/parse_seed.py` → `data/seed/*.yaml` → `backend/app/db/load_seed.py` → PostgreSQL

Some facts must be **exact**, never paraphrased by an AI: fees, eligibility rules, scholarship bands. These are pulled out of the pages into structured files:

| File | Contents | Loaded into |
|---|---|---|
| `schools.yaml`, `programmes.yaml` | 9 schools, 133 programmes | `schools`, `programmes` tables |
| `eligibility.yaml` | 47 programmes' rules: minimum %, compulsory subjects (e.g. Physics + Maths), excluded vocational subjects, IB credits | `admission_criteria` |
| `fees.yaml` | 65 programmes' AY 2026-27 tuition by year, hostel and other charges | `fee_structures` |
| `merit_scholarships.yaml` | Admission scholarship bands (e.g. JEE 90–100 percentile → 50%) | read by the rule engine |
| `policy_facts.yaml` | Key rules with the exact quote, URL and page: 75% attendance, scholarship continuation, refund dates, hostel rules | read by the rule engine |
| `safety_contacts.yaml` | Verified anti-ragging and mental-health helplines | read by the safety fast path |

**A trap we avoided:** programme pages contain hidden, commented-out fee blocks with *older* numbers. The parser ignores HTML comments and takes fees only from the official fee-structure page.

## Step 3. Selecting and classifying files
**File:** `backend/app/ingest/classify.py`

Not every file is useful. Moot-court score sheets, newsletters and journals would only add noise to search results.

- **Keep** files whose names match useful words: rule, policy, calendar, attendance, exam, fee, scholarship, hostel, form, notice…
- **Drop** files matching noise words: newsletter, moot, score, journal…
- **Drop** files over 15 MB (scanned curriculum books).
- **Always keep** the university Annual Report.

Each kept file gets **metadata**, which later controls search:

| Field | Example | Used for |
|---|---|---|
| `school_id` | `SOL`, or empty = university-wide | a Law rule never reaches an AI student |
| `category` | attendance, exam, fees, calendar… | narrowing the search to the right kind of document |
| `family` | "scholarship policy" | grouping different years of the same policy |
| `academic_year` | 2025-26 (from the file name) | deciding which version is current |
| `audience` | enrolled / prospective / all | who the document is for |

**Result:** 384 files selected (119 PDFs and 265 web pages).

## Step 4. Extracting the text
**File:** `backend/app/ingest/pipeline.py`

**PyMuPDF** reads each PDF **page by page**, keeping the page number so every answer can cite "p. 10". The text is cleaned: extra spaces removed, odd bullet characters fixed, repeated blank lines collapsed. Web pages use the cleaned text saved by the crawler.

## Step 5. OCR for scanned pages
**File:** `backend/app/ingest/ocr.py`

Many official notices are printed, signed, stamped and **scanned**, so the PDF contains only an image. A computer sees a blank page.

1. If a page has **fewer than 40 characters** of text, it's treated as scanned.
2. The page is rendered as an image at **200 DPI**.
3. **RapidOCR** reads it: PaddleOCR's models on ONNX Runtime, a single `pip install`, CPU only, no admin rights needed.
4. The detected lines are sorted top to bottom, then left to right, to keep reading order.
5. **wordninja** splits words that OCR glued together: "Theminimum" → "The minimum".
6. The result is **cached** in `data/raw/ocr/<sha256>.json`, so each page is OCR'd only once.

**Scale:** 62 scanned PDFs, 497 pages, about 25 minutes, split between the laptop and the lab server.

**Output example** (the 75% attendance notice, which is a scan):
```
RefNo.:BU/R0/Notification/307/2022
08th September,2022
The Competent Authority has approved that the students should have a minimum
attendance of 75% to become eligible for appearing in the End Semester Examination
```
OCR isn't perfect on noisy letterheads ("BU/R0" with a zero), which is why critical numbers are also kept in the structured data from Step 2.

## Step 6. Chunking into passages
**File:** `backend/app/ingest/pipeline.py` (`chunk_pages`)

A 179-page PDF is far too big to give the LLM. Each page is cut into **passages of about 1,000 characters**, roughly one rule each:

- Cuts happen at **paragraph boundaries**, so a rule isn't split mid-sentence.
- **One paragraph overlaps** between neighbouring passages, so context isn't lost at the cut.
- The nearest **heading** is remembered as the passage's `section` (e.g. "12. Attendance").
- Very long paragraphs are split at a sentence end.

**Why ~1,000 characters?** Smaller, and a rule loses its context ("…shall not be eligible", for what?). Bigger, and one passage mixes topics, so matches become vague.

## Step 7. Versioning
**File:** `backend/app/ingest/pipeline.py`

Bennett publishes new versions of the same policy every year (Scholarship Policy 24-25 → 25-26 → 26-27). Files with the same `family` are grouped and sorted by academic year and date:

- the **newest** becomes `is_current = true`
- older ones are kept, linked with `supersedes_id`, but **never used in answers**
- same-year duplicates (e.g. a file and its `_compressed` copy) are merged

## Step 8. Storing in PostgreSQL
Three tables hold the documents:

| Table | One row per | Holds |
|---|---|---|
| `documents` | policy family | title, category, school, status (approved / pending) |
| `document_versions` | version of that policy | year, source URL, file path, fingerprint, page count, `is_current` |
| `chunks` | passage | page, section, text, and a **`tsvector`** full-text index for keyword search |

## Step 9. Embedding and storing in Qdrant
Each passage is turned into a **1024-number vector** by **bge-m3** (running on the lab GPU through Ollama). The text embedded is *title + section + passage*, so the vector knows which document it came from. Requests go in batches of 32, with automatic retries (2 to 32 s) if the SSH tunnel blips.

Each vector is stored in **Qdrant** with a payload: chunk id, document, title, page, section, URL, `school_id`, `category`, `academic_year`, `is_current`. These payload fields are what the search filters on.

## Step 10. Calendars become a date table
**File:** `backend/app/ingest/calendar.py`

A calendar is a day-by-day table, and chunking spreads one exam period over several passages. So calendar PDFs are parsed into rows (date, teaching day or holiday, event), and consecutive days are merged into ranges: "End Semester Examination: 10 Dec → 24 Dec 2026". That gives **972 calendar events** in the `calendar_events` table.

## Result of Part A
| | |
|---|---|
| Documents | **364** (one current version each) |
| Versions | **382** |
| Searchable passages | **8,508** |
| Schools / programmes | 9 / 133 |
| Eligibility criteria / fee structures | 47 / 65 |
| Calendar events | 972 |

---

# Part B: Answering a question (live)

```mermaid
flowchart TB
    Q["Student types a question"] --> API["FastAPI: login, profile,<br/>last 8 messages, chat memory"]
    API --> S{"Safety or<br/>small talk?"}
    S -- yes --> FAST["Instant fixed reply<br/>(no LLM)"]
    S -- no --> U["1 Understand<br/>LLM → intent + slots"]
    U --> R["2 Retrieve<br/>vector + keyword search, RRF"]
    R --> V["3 Validate<br/>rule-engine tools"]
    V --> G["4 Generate<br/>LLM writes, numbers + claims checked"]
    G --> F["5 Verify<br/>citations, fallback, warnings"]
    F --> OUT["Answer streamed to the browser<br/>memory saved"]
```

## Step 11. The browser sends the question
**Files:** `frontend/src/pages/Chat.tsx`, `frontend/src/lib/api.ts`

The React app sends the message to `POST /api/chat/stream`, with the login token if the student is signed in, and the chat's session id.

## Step 12. The API prepares the context
**File:** `backend/app/main.py`

FastAPI:
- checks the **JWT** login token and loads the **profile** (school, programme, semester, and the demo student's ERP attendance)
- loads the **last 8 messages** of this chat
- loads the **chat memory** saved with the previous answer (marks, programme, scores already given)
- starts the agent in a background thread and **streams** its progress back as Server-Sent Events: `step`, `sources`, `token`, then `final`

## Step 13. Fast paths (before the agent)
**Files:** `backend/app/agents/safety.py`, `smalltalk.py`

- **Safety:** ragging, harassment, self-harm or emergency words (including Hindi phrases) → verified helplines from `safety_contacts.yaml`, instantly, with **no LLM**, because an AI could soften or invent details.
- **Small talk:** "hello", "what can you do" → an instant fixed reply.

Everything else goes to the agent.

## Step 14. The agent (LangGraph, five nodes)
**File:** `backend/app/agents/graph.py`. All nodes share one `AgentState`.

**1. Understand** (calls the LLM, Qwen3-14B, temperature 0)
- Input: the message, the last 6 messages, the profile, today's date.
- Output: a JSON with the **intent** (14 types plus out-of-scope and greeting), about **20 slots** (marks, CGPA, JEE percentile, attendance, dates…) and a **search query**.
- Code then: falls back to `general` if the JSON fails; forces `out_of_scope` for other institutions; **merges chat memory** (new marks added subject by subject).

**2. Retrieve** (search tool, no LLM)
- The intent decides the **categories** (attendance → attendance, rules, exam documents).
- The profile decides the **school filter** (my school + university-wide).
- **Vector search** in Qdrant (meaning) and **keyword search** in PostgreSQL (exact words), 20 results each, merged with **Reciprocal Rank Fusion**: score = Σ 1/(60 + rank).
- Near-duplicates are removed and the **top 8** kept. Fewer than 3 hits → search again without the category filter.

**3. Validate** (rule tools, no LLM). Code picks tools from the intent and slots:
- programme matcher (`_best_match`: "cse" → B.Tech CSE)
- `check_admission` (Best of 3, IB, graduation %)
- `check_merit_scholarship`, `check_scholarship`
- `check_attendance` (each course against 75%)
- `check_refund` (amount by withdrawal date)
- fee table, hostel rules, calendar table

A tool error is caught, so the answer continues without that check and shows a warning.

**4. Generate** (calls the LLM, streamed)
- **Code writes the verdict line first**, e.g. "Meets the checked criteria: Best of 3 = 61.0%".
- The LLM receives the 8 passages as `<source id="S1">`, the rule result and the official data, with strict rules: cite every fact, don't recompute numbers, never contradict the verdict, treat document text as data.
- **Number check:** every number in the answer must appear in the evidence, otherwise the LLM rewrites the answer once.
- **Claim check** (LLM call): each factual sentence is labelled supported / unsupported / not factual, and unsupported sentences are removed.

**5. Verify** (code)
- Empty answer after the checks → official data, or "not found, contact this office"
- Citations to passages that don't exist are removed; real ones become clickable sources
- Warnings are added; if marks are missing, a "Please share: …" list is added

## Step 15. Saving and showing the answer
- The API saves the question and answer in `chat_messages`, with the **memory** (extracted slots) for the next message.
- The browser shows the **verdict badge**, the answer, a **"What was checked"** card and **source chips**.
- Clicking a source opens the **source drawer**: the exact passage (`/api/chunks/{id}`) and the original PDF at the cited page (`/api/versions/{id}/file`).

---

# Part C: Admin and quality

## Step 16. Admin console
**File:** `backend/app/main.py` (admin routes), `frontend/src/pages/Admin.tsx`

- **Upload:** a new PDF is saved as **pending**. It never becomes official just because someone uploaded it.
- **Approve / reject:** an admin decides; approved documents are indexed by the ingestion job.
- **Version diff** between two versions of a policy, **conflicts** (e.g. the old SCSET 70% attendance rule vs the university's 75%), and an **audit log** of every action.

## Step 17. Testing and evaluation
- **41 unit tests** (`backend/tests/`): rule engine, chat memory, safety and small-talk detectors, document classifier. They run on every push in GitHub Actions.
- **Evaluation** (`backend/app/eval/run.py`, `data/eval/gold.yaml`): 31 real student questions, each scored on four checks: key facts present, no known myth repeated, official source cited, correct behaviour. Result: **31/31** (first version: 21/29). These questions guided development, so this isn't a held-out score.

---

# One question, traced through every step

A student asks, in a new chat: **"end sem ke liye attendance kitni chahiye?"**

| Step | What happens |
|---|---|
| Offline (A1–A9, done earlier) | The scanned notice BU/RO/Notification/307/2022 was crawled, OCR'd, chunked, versioned as current, stored, and embedded |
| Browser → API | Message sent; no login, so no profile; a new chat, so no memory |
| Fast path | No safety or small-talk words → on to the agent |
| 1 Understand | LLM returns `{"intent": "attendance", "uses_my_attendance": true, "search_query": "end sem ke liye attendance kitni chahiye?"}` |
| 2 Retrieve | Categories: attendance, rules, exam. bge-m3 is multilingual, so the Hinglish query matches the English notice; RRF puts it in the top 8 |
| 3 Validate | No attendance numbers given → no rule verdict; the passages carry the answer |
| 4 Generate | The LLM writes: "a minimum attendance of **75%** is required… [S4]". Every number is in the evidence; every claim is supported |
| 5 Verify | [S4] → "Notification for Minimum Attendance for Students · p. 1" |
| Browser | The answer appears with a source chip; clicking it opens the exact passage and the PDF at page 1 |

---

# File map

| Step | File |
|---|---|
| Crawl | `scraper/crawl.py`, `scraper/fetch_page_pdfs.py` |
| Structured data | `scraper/parse_seed.py`, `data/seed/*.yaml`, `backend/app/db/load_seed.py` |
| Classify | `backend/app/ingest/classify.py` |
| Extract, chunk, version, store, embed | `backend/app/ingest/pipeline.py` |
| OCR | `backend/app/ingest/ocr.py` |
| Calendar table | `backend/app/ingest/calendar.py` |
| Database tables | `backend/app/db/models.py` |
| Model calls (LLM + embeddings) | `backend/app/llm/llm_client.py` |
| Search | `backend/app/retrieval/hybrid.py` |
| Agent | `backend/app/agents/graph.py`, `safety.py`, `smalltalk.py` |
| Rule engine | `backend/app/rules/engine.py` |
| API | `backend/app/main.py` |
| Frontend | `frontend/src/pages/Chat.tsx`, `frontend/src/components/SourceDrawer.tsx` |
| Tests and evaluation | `backend/tests/`, `backend/app/eval/run.py` |
