"""Go-live for one office's mailbox, in one command on the server (asks three questions, does the rest):

    cd ~/bennett-mail/app/backend && .venv/bin/python -m app.mail.golive            # connect the office's mailbox
    .venv/bin/python -m app.mail.golive check                                      # is everything working?
    .venv/bin/python -m app.mail.golive password someone@bennett.edu.in            # new password for a login

`connect` (the default):
  1. asks for the Application (client) ID and Directory (tenant) ID that IT sends, and the office's email address
     (and, optionally, where the FAQ Excel is kept in OneDrive / SharePoint);
  2. pauses the Mail Desk, signs in to that mailbox with a code (the person who has the mailbox password signs in;
     the system can read mail and save drafts, never send);
  3. starts fresh: removes the test emails, and only emails that arrive from now on are drafted (the old inbox is
     never drafted);
  4. creates the office's own login (its email address, a new password) and removes the demo staff login;
  5. starts the Mail Desk again and checks everything.
If the Microsoft sign-in fails, nothing is changed: the previous setup is put back and the reason is explained."""
from __future__ import annotations

import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from app.config import REPO_ROOT, get_settings

HOME = Path(os.environ.get("BENNETT_MAIL_HOME", Path.home() / "bennett-mail"))
ENV = REPO_ROOT / "backend" / ".env"
GUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Microsoft sign-in errors, in plain words
AADSTS = {
    "65001": "IT has not given admin consent yet. Ask IT to open the app in Entra ID -> API permissions -> "
             "'Grant admin consent for Bennett University'.",
    "90094": "Admin approval is needed. Ask IT to click 'Grant admin consent' for the app's permissions.",
    "700016": "The Application (client) ID is not right, or the app is in a different tenant. Check both IDs with IT.",
    "90002": "The Directory (tenant) ID is not right. Check it with IT.",
    "7000218": "The app does not allow this kind of sign-in. Ask IT: Authentication -> 'Allow public client flows' = Yes.",
    "50020": "This account is not in the university's Microsoft 365. Sign in with the office's Bennett mailbox.",
    "50126": "Wrong password for the mailbox.",
    "50076": "Extra verification (MFA) was required and not finished. Try again and complete it.",
    "70016": "The code was not entered in time. Run this again and enter the code within 15 minutes.",
}


def say(msg: str = "") -> None:
    print(msg, flush=True)


def ok(msg: str) -> None:
    say(f"  OK   {msg}")


def bad(msg: str) -> None:
    say(f"  !!   {msg}")


def ask(q: str, check=None, default: str | None = None, hint: str = "") -> str:
    while True:
        v = input(f"{q}{f' [{default}]' if default else ''}: ").strip() or (default or "")
        if check is None or check(v):
            return v
        say(f"     {hint or 'That does not look right, try again.'}")


# ---------------------------------------------------------------- settings file
def read_env() -> str:
    return ENV.read_text(encoding="utf-8") if ENV.exists() else ""


def set_env(values: dict[str, str | None]) -> None:
    """Set (or, with None, remove) KEY=value lines in backend/.env, keeping everything else."""
    lines = read_env().splitlines()
    for k, v in values.items():
        lines = [ln for ln in lines if not re.match(rf"^\s*{k}\s*=", ln)]
        if v is not None:
            lines.append(f"{k}={v}")
    ENV.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    os.chmod(ENV, 0o600)
    get_settings.cache_clear()


# ---------------------------------------------------------------- the Mail Desk process (started by watchdog.sh)
def _pid() -> int | None:
    try:
        return int((HOME / "backend.pid").read_text().strip())
    except (OSError, ValueError):
        return None


def pause() -> None:
    (HOME / ".maintenance").write_text(datetime.now().isoformat())  # watchdog.sh leaves it stopped
    pid = _pid()
    if pid:
        try:
            os.kill(pid, signal.SIGTERM)
            time.sleep(4)
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def resume() -> bool:
    (HOME / ".maintenance").unlink(missing_ok=True)
    subprocess.run([str(HOME / "watchdog.sh")], check=False)
    return _wait_health()


def _wait_health(seconds: int = 90) -> bool:
    import httpx
    end = time.time() + seconds
    while time.time() < end:
        try:
            if httpx.get("http://127.0.0.1:8000/api/health", timeout=5).status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(3)
    return False


