# Mail Desk: AI-drafted replies to student emails, approved by staff

Students write to the helpdesk, housekeeping, admissions, the examination office, deans and professors.
The Mail Desk reads each email, works out **which team** it's for and **what is being asked**, and writes a
**draft reply**. A staff member reviews and edits it. Approving saves the reply in **Outlook's Drafts folder**,
threaded under the student's email; staff click **Send** themselves.

**The system cannot send email.** It only ever asks Microsoft for `Mail.ReadWrite` and `User.Read`, never `Mail.Send`.

## One mailbox per department, and no department sees another's emails
Each department has its own mailbox (`mailbox` in `data/seed/mail_routing.yaml`): admissions, examinations, finance,
housekeeping, IT helpdesk, placements, the dean's office, the faculty office, student welfare and a general helpdesk.
- **The mailbox decides the department.** An email sent to the housekeeping mailbox belongs to Housekeeping; the AI only
  works out the request type, urgency and details. Safety detection still runs on every email, so a ragging email sent
  to housekeeping is flagged **URGENT** inside the housekeeping inbox.
- **Each department has its own staff login** (the mailbox address; demo password `bennett123`) and sees **only its own
  mailbox**. The server enforces this on every request: another department's email returns "not found", even by its number.
- The **admin** account sees all mailboxes. It's for setting up and supporting the system; remove it from production
  use if no one should have a cross-department view.

## Controller of Examinations: automatic drafts in the office's own words
Every email to the CoE mailbox (`examinations@bennett.demo` in the demo; `bennettone.coe@outlook.com` for the live
Outlook test) is handled like this, with no button to press:

1. **Every minute** the server checks Outlook (Inbox and Junk) for new mail.
2. **Is it a CoE email?** The AI compares it with the CoE's own FAQ (`data/coe/FAQ.xlsx`) and circulars
   (`data/coe/notices/`). A second check reads the actual answer text and drops anything that doesn't really answer
   the question.
3. **The draft:**
   - an FAQ fits: the CoE's own Auto-reply, **word for word**, plus a request for any detail that answer needs
     (e.g. course code and exam date for "result shows absent");
   - a circular fits: the relevant section **quoted word for word** ("As per the examination circular…"); old
     circulars are never presented as current (expired ones are skipped or quoted with a staff warning);
   - a CoE topic with no FAQ/circular: an answer from official documents with sources, or a holding reply, flagged;
   - not a CoE email: a polite reply naming the right office, flagged for staff to check.
4. **The draft is saved straight into Outlook Drafts**, threaded under the student's email. Staff open Outlook, check
   it and click Send. Editing in the Mail Desk and saving replaces that Outlook draft (never two drafts).
5. **Learning from edits:** when staff send, the system records whether they changed the draft. *Reply quality* in
   the Mail Desk shows, per FAQ, how often drafts go out unchanged and what staff usually change. Suggestions only;
   the Excel is never changed automatically.
6. **Conflicts:** when a circular or the FAQ changes, the system checks it against the FAQ answers, the academic
   calendar and old date sheets still in the knowledge base, and lists any disagreement under *Conflicts*.

**Updating it is a file change, not a code change:** edit the Excel, or add a circular as a `.md` file in
`data/coe/notices/` (copy the header of an existing one: `title`, `relates_to`, `issued`, `valid_until`,
`after_expiry`, and `not_for_replies` for office-only lines such as disciplinary warnings). `data/coe/` stays off
GitHub.

**Friendlier wording, same facts:** with `reply_style: expressive` (CoE setting in `mail_routing.yaml`) the AI rewrites
the office's answer to be warmer and clearer. Code checks that every number, date, amount, email and link is already in
the office's answer, and a second AI check rejects any added rule, step, place or request. If either fails, the office's
exact wording is used. Staff always see the exact wording under the draft.

**Learning from corrections:** if a CoE email was handled wrongly, staff pick the right answer under "How BENNETT ONE
read it" (*Wrong? It should be: …* → **Re-draft this way**). The email is re-drafted that way and remembered in
`data/coe/learned_examples.yaml`; the 3 most similar remembered examples are shown to the AI for every new email.

**Large test set:** `uv run python -m app.mail.gen_coe_tests` writes ~290 generated emails with known answers
(`data/coe/eval/generated.yaml`), split into a **dev** half (allowed for learning) and a **test** half (never learned
from). `eval_coe --set generated --split dev --learn` stores the dev mistakes as examples;
`eval_coe --set generated --split test --full` measures accuracy and, with an AI judge, the drafts' relevance,
faithfulness and handling.

