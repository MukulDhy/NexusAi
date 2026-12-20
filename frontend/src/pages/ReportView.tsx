import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Mail, Pencil, RefreshCw, Trash2, X } from "lucide-react";
import { Fragment, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router";
import { CitationPanel, SqlArtifact } from "../components/Answer";
import { AnswerMarkdown } from "../components/Markdown";
import { BackLink, Badge, Button, ErrorBox, Input, Modal, Spinner, StatusBadge, Textarea, errMsg, useToast } from "../components/ui";
import { api, download, fmtDate } from "../lib/api";
import { useAuth } from "../lib/auth";

export default function ReportView() {
  const { feature } = useAuth();
  const { id } = useParams();
  const qc = useQueryClient();
  const nav = useNavigate();
  const toast = useToast();
  const q = useQuery<any>({ queryKey: ["report", id], queryFn: () => api.get(`/v1/reports/${id}`), refetchInterval: (x) => ((x.state.data as any)?.status === "generating" ? 2000 : false) });
  const r = q.data;
  const [edit, setEdit] = useState<string | null>(null);
  const [send, setSend] = useState(false);
  const [cite, setCite] = useState<any>(null);
  const sqlById = useMemo(() => Object.fromEntries((r?.artifacts?.sections || []).flatMap((s: any) => s.sql || []).map((x: any) => [x.id, x])), [r]);
  const allCites = useMemo(() => (r?.artifacts?.sections || []).flatMap((s: any) => [...(s.citations || []), ...(s.web || [])]), [r]);
  const set = (x: any) => { qc.setQueryData(["report", id], x); qc.invalidateQueries({ queryKey: ["reports"] }); };
  const save = useMutation({ mutationFn: (body: any) => api.patch(`/v1/reports/${id}`, body), onSuccess: (x) => { set(x); setEdit(null); toast("Saved."); }, onError: (e) => toast(errMsg(e), "error") });
  const regen = useMutation({ mutationFn: () => api.post(`/v1/reports/${id}/regenerate`), onSuccess: set, onError: (e) => toast(errMsg(e), "error") });
  const cancel = useMutation({ mutationFn: () => api.post(`/v1/jobs/${r.job_id}/cancel`), onSuccess: () => q.refetch(), onError: (e) => toast(errMsg(e), "error") });
  const del = async () => {
    if (!confirm("Delete this report?")) return;
    try { await api.del(`/v1/reports/${id}`); } catch (e) { toast(errMsg(e), "error"); return; }
    qc.invalidateQueries({ queryKey: ["reports"] });
    nav("/app/reports", { replace: true });
  };
  const onCite = (cid: string) => {
    if (/Q\d+$/.test(cid)) document.getElementById(`art-${cid}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    else setCite(allCites.find((c: any) => c.id === cid) || null);
  };
  if (q.isLoading) return <Spinner />;
  if (q.error) return <div className="p-8"><ErrorBox error={q.error} /></div>;
  const parts = (r.content_md || "").split(/<!-- chart:([A-Za-z0-9-]+) -->/);
  const name = r.title.replace(/[^a-z0-9]+/gi, "-").slice(0, 60) || "report";
  return (
    <div className="mx-auto max-w-4xl px-8 py-8">
      <BackLink to="/app/reports">Reports</BackLink>
      <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">{r.title}</h1>
          <div className="mt-1 flex items-center gap-2 text-sm text-slate-500"><StatusBadge status={r.status} /> <Badge color={r.visibility === "org" ? "blue" : "gray"}>{r.visibility === "org" ? "shared" : "private"}</Badge> Updated {fmtDate(r.updated_at)}</div>
        </div>
        {r.status !== "generating" && (
          <div className="flex flex-wrap gap-2">
            {feature("exports") && ["md", "html", "docx"].map((f) => <Button key={f} size="sm" variant="secondary" disabled={!r.content_md} onClick={() => download(`/v1/reports/${id}/export?format=${f}`, `${name}.${f}`).catch((e) => toast(errMsg(e), "error"))}><Download className="h-3.5 w-3.5" /> {f.toUpperCase()}</Button>)}
            {r.can_edit && <>
              <Button size="sm" variant="secondary" onClick={() => save.mutate({ visibility: r.visibility === "org" ? "private" : "org" })}>{r.visibility === "org" ? "Make private" : "Share"}</Button>
              <Button size="sm" variant="secondary" onClick={() => setEdit(r.content_md)} disabled={!r.content_md}><Pencil className="h-3.5 w-3.5" /> Edit</Button>
              <Button size="sm" variant="secondary" onClick={() => confirm("Regenerate? Manual edits will be replaced.") && regen.mutate()}><RefreshCw className="h-3.5 w-3.5" /> Regenerate</Button>
              {feature("approvals") && <Button size="sm" onClick={() => setSend(true)} disabled={r.status !== "draft" || !r.content_md}><Mail className="h-3.5 w-3.5" /> Send</Button>}
              <Button size="sm" variant="ghost" onClick={del} aria-label="Delete report"><Trash2 className="h-3.5 w-3.5" /></Button>
            </>}
          </div>
        )}
      </div>
      {r.status === "generating" && (
        <div className="mb-6 rounded-xl border border-slate-200 bg-surface p-5">
          <div className="flex items-center justify-between text-sm"><span className="text-slate-700">{r.progress_message || "Queued…"}</span><span className="text-slate-500">{r.progress ?? 0}%</span></div>
          <div className="mt-2 h-1.5 overflow-hidden rounded bg-slate-100"><div className="h-full bg-brand-500 transition-all" style={{ width: `${r.progress ?? 0}%` }} /></div>
          {r.job_id && <Button size="sm" variant="secondary" className="mt-3" onClick={() => cancel.mutate()}><X className="h-3.5 w-3.5" /> Cancel</Button>}
        </div>
      )}
      {r.status === "failed" && <div className="mb-4"><ErrorBox error={{ message: r.job_error || "Report generation failed. Try regenerating." }} /></div>}
      {edit !== null ? (
        <div>
          <Textarea aria-label="Report markdown" rows={28} className="font-mono text-[13px]" value={edit} onChange={(e) => setEdit(e.target.value)} />
          <div className="mt-2 flex justify-end gap-2"><Button variant="secondary" onClick={() => setEdit(null)}>Cancel</Button><Button onClick={() => save.mutate({ content_md: edit })} loading={save.isPending}>Save</Button></div>
        </div>
      ) : r.content_md ? (
        <article className="rounded-xl border border-slate-200 bg-surface p-8">
          {parts.map((p: string, i: number) => i % 2 === 0
            ? <Fragment key={i}><AnswerMarkdown text={p} onCite={onCite} /></Fragment>
            : sqlById[p] ? <SqlArtifact key={i} q={sqlById[p]} /> : null)}
        </article>
      ) : null}
      {r.prompt && <details className="mt-4 text-sm text-slate-500"><summary className="cursor-pointer">Brief</summary><p className="mt-1 whitespace-pre-wrap">{r.prompt}</p></details>}
      <CitationPanel cite={cite} onClose={() => setCite(null)} />
      {send && <SendModal id={id!} onClose={() => setSend(false)} />}
    </div>
  );
}

function SendModal({ id, onClose }: { id: string; onClose: () => void }) {
  const toast = useToast();
  const nav = useNavigate();
  const [to, setTo] = useState("");
  const [msg, setMsg] = useState("");
  const m = useMutation({
    mutationFn: () => api.post(`/v1/reports/${id}/send`, { recipients: to.split(/[,\s]+/).filter(Boolean), message: msg }),
    onSuccess: () => { toast("Approval requested. The email is sent only after an admin approves it."); onClose(); nav("/app/approvals"); },
    onError: (e) => toast(errMsg(e), "error"),
  });
  return (
    <Modal open onClose={onClose} title="Email this report" footer={<><Button variant="secondary" onClick={onClose}>Cancel</Button><Button onClick={() => m.mutate()} loading={m.isPending} disabled={!to.trim()}>Request approval</Button></>}>
      <div className="space-y-3">
        <Input label="Recipients (comma-separated)" value={to} onChange={(e) => setTo(e.target.value)} placeholder="cfo@example.com, ops@example.com" />
        <Textarea label="Message (optional)" rows={3} value={msg} onChange={(e) => setMsg(e.target.value)} />
        <p className="rounded-lg bg-amber-50 p-2.5 text-xs text-amber-900">Sending a report discloses business data outside NexusAI, so it requires approval from an owner or admin. Nothing is sent until then.</p>
      </div>
    </Modal>
  );
}
