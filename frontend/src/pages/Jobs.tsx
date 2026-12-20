import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { Badge, Button, EmptyState, ErrorBox, Modal, PageHeader, Select, Spinner, StatusBadge, errMsg, useToast } from "../components/ui";
import { api, fmtDate } from "../lib/api";
import { CopyButton, dur } from "./admin/common";

export default function Jobs() {
  return (
    <div className="mx-auto max-w-6xl px-8 py-8">
      <JobsTable header />
    </div>
  );
}

/** Job list with detail drawer. Used on the Jobs page and inside Monitoring (embedded). */
export function JobsTable({ header, initialStatus = "", openId, onOpen, auto }: { header?: boolean; initialStatus?: string; openId?: string; onOpen?: (id: string | null) => void; auto?: boolean }) {
  const [status, setStatus] = useState(initialStatus);
  const [local, setLocal] = useState<string | null>(null);
  const open = openId ?? local;
  const setOpen = (id: string | null) => (onOpen ? onOpen(id) : setLocal(id));
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery<any[]>({
    queryKey: ["jobs", status], queryFn: () => api.get(`/v1/jobs${status ? `?status=${status}` : ""}`),
    refetchInterval: (x) => auto || ((x.state.data as any[]) || []).some((j) => ["queued", "running"].includes(j.status)) ? 3000 : 15000,
  });
  const act = useMutation({ mutationFn: ({ id, a }: { id: string; a: string }) => api.post(`/v1/jobs/${id}/${a}`), onSuccess: () => { qc.invalidateQueries({ queryKey: ["jobs"] }); qc.invalidateQueries({ queryKey: ["job"] }); }, onError: (e) => toast(errMsg(e), "error") });
  const filter = <Select aria-label="Filter by status" value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All statuses</option>{["queued", "running", "succeeded", "failed", "cancelled"].map((s) => <option key={s}>{s}</option>)}</Select>;
  return (
    <div>
      {header ? <PageHeader title="Jobs" description="Background work: document indexing, schema refreshes, reports, dashboard generation, automations and evaluations." actions={filter} />
        : <div className="mb-3 flex justify-end">{filter}</div>}
      {q.isLoading && <Spinner />}
      <ErrorBox error={q.error} />
      {q.data?.length === 0 && <EmptyState title="No jobs">Jobs appear here when you upload documents, generate reports and more.</EmptyState>}
      {(q.data?.length || 0) > 0 && (
        <div className="overflow-auto rounded-xl border border-slate-200 bg-surface">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500"><tr><th className="px-4 py-2.5">Job</th><th>Status</th><th>Progress</th><th>Attempts</th><th>Created</th><th>Finished</th><th /></tr></thead>
            <tbody>
              {q.data!.map((j) => (
                <tr key={j.id} className="cursor-pointer border-t border-slate-100 align-top hover:bg-slate-50" onClick={() => setOpen(j.id)}>
                  <td className="px-4 py-2.5"><div className="font-medium text-slate-800">{j.title || j.kind}</div><div className="text-xs text-slate-400">{j.kind}</div>{j.error && <div className="mt-0.5 text-xs text-red-600">{j.error}</div>}</td>
                  <td className="py-2.5"><StatusBadge status={j.status} />{j.stale && <Badge color="red">stale lock</Badge>}</td>
                  <td className="py-2.5"><div className="h-1.5 w-24 overflow-hidden rounded bg-slate-100"><div className="h-full bg-brand-500" style={{ width: `${j.progress}%` }} /></div><div className="mt-0.5 max-w-48 truncate text-[11px] text-slate-500">{j.progress_message}</div></td>
                  <td className="py-2.5 text-slate-600">{j.attempts}/{j.max_attempts}</td>
                  <td className="py-2.5 text-xs text-slate-500">{fmtDate(j.created_at)}</td>
                  <td className="py-2.5 text-xs text-slate-500">{fmtDate(j.finished_at)}</td>
                  <td className="py-2.5 pr-3 text-right" onClick={(e) => e.stopPropagation()}>
                    {j.can_cancel && <Button size="sm" variant="secondary" onClick={() => act.mutate({ id: j.id, a: "cancel" })}>Cancel</Button>}
                    {j.can_retry && <Button size="sm" variant="secondary" onClick={() => act.mutate({ id: j.id, a: "retry" })}>Retry</Button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {open && <JobDetail id={open} onClose={() => setOpen(null)} act={(a) => act.mutate({ id: open, a })} />}
    </div>
  );
}

function JobDetail({ id, onClose, act }: { id: string; onClose: () => void; act: (a: string) => void }) {
  const q = useQuery<any>({ queryKey: ["job", id], queryFn: () => api.get(`/v1/jobs/${id}`), refetchInterval: (x) => ["queued", "running"].includes((x.state.data as any)?.status) ? 2000 : false });
  const j = q.data;
  return (
    <Modal open onClose={onClose} title={j?.title || "Job"} wide
      footer={j && <>{j.can_cancel && <Button variant="secondary" onClick={() => act("cancel")}>Cancel job</Button>}{j.can_retry && <Button onClick={() => act("retry")}>Retry</Button>}</>}>
      {q.isLoading ? <Spinner /> : q.error ? <ErrorBox error={q.error} /> : (
        <div className="space-y-3 text-sm">
          <div className="flex flex-wrap items-center gap-2"><StatusBadge status={j.status} />{j.stale && <Badge color="red">stale lock</Badge>}<Badge>{j.kind}</Badge><Badge>attempt {j.attempts}/{j.max_attempts}</Badge>{j.cancel_requested && <Badge color="amber">cancel requested</Badge>}</div>
          {j.error && <ErrorBox error={{ message: j.error }} />}
          <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-xs sm:grid-cols-3">
            <div><dt className="text-slate-400">Created</dt><dd>{fmtDate(j.created_at)}</dd></div>
            <div><dt className="text-slate-400">Started</dt><dd>{fmtDate(j.started_at)}</dd></div>
            <div><dt className="text-slate-400">Finished</dt><dd>{fmtDate(j.finished_at)}</dd></div>
            <div><dt className="text-slate-400">Worker</dt><dd className="font-mono">{j.locked_by || "—"}</dd></div>
            <div><dt className="text-slate-400">Progress</dt><dd>{j.progress}% {j.progress_message}</dd></div>
            <div><dt className="text-slate-400">Request id</dt><dd className="font-mono">{j.request_id ? <>{j.request_id} <CopyButton text={j.request_id} /></> : "—"}</dd></div>
          </dl>
          <div>
            <div className="mb-1 font-medium">Attempts and error history</div>
            {(j.history || []).length === 0 ? <p className="text-xs text-slate-500">No attempts recorded yet.</p> : (
              <ol className="space-y-1.5">
                {j.history.map((h: any, i: number) => (
                  <li key={i} className="rounded-lg border border-slate-200 p-2 text-xs">
                    {h.event ? <span>↻ <b>Manual retry</b> by {h.by} · {fmtDate(h.at)}</span> : <>
                      <b>Attempt {h.attempt}</b> · <StatusBadge status={h.outcome === "retry" ? "queued" : h.outcome === "interrupted" ? "failed" : h.outcome} /> {h.outcome === "retry" && "(will retry)"}
                      <span className="text-slate-500"> · {fmtDate(h.started_at)}{h.finished_at && h.started_at ? ` · ${dur((new Date(h.finished_at).getTime() - new Date(h.started_at).getTime()) / 1000)}` : ""} · {h.worker}</span>
                      {h.error && <div className="mt-0.5 text-red-600">{h.error}</div>}</>}
                  </li>
                ))}
              </ol>
            )}
          </div>
          {j.request_id && <Link to={`/app/admin?tab=lookup&q=${j.request_id}`} className="text-xs text-brand-600 hover:underline">Everything tied to this request →</Link>}
          {j.payload_keys?.length > 0 && <p className="text-xs text-slate-400">Input fields: {j.payload_keys.join(", ")} (values are not shown)</p>}
        </div>
      )}
    </Modal>
  );
}
