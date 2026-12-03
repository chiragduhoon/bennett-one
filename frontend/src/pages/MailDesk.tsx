import { useCallback, useEffect, useMemo, useState } from "react";
import { Navigate, useSearchParams } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { AlertTriangle, CheckCircle2, ChevronDown, History, Eye, FileText, Inbox, Loader2, Mail, PencilLine, RefreshCw, RotateCcw, ShieldAlert, XCircle } from "lucide-react";
import { api, type Citation } from "../lib/api";
import { useAuth } from "../lib/auth";
import { MAIL_ONLY } from "../lib/mode";

type MailRow = { id: number; source: string; from_name: string | null; from_email: string | null; to_email: string | null; subject: string;
  received_at: string | null; department: string | null; request_type: string | null; urgency: string | null;
  summary: string | null; status: string; reviewed_at: string | null };
type MailItem = MailRow & { body_text: string; extracted: Record<string, string>; draft_body: string | null;
  citations: Citation[]; warnings: string[]; outlook_draft_id: string | null; final_body: string | null; sent_at: string | null; edited: boolean | null };
type Status = { configured: boolean; connected: boolean; account: string | null; error?: string;
  scope: string | null; mailbox: string | null; team: string | null; auto_sync_seconds?: number;
  auto?: { last_run: string | null; last_error: string | null; last_new: number } };
type Options = { faqs: { label: string; text: string }[]; circulars: { label: string; text: string }[];
  departments: { label: string; text: string }[]; none: { label: string; text: string } };
type History = { contact: { email: string; name: string | null; enrollment_no: string | null; first_seen: string | null } | null;
  thread: { status: string; topic: string | null; overdue: boolean; reply_working_days: number | null } | null;
  messages: { direction: string; status: string; from: string | null; at: string | null; subject: string; body: string; edited: boolean | null }[];
  versions: { version: number; source: string; at: string | null; matched: string | null; body: string }[];
  other_threads: { thread_id: number; subject: string; topic: string | null; status: string; opened_at: string | null; question: string;
    reply: string | null; mail_item_id: number | null }[] };
const VERSION: Record<string, string> = { ai: "AI draft", redraft: "AI re-draft", staff_edit: "Staff edit", sent: "Sent" };
const when = (s: string | null) => (s ? s.replace("T", " ").slice(0, 16) : "");

const DEPT: Record<string, { label: string; tone: string }> = {
  admissions: { label: "Admissions", tone: "bg-sky-50 text-sky-700 ring-sky-200" },
  academics_exams: { label: "Academics & Exams", tone: "bg-indigo-50 text-indigo-700 ring-indigo-200" },
  fees_scholarships: { label: "Fees & Scholarships", tone: "bg-amber-50 text-amber-800 ring-amber-200" },
  hostel_housekeeping: { label: "Hostel & Housekeeping", tone: "bg-teal-50 text-teal-700 ring-teal-200" },
  it_helpdesk: { label: "IT Helpdesk", tone: "bg-violet-50 text-violet-700 ring-violet-200" },
  placements: { label: "Placements", tone: "bg-lime-50 text-lime-800 ring-lime-200" },
  dean_office: { label: "Dean's Office", tone: "bg-rose-50 text-rose-700 ring-rose-200" },
  faculty: { label: "Faculty", tone: "bg-fuchsia-50 text-fuchsia-700 ring-fuchsia-200" },
  safety_urgent: { label: "URGENT: Safety", tone: "bg-red-600 text-white ring-red-600" },
  other: { label: "General", tone: "bg-slate-100 text-slate-700 ring-slate-200" },
};
const TYPE: Record<string, string> = { policy_question: "Policy question", service_request: "Service request", complaint: "Complaint",
  appointment_or_letter: "Meeting / letter", safety: "Safety", other: "Other", office_faq: "Office FAQ reply",
  office_circular: "Circular quoted", office_no_match: "No FAQ match", office_staff_decision: "Decision for staff", office_staff_answer: "Answer for staff", redirect: "Other department" };
