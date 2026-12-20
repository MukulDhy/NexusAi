import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, Download, RefreshCw, Search, Trash2, Upload, X } from "lucide-react";
import { useRef, useState, type DragEvent } from "react";
import { Link } from "react-router";
import { Badge, Button, EmptyState, ErrorBox, Modal, PageHeader, Spinner, StatusBadge, errMsg, useToast } from "../components/ui";
import { api, download, fmtBytes, fmtDate } from "../lib/api";
import { useAuth } from "../lib/auth";

const ACCEPT = ".pdf,.docx,.md,.markdown,.txt,.csv,.xlsx";
const ACTIVE = ["uploaded", "queued", "processing"];

export default function Documents() {
  const { can } = useAuth();
  const manage = can("documents.manage");
  const qc = useQueryClient();
  const toast = useToast();
  const [q, setQ] = useState("");
  const [old, setOld] = useState(false);
  const [drag, setDrag] = useState(false);
  const [uploading, setUploading] = useState<string[]>([]);
  const [access, setAccess] = useState<any>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const replaceRef = useRef<HTMLInputElement>(null);
  const [replacing, setReplacing] = useState<string | null>(null);
  const list = useQuery<any>({
    queryKey: ["documents", q, old],
    queryFn: () => api.get(`/v1/documents?${new URLSearchParams({ ...(q ? { q } : {}), include_old_versions: String(old) })}`),
    placeholderData: keepPreviousData,
    refetchInterval: (query) => ((query.state.data as any)?.documents || []).some((d: any) => ACTIVE.includes(d.status)) ? 2000 : false,
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["documents"] });

  const upload = async (files: FileList | File[]) => {
    for (const f of Array.from(files)) {
      setUploading((u) => [...u, f.name]);
      const form = new FormData();
      form.append("file", f);
      try {
        await api.upload("/v1/documents", form);
      } catch (e: any) {
        toast(`${f.name}: ${errMsg(e)}`, "error");
      } finally {
        setUploading((u) => u.filter((x) => x !== f.name));
        refresh();
      }
    }
  };
  const doReplace = async (files: FileList | null) => {
    if (!files?.[0] || !replacing) { setReplacing(null); return; }
    const form = new FormData();
    form.append("file", files[0]);
    try {
      await api.upload(`/v1/documents/${replacing}/replace`, form);
      toast("New version uploaded; the previous version is kept in history.");
    } catch (e) {
      toast(errMsg(e), "error");
    }
    setReplacing(null);
    refresh();
  };
  const act = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "retry" | "cancel" | "delete" }) => (action === "delete" ? api.del(`/v1/documents/${id}`) : api.post(`/v1/documents/${id}/${action}`)),
    onSuccess: refresh,
    onError: (e) => toast(errMsg(e), "error"),
  });
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDrag(false);
    if (manage && e.dataTransfer.files.length) upload(e.dataTransfer.files);
  };
  const storage = list.data?.storage;
  return (
    <div className="mx-auto max-w-6xl px-8 py-8" onDragOver={(e) => { e.preventDefault(); if (manage) setDrag(true); }} onDragLeave={() => setDrag(false)} onDrop={onDrop}>
      <PageHeader title="Documents" description="Policies, contracts, reports and spreadsheets NexusAI can cite. Supported: PDF, DOCX, Markdown, TXT, CSV, XLSX."
        actions={manage && <><input ref={fileRef} type="file" multiple accept={ACCEPT} className="hidden" onChange={(e) => { if (e.target.files) upload(Array.from(e.target.files)); e.target.value = ""; }} /><Button onClick={() => fileRef.current?.click()}><Upload className="h-4 w-4" /> Upload</Button></>} />
      <input ref={replaceRef} type="file" accept={ACCEPT} className="hidden" onChange={(e) => { const f = e.target.files; e.target.value = ""; doReplace(f); }} />
      {drag && <div className="mb-4 rounded-xl border-2 border-dashed border-brand-500 bg-brand-50 p-8 text-center text-sm text-brand-700">Drop files to upload</div>}
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div className="relative w-72"><Search className="absolute top-2.5 left-2.5 h-3.5 w-3.5 text-slate-400" /><input aria-label="Search documents" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search by title or filename" className="w-full rounded-lg border border-slate-200 py-1.5 pr-2 pl-8 text-sm" /></div>
        <label className="flex items-center gap-1.5 text-sm text-slate-600"><input type="checkbox" checked={old} onChange={(e) => setOld(e.target.checked)} /> Show previous versions</label>
        {storage && <span className="ml-auto text-xs text-slate-500">Storage: {storage.used_mb.toFixed(1)} of {storage.limit_mb} MB</span>}
      </div>
      {uploading.map((n) => <div key={n} className="mb-2 flex items-center gap-2 rounded-lg bg-brand-50 px-3 py-2 text-sm text-brand-800"><Spinner label={`Uploading ${n}…`} /></div>)}
      {list.isLoading && <Spinner />}
      <ErrorBox error={list.error} />
      {list.data?.documents.length === 0 && <EmptyState icon={<BookOpen className="h-8 w-8" />} title={q ? "No matching documents" : "No documents yet"} action={manage && !q && <Button onClick={() => fileRef.current?.click()}>Upload a document</Button>}>Uploaded files are parsed, chunked and indexed for cited answers.</EmptyState>}
      {(list.data?.documents.length || 0) > 0 && (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-surface">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500"><tr><th className="px-4 py-2.5">Document</th><th>Status</th><th>Size</th><th>Chunks</th><th>Access</th><th>Added</th><th /></tr></thead>
            <tbody>
              {list.data.documents.map((d: any) => (
                <tr key={d.id} className="border-t border-slate-100">
                  <td className="px-4 py-2.5">
                    <Link to={`/app/documents/${d.id}`} className="font-medium text-slate-800 hover:text-brand-700">{d.title}</Link>
                    <div className="text-xs text-slate-400">{d.filename} · v{d.version}{!d.is_current && " (superseded)"}{d.page_count ? ` · ${d.page_count} pages` : ""}</div>
                  </td>
                  <td>
                    <StatusBadge status={d.status} />
                    {ACTIVE.includes(d.status) && d.progress != null && <div className="mt-1 h-1 w-24 overflow-hidden rounded bg-slate-100"><div className="h-full bg-brand-500 transition-all" style={{ width: `${d.progress}%` }} /></div>}
                    {d.status === "failed" && d.error && <div className="mt-0.5 max-w-48 text-xs text-red-600">{d.error}</div>}
                  </td>
                  <td className="text-slate-600">{fmtBytes(d.size_bytes)}</td>
                  <td className="text-slate-600">{d.chunk_count || "—"}</td>
                  <td><button disabled={!manage} onClick={() => setAccess(d)} className="flex gap-1">{["owner/admin", ...d.access_roles].map((r: string) => <Badge key={r}>{r}</Badge>)}</button></td>
                  <td className="text-xs text-slate-500">{fmtDate(d.created_at)}</td>
                  <td className="pr-3 text-right whitespace-nowrap">
                    <button aria-label="Download" title="Download" className="p-1 text-slate-400 hover:text-slate-600" onClick={() => download(`/v1/documents/${d.id}/download`, d.filename).catch((e) => toast(errMsg(e), "error"))}><Download className="h-4 w-4" /></button>
                    {manage && <>
                      {["failed", "cancelled"].includes(d.status) && <button aria-label="Retry" title="Retry" className="p-1 text-slate-400 hover:text-slate-600" onClick={() => act.mutate({ id: d.id, action: "retry" })}><RefreshCw className="h-4 w-4" /></button>}
                      {ACTIVE.includes(d.status) && <button aria-label="Cancel processing" title="Cancel" className="p-1 text-slate-400 hover:text-slate-600" onClick={() => act.mutate({ id: d.id, action: "cancel" })}><X className="h-4 w-4" /></button>}
                      {d.is_current && <button title="Upload new version" className="px-1 text-xs text-brand-600" onClick={() => { setReplacing(d.id); replaceRef.current?.click(); }}>Replace</button>}
                      <button aria-label="Delete" title="Delete" className="p-1 text-slate-400 hover:text-red-600" onClick={() => confirm(`Delete "${d.title}" and its index?`) && act.mutate({ id: d.id, action: "delete" })}><Trash2 className="h-4 w-4" /></button>
                    </>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {access && <AccessModal doc={access} onClose={() => { setAccess(null); refresh(); }} />}
    </div>
  );
}

function AccessModal({ doc, onClose }: { doc: any; onClose: () => void }) {
  const toast = useToast();
  const [roles, setRoles] = useState<string[]>(doc.access_roles);
  const save = useMutation({ mutationFn: () => api.patch(`/v1/documents/${doc.id}`, { access_roles: roles }), onSuccess: onClose, onError: (e) => toast(errMsg(e), "error") });
  return (
    <Modal open onClose={onClose} title={`Access: ${doc.title}`} footer={<><Button variant="secondary" onClick={onClose}>Cancel</Button><Button onClick={() => save.mutate()} loading={save.isPending}>Save</Button></>}>
      <p className="mb-3 text-sm text-slate-500">Choose which roles can see this document and have it cited in their answers. Owners and admins always have access.</p>
      {["analyst", "viewer"].map((r) => <label key={r} className="flex items-center gap-2 py-1 text-sm capitalize"><input type="checkbox" checked={roles.includes(r)} onChange={() => setRoles(roles.includes(r) ? roles.filter((x) => x !== r) : [...roles, r])} /> {r}s</label>)}
    </Modal>
  );
}
