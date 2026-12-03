import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, CheckCircle2, Download, ExternalLink, FlaskConical, History, Loader2, Pencil, Plus, RefreshCw, Search, Trash2, Undo2, Upload, X } from "lucide-react";
import { api } from "../lib/api";

type Faq = { id: number; topic: string; question: string; reply: string; staff_note: string };
type Backup = { name: string; saved_at: string; note: string };
type Shared = { web_url: string | null; name: string | null; synced_at: string | null; checked_at: string | null;
  modified_by: string | null; modified_at: string | null; error: string | null };
type Listing = { department: string; team: string; faqs: Faq[]; file: string; updated_at: string | null; history: Backup[]; shared: Shared | null };
type Tried = { matched: string; request_type: string; suggested_department: string | null; draft_body: string; warnings: string[] };
type Edit = Omit<Faq, "id"> & { id: number | null };

const EMPTY: Edit = { id: null, topic: "", question: "", reply: "", staff_note: "" };
const when = (s: string) => s.replace("T", " ").slice(0, 16);

/** Staff keep the office's FAQ up to date: edit, add or delete an answer, upload a new Excel, undo a change, and
 * try a sample email to see which FAQ it gets. The next email uses the change; every change is backed up. */
export default function FaqEditor() {
  const [list, setList] = useState<Listing | null>(null);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [q, setQ] = useState("");
  const [edit, setEdit] = useState<Edit | null>(null);
  const [showHistory, setShowHistory] = useState(false);
  const [tryText, setTryText] = useState({ subject: "", body: "" });
  const [tried, setTried] = useState<Tried | null>(null);
  const [trying, setTrying] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const err = (e: unknown) => setMsg(e instanceof Error ? e.message : String(e));

  const load = useCallback(() => api.get<Listing>("/mail/faq").then(setList).catch(err), []);
  useEffect(() => { load(); }, [load]);

  const shown = useMemo(() => {
    const s = q.trim().toLowerCase();
    return (list?.faqs || []).filter(f => !s || `${f.id} ${f.topic} ${f.question} ${f.reply}`.toLowerCase().includes(s));
  }, [list, q]);

  const save = async () => {
    if (!edit) return;
    setBusy(true); setMsg("");
    try {
      const r = await api.post<Faq>("/mail/faq", edit);
      setEdit(null); await load();
      setMsg(`FAQ #${r.id} ${edit.id ? "updated" : "added"}. The next email uses it.`);
    } catch (e) { err(e); } finally { setBusy(false); }
  };
  const remove = async (f: Faq) => {
    if (!confirm(`Delete FAQ #${f.id} (${f.topic || f.question.slice(0, 40)})? Emails will no longer be answered with it. You can undo this from "Earlier versions".`)) return;
    try { await api.del(`/mail/faq/${f.id}`); await load(); setMsg(`FAQ #${f.id} deleted.`); } catch (e) { err(e); }
  };
  const upload = async (file: File) => {
    if (!confirm(`Replace the whole FAQ with “${file.name}”? The current version is kept under "Earlier versions".`)) {
      if (fileRef.current) fileRef.current.value = ""; return;
    }
    setBusy(true); setMsg("");
    try {
      const fd = new FormData(); fd.append("file", file);
      const r = await api.post<{ faqs: number }>("/mail/faq/upload", fd);
      await load(); setMsg(`New FAQ in use: ${r.faqs} questions.`);
    } catch (e) { err(e); } finally { setBusy(false); if (fileRef.current) fileRef.current.value = ""; }
  };
  const restore = async (b: Backup) => {
    if (!confirm(`Go back to the FAQ as it was on ${when(b.saved_at)}? The current version is kept too.`)) return;
    try { await api.post(`/mail/faq/restore/${encodeURIComponent(b.name)}`, {}); await load(); setMsg(`Restored the version from ${when(b.saved_at)}.`); }
    catch (e) { err(e); }
  };
  const syncNow = async () => {
    setBusy(true); setMsg("");
    try {
      const r = await api.post<{ result: string }>("/mail/faq/sync", {});
      await load();
      setMsg({ updated: "The new version of the shared Excel is now in use.", unchanged: "No change since the last check.",
        rejected: "The shared Excel was changed but could not be used: see the message above.", error: "Could not open the shared Excel: see the message above.",
        off: "" }[r.result] || r.result);
    } catch (e) { err(e); } finally { setBusy(false); }
  };
  const tryIt = async () => {
    setTrying(true); setTried(null); setMsg("");
    try { setTried(await api.post<Tried>("/mail/faq/try", tryText)); } catch (e) { err(e); } finally { setTrying(false); }
  };

  return (
    <div className="mt-4 space-y-4 text-sm">
      <div className="card p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="font-semibold">Office FAQ{list && ` · ${list.team}`}</div>
            <p className="text-slate-500">Replies are built from these answers: same facts, only the tone made friendlier (the exact wording is shown to staff). A change is used from the next email on; every change is
              backed up and can be undone.{list?.updated_at && ` Last changed ${when(list.updated_at)}.`}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            {list?.shared ? <>
              {list.shared.web_url && <a className="btn-primary" href={list.shared.web_url} target="_blank" rel="noreferrer"><ExternalLink size={15} /> Open the shared Excel</a>}
              <button className="btn bg-white ring-1 ring-slate-200" disabled={busy} onClick={syncNow}>
                {busy ? <Loader2 size={15} className="animate-spin" /> : <RefreshCw size={15} />} Check now</button>
            </> : <>
            <button className="btn-primary" onClick={() => setEdit({ ...EMPTY })}><Plus size={15} /> Add FAQ</button>
            <input ref={fileRef} type="file" className="hidden" accept=".xlsx" onChange={e => e.target.files?.[0] && upload(e.target.files[0])} />
            <button className="btn bg-white ring-1 ring-slate-200" disabled={busy} onClick={() => fileRef.current?.click()}>
              {busy ? <Loader2 size={15} className="animate-spin" /> : <Upload size={15} />} Upload Excel</button>
            </>}
            <button className="btn bg-white ring-1 ring-slate-200" onClick={() => api.download("/mail/faq/download", "FAQ.xlsx").catch(err)}>
              <Download size={15} /> Download Excel</button>
            <button className="btn bg-white ring-1 ring-slate-200" onClick={() => setShowHistory(!showHistory)}><History size={15} /> Earlier versions</button>
          </div>
        </div>
        {list?.shared && <div className="mt-3 rounded-lg bg-sky-50 px-3 py-2 text-xs text-sky-900">
          <b>This FAQ comes from the office's shared Excel{list.shared.name ? ` (${list.shared.name})` : ""}.</b> Edit it there, in Excel:
          a saved change is used for replies within a minute. A file without the question and reply columns is not used (the last good FAQ stays).
          {list.shared.synced_at && <> Last change used: {when(list.shared.synced_at)}{list.shared.modified_by && `, saved by ${list.shared.modified_by}`}.</>}
          {list.shared.checked_at && <> Last checked: {when(list.shared.checked_at)}.</>}
        </div>}
        {list?.shared?.error && <div className="mt-2 flex gap-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900">
          <AlertTriangle size={14} className="mt-0.5 shrink-0" />{list.shared.error}</div>}
        {msg && <p className="mt-2 flex items-center gap-1 text-bu-blue"><CheckCircle2 size={14} /> {msg}</p>}
        {showHistory && list && <div className="mt-3 rounded-lg border border-slate-200 p-3">
          {list.history.length === 0 ? <p className="text-slate-500">No earlier versions yet.</p> : list.history.map(b =>
            <div key={b.name} className="flex items-center gap-3 border-t border-slate-100 py-1.5 first:border-0">
              <span className="w-36 shrink-0 text-xs text-slate-500">{when(b.saved_at)}</span>
              <span className="min-w-0 flex-1 truncate text-xs">before: {b.note}</span>
              {!list.shared && <button className="btn-ghost px-2 py-1 text-xs" onClick={() => restore(b)}><Undo2 size={13} /> Go back to this</button>}
            </div>)}
        </div>}
      </div>

      <div className="card p-5">
        <div className="flex items-center gap-2 font-semibold"><FlaskConical size={15} /> Try a question</div>
        <p className="text-slate-500">Type a student's email to see which FAQ answers it and the draft it would get. Nothing is saved or sent.</p>
        <div className="mt-2 grid gap-2 md:grid-cols-[1fr_2fr_auto]">
          <input className="input" placeholder="Subject (optional)" value={tryText.subject} onChange={e => setTryText({ ...tryText, subject: e.target.value })} />
          <input className="input" placeholder="e.g. I can't find my admit card on CAMU" value={tryText.body}
            onChange={e => setTryText({ ...tryText, body: e.target.value })} onKeyDown={e => e.key === "Enter" && tryText.body.trim() && tryIt()} />
          <button className="btn-primary" disabled={trying || !tryText.body.trim()} onClick={tryIt}>
            {trying ? <Loader2 size={15} className="animate-spin" /> : <FlaskConical size={15} />} Try</button>
        </div>
        {trying && <p className="mt-2 text-xs text-slate-500">Drafting (about 10–20 seconds)…</p>}
        {tried && <div className="mt-3 rounded-lg border border-slate-200 p-3">
          <div className="text-xs"><b>Answered with:</b> {tried.matched || (tried.suggested_department ? `not this office: ${tried.suggested_department}` : "no FAQ or circular (holding reply for staff)")}</div>
          <pre className="mt-2 max-h-80 overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-2 font-sans text-xs">{tried.draft_body}</pre>
        </div>}
      </div>

      <div className="card p-5">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <span className="font-semibold">{list ? `${list.faqs.length} questions` : "Questions"}</span>
          <div className="relative"><Search size={14} className="absolute left-2 top-2.5 text-slate-400" />
            <input className="input pl-7" placeholder="Search the FAQ" value={q} onChange={e => setQ(e.target.value)} /></div>
        </div>
        {!list ? <Loader2 size={16} className="animate-spin" /> : <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead><tr className="text-slate-500"><th className="py-1 pr-2">#</th><th className="pr-2">Topic</th><th className="pr-2">Student's question</th><th className="pr-2">Reply</th><th /></tr></thead>
            <tbody>{shown.map(f => <tr key={f.id} className="border-t border-slate-100 align-top">
              <td className="py-2 pr-2 font-medium">{f.id}</td>
              <td className="py-2 pr-2">{f.topic}</td>
              <td className="max-w-xs py-2 pr-2">{f.question}</td>
              <td className="max-w-md py-2 pr-2 text-slate-600">{f.reply}
                {f.staff_note && <div className="mt-1 text-amber-700">Note for staff: {f.staff_note}</div>}</td>
              <td className="whitespace-nowrap py-2">{!list.shared && <>
                <button className="btn-ghost px-2 py-1" title="Edit" onClick={() => setEdit({ ...f })}><Pencil size={13} /></button>
                <button className="btn-ghost px-2 py-1" title="Delete" onClick={() => remove(f)}><Trash2 size={13} /></button>
              </>}</td></tr>)}</tbody>
          </table></div>}
      </div>

      {edit && <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/40 p-4">
        <div className="card w-full max-w-3xl bg-white p-5">
          <div className="flex items-center justify-between"><div className="font-semibold">{edit.id ? `Edit FAQ #${edit.id}` : "Add a new FAQ"}</div>
            <button className="btn-ghost px-2 py-1" onClick={() => setEdit(null)}><X size={16} /></button></div>
          <div className="mt-3 space-y-3">
            <div><label className="label">Topic</label><input className="input" placeholder="e.g. Admit Card" value={edit.topic} onChange={e => setEdit({ ...edit, topic: e.target.value })} /></div>
            <div><label className="label">Student's question (how students usually ask it)</label>
              <textarea className="input min-h-[60px]" value={edit.question} onChange={e => setEdit({ ...edit, question: e.target.value })} /></div>
            <div><label className="label">Reply (drafts take their facts only from this)</label>
              <textarea className="input min-h-[140px]" value={edit.reply} onChange={e => setEdit({ ...edit, reply: e.target.value })} /></div>
            <div><label className="label">Note for staff (optional: shown to staff, never sent to students)</label>
              <input className="input" value={edit.staff_note} onChange={e => setEdit({ ...edit, staff_note: e.target.value })} /></div>
            <div className="flex justify-end gap-2 border-t pt-3">
              <button className="btn bg-white ring-1 ring-slate-200" onClick={() => setEdit(null)}>Cancel</button>
              <button className="btn-primary" disabled={busy || !edit.question.trim() || !edit.reply.trim()} onClick={save}>
                {busy ? <Loader2 size={15} className="animate-spin" /> : <CheckCircle2 size={15} />} Save: use for replies</button>
            </div>
          </div>
        </div>
      </div>}
    </div>
  );
}