# ---------------------------------------------------------------- steps
def _signin(files: bool) -> tuple[bool, str]:
    from app.mail import outlook
    try:
        outlook.login(files=files)
    except SystemExit as e:
        text = str(e)
        code = next((c for c in AADSTS if f"AADSTS{c}" in text), None)
        return False, AADSTS[code] if code else text[:400]
    except Exception as e:
        return False, str(e)[:400]
    st = outlook.status()
    return bool(st.get("connected")), st.get("account") or st.get("error") or ""


def fresh_start(office: str, mailbox: str) -> tuple[str, str]:
    """Remove the test emails and records; only emails from now on are drafted.
    The office's existing website login (and its password) is kept; one is created only if there is none.
    Returns (login email, new password or "" when the existing login was kept)."""
    from sqlalchemy import text
    from app.auth.security import hash_password
    from app.db.models import User
    from app.db.session import SessionLocal, engine
    from app.mail import drafter
    with engine().begin() as c:
        c.execute(text("TRUNCATE mail_draft_versions, mail_messages, mail_items, mail_threads, mail_contacts "
                       "RESTART IDENTITY CASCADE"))
    team = drafter.team(office)["team"]
    db = SessionLocal()
    try:
        staff = [u for u in db.query(User).filter(User.role == "staff").all()
                 if (u.profile or {}).get("department") == office]
        if staff:
            return staff[0].email, ""
        pw = secrets.token_urlsafe(9)
        db.add(User(email=mailbox, name=team, role="staff", password_hash=hash_password(pw),
                    profile={"department": office, "mailbox": mailbox, "team": team}))
        db.commit()
        return mailbox, pw
    finally:
        db.close()


def checks() -> list[dict]:
    """Every part, in plain words: [{"name", "ok", "detail"}]. Used by the website's Status page and `golive check`."""
    import httpx
    from app.mail import faq as F
    from app.mail import drafter, faq_remote, outlook, service
    s = get_settings()
    out = []
    add = lambda name, good, detail="": out.append({"name": name, "ok": bool(good), "detail": detail})
    try:
        httpx.get("http://127.0.0.1:11434/api/version", timeout=5).raise_for_status()
        add("AI model server", True, "running")
    except Exception:
        add("AI model server", False, "not answering (the watchdog restarts it within a minute)")
    st = outlook.status()
    add("Outlook mailbox", st.get("connected"), f"connected: {st.get('account')}" if st.get("connected")
        else f"not connected: {st.get('error') or 'not signed in'}")
    a = service.auto_state
    add("Checking for new email", a.get("last_run") and not a.get("last_error") and not a.get("paused"),
        "paused while a mailbox is being connected" if a.get("paused") else
        f"every {s.mail_auto_sync_seconds} s, last check {(a.get('last_run') or 'not yet').replace('T', ' ')}"
        + (f" (problem: {a['last_error']})" if a.get("last_error") else ""))
    office = s.mail_only_office or "academics_exams"
    t = drafter.team(office)
    if t.get("faq_file"):
        n = len(F.load_faq(t["faq_file"]))
        add("FAQ", n > 0, f"{n} questions in use")
        if faq_remote.shared_url(office):
            fs = faq_remote.state(t["faq_file"])
            add("FAQ Excel in OneDrive / SharePoint", not fs.get("error"), fs.get("error") or
                f"last checked {(fs.get('checked_at') or 'not yet').replace('T', ' ')}")
    if s.mail_start_after:
        add("Only new emails", True, f"emails received after {s.mail_start_after.replace('T', ' ').replace('Z', ' UTC')} are drafted")
    try:
        cron = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=5).stdout
        add("Restarts by itself", "bennett-mail/watchdog.sh" in cron, "watchdog every minute and after a reboot"
            if "bennett-mail/watchdog.sh" in cron else "watchdog is not scheduled")
    except Exception:
        pass
    return out


def check() -> bool:
    """Plain-words status of every part (terminal)."""
    import httpx
    say("\nChecking BENNETT ONE Mail Desk")
    try:
        httpx.get("http://127.0.0.1:8000/api/health", timeout=10).raise_for_status()
        ok("Mail Desk is running (website and API on port 8000)")
        good = True
    except Exception:
        bad("Mail Desk is not answering (the watchdog starts it within a minute)")
        good = False
    for c in checks():
        (ok if c["ok"] else bad)(f"{c['name']}: {c['detail']}")
        good = good and (c["ok"] or c["name"] == "Checking for new email")  # that one lives in the web process
    if (HOME / ".maintenance").exists():
        bad("Paused for maintenance (run this tool again, or delete ~/bennett-mail/.maintenance)"); good = False
    say(f"\nLog of every email: tail -f {HOME}/logs/mail-{datetime.now():%Y-%m-%d}.log")
    return good