const STATUS: Record<string, { label: string; tone: string }> = {
  new: { label: "Queued", tone: "bg-slate-100 text-slate-600" }, drafting: { label: "Drafting…", tone: "bg-sky-50 text-sky-700" },
  drafted: { label: "Needs review", tone: "bg-amber-50 text-amber-800" }, approved: { label: "Approved", tone: "bg-emerald-50 text-emerald-700" },
  in_outlook_drafts: { label: "Draft in Outlook", tone: "bg-emerald-50 text-emerald-700" }, rejected: { label: "Rejected", tone: "bg-slate-100 text-slate-500" },
  sent: { label: "Sent by staff", tone: "bg-emerald-600 text-white" },
  error: { label: "Error", tone: "bg-red-50 text-red-700" },
};
const FIELD: Record<string, string> = { issue: "Issue", room: "Room / hostel", location: "Location", device: "Device", student_id: "Student ID",
  programme: "Programme", deadline: "Deadline", requested_action: "Requested", enrollment_no: "Enrollment no.", course_code: "Course code",
  exam_date: "Exam date", semester: "Semester", matched: "Answered with", suggested_department: "Belongs to" };

export default function MailDesk() {
  const { me, ready } = useAuth();
  const [rows, setRows] = useState<MailRow[]>([]);
  const [sel, setSel] = useState<MailItem | null>(null);
  const [draft, setDraft] = useState("");
  const [preview, setPreview] = useState(true);
  const [dept, setDept] = useState("");
  const [status, setStatus] = useState<Status | null>(null);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState("");
  const [hist, setHist] = useState<History | null>(null);
  const [showHist, setShowHist] = useState(true);
  const [opts, setOpts] = useState<Options | null>(null);
  const [fix, setFix] = useState("");
  const [params] = useSearchParams();

  const load = useCallback(() => api.get<MailRow[]>(`/mail${dept ? `?department=${dept}` : ""}`).then(setRows).catch(e => setMsg(String(e.message || e))), [dept]);
  const open = useCallback((id: number) => api.get<MailItem>(`/mail/${id}`).then(m => { setSel(m); setDraft(m.draft_body || ""); }), []);

  const staff = me.role === "staff", admin = me.role === "admin";
  useEffect(() => { if (admin || staff) { load(); api.get<Status>("/mail/status").then(setStatus)
    .catch(() => setStatus({ configured: true, connected: false, account: null, error: "unreachable", scope: null, mailbox: null, team: null })); } }, [admin, staff, load]);
  const working = rows.some(r => r.status === "new" || r.status === "drafting");
  useEffect(() => {  // poll while the GPU is drafting
    if (!working) return;
    const t = setInterval(() => { load(); if (sel && (sel.status === "new" || sel.status === "drafting")) open(sel.id); }, 3000);
    return () => clearInterval(t);
  }, [working, load, open, sel]);

  useEffect(() => {  // Outlook is checked every minute on the server: refresh the list so new emails appear by themselves
    if (!status?.connected) return;
    const t = setInterval(() => { load(); api.get<Status>("/mail/status").then(setStatus).catch(() => null); }, 20000);
    return () => clearInterval(t);
  }, [status?.connected, load]);

  useEffect(() => {  // opened from Mail Records: /mail?open=<id>
    const id = Number(params.get("open"));
    if (id && (admin || staff)) open(id).catch(e => setMsg(String(e.message || e)));
  }, [params, admin, staff, open]);
  useEffect(() => {  // offices with their own FAQ (the CoE): staff can correct how an email was handled
    setOpts(null); setFix("");
    if (sel && ["office_faq", "office_circular", "office_no_match", "office_staff_decision", "office_staff_answer", "redirect"].includes(sel.request_type || ""))
      api.get<Options>(`/mail/${sel.id}/options`).then(o => setOpts(o && o.faqs ? o : null)).catch(() => null);
  }, [sel?.id, sel?.request_type]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    setHist(null);
    if (sel) api.get<History>(`/mail/${sel.id}/history`).then(setHist).catch(() => null);
  }, [sel?.id, sel?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  const counts = useMemo(() => ({
    review: rows.filter(r => r.status === "drafted").length,
    urgent: rows.filter(r => (r.request_type === "safety" || r.department === "safety_urgent") && r.status !== "rejected").length,
    done: rows.filter(r => ["approved", "in_outlook_drafts", "sent"].includes(r.status)).length,
  }), [rows]);

  if (!ready) return null;
  if (!admin && !staff) return <Navigate to="/login" />;

  async function act(label: string, fn: () => Promise<unknown>, after?: string) {
    setBusy(label); setMsg("");
    try { await fn(); if (after) setMsg(after); await load(); if (sel) await open(sel.id); }
    catch (e) { setMsg(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(""); }
  }

  return (
    <div className="mx-auto max-w-7xl px-4 py-8">
      <div className="text-xs font-semibold uppercase tracking-widest text-bu-red">{staff ? `Mail Desk · ${status?.team || "your department"}` : "Mail Desk · all department mailboxes (admin)"}</div>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h1 className="text-3xl font-bold">Student emails, answered with official sources</h1>
        {staff ? <span className="chip bg-bu-blue text-white"><Mail size={13} /> Mailbox: {status?.mailbox}</span> :
        <span className={`chip ring-1 ${status?.connected ? "bg-emerald-50 text-emerald-700 ring-emerald-200" : "bg-slate-50 text-slate-600 ring-slate-200"}`}>
          <Mail size={13} /> {!status ? "Checking Outlook…" : status.connected ? `Outlook connected · ${status.account}` : status.configured ? "Outlook: sign-in needed" : "Outlook not configured · demo inbox"}
        </span>}
      </div>
      <div className="mt-3 flex items-center gap-2 rounded-xl bg-bu-mist px-4 py-2.5 text-sm text-slate-700 ring-1 ring-slate-200">
        <ShieldAlert size={16} className="shrink-0 text-bu-blue" />
        AI drafts only. A staff member reviews every reply; approving saves it to Outlook Drafts. The system cannot send email.
        {staff && " You see only the emails sent to your department's mailbox."}
      </div>
      {status?.connected && !!status.auto_sync_seconds && <p className="mt-2 flex flex-wrap items-center gap-2 text-xs text-slate-500">
        <RefreshCw size={12} /> Outlook is checked automatically every {status.auto_sync_seconds >= 60 ? `${Math.round(status.auto_sync_seconds / 60)} min` : `${status.auto_sync_seconds} s`};
        each draft is saved straight into Outlook Drafts.{status.auto?.last_run && ` Last checked ${status.auto.last_run.slice(11, 16)}.`}
        {status.auto?.last_error && <span className="text-red-600">Last check failed: {status.auto.last_error}</span>}
      </p>}

      <div className="mt-5 grid gap-4 sm:grid-cols-4">
        {[["Emails", rows.length], ["Waiting for review", counts.review], ["Urgent (safety)", counts.urgent], ["Approved / in Outlook", counts.done]].map(([l, n]) => (
          <div key={l as string} className="card p-4"><div className={`font-display text-2xl font-bold ${l === "Urgent (safety)" && n ? "text-red-600" : "text-bu-blue"}`}>{n}</div><div className="text-xs text-slate-500">{l}</div></div>
        ))}
      </div>

      {admin && <div className="mt-5 flex flex-wrap items-center gap-2">
        <button className="btn-primary" disabled={!status?.connected || !!busy} onClick={() => act("sync", () => api.post<{ added: number }>("/mail/sync", {}), "Checked Outlook for new emails.")}>
          {busy === "sync" ? <Loader2 size={15} className="animate-spin" /> : <RefreshCw size={15} />} {MAIL_ONLY ? "Check for new email now" : "Sync Outlook"}</button>
        {!MAIL_ONLY && <>
        <button className="btn bg-white ring-1 ring-slate-200" disabled={!!busy} onClick={() => act("demo", () => api.post("/mail/demo", {}), "Demo inbox loaded; drafts appear as they are written.")}>
          <Inbox size={15} /> Load demo inbox</button>
        <button className="btn bg-white ring-1 ring-slate-200" disabled={!!busy} onClick={() => act("reset", () => api.post("/mail/demo?reset=true", {}), "Demo inbox reset.")}>
          <RotateCcw size={15} /> Reset demo</button>
        <select className="input ml-auto w-56" value={dept} onChange={e => setDept(e.target.value)}>
          <option value="">All departments</option>
          {Object.entries(DEPT).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
        </select></>}
      </div>}
      {msg && <p className="mt-2 text-sm text-slate-600">{msg}</p>}
      {working && <p className="mt-2 flex items-center gap-2 text-sm text-sky-700"><Loader2 size={14} className="animate-spin" /> Drafting replies on the campus GPU…</p>}

      <div className="mt-4 grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <div className="card max-h-[75vh] divide-y divide-slate-100 overflow-y-auto">
          {rows.length === 0 && <div className="p-6 text-sm text-slate-500">{MAIL_ONLY ? "No emails yet. New emails appear here within a minute." : "No emails yet. Load the demo inbox or sync Outlook."}</div>}
          {rows.map(r => {
            const d = DEPT[r.department || ""]; const s = STATUS[r.status] || STATUS.new;
            return (
              <button key={r.id} onClick={() => open(r.id)} className={`block w-full px-4 py-3 text-left hover:bg-slate-50 ${sel?.id === r.id ? "bg-bu-mist" : ""}`}>
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-sm font-semibold">{r.from_name || r.from_email}</span>
                  <span className={`chip shrink-0 text-[11px] ${s.tone}`}>{s.label}</span>
                </div>
                <div className="truncate text-sm text-slate-700">{r.subject}</div>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {r.request_type === "safety" && r.department !== "safety_urgent" && <span className={`chip text-[11px] ring-1 ${DEPT.safety_urgent.tone}`}>URGENT: Safety</span>}
                  {d && <span className={`chip text-[11px] ring-1 ${d.tone}`}>{d.label}</span>}
                  {r.request_type && <span className="chip bg-slate-50 text-[11px] text-slate-600 ring-1 ring-slate-200">{TYPE[r.request_type] || r.request_type}</span>}
                  {r.urgency === "high" && <span className="chip bg-red-50 text-[11px] text-red-700 ring-1 ring-red-200">High urgency</span>}
                  {r.source === "outlook" && <span className="chip bg-sky-50 text-[11px] text-sky-700"><Mail size={11} /> Outlook</span>}
                </div>
              </button>
            );
          })}
        </div>

        <div className="card min-h-[50vh] p-5">
          {!sel ? <div className="grid h-full place-items-center text-sm text-slate-500">Select an email to review its draft.</div> : (
            <div className="space-y-4">
              <div>
                <div className="text-xs text-slate-500">From {sel.from_name} &lt;{sel.from_email}&gt;{sel.to_email && <> · To <b className="text-slate-700">{sel.to_email}</b></>}</div>
                <h2 className="text-lg font-semibold">{sel.subject}</h2>
                <pre className="mt-2 max-h-48 overflow-y-auto whitespace-pre-wrap rounded-xl bg-slate-50 p-3 font-sans text-sm text-slate-700 ring-1 ring-slate-200">{sel.body_text}</pre>
              </div>

              {hist && (hist.messages.length > 1 || hist.versions.length > 1 || hist.other_threads.length > 0 || hist.contact) && <div className="rounded-xl border border-slate-200 p-4">
                <button className="flex w-full items-center justify-between text-xs font-semibold uppercase tracking-wide text-slate-500" onClick={() => setShowHist(v => !v)}>
                  <span className="flex items-center gap-1.5"><History size={14} /> Student history
                    {hist.contact && <span className="normal-case tracking-normal text-slate-400">· {hist.contact.email}{hist.contact.enrollment_no && ` · ${hist.contact.enrollment_no}`}
                      {` · ${hist.other_threads.length + 1} conversation${hist.other_threads.length ? "s" : ""}`}</span>}</span>
                  <ChevronDown size={14} className={showHist ? "rotate-180" : ""} /></button>
                {showHist && <div className="mt-3 space-y-3 text-sm">
                  {hist.thread?.overdue && <div className="flex items-center gap-2 rounded-lg bg-red-50 px-3 py-2 text-xs text-red-700"><AlertTriangle size={13} /> Open for more than 3 working days.</div>}
                  {hist.messages.length > 1 && <div><div className="mb-1 text-xs text-slate-500">This conversation</div>
                    {hist.messages.map((x, i) => <div key={i} className={`mb-1.5 rounded-lg px-3 py-2 text-xs ${x.direction === "in" ? "bg-slate-50" : "bg-emerald-50"}`}>
                      <div className="font-semibold">{x.direction === "in" ? "Student" : x.status === "sent" ? "Reply sent" : "Reply approved (demo, not sent)"} · {when(x.at)}{x.edited && " · changed by staff"}</div>
                      <div className="mt-0.5 line-clamp-3 whitespace-pre-wrap text-slate-600">{x.body}</div></div>)}</div>}
                  {hist.versions.length > 1 && <div><div className="mb-1 text-xs text-slate-500">Versions of this reply</div>
                    <div className="flex flex-wrap gap-1.5">{hist.versions.map(v => <span key={v.version} title={v.body} className="chip bg-white text-[11px] ring-1 ring-slate-200">
                      v{v.version} · {VERSION[v.source] || v.source} · {when(v.at)}</span>)}</div></div>}
                  {hist.other_threads.length > 0 && <div><div className="mb-1 text-xs text-slate-500">Earlier conversations with this student</div>
                    {hist.other_threads.map(o => <div key={o.thread_id} className="mb-1.5 rounded-lg bg-slate-50 px-3 py-2 text-xs">
                      <div className="flex justify-between gap-2"><span className="font-semibold">{o.subject}</span><span className="shrink-0 text-slate-500">{when(o.opened_at)} · {o.status}</span></div>
                      {o.topic && <div className="text-slate-500">{o.topic}</div>}
                      <div className="mt-0.5 line-clamp-2 text-slate-600">{o.question}</div>
                      {o.reply && <div className="mt-1 line-clamp-2 border-l-2 border-emerald-300 pl-2 text-slate-600">{o.reply}</div>}
                      {o.mail_item_id && <button className="mt-1 font-medium text-bu-blue hover:underline" onClick={() => open(o.mail_item_id!)}>Open</button>}</div>)}</div>}
                </div>}
              </div>}

              {sel.department && <div className="rounded-xl border border-slate-200 bg-bu-mist/50 p-4">
                <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">How BENNETT ONE read it</div>
                <div className="flex flex-wrap gap-1.5">
                  <span className={`chip ring-1 ${DEPT[sel.department]?.tone}`}>{DEPT[sel.department]?.label}</span>
                  <span className="chip bg-white ring-1 ring-slate-200">{TYPE[sel.request_type || "other"]}</span>
                  <span className={`chip ring-1 ${sel.urgency === "high" ? "bg-red-50 text-red-700 ring-red-200" : "bg-white ring-slate-200"}`}>Urgency: {sel.urgency}</span>
                </div>
                {sel.summary && <p className="mt-2 text-sm text-slate-700">{sel.summary}</p>}
                {Object.keys(sel.extracted || {}).some(k => !k.startsWith("_") && k !== "topic") && <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-sm">
                  {Object.entries(sel.extracted).filter(([k]) => !k.startsWith("_") && k !== "topic").map(([k, v]) => <div key={k}><dt className="inline text-slate-500">{FIELD[k] || k}: </dt><dd className="inline font-medium">{v}</dd></div>)}
                </dl>}
                {opts && <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-slate-200 pt-3 text-xs">
                  <span className="text-slate-500">Wrong? It should be:</span>
                  <select className="input w-auto max-w-xs py-1 text-xs" value={fix} onChange={e => setFix(e.target.value)}>
                    <option value="">choose…</option>
                    <optgroup label="Office FAQ">{opts.faqs.map(o => <option key={o.label} value={o.label}>{o.text}</option>)}</optgroup>
                    <optgroup label="Circular section">{opts.circulars.map(o => <option key={o.label} value={o.label}>{o.text}</option>)}</optgroup>
                    <optgroup label="Another office">{opts.departments.map(o => <option key={o.label} value={o.label}>{o.text}</option>)}</optgroup>
                    <option value={opts.none.label}>{opts.none.text}</option>
                  </select>
                  <button className="btn bg-white px-2.5 py-1 text-xs ring-1 ring-slate-200" disabled={!fix || !!busy}
                    onClick={() => act("correct", () => api.post(`/mail/${sel.id}/correct`, { label: fix }),
                      "Re-drafting with your correction. It is remembered, so similar emails will be handled this way.")}>
                    {busy === "correct" ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />} Re-draft this way</button>
                </div>}
              </div>}

              {(sel.status === "new" || sel.status === "drafting") ? (
                <div className="flex items-center gap-2 text-sm text-sky-700"><Loader2 size={15} className="animate-spin" /> Writing the draft…</div>
              ) : (
                <div>
                  <div className="mb-2 flex items-center justify-between">
                    <div className="text-xs font-semibold uppercase tracking-wide text-slate-500">Draft reply</div>
                    <button className="btn-ghost px-2 py-1 text-xs" onClick={() => setPreview(p => !p)}>{preview ? <><PencilLine size={13} /> Edit</> : <><Eye size={13} /> Preview</>}</button>
                  </div>
                  {preview
                    ? <div className="prose-bu max-h-[45vh] overflow-y-auto rounded-xl border border-slate-200 p-4"><ReactMarkdown remarkPlugins={[remarkGfm]}>{draft.replace(/([^\n])\n(?!\n|\s*[-*] )/g, "$1  \n")}</ReactMarkdown></div>
                    : <textarea className="input h-[45vh] font-mono text-xs" value={draft} onChange={e => setDraft(e.target.value)} />}
                  {sel.citations?.length > 0 && <div className="mt-3 flex flex-wrap gap-2">
                    {sel.citations.map((c, i) => <a key={i} href={c.url} target="_blank" rel="noreferrer" className="chip max-w-full bg-slate-50 text-slate-700 ring-1 ring-slate-200 hover:ring-bu-blue/40">
                      <FileText size={13} className="shrink-0 text-bu-red" /><span className="truncate">{c.title}{c.page ? ` · p.${c.page}` : ""}</span></a>)}
                  </div>}
                  {sel.warnings?.map(w => <div key={w} className="mt-3 flex items-center gap-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800"><AlertTriangle size={14} /> {w}</div>)}
                  {sel.extracted?._verbatim && sel.extracted._verbatim !== sel.draft_body && <details className="mt-3 rounded-lg border border-slate-200 px-3 py-2 text-xs">
                    <summary className="cursor-pointer font-semibold text-slate-600">The office's exact wording (FAQ / circular, before rewording)</summary>
                    <div className="mt-2 flex justify-end"><button className="btn-ghost px-2 py-1 text-xs" onClick={() => { setDraft(sel.extracted._verbatim); setPreview(false); }}>Use this wording instead</button></div>
                    <pre className="mt-1 whitespace-pre-wrap font-sans text-slate-600">{sel.extracted._verbatim}</pre></details>}
                  {sel.status === "sent" && sel.final_body && <div className="mt-3 rounded-xl border border-emerald-200 bg-emerald-50/50 p-3 text-sm">
                    <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-emerald-700">
                      What staff sent{sel.sent_at && ` · ${sel.sent_at.replace("T", " ").slice(0, 16)}`} · {sel.edited ? "changed before sending" : "sent unchanged"}</div>
                    <pre className="whitespace-pre-wrap font-sans text-slate-700">{sel.final_body}</pre></div>}
                  <div className="mt-4 flex flex-wrap gap-2">
                    <button className="btn-primary" disabled={!!busy || !draft.trim() || ["approved", "sent"].includes(sel.status)
                      || (sel.status === "in_outlook_drafts" && draft.trim() === (sel.draft_body || "").trim())}
                      onClick={() => act("approve", () => api.post(`/mail/${sel.id}/approve`, { body: draft }),
                        sel.source === "outlook" ? "Saved in Outlook Drafts, threaded under the student's email. Open Outlook to send it." : "Approved.")}>
                      {busy === "approve" ? <Loader2 size={15} className="animate-spin" /> : <CheckCircle2 size={15} />}
                      {sel.source !== "outlook" ? "Approve" : sel.status === "in_outlook_drafts" ? "Save my changes to the Outlook draft" : "Approve → save to Outlook Drafts"}</button>
                    <button className="btn bg-white ring-1 ring-slate-200" disabled={!!busy || sel.status === "sent"} onClick={() => act("redraft", () => api.post(`/mail/${sel.id}/redraft`, {}))}><RefreshCw size={15} /> Re-draft</button>
                    <button className="btn bg-white ring-1 ring-slate-200" disabled={!!busy || sel.status === "rejected"} onClick={() => act("reject", () => api.post(`/mail/${sel.id}/reject`, {}))}><XCircle size={15} /> Reject</button>
                    <span className={`chip ml-auto ${STATUS[sel.status]?.tone}`}>{STATUS[sel.status]?.label}</span>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
