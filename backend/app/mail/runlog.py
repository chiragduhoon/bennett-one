"""Mail Desk run log: one readable line per step for every email (received, how it was read, drafted, saved to
Outlook, sent by staff) and every error, written to a SHARED folder so it can be opened from any laptop.

Folder: MAIL_LOG_DIR in backend/.env (e.g. a network share or a synced OneDrive / Google Drive folder). Default:
"<OneDrive>/BENNETT ONE logs" when OneDrive is set up on this computer, else data/logs/. One file per day:
mail-YYYY-MM-DD.log. Student email addresses and email text are not written, only names, subjects and decisions.
Logging never stops the Mail Desk: if the folder can't be written, the line still goes to the console."""
from __future__ import annotations

import logging
import os
import threading
from datetime import datetime
from pathlib import Path

from app.config import REPO_ROOT, get_settings

_lock = threading.Lock()
_console = logging.getLogger("bennett.mail")
_last_error: str | None = None


def log_dir() -> Path:
    d = (get_settings().mail_log_dir or "").strip()
    if d:
        return Path(os.path.expandvars(os.path.expanduser(d)))
    od = os.environ.get("OneDrive")
    if od and Path(od).is_dir():
        return Path(od) / "BENNETT ONE logs"
    return REPO_ROOT / "data" / "logs"


def log(event: str, text: str, item_id: int | None = None) -> None:
    now = datetime.now()
    line = f"{now:%Y-%m-%d %H:%M:%S}  {('#' + str(item_id)) if item_id else '':<5} {event:<10} {text}".rstrip()
    print(line, flush=True)
    if os.environ.get("PYTEST_CURRENT_TEST") and not get_settings().mail_log_dir:
        return  # tests never write into the real shared log
    try:
        d = log_dir()
        with _lock:
            d.mkdir(parents=True, exist_ok=True)
            with open(d / f"mail-{now:%Y-%m-%d}.log", "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception as e:  # a missing share must never stop drafting
        _console.warning("run log not written (%s): %s", e, line)


def error_once(where: str, err: Exception | str) -> None:
    """Repeated identical errors (e.g. every minute while the network is down) are written once."""
    global _last_error
    msg = f"{where}: {err}"[:400]
    if msg != _last_error:
        _last_error = msg
        log("ERROR", msg)


def recovered(where: str) -> None:
    global _last_error
    if _last_error and _last_error.startswith(where):
        _last_error = None
        log("OK", f"{where}: working again")