def connect() -> int:
    s = get_settings()
    office = s.mail_only_office or "academics_exams"
    say("\n=== Connect the office's mailbox to BENNETT ONE Mail Desk ===")
    say("You need: the two IDs from IT, and the person who has the office mailbox's password.\n")
    client = ask("1. Application (client) ID from IT", GUID.match, hint="It looks like 1a2b3c4d-1234-5678-9abc-1234567890ab.")
    tenant = ask("2. Directory (tenant) ID from IT", lambda v: bool(GUID.match(v) or re.match(r"^[\w.-]+\.[a-z]{2,}$", v) or v in ("consumers", "organizations")),
                 hint="It looks like 1a2b3c4d-... (or the domain, e.g. bennett.edu.in).")
    mailbox = ask("3. The office's email address (the mailbox to connect)", EMAIL.match,
                  hint="An email address, e.g. coeoffice@bennett.edu.in.").lower()
    faq_at = ask("4. Where is the FAQ Excel kept? (OneDrive path or SharePoint link; press Enter to keep the FAQ "
                 "on this server, editable on the website)", default="").strip()

    say("\nPausing the Mail Desk...")
    old_env = read_env()
    cache = Path(s.private_dir) / "msal_cache.json"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = cache.with_name(f"msal_cache.before-golive-{stamp}.json")
    pause()
    if cache.exists():
        shutil.move(str(cache), str(backup))
    set_env({"MS_CLIENT_ID": client, "MS_TENANT": tenant,
             "FAQ_SHARED_URLS": ('{"%s": "%s"}' % (office, faq_at.replace('"', ""))) if faq_at else None})

    say("\nSign in to the office mailbox. The person with its password should now:")
    say("  - open the link below on any phone or laptop, enter the code, and sign in as " + mailbox)
    say("  - accept the permissions (read and save drafts; it can NOT send email)\n")
    signed, info = _signin(files=bool(faq_at))
    if signed and info.lower() != mailbox:  # e.g. the account's main address differs from the one typed
        signed = ask(f"Signed in as {info}, not {mailbox}. Is this the office mailbox? (y/n)",
                     lambda v: v.lower() in ("y", "n")).lower() == "y"
        info = info if signed else f"signed in as {info}, which is not the office mailbox"
    if not signed:
        reason = info
        bad(f"Sign-in did not work: {reason}")
        say("Putting the previous setup back (nothing was changed).")
        ENV.write_text(old_env, encoding="utf-8"); get_settings.cache_clear()
        cache.unlink(missing_ok=True)
        if backup.exists():
            shutil.move(str(backup), str(cache))
        resume()
        return 1
    ok(f"Signed in as {info}")

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    set_env({"MAIL_START_AFTER": now})
    login_email, pw = fresh_start(office, mailbox)
    ok("Test emails removed; only emails that arrive from now on will be drafted")
    if pw:
        (HOME / "LOGINS.txt").write_text(f"BENNETT ONE Mail Desk logins (keep private)\nOffice: {login_email}  /  {pw}\n"
                                         + "".join(ln + "\n" for ln in _admin_lines()), encoding="utf-8")
        os.chmod(HOME / "LOGINS.txt", 0o600)

    say("\nStarting the Mail Desk...")
    started = resume()
    all_ok = check() and started
    host = subprocess.run(["hostname", "-I"], capture_output=True, text=True).stdout.split()
    say("\n=================================================================")
    say(f" Website:  http://{host[0] if host else '<server address>'}:8000")
    say(f" Login:    {login_email}")
    say(f" Password: {pw or 'unchanged (same as before)'}")
    say(" Send a test email to " + mailbox + ": the draft appears in its Outlook Drafts in 1-2 minutes.")
    say("=================================================================")
    return 0 if all_ok else 2


# ---------------------------------------------------------------- the same, from the website (admin: Connect mailbox)
import threading  # noqa: E402

web: dict = {"step": "idle"}
_web_lock = threading.Lock()


def explain(text: str) -> str:
    code = next((c for c in AADSTS if f"AADSTS{c}" in text), None)
    return AADSTS[code] if code else text[:400]


