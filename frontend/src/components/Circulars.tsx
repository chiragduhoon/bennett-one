import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, Archive, CheckCircle2, FileText, Loader2, Plus, Trash2, Upload, X } from "lucide-react";
import { api } from "../lib/api";

type Section = { heading: string; text: string };
type Pending = { id: string; filename: string; uploaded_by: string; uploaded_at: string; status: "processing" | "ready" | "failed";
  error?: string | null; title?: string | null };
type Published = { file: string; title: string; relates_to: string; issued: string | null; valid_until: string | null;
  in_use: boolean; note: string | null; sections: string[] };
type Listing = { department: string; team: string; pending: Pending[]; published: Published[] };
type Detail = Pending & { how?: string; text?: string; relates_to?: string; issued?: string; valid_until?: string;
  sections?: Section[]; warnings?: string[] };

const isImage = (name: string) => /\.(png|jpe?g|webp|bmp|tiff?)$/i.test(name);

/** Staff upload a circular (photo, PDF or text), check what was read from it, and publish it for replies. */
export default function Circulars() {
  const [list, setList] = useState<Listing | null>(null);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<Detail | null>(null);
  const [orig, setOrig] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const err = (e: unknown) => setMsg(e instanceof Error ? e.message : String(e));

  const load = useCallback(() => api.get<Listing>("/mail/circulars").then(setList).catch(err), []);
  useEffect(() => { load(); }, [load]);
  // while something is being read, check again every 5 s
  useEffect(() => {
    if (!list?.pending.some(p => p.status === "processing")) return;
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [list, load]);

  const upload = async (file: File) => {
    setMsg(""); setBusy(true);
    try {
      const fd = new FormData(); fd.append("file", file);
      await api.post("/mail/circulars", fd);
      await load();
    } catch (e) { err(e); } finally { setBusy(false); if (fileRef.current) fileRef.current.value = ""; }
  };

  const review = async (id: string) => {
    setMsg("");
    try {
      const d = await api.get<Detail>(`/mail/circulars/pending/${id}`);
      setOpen(d);
      if (orig) URL.revokeObjectURL(orig);
      setOrig(await api.blobUrl(`/mail/circulars/pending/${id}/original`));
    } catch (e) { err(e); }
  };
  const close = () => { setOpen(null); if (orig) URL.revokeObjectURL(orig); setOrig(null); };

  const setSec = (i: number, k: keyof Section, v: string) =>
    open && setOpen({ ...open, sections: open.sections!.map((s, j) => (j === i ? { ...s, [k]: v } : s)) });

  const publish = async () => {
    if (!open) return;
    setBusy(true); setMsg("");
    try {
      const r = await api.post<{ file: string }>(`/mail/circulars/pending/${open.id}/publish`, {
        title: open.title, relates_to: open.relates_to || "", issued: open.issued || "", valid_until: open.valid_until || "",
        after_expiry: "skip", sections: open.sections });
      close(); await load(); setMsg(`Published as ${r.file}. The next email can be answered from it.`);
    } catch (e) { err(e); } finally { setBusy(false); }
  };

  const discard = async (id: string) => {
    if (!confirm("Discard this upload?")) return;
    try { await api.del(`/mail/circulars/pending/${id}`); if (open?.id === id) close(); await load(); } catch (e) { err(e); }
  };
  const archive = async (file: string) => {
    if (!confirm("Stop using this circular for replies? It is moved to the archive, not deleted.")) return;
    try { await api.post(`/mail/circulars/${encodeURIComponent(file)}/archive`, {}); await load(); } catch (e) { err(e); }
  };

  return (
    <div className="mt-4 space-y-4 text-sm">
      <div className="card p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="font-semibold">Add a circular</div>
            <p className="text-slate-500">A photo, a PDF (scanned or typed) or a text file. The text is read on this server (OCR for photos and scans),
              split into the circular's own sections, and shown to you to check. Replies use it only after you click <b>Publish</b>.</p>
          </div>
          <input ref={fileRef} type="file" className="hidden" accept=".png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff,.pdf,.txt,.md"
            onChange={e => e.target.files?.[0] && upload(e.target.files[0])} />
          <button className="btn-primary" disabled={busy} onClick={() => fileRef.current?.click()}>
            {busy ? <Loader2 size={15} className="animate-spin" /> : <Upload size={15} />} Upload circular</button>
        </div>
        {msg && <p className="mt-2 text-sm text-bu-blue">{msg}</p>}
      </div>

      {!list ? <Loader2 size={16} className="animate-spin" /> : <>
        {list.pending.length > 0 && <div className="card p-5">
          <div className="mb-2 font-semibold">Waiting for your check</div>
          {list.pending.map(p => <div key={p.id} className="flex flex-wrap items-center gap-3 border-t border-slate-100 py-2 first:border-0">
            <FileText size={15} className="text-slate-400" />
            <div className="min-w-0 flex-1"><div className="truncate font-medium">{p.title || p.filename}</div>
              <div className="text-xs text-slate-500">{p.filename} · uploaded {p.uploaded_at.replace("T", " ").slice(0, 16)} by {p.uploaded_by}</div>
              {p.status === "failed" && <div className="text-xs text-red-600">{p.error}</div>}</div>
            {p.status === "processing" && <span className="chip bg-amber-50 text-amber-800"><Loader2 size={12} className="animate-spin" /> Reading… (about a minute)</span>}
            {p.status === "ready" && <button className="btn-primary px-3 py-1" onClick={() => review(p.id)}>Check &amp; publish</button>}
            <button className="btn-ghost px-2 py-1" title="Discard" onClick={() => discard(p.id)}><Trash2 size={14} /></button>
          </div>)}
        </div>}

        <div className="card p-5">
          <div className="mb-2 font-semibold">Circulars in use · {list.team}</div>
          {list.published.length === 0 ? <p className="text-slate-500">None yet.</p> : list.published.map(n => (
            <div key={n.file} className="border-t border-slate-100 py-2 first:border-0">
              <div className="flex items-start gap-2">
                {n.in_use ? <CheckCircle2 size={15} className="mt-0.5 text-emerald-600" /> : <AlertTriangle size={15} className="mt-0.5 text-slate-400" />}
                <div className="min-w-0 flex-1">
                  <div className={`font-medium ${n.in_use ? "" : "text-slate-400"}`}>{n.title}</div>
                  <div className="text-xs text-slate-500">{n.relates_to}{n.issued && ` · issued ${n.issued}`}{n.valid_until && ` · valid until ${n.valid_until}`}</div>
                  {n.note && <div className="text-xs text-amber-700">{n.note}</div>}
                  <div className="mt-1 text-[11px] text-slate-500">{n.sections.length} sections: {n.sections.join(" · ")}</div>
                </div>
                <button className="btn-ghost px-2 py-1 text-xs" onClick={() => archive(n.file)}><Archive size={13} /> Stop using</button>
              </div>
            </div>))}
        </div>
      </>}

      {open && <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/40 p-4">
        <div className="card w-full max-w-6xl bg-white p-5">
          <div className="flex items-center justify-between"><div className="font-semibold">Check the circular before it is used in replies</div>
            <button className="btn-ghost px-2 py-1" onClick={close}><X size={16} /></button></div>
          {(open.warnings || []).map(w => <div key={w} className="mt-2 flex gap-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900">
            <AlertTriangle size={14} className="mt-0.5 shrink-0" />{w}</div>)}
          <div className="mt-3 grid gap-4 lg:grid-cols-2">
            <div className="min-w-0">
              <div className="label">Original ({open.filename}{open.how && ` · read by ${open.how}`})</div>
              {orig && (isImage(open.filename) ? <img src={orig} alt="Uploaded circular" className="max-h-[70vh] w-full rounded border object-contain" />
                : open.filename.toLowerCase().endsWith(".pdf") ? <iframe src={orig} title="Uploaded circular" className="h-[70vh] w-full rounded border" />
                : <pre className="max-h-[70vh] overflow-auto whitespace-pre-wrap rounded border bg-slate-50 p-2 text-xs">{open.text}</pre>)}
            </div>
            <div className="min-w-0 space-y-3">
              <div><label className="label">Title</label><input className="input" value={open.title || ""} onChange={e => setOpen({ ...open, title: e.target.value })} /></div>
              <div><label className="label">What it is about</label><input className="input" value={open.relates_to || ""} onChange={e => setOpen({ ...open, relates_to: e.target.value })} /></div>
              <div className="grid grid-cols-2 gap-3">
                <div><label className="label">Issued on</label><input className="input" type="date" value={open.issued || ""} onChange={e => setOpen({ ...open, issued: e.target.value })} /></div>
                <div><label className="label">Valid until (empty = standing rule)</label><input className="input" type="date" value={open.valid_until || ""} onChange={e => setOpen({ ...open, valid_until: e.target.value })} /></div>
              </div>
              <p className="text-xs text-slate-500">After the “valid until” date it is no longer quoted in replies.</p>
              <div className="label">Sections (replies quote these word for word: correct any reading errors)</div>
              <div className="max-h-[45vh] space-y-2 overflow-y-auto pr-1">
                {open.sections?.map((s, i) => <div key={i} className="rounded border border-slate-200 p-2">
                  <div className="flex gap-2"><input className="input py-1 font-medium" value={s.heading} onChange={e => setSec(i, "heading", e.target.value)} />
                    <button className="btn-ghost px-2" title="Remove section" onClick={() => setOpen({ ...open, sections: open.sections!.filter((_, j) => j !== i) })}><Trash2 size={14} /></button></div>
                  <textarea className="input mt-1 min-h-[70px] text-xs" value={s.text} onChange={e => setSec(i, "text", e.target.value)} />
                </div>)}
              </div>
              <button className="btn-ghost px-2 py-1 text-xs" onClick={() => setOpen({ ...open, sections: [...(open.sections || []), { heading: "", text: "" }] })}><Plus size={13} /> Add section</button>
              <div className="flex justify-end gap-2 border-t pt-3">
                <button className="btn bg-white ring-1 ring-slate-200" onClick={close}>Later</button>
                <button className="btn-primary" disabled={busy || !open.title || !open.sections?.length} onClick={publish}>
                  {busy ? <Loader2 size={15} className="animate-spin" /> : <CheckCircle2 size={15} />} Publish: use for replies</button>
              </div>
            </div>
          </div>
        </div>
      </div>}
    </div>
  );
}
