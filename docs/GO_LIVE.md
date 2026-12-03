# Tomorrow: connect the CoE mailbox (about 10 minutes)

The Mail Desk already runs on the lab server and restarts by itself. Tomorrow you only connect the CoE's real
mailbox. Everything is done on the website, with no terminal.

## Bring
1. The **two IDs from IT**: *Application (client) ID* and *Directory (tenant) ID*. Ask IT for them in advance (email below).
2. The **person who has the CoE mailbox password**, with their phone.
3. Your laptop on the campus network.

## Steps
1. Open **http://10.14.8.142:8000**, sign in with the **CoE login** (examinations@bennett.demo) and click
   **Setup & status** at the top.
2. Check that the top box is green. The "Outlook mailbox" line may be red, which is fine: it's not connected yet.
3. In **Connect the office's mailbox**, fill in:
   - **1.** Application (client) ID from IT
   - **2.** Directory (tenant) ID from IT
   - **3.** The CoE's email address (e.g. `coeoffice@bennett.edu.in`)
   - **4.** Leave empty

   Click **Connect**.
4. A big code appears. The CoE person, on their phone:
   1. opens **microsoft.com/link**;
   2. types the code;
   3. signs in with the CoE email and password;
   4. clicks **Accept**.
5. The page turns green: **Connected**. The CoE login stays the same as before (below).
6. **Test:** from your phone, email the CoE address, e.g. *"I can't download my admit card"*. In 1–2 minutes a reply
   appears in the CoE's **Outlook → Drafts**. Staff read it and click Send themselves. The system never sends email.

## CoE login for the website (unchanged)
- Email: **examinations@bennett.demo**
- Password: the one you already have

They can change the password after signing in (key icon, top right).

## If something goes wrong
- **The page shows a red message after the code:** nothing was changed. The message says why in plain words, e.g.
  *"IT has not given admin consent yet"*. Ask IT to fix that one thing, then click **Connect** again.
- **The code expired** (15 minutes): click **Connect** again for a new code.
- **No draft after 3 minutes:** on Setup & status, click **Check again** and **Show** (Today's log). The log says
  what happened to the email.

## What it does by itself
- Ignores emails already in the CoE inbox; only new emails get a draft.
- Removes the test emails from the records.
- Checks the mailbox every minute, day and night, and restarts by itself if the server reboots.

---

## Email to Bennett IT (send before the meeting)

> **Subject:** App approval for the CoE Mail Desk (read mail and save drafts, no sending)
>
> Dear IT team,
>
> The Office of the Controller of Examinations will use the BENNETT ONE Mail Desk. It reads emails that arrive in the
> CoE mailbox and saves a suggested reply in the mailbox's **Drafts** folder. CoE staff check every draft and send it
> themselves. **The system cannot send email:** it never asks for the Mail.Send permission.
>
> Could you please:
> 1. Register an app in Microsoft Entra ID → App registrations → **New registration**:
>    name **BENNETT ONE Mail Desk**, supported account types **Accounts in this organizational directory only**,
>    no redirect URI.
> 2. In the app: **Authentication** → *Allow public client flows* = **Yes** → Save.
> 3. **API permissions** → Add → Microsoft Graph → **Delegated**:
>    `Mail.ReadWrite`, `User.Read`, `offline_access`, `Files.Read.All`. Then **Grant admin consent for Bennett University**.
> 4. Send us the **Application (client) ID** and the **Directory (tenant) ID** (both on the app's Overview page).
>
> The app runs on the university network (server 10.14.8.142) and only needs outgoing access to
> graph.microsoft.com and login.microsoftonline.com. The person who holds the CoE mailbox password signs in once.
>
> Thank you.
