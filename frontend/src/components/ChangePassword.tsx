import { useState } from "react";
import { CheckCircle2, KeyRound, Loader2, X } from "lucide-react";
import { api } from "../lib/api";

/** Staff set their own password (key icon next to Sign out). */
export default function ChangePassword() {
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ current: "", next: "", again: "" });
  const [msg, setMsg] = useState("");
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const close = () => { setOpen(false); setF({ current: "", next: "", again: "" }); setMsg(""); setDone(false); };
  const save = async () => {
    if (f.next.length < 10) return setMsg("Choose a new password of at least 10 characters.");
    if (f.next !== f.again) return setMsg("The two new passwords are not the same.");
    setBusy(true); setMsg("");
    try { await api.post("/auth/password", { current: f.current, new: f.next }); setDone(true); }
    catch (e) { setMsg(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  return <>
    <button onClick={() => setOpen(true)} className="btn-ghost px-2.5" title="Change password"><KeyRound size={16} /></button>
    {open && <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/40 p-4 pt-24">
      <div className="card w-full max-w-sm bg-white p-5 text-sm">
        <div className="flex items-center justify-between"><div className="font-semibold">Change password</div>
          <button className="btn-ghost px-2 py-1" onClick={close}><X size={16} /></button></div>
        {done ? <p className="mt-4 flex items-center gap-2 text-emerald-700"><CheckCircle2 size={16} /> Password changed. Use it next time you sign in.</p> : <>
          <label className="label mt-3">Current password</label>
          <input className="input" type="password" value={f.current} onChange={e => setF({ ...f, current: e.target.value })} />
          <label className="label mt-3">New password (at least 10 characters)</label>
          <input className="input" type="password" value={f.next} onChange={e => setF({ ...f, next: e.target.value })} />
          <label className="label mt-3">New password again</label>
          <input className="input" type="password" value={f.again} onChange={e => setF({ ...f, again: e.target.value })}
            onKeyDown={e => e.key === "Enter" && save()} />
          {msg && <p className="mt-2 text-red-600">{msg}</p>}
          <div className="mt-4 flex justify-end gap-2">
            <button className="btn bg-white ring-1 ring-slate-200" onClick={close}>Cancel</button>
            <button className="btn-primary" disabled={busy || !f.current || !f.next} onClick={save}>
              {busy ? <Loader2 size={15} className="animate-spin" /> : <KeyRound size={15} />} Change</button>
          </div>
        </>}
      </div>
    </div>}
  </>;
}
