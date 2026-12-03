import { useCallback, useEffect, useState } from "react";
import { Link, Navigate } from "react-router-dom";
import { AlertTriangle, BarChart3, BookOpenCheck, Download, FileStack, GitCompareArrows, Loader2, MessagesSquare, PencilLine, RefreshCw, Search } from "lucide-react";
import Circulars from "../components/Circulars";
import FaqEditor from "../components/FaqEditor";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { MAIL_ONLY } from "../lib/mode";

type Row = { thread_id: number; subject: string; student_email: string | null; student_name: string | null; enrollment_no: string | null;
  department: string | null; topic: string | null; status: string; opened_at: string | null; last_activity_at: string | null;
  messages: number; reply_working_days: number | null; overdue: boolean; mail_item_id: number | null };
type Stats = { weeks: number; total: number; by_status: Record<string, number>; by_topic: { topic: string; count: number }[];
  weekly: { week: string; total: number; top: [string, number][] }[]; avg_reply_working_days: number | null;
  within_norm_pct: number | null; reply_norm_working_days: number; overdue: number; sent: number; sent_unedited: number };

type Quality = { pct_unedited: number | null; sent: number; sent_unedited: number; rows: { key: string; drafted: number; sent: number;
  sent_unedited: number; pct_unedited: number | null; common_additions: string[]; common_removals: string[]; suggested_wording: string | null }[] };
type Conflicts = { department: string; team: string; checked_at: string | null; refreshing?: boolean;
  conflicts: { kind: string; notice: string; detail: string; faq_id?: number }[] }[];

const STATUS_TONE: Record<string, string> = { open: "bg-amber-50 text-amber-800", answered: "bg-emerald-50 text-emerald-700",
  closed: "bg-slate-100 text-slate-500" };
const day = (s: string | null) => (s ? s.replace("T", " ").slice(0, 16) : "");

