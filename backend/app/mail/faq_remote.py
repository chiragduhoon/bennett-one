"""The office keeps its FAQ in a shared Excel (OneDrive / SharePoint) and edits it there, in Excel, like any file.

Every minute (with the Outlook check) the file's version tag is read; when it changed, the file is downloaded,
checked (it must have question + reply columns and at least one FAQ), the current FAQ is backed up, and the new one
is used from the next email on. A file that fails the check is NOT used: the last good FAQ stays, and the problem is
shown on the FAQ page and written to the run log. Read-only: nothing is ever written back to the shared file.

Link per office: FAQ_SHARED_URLS in backend/.env (kept out of git, since anyone with some links can open the file)."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from app.config import get_settings
from app.mail import faq as F
from app.mail import faq_admin, outlook, runlog


def shared_url(dept: str) -> str:
    return (get_settings().faq_shared_urls or {}).get(dept, "").strip()


def _state_file(faq_file: str) -> Path:
    return F._path(faq_file).parent / "faq_shared_state.json"


def state(faq_file: str) -> dict:
    p = _state_file(faq_file)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (OSError, ValueError):
        return {}


def _save_state(faq_file: str, st: dict) -> None:
    p = _state_file(faq_file)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st, indent=1), encoding="utf-8")


def sync(dept: str, faq_file: str, info_fn=None, content_fn=None) -> str:
    """Returns "unchanged", "updated", "rejected", "error" or "off" (no shared file for this office)."""
    url = shared_url(dept)
    if not url:
        return "off"
    info_fn, content_fn = info_fn or outlook.shared_file_info, content_fn or outlook.shared_file_content
    st = state(faq_file)
    now = datetime.now().isoformat(timespec="seconds")
    try:
        info = info_fn(url)
    except Exception as e:
        st.update({"checked_at": now, "error": str(e)[:300]})
        _save_state(faq_file, st)
        runlog.error_once(f"Shared FAQ Excel ({dept})", e)
        return "error"
    st.update({"checked_at": now, "web_url": info.get("web_url"), "name": info.get("name")})
    if info["version"] and info["version"] == st.get("version"):
        if st.get("error") and not st.get("rejected"):
            st["error"] = None
            runlog.recovered(f"Shared FAQ Excel ({dept})")
        _save_state(faq_file, st)
        return "unchanged"
    who = info.get("modified_by") or "someone"
    try:
        data = content_fn(url)
        n = faq_admin.replace_file(faq_file, data, info["name"] if info["name"].lower().endswith(".xlsx") else "FAQ.xlsx",
                                   f"shared Excel, saved by {who}")
    except ValueError as e:  # the new file is not usable: keep the last good FAQ
        st.update({"version": info["version"], "error": f"The shared Excel saved by {who} was not used: {e}",
                   "rejected": True})
        _save_state(faq_file, st)
        runlog.log("FAQ", f"shared Excel ({dept}) saved by {who} NOT used, the previous FAQ stays: {e}")
        return "rejected"
    except Exception as e:
        st.update({"error": str(e)[:300]})
        _save_state(faq_file, st)
        runlog.error_once(f"Shared FAQ Excel ({dept})", e)
        return "error"
    st.update({"version": info["version"], "synced_at": now, "modified_at": info.get("modified_at"),
               "modified_by": who, "faqs": n, "error": None, "rejected": False})
    _save_state(faq_file, st)
    runlog.log("FAQ", f"updated from the shared Excel ({dept}), saved by {who}: {n} questions in use")
    return "updated"


def sync_all() -> None:
    from app.mail import drafter
    for dept, t in drafter.routing().items():
        if t.get("faq_file") and shared_url(dept):
            sync(dept, t["faq_file"])
