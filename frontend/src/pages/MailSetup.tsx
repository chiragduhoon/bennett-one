import { useCallback, useEffect, useState } from "react";
import { Navigate } from "react-router-dom";
import { CheckCircle2, Copy, Loader2, Mail, RefreshCw, ScrollText, XCircle } from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";

type Check = { name: string; ok: boolean; detail: string };
type Connect = { step: "idle" | "waiting" | "done" | "failed"; code?: string; link?: string; mailbox?: string;
  login?: string; password?: string; account?: string; note?: string; message?: string };

/** Admin: connect the office's mailbox (no terminal), see that every part works, and read today's log. */
export default function MailSetup() {
  const { me, ready } = useAuth();
  const [checks, setChecks] = useState<Check[] | null>(null);
  const [con, setCon] = useState<Connect>({ step: "idle" });
  const [f, setF] = useState({ client_id: "", tenant_id: "", mailbox: "", faq_location: "" });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [log, setLog] = useState<string[] | null>(null);
  const [showLog, setShowLog] = useState(false);

  const loadStatus = useCallback(() => api.get<{ checks: Check[]; connect: Connect }>("/mail/setup/status")
    .then(r => { setChecks(r.checks); }).catch(e => setErr(String(e.message || e))), []);
  const loadLog = useCallback(() => api.get<{ lines: string[] }>("/mail/setup/log?lines=300").then(r => setLog(r.lines)).catch(() => {}), []);
  useEffect(() => { if (me.role === "admin" || me.role === "staff") { loadStatus(); api.get<Connect>("/mail/setup/connect").then(setCon).catch(() => {}); } }, [me.role, loadStatus]);
  // while waiting for the code: check every 3 s
  useEffect(() => {
    if (con.step !== "waiting") return;
    const t = setInterval(() => api.get<Connect>("/mail/setup/connect").then(r => { setCon(r); if (r.step !== "waiting") loadStatus(); }), 3000);
    return () => clearInterval(t);
  }, [con.step, loadStatus]);
  useEffect(() => {
    if (!showLog) return;
    loadLog();
    const t = setInterval(loadLog, 10000);
    return () => clearInterval(t);
  }, [showLog, loadLog]);

  if (!ready) return null;
  if (me.role !== "admin" && me.role !== "staff") return <Navigate to="/login" replace />;

  const start = async () => {
    setErr(""); setBusy(true);
    try { setCon(await api.post<Connect>("/mail/setup/connect", f)); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  };
  const allOk = checks?.every(c => c.ok);

  return (
    <div className="mx-auto max-w-5xl space-y-5 px-4 py-8 text-sm">
      <div>
        <div className="text-xs font-semibold uppercase tracking-widest text-bu-red">Setup</div>
        <h1 className="text-3xl font-bold">Mailbox and status</h1>
      </div>

      {/* status */}
      <div className="card p-5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 font-semibold">
            {checks == null ? <Loader2 size={16} className="animate-spin" /> : allOk ? <CheckCircle2 size={18} className="text-emerald-600" /> : <XCircle size={18} className="text-red-600" />}
            {checks == null ? "Checking…" : allOk ? "Everything is working" : "Something needs attention"}
          </div>
          <button className="btn-ghost px-2 py-1" onClick={loadStatus}><RefreshCw size={14} /> Check again</button>
        </div>
        <div className="mt-3 divide-y divide-slate-100">
          {checks?.map(c => <div key={c.name} className="flex items-start gap-3 py-2">
            {c.ok ? <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-emerald-600" /> : <XCircle size={16} className="mt-0.5 shrink-0 text-red-600" />}
            <div><div className="font-medium">{c.name}</div><div className="text-xs text-slate-500">{c.detail}</div></div>
          </div>)}
        </div>
      </div>

      {/* connect */}
      <div className="card p-5">
        <div className="flex items-center gap-2 font-semibold"><Mail size={16} /> Connect the office's mailbox</div>

        {(con.step === "idle" || con.step === "failed") && <>
          <p className="mt-1 text-slate-500">Paste the two IDs that Bennett IT sent, and the office's email address. The person who has that mailbox's
            password then signs in once with a code. From then on, every new email gets a draft in that mailbox's Outlook (it cannot send).</p>
          {con.step === "failed" && <div className="mt-3 flex gap-2 rounded-lg bg-red-50 px-3 py-2 text-red-800">
            <XCircle size={16} className="mt-0.5 shrink-0" /><div><b>It did not connect, nothing was changed.</b> {con.message}</div></div>}
          <div className="mt-4 grid gap-3 md:grid-cols-2">
            <div><label className="label">1. Application (client) ID</label>
              <input className="input font-mono" placeholder="1a2b3c4d-1234-5678-9abc-1234567890ab" value={f.client_id} onChange={e => setF({ ...f, client_id: e.target.value })} /></div>
            <div><label className="label">2. Directory (tenant) ID</label>
              <input className="input font-mono" placeholder="1a2b3c4d-… or bennett.edu.in" value={f.tenant_id} onChange={e => setF({ ...f, tenant_id: e.target.value })} /></div>
            <div><label className="label">3. The office's email address</label>
              <input className="input" placeholder="coeoffice@bennett.edu.in" value={f.mailbox} onChange={e => setF({ ...f, mailbox: e.target.value })} /></div>
            <div><label className="label">4. FAQ Excel in OneDrive (optional)</label>
              <input className="input" placeholder="Leave empty, or e.g. BENNETT ONE FAQ/FAQ.xlsx" value={f.faq_location} onChange={e => setF({ ...f, faq_location: e.target.value })} /></div>
          </div>
          {err && <p className="mt-2 text-red-600">{err}</p>}
          <div className="mt-4 flex justify-end">
            <button className="btn-primary" disabled={busy || !f.client_id || !f.tenant_id || !f.mailbox} onClick={start}>
              {busy ? <Loader2 size={15} className="animate-spin" /> : <Mail size={15} />} Connect</button>
          </div>
        </>}

        {con.step === "waiting" && <div className="mt-4 rounded-xl border-2 border-bu-blue/30 bg-bu-blue/5 p-6 text-center">
          <p className="text-base">The person with the password for <b>{con.mailbox}</b>, on their phone or laptop:</p>
          <p className="mt-3">1. Open <b className="text-bu-blue">microsoft.com/link</b></p>
          <p className="mt-1">2. Type this code:</p>
          <div className="mt-3 flex items-center justify-center gap-3">
            <span className="rounded-lg bg-white px-6 py-3 font-mono text-4xl font-bold tracking-[0.3em] shadow">{con.code}</span>
            <button className="btn-ghost" title="Copy" onClick={() => navigator.clipboard?.writeText(con.code || "")}><Copy size={16} /></button>
          </div>
          <p className="mt-3">3. Sign in as <b>{con.mailbox}</b> and click <b>Accept</b>.</p>
          <p className="mt-4 flex items-center justify-center gap-2 text-slate-500"><Loader2 size={14} className="animate-spin" /> Waiting for the sign-in… (the code works for 15 minutes)</p>
        </div>}

        {con.step === "done" && <div className="mt-4 rounded-xl bg-emerald-50 p-6">
          <div className="flex items-center gap-2 text-lg font-semibold text-emerald-800"><CheckCircle2 size={22} /> Connected: {con.account}</div>
          {con.note && <p className="mt-1 text-xs text-emerald-900">{con.note}</p>}
          <p className="mt-3">Only emails that arrive from now on get a draft; the old inbox is left alone. The test emails were removed.</p>
          <div className="mt-4 rounded-lg bg-white p-4 shadow-sm">
            <div className="font-semibold">The office's login for this website</div>
            <div className="mt-1 font-mono">Email: {con.login}</div>
            <div className="font-mono">Password: {con.password || "same as before (unchanged)"}</div>
            <p className="mt-2 text-xs text-slate-500">They can change it after signing in (key icon, top right).</p>
          </div>
          <p className="mt-4"><b>Now test it:</b> send an email to {con.account} from a phone. In 1–2 minutes the reply is in that mailbox's <b>Outlook → Drafts</b>.</p>
          <button className="btn-ghost mt-3 px-2 py-1 text-xs" onClick={() => { setCon({ step: "idle" }); setF({ client_id: "", tenant_id: "", mailbox: "", faq_location: "" }); }}>Connect a different mailbox</button>
        </div>}
      </div>

      {/* log */}
      <div className="card p-5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 font-semibold"><ScrollText size={16} /> Today's log</div>
          <button className="btn-ghost px-2 py-1" onClick={() => setShowLog(!showLog)}>{showLog ? "Hide" : "Show"}</button>
        </div>
        <p className="text-slate-500">Every email, how it was read, the draft, Outlook, and every restart. Updates every 10 seconds.</p>
        {showLog && <pre className="mt-3 max-h-[60vh] overflow-auto whitespace-pre-wrap rounded-lg bg-slate-900 p-3 font-mono text-[11px] leading-relaxed text-slate-100">
          {log == null ? "Loading…" : log.length ? log.join("\n") : "Nothing yet today."}</pre>}
      </div>
    </div>
  );
}
