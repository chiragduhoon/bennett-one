"""Go-live tool: settings changes keep the rest of .env; Microsoft errors become plain words; the old inbox is never drafted."""
from app.mail import golive as G


def test_set_env_changes_only_the_named_keys(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("DATABASE_URL=postgresql://x\nMS_CLIENT_ID=old\nFAQ_SHARED_URLS={}\n", encoding="utf-8")
    monkeypatch.setattr(G, "ENV", env)
    G.set_env({"MS_CLIENT_ID": "new-id", "MS_TENANT": "tenant", "FAQ_SHARED_URLS": None})
    lines = env.read_text(encoding="utf-8").splitlines()
    assert "DATABASE_URL=postgresql://x" in lines and "MS_CLIENT_ID=new-id" in lines and "MS_TENANT=tenant" in lines
    assert not any(ln.startswith("FAQ_SHARED_URLS") for ln in lines) and "MS_CLIENT_ID=old" not in lines


def test_microsoft_errors_are_explained(monkeypatch):
    from app.mail import outlook

    def fail(files=False):
        raise SystemExit("Sign-in failed: AADSTS65001: The user or administrator has not consented to use the application")
    monkeypatch.setattr(outlook, "login", fail)
    ok, why = G._signin(files=False)
    assert not ok and "admin consent" in why


def test_old_inbox_is_not_drafted_after_golive(monkeypatch):
    from app.config import get_settings
    from app.mail import service
    msgs = [{"id": "old", "received_at": "2026-12-04T08:00:00Z"}, {"id": "new", "received_at": "2026-12-05T09:31:00Z"},
            {"id": "no-date", "received_at": None}]
    monkeypatch.setattr(get_settings(), "mail_start_after", "")
    assert len(service.after_golive(msgs)) == 3  # not live yet: no limit
    monkeypatch.setattr(get_settings(), "mail_start_after", "2026-12-05T09:30:00Z")
    assert [m["id"] for m in service.after_golive(msgs)] == ["new"]


def _fake_env(tmp_path, monkeypatch):
    from app.config import get_settings
    env = tmp_path / ".env"
    env.write_text("MS_CLIENT_ID=old-client\nMS_TENANT=consumers\n", encoding="utf-8")
    monkeypatch.setattr(G, "ENV", env)
    monkeypatch.setattr(G, "HOME", tmp_path / "no-server-home")
    priv = tmp_path / "private"
    priv.mkdir()
    (priv / "msal_cache.json").write_text("OLD TOKEN", encoding="utf-8")
    monkeypatch.setattr(get_settings(), "private_dir", str(priv))
    monkeypatch.setattr(G.get_settings, "cache_clear", lambda: None)  # keep the patched settings object
    return env, priv


def _wait(step):
    import time
    for _ in range(100):
        if G.web.get("step") == step:
            return True
        time.sleep(0.05)
    return False


CLIENT = "11111111-2222-3333-4444-555555555555"


def test_website_connect_success(tmp_path, monkeypatch):
    from app.mail import outlook, service
    env, priv = _fake_env(tmp_path, monkeypatch)
    monkeypatch.setattr(outlook, "start_sign_in", lambda files=False: ("handle", "ABCD1234", "https://microsoft.com/link"))
    monkeypatch.setattr(outlook, "finish_sign_in", lambda h: None)
    monkeypatch.setattr(outlook, "status", lambda: {"connected": True, "account": "coeoffice@bennett.edu.in"})
    monkeypatch.setattr(G, "fresh_start", lambda office, mailbox: (mailbox, "NEW-PASSWORD"))
    G.web.clear(); G.web["step"] = "idle"
    out = G.web_start(CLIENT, "bennett.edu.in", "CoEOffice@bennett.edu.in")
    assert out["code"] == "ABCD1234" and out["step"] in ("waiting", "done")
    assert _wait("done")
    assert G.web["login"] == "coeoffice@bennett.edu.in" and G.web["password"] == "NEW-PASSWORD" and not G.web["note"]
    text = env.read_text(encoding="utf-8")
    assert f"MS_CLIENT_ID={CLIENT}" in text and "MS_TENANT=bennett.edu.in" in text and "MAIL_START_AFTER=" in text
    assert service.auto_state["paused"] is False


def test_website_connect_failure_puts_everything_back(tmp_path, monkeypatch):
    from app.mail import outlook, service
    env, priv = _fake_env(tmp_path, monkeypatch)
    before = env.read_text(encoding="utf-8")
    monkeypatch.setattr(outlook, "start_sign_in", lambda files=False: ("handle", "ABCD1234", "https://microsoft.com/link"))

    def refused(h):
        raise SystemExit("Sign-in failed: AADSTS65001: not consented")
    monkeypatch.setattr(outlook, "finish_sign_in", refused)
    G.web.clear(); G.web["step"] = "idle"
    G.web_start(CLIENT, "bennett.edu.in", "coeoffice@bennett.edu.in")
    assert _wait("failed") and "admin consent" in G.web["message"]
    assert env.read_text(encoding="utf-8") == before  # settings back
    assert (priv / "msal_cache.json").read_text(encoding="utf-8") == "OLD TOKEN"  # the old sign-in back
    assert service.auto_state["paused"] is False


def test_website_connect_rejects_bad_ids():
    import pytest
    G.web.clear(); G.web["step"] = "idle"
    with pytest.raises(ValueError):
        G.web_start("not-an-id", "bennett.edu.in", "coeoffice@bennett.edu.in")
    with pytest.raises(ValueError):
        G.web_start(CLIENT, "bennett.edu.in", "not an email")
