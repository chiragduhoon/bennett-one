"""Outlook via Microsoft Graph, with the smallest possible permissions.

Scopes: Mail.ReadWrite (read the inbox, save reply drafts) + User.Read. Mail.Send is never requested,
so this code CANNOT send an email: staff send every reply themselves from Outlook.
Optional: Files.Read.All, only to read the office's shared FAQ Excel (OneDrive / SharePoint). Read-only; asked for
separately so the mail part keeps working if it is not granted.

One-time sign-in (device code; works for personal Outlook.com and, later, university accounts):
    uv run python -m app.mail.outlook login              # mail only
    uv run python -m app.mail.outlook login --files      # mail + read the shared FAQ Excel
"""
from __future__ import annotations

import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from app.config import get_settings

GRAPH = "https://graph.microsoft.com/v1.0"
SCOPES = ["Mail.ReadWrite", "User.Read"]
FILE_SCOPES = ["Files.Read.All"]


class NotConnected(RuntimeError):
    pass


# Footers phone mail apps add ("Get Outlook for iOS<https://aka.ms/...>", "Sent from my iPhone"): not part of the request.
_APP_FOOTER = re.compile(r"^\s*(get outlook for (ios|android)\b.*|sent from (my )?(iphone|ipad|android|samsung|mobile|outlook|mail for windows)\b.*)$",
                         re.I | re.M)


