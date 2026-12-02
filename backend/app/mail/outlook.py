"""Outlook via Microsoft Graph, with the smallest possible permissions.

Scopes: Mail.ReadWrite (read the inbox, save reply drafts) + User.Read. Mail.Send is never requested,
so this code CANNOT send an email: staff send every reply themselves from Outlook.

One-time sign-in (device code; works for personal Outlook.com and, later, university accounts):
    uv run python -m app.mail.outlook login
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import httpx

from app.config import get_settings

GRAPH = "https://graph.microsoft.com/v1.0"
SCOPES = ["Mail.ReadWrite", "User.Read"]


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


def token() -> str:
    app, cache = _app()
    accounts = app.get_accounts()
    if not accounts:
        raise NotConnected("Not signed in. Run: uv run python -m app.mail.outlook login")
    res = app.acquire_token_silent(SCOPES, account=accounts[0])
    _save(cache)
    if not res or "access_token" not in res:
        raise NotConnected("Sign-in expired. Run: uv run python -m app.mail.outlook login")
    return res["access_token"]


def _client() -> httpx.Client:
    return httpx.Client(base_url=GRAPH, timeout=30, headers={"Authorization": f"Bearer {token()}"})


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


def list_unread(top: int = 25) -> list[dict]:
    """Unread messages in the Inbox and the Junk folder (Outlook often files mail to a new address as junk),
    newest first, with plain-text bodies. Junk messages are marked so staff can see where they came from."""
    params = {"$filter": "isRead eq false", "$top": str(top),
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


def login() -> None:
    app, cache = _app()
    flow = app.initiate_device_flow(scopes=SCOPES)
    if "user_code" not in flow:
        raise SystemExit(f"Could not start sign-in: {flow}")
    print(flow["message"], flush=True)  # "To sign in, use a web browser to open https://microsoft.com/devicelogin and enter the code ..."
    res = app.acquire_token_by_device_flow(flow)
    _save(cache)
    if "access_token" not in res:
        raise SystemExit(f"Sign-in failed: {res.get('error_description') or res}")
    print("Signed in. Mail Desk can now read the inbox and save reply drafts (it cannot send).")


if __name__ == "__main__":
    if sys.argv[1:] == ["login"]:
        login()
    else:
        print(status())