export default function MailRecords() {
  const { me, ready } = useAuth();
  const [tab, setTab] = useState<"conversations" | "stats" | "quality" | "conflicts" | "circulars" | "faq">("conversations");
  const [f, setF] = useState({ q: "", status: "", topic: "", date_from: "", date_to: "", overdue: false });
  const [rows, setRows] = useState<Row[] | null>(null);
  const [stats, setStats] = useState<Stats | null>(null);
  const [weeks, setWeeks] = useState(8);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [quality, setQuality] = useState<Quality | null>(null);
  const [conflicts, setConflicts] = useState<Conflicts | null>(null);

  const query = useCallback(() => new URLSearchParams(Object.entries(f).filter(([, v]) => v !== "" && v !== false)
    .map(([k, v]) => [k, String(v)])).toString(), [f]);
  const search = useCallback(() => { setRows(null); api.get<Row[]>(`/mail/records?${query()}`).then(setRows).catch(e => setMsg(String(e.message || e))); }, [query]);
  const allowed = me.role === "staff" || me.role === "admin";
  useEffect(() => { if (allowed && tab === "conversations") search(); }, [allowed, tab]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (allowed && tab === "stats") api.get<Stats>(`/mail/stats?weeks=${weeks}`).then(setStats).catch(e => setMsg(String(e.message || e))); }, [allowed, tab, weeks]);

  useEffect(() => {
    if (allowed && tab === "quality") api.get<Quality>("/mail/quality").then(setQuality).catch(e => setMsg(String(e.message || e)));
    if (allowed && tab === "conflicts") api.get<Conflicts>("/mail/conflicts").then(setConflicts).catch(e => setMsg(String(e.message || e)));
  }, [allowed, tab]);

  if (!ready) return null;
  if (!allowed) return <Navigate to="/login" />;
  const maxTopic = Math.max(1, ...(stats?.by_topic.map(t => t.count) || [1]));
  const maxWeek = Math.max(1, ...(stats?.weekly.map(w => w.total) || [1]));

  return (
    <div className="mx-auto max-w-7xl px-4 py-8">
      <div className="text-xs font-semibold uppercase tracking-widest text-bu-red">Mail records{me.role === "staff" ? " · your department" : " · all departments (admin)"}</div>
      <h1 className="text-3xl font-bold">Every email and every reply, by student and topic</h1>
      <div className="mt-4 flex flex-wrap gap-2">
        <button className={`btn-ghost ${tab === "conversations" ? "bg-bu-blue/10 text-bu-blue" : ""}`} onClick={() => setTab("conversations")}><MessagesSquare size={15} /> Conversations</button>
        <button className={`btn-ghost ${tab === "stats" ? "bg-bu-blue/10 text-bu-blue" : ""}`} onClick={() => setTab("stats")}><BarChart3 size={15} /> Statistics</button>
        {!MAIL_ONLY && <>
        <button className={`btn-ghost ${tab === "quality" ? "bg-bu-blue/10 text-bu-blue" : ""}`} onClick={() => setTab("quality")}><PencilLine size={15} /> Reply quality</button>
        <button className={`btn-ghost ${tab === "conflicts" ? "bg-bu-blue/10 text-bu-blue" : ""}`} onClick={() => setTab("conflicts")}><GitCompareArrows size={15} /> Conflicts</button></>}
        <button className={`btn-ghost ${tab === "circulars" ? "bg-bu-blue/10 text-bu-blue" : ""}`} onClick={() => setTab("circulars")}><FileStack size={15} /> Circulars</button>
        <button className={`btn-ghost ${tab === "faq" ? "bg-bu-blue/10 text-bu-blue" : ""}`} onClick={() => setTab("faq")}><BookOpenCheck size={15} /> FAQ</button>
      </div>
      {msg && <p className="mt-2 text-sm text-red-600">{msg}</p>}

      {tab === "conversations" && <>
        <form className="card mt-4 grid gap-3 p-4 sm:grid-cols-2 lg:grid-cols-6" onSubmit={e => { e.preventDefault(); search(); }}>
          <div className="lg:col-span-2"><label className="label">Search</label>
            <input className="input" placeholder="Student email, name, enrollment no., subject or text" value={f.q} onChange={e => setF({ ...f, q: e.target.value })} /></div>
          <div><label className="label">Status</label>
            <select className="input" value={f.status} onChange={e => setF({ ...f, status: e.target.value })}>
              <option value="">Any</option><option value="open">Open</option><option value="answered">Answered</option><option value="closed">Closed</option></select></div>
          <div><label className="label">Topic</label><input className="input" placeholder="e.g. Revaluation, FAQ #15" value={f.topic} onChange={e => setF({ ...f, topic: e.target.value })} /></div>
          <div><label className="label">From</label><input className="input" type="date" value={f.date_from} onChange={e => setF({ ...f, date_from: e.target.value })} /></div>
          <div><label className="label">To</label><input className="input" type="date" value={f.date_to} onChange={e => setF({ ...f, date_to: e.target.value })} /></div>
          <label className="flex items-center gap-2 text-sm lg:col-span-2"><input type="checkbox" checked={f.overdue} onChange={e => setF({ ...f, overdue: e.target.checked })} />
            Only overdue (open for more than 3 working days)</label>
          <div className="flex gap-2 lg:col-span-4 lg:justify-end">
            <button className="btn-primary"><Search size={15} /> Search</button>
            <button type="button" className="btn bg-white ring-1 ring-slate-200" disabled={busy}
              onClick={async () => { setBusy(true); try { await api.download(`/mail/export.xlsx?${query()}`, `mail-records-${new Date().toISOString().slice(0, 10)}.xlsx`); } catch (e) { setMsg(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); } }}>
              {busy ? <Loader2 size={15} className="animate-spin" /> : <Download size={15} />} Export to Excel</button>
          </div>
        </form>
        <div className="card mt-4 overflow-x-auto">
          {!rows ? <div className="p-6"><Loader2 className="animate-spin" size={18} /></div> : rows.length === 0 ? <div className="p-6 text-sm text-slate-500">No conversations match.</div> :
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500"><tr><th className="px-3 py-2">Opened</th><th>Student</th><th>Subject</th><th>Topic</th><th>Status</th><th>Emails</th><th>Reply time</th><th></th></tr></thead>
            <tbody>{rows.map(r => <tr key={r.thread_id} className="border-t border-slate-100 align-top">
              <td className="whitespace-nowrap px-3 py-2 text-xs text-slate-500">{day(r.opened_at)}</td>
              <td className="py-2"><div className="font-medium">{r.student_name || r.student_email}</div>
                <div className="text-xs text-slate-500">{r.student_email}{r.enrollment_no && ` · ${r.enrollment_no}`}</div></td>
              <td className="py-2 pr-2">{r.subject}</td>
              <td className="py-2 pr-2 text-xs">{r.topic}</td>
              <td className="py-2"><span className={`chip text-[11px] ${STATUS_TONE[r.status] || ""}`}>{r.status}</span>
                {r.overdue && <span className="chip ml-1 bg-red-50 text-[11px] text-red-700"><AlertTriangle size={11} /> overdue</span>}</td>
              <td className="py-2 text-center">{r.messages}</td>
              <td className="py-2 text-xs">{r.reply_working_days === null ? "–" : `${r.reply_working_days} working days`}</td>
              <td className="py-2 pr-3">{r.mail_item_id && <Link className="text-xs font-medium text-bu-blue hover:underline" to={`/mail?open=${r.mail_item_id}`}>Open →</Link>}</td>
            </tr>)}</tbody></table>}
        </div>
      </>}

      {tab === "stats" && (!stats ? <div className="p-6"><Loader2 className="animate-spin" size={18} /></div> : <>
        <div className="mt-4 flex items-center gap-2 text-sm"><span className="text-slate-500">Period:</span>
          {[4, 8, 26].map(w => <button key={w} className={`btn-ghost px-3 py-1 ${weeks === w ? "bg-bu-blue/10 text-bu-blue" : ""}`} onClick={() => setWeeks(w)}>last {w} weeks</button>)}</div>
        <div className="mt-3 grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          {[["Conversations", stats.total], ["Open", stats.by_status.open || 0], ["Answered", stats.by_status.answered || 0],
            [`Average reply time`, stats.avg_reply_working_days === null ? "–" : `${stats.avg_reply_working_days} days`],
            [`Overdue (> ${stats.reply_norm_working_days} working days)`, stats.overdue]].map(([l, n]) => (
            <div key={l as string} className="card p-4"><div className={`font-display text-2xl font-bold ${String(l).startsWith("Overdue") && Number(n) > 0 ? "text-red-600" : "text-bu-blue"}`}>{n}</div>
              <div className="text-xs text-slate-500">{l}</div></div>))}
        </div>
        <p className="mt-2 text-xs text-slate-500">Reply time counts working days (Mon–Fri) from the student's email to the first reply.
          {stats.within_norm_pct !== null && ` ${stats.within_norm_pct}% answered within the CoE's ${stats.reply_norm_working_days}-working-day norm.`}
          {stats.sent > 0 && ` ${stats.sent_unedited} of ${stats.sent} AI drafts were sent without changes.`}</p>
        <div className="mt-4 grid gap-4 lg:grid-cols-2">
          <div className="card p-5"><div className="mb-3 font-semibold">What students write about</div>
            {stats.by_topic.map(t => <div key={t.topic} className="mb-2"><div className="flex justify-between text-xs"><span className="truncate pr-2">{t.topic}</span><span className="font-semibold">{t.count}</span></div>
              <div className="mt-1 h-2 rounded bg-slate-100"><div className="h-2 rounded bg-bu-blue" style={{ width: `${(100 * t.count) / maxTopic}%` }} /></div></div>)}</div>
          <div className="card p-5"><div className="mb-3 font-semibold">Emails per week</div>
            {stats.weekly.length === 0 ? <p className="text-sm text-slate-500">No emails in this period.</p> : stats.weekly.map(w => <div key={w.week} className="mb-2">
              <div className="flex justify-between text-xs"><span>Week of {w.week}</span><span className="font-semibold">{w.total}</span></div>
              <div className="mt-1 h-2 rounded bg-slate-100"><div className="h-2 rounded bg-bu-red" style={{ width: `${(100 * w.total) / maxWeek}%` }} /></div>
              <div className="mt-0.5 truncate text-[11px] text-slate-500">{w.top.map(([t, n]) => `${t} (${n})`).join(" · ")}</div></div>)}</div>
        </div>
      </>)}

      {tab === "quality" && <div className="card mt-4 p-5 text-sm">
        <div className="mb-1 font-semibold">How often staff send the AI draft without changing it</div>
        <p className="text-slate-500">Counted when the reply is sent from Outlook. Suggestions only: the office's FAQ file is never changed automatically.</p>
        {!quality ? <Loader2 size={16} className="mt-3 animate-spin" /> : <>
          <div className="mt-3 font-display text-2xl font-bold text-bu-blue">{quality.pct_unedited === null ? "–" : `${quality.pct_unedited}%`}
            <span className="ml-2 text-xs font-normal text-slate-500">sent unchanged ({quality.sent_unedited} of {quality.sent} sent)</span></div>
          <table className="mt-3 w-full text-left text-xs"><thead><tr className="text-slate-500"><th className="py-1">Answered with</th><th>Drafted</th><th>Sent</th><th>Unchanged</th><th>What staff usually change</th></tr></thead>
            <tbody>{quality.rows.map(r => <tr key={r.key} className="border-t border-slate-100 align-top">
              <td className="py-1.5 font-medium">{r.key}</td><td>{r.drafted}</td><td>{r.sent}</td><td>{r.pct_unedited === null ? "–" : `${r.pct_unedited}%`}</td>
              <td className="text-slate-600">{r.common_additions.map(a => <div key={a}>+ {a}</div>)}{r.common_removals.map(a => <div key={a} className="text-slate-400 line-through">{a}</div>)}
                {r.suggested_wording && <div className="mt-1 rounded bg-emerald-50 p-1.5 text-emerald-800">Suggested wording: {r.suggested_wording}</div>}</td></tr>)}</tbody></table>
        </>}
      </div>}

      {tab === "conflicts" && <div className="card mt-4 p-5 text-sm">
        <div className="mb-1 flex items-center justify-between"><span className="font-semibold">Circulars that disagree with the FAQ, the calendar or old documents</span>
          <button className="btn-ghost px-2 py-1 text-xs" disabled={busy}
            onClick={async () => { setBusy(true); try { setConflicts(await api.get<Conflicts>("/mail/conflicts?refresh=true")); } catch (e) { setMsg(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); } }}>
            {busy ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />} Check again</button></div>
        {!conflicts ? <Loader2 size={16} className="mt-3 animate-spin" /> : conflicts.length === 0 ? <p className="text-slate-500">No office with its own FAQ for this account.</p> :
          conflicts.map(c => <div key={c.department} className="mt-2">
            <div className="text-xs text-slate-500">{c.team} · {c.refreshing ? "re-checking in the background…" : c.checked_at ? `checked ${c.checked_at.replace("T", " ").slice(0, 16)}` : "not checked yet"}</div>
            {c.conflicts.length === 0 ? <p className="mt-1 text-emerald-700">No conflicts found.</p> :
              c.conflicts.map((x, i) => <div key={i} className="mt-2 flex gap-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900"><AlertTriangle size={14} className="mt-0.5 shrink-0" />
                <div><b>{x.notice}</b>: {x.detail}</div></div>)}
          </div>)}
      </div>}

      {tab === "circulars" && <Circulars />}
      {tab === "faq" && <FaqEditor />}
    </div>
  );
}