def clean_body(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", _APP_FOOTER.sub("", text or "")).strip()


def _cache_path() -> Path:
    p = Path(get_settings().private_dir)
    p.mkdir(parents=True, exist_ok=True)
    return p / "msal_cache.json"


def _app():
    import msal
    s = get_settings()
    if not s.ms_client_id:
        raise NotConnected("MS_CLIENT_ID is not set in backend/.env")
    cache = msal.SerializableTokenCache()
    if _cache_path().exists():
        cache.deserialize(_cache_path().read_text(encoding="utf-8"))
    app = msal.PublicClientApplication(s.ms_client_id, authority=f"https://login.microsoftonline.com/{s.ms_tenant}",
                                       token_cache=cache)
    return app, cache


def _save(cache) -> None:
    if cache.has_state_changed:
        _cache_path().write_text(cache.serialize(), encoding="utf-8")


def token(scopes: list[str] | None = None) -> str:
    app, cache = _app()
    accounts = app.get_accounts()
    files = scopes == FILE_SCOPES
    if not accounts:
        raise NotConnected("Not signed in yet. Use Connect below.")
    res = app.acquire_token_silent(scopes or SCOPES, account=accounts[0])
    _save(cache)
    if not res or "access_token" not in res:
        raise NotConnected("No permission to read the shared FAQ Excel. Connect the mailbox again below."
                           if files else "Sign-in expired. Connect the mailbox again below.")
    return res["access_token"]


def _client(scopes: list[str] | None = None) -> httpx.Client:
    return httpx.Client(base_url=GRAPH, timeout=60, follow_redirects=True,
                        headers={"Authorization": f"Bearer {token(scopes)}"})


def _share_id(url: str) -> str:
    """Graph's id for a sharing link: 'u!' + base64url(link) without padding."""
    import base64
    return "u!" + base64.urlsafe_b64encode(url.strip().encode()).decode().rstrip("=")


def _item(ref: str) -> str:
    """A sharing link (OneDrive / SharePoint, any owner) or a path in the signed-in account's own OneDrive
    (e.g. "BENNETT ONE FAQ/FAQ.xlsx")."""
    from urllib.parse import quote
    if ref.strip().lower().startswith("http"):
        return f"/shares/{_share_id(ref)}/driveItem"
    return f"/me/drive/root:/{quote(ref.strip().strip('/'))}:"


def shared_file_info(url: str) -> dict:
    """Name, version tag and last change of the shared FAQ file (OneDrive or SharePoint). Read-only."""
    with _client(FILE_SCOPES) as c:
        r = c.get(_item(url),
                  params={"$select": "name,eTag,cTag,lastModifiedDateTime,lastModifiedBy,webUrl,size"})
        if r.status_code in (401, 403, 404):
            raise NotConnected(f"Cannot open the shared FAQ Excel ({r.status_code}): check the link is shared with the "
                               "signed-in mailbox account.")
        m = r.raise_for_status().json()
    who = ((m.get("lastModifiedBy") or {}).get("user") or {}).get("displayName") or ""
    return {"name": m.get("name") or "FAQ.xlsx", "version": m.get("cTag") or m.get("eTag") or "",
            "modified_at": m.get("lastModifiedDateTime"), "modified_by": who, "web_url": m.get("webUrl"),
            "size": m.get("size") or 0}


def shared_file_content(url: str) -> bytes:
    with _client(FILE_SCOPES) as c:
        return c.get(f"{_item(url)}/content").raise_for_status().content


def status() -> dict:
    s = get_settings()
    if not s.ms_client_id:
        return {"configured": False, "connected": False, "account": None}
    try:
        with _client() as c:
            me = c.get("/me").raise_for_status().json()
        return {"configured": True, "connected": True, "account": me.get("mail") or me.get("userPrincipalName")}
    except Exception as e:
        return {"configured": True, "connected": False, "account": None, "error": str(e)[:200]}


def list_unread(top: int = 25, days: int = 2) -> list[dict]:
    """Recent messages (last `days` days) in the Inbox and the Junk folder (Outlook often files mail to a new
    address as junk), newest first, with plain-text bodies. Read or unread: staff often open an email in Outlook
    before the next sync, and that must not stop it being drafted (the caller skips ones already handled).
    Junk messages are marked so staff can see where they came from."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    params = {"$filter": f"receivedDateTime ge {since}", "$orderby": "receivedDateTime desc", "$top": str(top),
              "$select": "id,subject,from,toRecipients,ccRecipients,receivedDateTime,body,conversationId"}
    msgs = []
    with _client() as c:
        for folder in ("inbox", "junkemail"):
            r = c.get(f"/me/mailFolders/{folder}/messages", params=params,
                      headers={"Prefer": 'outlook.body-content-type="text"'})
            if folder == "junkemail" and r.status_code >= 400:
                continue  # no Junk folder on this mailbox: inbox only
            for m in r.raise_for_status().json().get("value", []):
                sender = (m.get("from") or {}).get("emailAddress") or {}
                msgs.append({"id": m["id"], "subject": m.get("subject") or "", "from_name": sender.get("name"),
                             "from_email": sender.get("address"), "received_at": m.get("receivedDateTime"),
                             "to": [((x.get("emailAddress") or {}).get("address") or "")
                                    for x in (m.get("toRecipients") or []) + (m.get("ccRecipients") or [])],
                             "body_text": clean_body((m.get("body") or {}).get("content") or ""),
                             "conversation_id": m.get("conversationId"), "folder": folder})
    return sorted(msgs, key=lambda x: x["received_at"] or "", reverse=True)


def create_reply_draft(message_id: str, html_body: str) -> str:
    """Save a reply draft (threaded under the original, original quoted below). Returns the draft id. Never sends."""
    with _client() as c:
        d = c.post(f"/me/messages/{message_id}/createReply", json={}).raise_for_status().json()
        quoted = ((d.get("body") or {}).get("content") or "")
        c.patch(f"/me/messages/{d['id']}", json={"body": {"contentType": "HTML", "content": html_body + "<br>" + quoted}}
                ).raise_for_status()
    return d["id"]


def message_exists(message_id: str) -> bool:
    with _client() as c:
        r = c.get(f"/me/messages/{message_id}", params={"$select": "id,isDraft"})
    if r.status_code == 404:
        return False
    r.raise_for_status()
    return True


def delete_draft(message_id: str) -> None:
    """Delete one of OUR reply drafts (only ever called with an id this app created)."""
    with _client() as c:
        r = c.delete(f"/me/messages/{message_id}")
    if r.status_code not in (204, 404):
        r.raise_for_status()


def sent_reply(conversation_id: str, since_iso: str | None = None) -> dict | None:
    """The reply staff sent in this thread (Sent Items), with only the new text (uniqueBody), or None."""
    if not conversation_id:
        return None
    with _client() as c:
        r = c.get("/me/mailFolders/sentitems/messages",
                  params={"$filter": f"conversationId eq '{conversation_id}'", "$select": "uniqueBody,sentDateTime,subject",
                          "$top": "10"}, headers={"Prefer": 'outlook.body-content-type="text"'})
        r.raise_for_status()
    msgs = [m for m in r.json().get("value", []) if not since_iso or (m.get("sentDateTime") or "") >= since_iso]
    if not msgs:
        return None
    m = max(msgs, key=lambda x: x.get("sentDateTime") or "")
    return {"text": clean_body((m.get("uniqueBody") or {}).get("content") or ""), "sent_at": m.get("sentDateTime")}


def start_sign_in(files: bool = False) -> tuple:
    """Step 1 of a device-code sign-in: returns (handle, code, link). The person with the mailbox password opens the
    link on any device and enters the code. Raises SystemExit with Microsoft's reason if it cannot start."""
    app, cache = _app()
    flow = app.initiate_device_flow(scopes=SCOPES + (FILE_SCOPES if files else []))
    if "user_code" not in flow:
        raise SystemExit(f"Could not start sign-in: {flow.get('error_description') or flow}")
    return (app, cache, flow), flow["user_code"], flow.get("verification_uri") or "https://microsoft.com/devicelogin"


def finish_sign_in(handle: tuple) -> None:
    """Step 2: waits (up to ~15 minutes) until the code was entered. Raises SystemExit with Microsoft's reason."""
    app, cache, flow = handle
    res = app.acquire_token_by_device_flow(flow)
    _save(cache)
    if "access_token" not in res:
        raise SystemExit(f"Sign-in failed: {res.get('error_description') or res}")


def login(files: bool = False) -> None:
    handle, code, link = start_sign_in(files)
    print(f"To sign in, use a web browser to open the page {link} and enter the code {code} to authenticate.", flush=True)
    finish_sign_in(handle)
    print("Signed in. Mail Desk can now read the inbox and save reply drafts (it cannot send)."
          + (" It can also read the shared FAQ Excel." if files else ""))


if __name__ == "__main__":
    if sys.argv[1:2] == ["login"]:
        login(files="--files" in sys.argv[2:])
    else:
        print(status())