def web_start(client: str, tenant: str, mailbox: str, faq_at: str = "") -> dict:
    """Start connecting a mailbox: returns the code to show. The rest runs in the background (see web["step"])."""
    from app.mail import outlook, service
    client, tenant, mailbox, faq_at = client.strip(), tenant.strip(), mailbox.strip().lower(), faq_at.strip()
    if not GUID.match(client):
        raise ValueError("The Application (client) ID looks like 1a2b3c4d-1234-5678-9abc-1234567890ab. Copy it again from IT's email.")
    if not (GUID.match(tenant) or re.match(r"^[\w.-]+\.[a-z]{2,}$", tenant) or tenant in ("consumers", "organizations")):
        raise ValueError("The Directory (tenant) ID looks like 1a2b3c4d-... (or the domain, e.g. bennett.edu.in).")
    if not EMAIL.match(mailbox):
        raise ValueError("Enter the office's email address, e.g. coeoffice@bennett.edu.in.")
    with _web_lock:
        if web.get("step") == "waiting":
            raise ValueError("A sign-in is already waiting for its code. Finish it or wait 15 minutes.")
        s = get_settings()
        office = s.mail_only_office or "academics_exams"
        cache = Path(s.private_dir) / "msal_cache.json"
        backup = cache.with_name(f"msal_cache.before-golive-{datetime.now():%Y%m%d-%H%M%S}.json")
        undo = {"env": read_env(), "cache": cache, "backup": backup}
        service.auto_state["paused"] = True
        if cache.exists():
            shutil.copy2(cache, backup)
            cache.unlink()
        set_env({"MS_CLIENT_ID": client, "MS_TENANT": tenant,
                 "FAQ_SHARED_URLS": ('{"%s": "%s"}' % (office, faq_at.replace('"', ""))) if faq_at else None})
        try:
            handle, code, link = outlook.start_sign_in(files=bool(faq_at))
        except SystemExit as e:
            _web_undo(undo)
            raise ValueError(explain(str(e))) from None
        web.clear()
        web.update({"step": "waiting", "code": code, "link": link, "mailbox": mailbox, "started_at": datetime.now().isoformat()})
    threading.Thread(target=_web_finish, args=(handle, undo, office, mailbox), daemon=True, name="golive").start()
    return dict(web)


def _web_undo(undo: dict) -> None:
    from app.mail import service
    ENV.write_text(undo["env"], encoding="utf-8")
    get_settings.cache_clear()
    undo["cache"].unlink(missing_ok=True)
    if undo["backup"].exists():
        shutil.move(str(undo["backup"]), str(undo["cache"]))
    service.auto_state["paused"] = False


def _web_finish(handle, undo: dict, office: str, mailbox: str) -> None:
    from app.mail import outlook, runlog, service
    try:
        outlook.finish_sign_in(handle)
        st = outlook.status()
        if not st.get("connected"):
            raise SystemExit(st.get("error") or "Signed in, but the mailbox could not be opened.")
        account = (st.get("account") or "").lower()
        set_env({"MAIL_START_AFTER": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
        login_email, pw = fresh_start(office, mailbox)
        if pw and HOME.is_dir():
            (HOME / "LOGINS.txt").write_text(f"BENNETT ONE Mail Desk logins (keep private)\nOffice: {login_email}  /  {pw}\n"
                                             + "".join(ln + "\n" for ln in _admin_lines()), encoding="utf-8")
            os.chmod(HOME / "LOGINS.txt", 0o600)
        service.auto_state.update({"paused": False, "last_error": None})
        web.update({"step": "done", "account": account, "login": login_email, "password": pw,
                    "note": "" if account == mailbox else f"Microsoft says this mailbox is {account}."})
        runlog.log("GO-LIVE", f"mailbox {account} connected; only emails from now on are drafted; login {login_email}")
    except BaseException as e:  # SystemExit from the sign-in, or anything else: put everything back
        _web_undo(undo)
        web.update({"step": "failed", "message": explain(str(e))})
        try:
            runlog.log("GO-LIVE", f"connecting {mailbox} failed, previous setup kept: {explain(str(e))}")
        except Exception:
            pass


def _admin_lines() -> list[str]:
    p = HOME / "LOGINS.txt"
    try:
        return [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.startswith("Admin:")]
    except OSError:
        return []


def new_password(email: str) -> int:
    from app.auth.security import hash_password
    from app.db.models import User
    from app.db.session import SessionLocal
    db = SessionLocal()
    try:
        u = db.query(User).filter_by(email=email.lower()).one_or_none()
        if not u:
            bad(f"No login {email}"); return 1
        pw = secrets.token_urlsafe(9)
        u.password_hash = hash_password(pw)
        db.commit()
        say(f"New password for {email}: {pw}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["check"]:
        sys.exit(0 if check() else 1)
    if args[:1] == ["password"] and len(args) == 2:
        sys.exit(new_password(args[1]))
    sys.exit(connect())