**Testing:** `uv run python -m app.mail.eval_coe` runs 45 synthetic test emails (first result: 43/45 right reply,
45/45 correctly recognised as CoE or not). For the real number, `--make-template` creates
`data/coe/eval/real_emails.xlsx`: fill it with 30–50 past CoE emails (names removed) and the reply the office
sent, then run `--set real`.

**Updating the FAQ (no programmer needed):** *Mail Records → FAQ*. Staff edit, add or delete an answer, or upload a
whole new Excel (checked before it is used), and can download the current one. The Excel stays the single source:
the website rewrites `data/coe/FAQ.xlsx`, and the next email uses the change (no restart). Every change first saves
the previous version in `data/coe/faq_history/` (*Earlier versions → Go back to this*). FAQ numbers never change; a
new FAQ gets the next free number. *Try a question* drafts a reply to a sample email with the current FAQ, without
saving or sending anything. Each change is in the audit log and the run log. Code: `backend/app/mail/faq_admin.py`.

**The FAQ as a shared Excel (OneDrive / SharePoint):** the office keeps its FAQ Excel in OneDrive or SharePoint and
edits it there, in Excel, like any file. Every minute the server checks the file's version; when it changed, the new
file is checked (question and reply columns, at least one FAQ), the current FAQ is backed up, and the new one is used
from the next email on. A file that fails the check is not used: the last good FAQ stays and the problem is shown on
the FAQ page and in the run log. Read-only: nothing is written back. Set it up:
1. Put the Excel in the mailbox account's OneDrive (or share it with that account from SharePoint / another OneDrive).
2. In `backend/.env`: `FAQ_SHARED_URLS={"academics_exams": "BENNETT ONE FAQ/FAQ.xlsx"}` (a path in the signed-in
   account's OneDrive) or `{"academics_exams": "https://...sharing link..."}`. Kept out of git.
3. Sign in once with file access: `uv run python -m app.mail.outlook login --files` (adds `Files.Read.All`, read-only;
   for a Bennett mailbox, IT grants it together with `Mail.ReadWrite`). Without it the mail part still works.
While a shared Excel is set, the FAQ page shows its link, when the last change was used and who saved it, and a
**Check now** button; editing on the website is switched off (it would be overwritten). Code: `backend/app/mail/faq_remote.py`.

**Adding a new circular (no programmer needed):** *Mail Records → Circulars → Upload circular*. A photo, a PDF
(typed or scanned) or a text file. The text is read on our own server: PDF text directly, photos and scanned pages
with offline OCR (RapidOCR), so the circular never leaves the university. The AI then splits it into the circular's
own sections (wording copied, not rewritten) and reads its title, issue date and "valid until" date. About a minute
later it is listed under *Waiting for your check*: staff see the original next to the extracted text, correct any
reading errors, and click **Publish: use for replies**. From the next email on, replies can quote it word for word.
Nothing uploaded is used until a person publishes it. Sections whose words are not in the original are flagged,
and so is every OCR read (check names, dates and numbers). After its "valid until" date a circular is no longer
quoted; **Stop using** moves it to the archive. Code: `backend/app/mail/circulars.py`; files are stored in
`data/coe/notices/` (published), `pending/`, `originals/` and `archived/`.

## Run log (shared folder)
Every step for every email is written as one line to a **shared folder**, so it can be followed from any laptop
without logging in to the server: received → how it was read (FAQ / circular / redirect / holding reply, and which
one) → drafted (time taken) → saved in Outlook Drafts → approved / edited / sent by staff, plus every error (Outlook
connection, AI server, saving a draft). A repeated error is written once, then "working again" when it recovers.
```
2026-12-02 18:16:08  #49   DRAFTING   "Concern regarding the admit card" from <student name>
2026-12-02 18:16:31  #49   READ AS    office_faq · department academics_exams · used: FAQ #2, How to Download the Admit Card, ...
2026-12-02 18:16:31  #49   DRAFTED    in 23 s · 4 note(s) for staff
2026-12-02 18:16:36  #49   OUTLOOK    draft saved in Outlook Drafts (automatic)
```
Folder: `MAIL_LOG_DIR` in `backend/.env` (a network share or a synced OneDrive / Google Drive folder); by default
`OneDrive/BENNETT ONE logs` on the computer running the backend. One file per day (`mail-YYYY-MM-DD.log`). Only
names, subjects and decisions are written, never email addresses or email text. Code: `backend/app/mail/runlog.py`.

## The mail record (database)
Every email and every reply is stored in PostgreSQL, organised so it can be searched and reported on:

| Table | One row per | Holds |
|---|---|---|
| `mail_contacts` | sender (student) | email, name, latest enrollment no., first and last contact |
| `mail_threads` | conversation (Outlook thread) | subject, mailbox, department, **topic** (e.g. "FAQ #15 · Rechecking/Re-revaluation"), status open → answered → closed, opened, last activity, first reply |
| `mail_messages` | email, in order | IN (from the student) or OUT (the reply that went out), full text, date, details found (enrollment no., course code, exam date), whether staff changed the AI draft |
| `mail_draft_versions` | version of a reply | v1 AI draft → re-drafts / staff edits → what was sent, with which FAQ or circular it used |
| `mail_items` | email being worked on | the Mail Desk's queue (how it was read, current draft, warnings) |
| `audit_log` | action | who did what, when |

A student's follow-up in the same Outlook thread joins the same conversation and re-opens it. Existing emails were
moved into the record automatically.

**Mail Records** page (staff see only their own department):
- **Conversations:** search by student email, name, enrollment no., subject or text; filter by status, topic, dates,
  or only overdue (open for more than 3 working days, the CoE's own norm); **Export to Excel** (a Conversations sheet
  and a Messages sheet with every email and reply).
- **Statistics:** conversations, open / answered, average reply time in working days, % within 3 working days,
  overdue count, topics students write about, emails per week.
- In the Mail Desk, each email shows the **student's history**: the conversation so far, the versions of the reply,
  and earlier conversations with the same student (only within the staff member's own department). If a student
  has written 3 or more emails in 14 days, the draft gets a note to check the history first.

## How each email is handled
| Email | Draft |
|---|---|
| Policy question (admissions, attendance, fees, scholarships, hostel rules) | Answered by the BENNETT ONE agent from official documents, with a numbered source list |
| Service request or complaint (housekeeping, IT) | Acknowledgement listing the details found (room, issue, student ID), the team it's routed to, and a reference number. It asks for missing details and promises no timelines |
| Meeting, letter or approval request (deans, professors) | A short holding reply with `[placeholders]` for whatever staff must decide |
| Ragging, harassment, self-harm | Marked **URGENT**, with verified helplines; detected by fixed rules, never left to the AI |

Team names and signatures: `data/seed/mail_routing.yaml`. Demo emails: `data/seed/demo_inbox.yaml`.

## Using it
Sign in as an admin → **Mail Desk**. Click **Load demo inbox** (no Outlook needed), or **Sync Outlook** once it's connected.
Select an email → check how it was read → edit the draft → **Approve**, **Re-draft** or **Reject**. Every action is in the audit log.

## Connecting a personal Outlook.com mailbox (demo, about 10 minutes)
1. Create a test mailbox at outlook.com (e.g. a "helpdesk demo" address) and send it a few emails from another account.
2. Open **https://portal.azure.com**, sign in with that Outlook.com account, and go to **Microsoft Entra ID → App registrations → New registration**.
   - Name: `BENNETT ONE Mail Desk`
   - Supported account types: **Personal Microsoft accounts only**
   - Redirect URI: leave empty → **Register**
3. In the new app:
   - **Authentication** → *Advanced settings* → **Allow public client flows: Yes** → Save
   - **API permissions** → Add a permission → Microsoft Graph → **Delegated** → `Mail.ReadWrite` → Add
   - Copy the **Application (client) ID** from **Overview**
4. In `backend/.env` add:
   ```
   MS_CLIENT_ID=<the Application (client) ID>
   MS_TENANT=consumers
   ```
5. Sign in once (the token is cached in `data/private/`, which is git-ignored):
   ```
   cd backend
   uv run python -m app.mail.outlook login
   ```
   Open the link it prints, enter the code, sign in with the test mailbox and accept the permissions.
6. Restart the backend. The Mail Desk shows **Outlook connected**; click **Sync Outlook**.

## Connecting university mailboxes (later)
Bennett IT registers the same app in the **Bennett Microsoft 365 tenant**, grants admin consent for `Mail.ReadWrite`
on the chosen shared mailboxes (helpdesk, admissions, hostel office, a dean's office), and gives us the tenant ID.
Then set `MS_TENANT=<Bennett tenant id>` and `MS_CLIENT_ID=<app id>`. No code changes.

## Privacy
Emails are processed by the self-hosted model on the campus GPU; no email content goes to an outside AI service.
Microsoft Graph is used only to read the inbox and save drafts in the university's own Microsoft 365.
