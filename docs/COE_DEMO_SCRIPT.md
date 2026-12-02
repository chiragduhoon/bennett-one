# CoE Mail Desk: demo script

*About 10 minutes. Every email below was tested on 1 Dec 2026 and gives the result described.*

## The evening before
1. `cd C:\Users\pooja\Desktop\Github\bennett-one` → `.\scripts\start.ps1` (or `powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1`).
   Keep the three windows open: GPU tunnel, backend, website.
2. GPU free and the model server up:
   ```
   ssh chirag "nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv; curl -s -o /dev/null -w '%{http_code}' localhost:11434/api/tags"
   ```
   Memory used below ~4,000 MiB and `200` = good. If it prints `000`, the model server stopped: ask for it to be restarted.
3. Send ONE test email from your phone to **bennettone.coe@outlook.com**, wait 2 minutes, check it appears in the Mail
   Desk and in **outlook.live.com → Drafts** (signed in to the connected Microsoft account).
4. In outlook.live.com: open **Junk**, select your test email, click **Not junk** (so the demo emails land in the Inbox).

## 30 minutes before
- Start everything again if the laptop slept; ask one test question in the chat to warm up the model.
- Browser tabs: (1) http://localhost:5173/login → **Staff · …** or sign in as `examinations@bennett.demo` / `bennett123`
  → **Mail Desk**; (2) **outlook.live.com** → Drafts; (3) **Mail Records**.
- Phone ready with the emails below typed as drafts (send them live).

## The demo
**1. The problem (30 s).** "The CoE office gets emails every hour and answers most of them with standard replies. The
system reads each email as it arrives, decides whether it is for the CoE, and drafts the reply in the office's own
words, straight into Outlook Drafts. A person still sends every reply: it has no permission to send."

**2. Live email: an FAQ (2 min).** From the phone, to bennettone.coe@outlook.com:
> *Subject:* Result shows absent · *Body:* Sir I was present in my DBMS exam but my result shows absent. Please help.

Within about a minute (no button) it appears in the Mail Desk: **Office FAQ reply · FAQ #1**. Show: the CoE's own
answer, the line asking for the course code and exam date, the "With Regards, Office of the Controller of Examinations"
signature with the office email and landline. Switch to **Outlook → Drafts**: the reply is there, under the student's
email. "Staff just check it and click Send."

**3. Live email: a circular (1 min).**
> What is the reporting time for shift B and how long is the exam?

→ quotes the date-sheet circular's **Reporting Time** and **Exam Duration** sections word for word.

**4. Live email: not for the CoE (1 min).**
> The AC in my hostel room C2-712 is not working.

→ "handled by the **Hostel & Housekeeping Office**, not this office", flagged for staff.

**5. Live email: a personal request (1 min).**
> I was hospitalised on the day of my exam and missed it. I have a medical certificate. Can I get a make-up exam?

→ an empathetic holding reply, **no decision**: "We will get back to you with a decision by [date]." "The AI never
decides an exception; the office does."

**6. Staff correct it, and it learns (1 min).**
> Please send the topper list of my batch.

→ it redirects to the Dean's office. Under *How BENNETT ONE read it* → **Wrong? It should be:** → *No standard answer:
staff decide* → **Re-draft this way**. "It re-drafts and remembers: similar emails are handled this way from now on."

**7. The record and the numbers (2 min).** **Mail Records**: every conversation by student and topic, search,
**Export to Excel**, **Statistics** (reply time vs the CoE's 3-working-day norm), **Reply quality** (how often drafts go
out unchanged), **Conflicts** (circulars that disagree with the calendar or old documents).

> "We tested it on **628 different emails**: 91% handled correctly on emails it had never seen, 98% correctly recognised as CoE or
> not, 95–99% of drafts faithful to the office's facts. Every number in a reply is checked against the office's text."

## If something goes wrong
| Problem | Do this |
|---|---|
| The email doesn't appear after 2 minutes | It may be in Junk (the system checks it, but give it another minute); or the backend window closed: show an earlier email instead |
| "Drafting…" never finishes | The GPU or tunnel dropped: switch to the drafts already in the Mail Desk |
| Outlook Drafts doesn't show the reply | Refresh outlook.live.com; the draft is also visible in the Mail Desk |

## Questions you may get
| Question | Answer |
|---|---|
| Can it send emails by itself? | No. It only has read and draft permission; a person clicks Send in Outlook |
| Does it make up answers? | Answers come from the CoE's own FAQ and circulars; every number, date and contact is checked against them; if no answer exists it writes a holding reply for staff |
| What if the CoE changes a rule? | Edit the FAQ Excel or add a circular file; the next email uses it. No code change |
| What if it gets one wrong? | Staff correct it in one click; it is re-drafted and remembered for similar emails |
| Student data? | The AI runs on the campus GPU; emails never go to an outside AI company |
| How accurate is it really? | 91% on unseen generated emails, 94% on 19 real student questions. The real number should come from 30–50 past CoE emails, which we can test next |
