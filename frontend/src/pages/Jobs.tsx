import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button, EmptyState, ErrorBox, PageHeader, Select, Spinner, StatusBadge, errMsg, useToast } from "../components/ui";
import { api, fmtDate } from "../lib/api";

export default function Jobs() {
  const [status, setStatus] = useState("");
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery<any[]>({
    queryKey: ["jobs", status], queryFn: () => api.get(`/v1/jobs${status ? `?status=${status}` : ""}`),
    refetchInterval: (x) => ((x.state.data as any[]) || []).some((j) => ["queued", "running"].includes(j.status)) ? 2000 : 15000,
  });
  const act = useMutation({ mutationFn: ({ id, a }: { id: string; a: string }) => api.post(`/v1/jobs/${id}/${a}`), onSuccess: () => qc.invalidateQueries({ queryKey: ["jobs"] }), onError: (e) => toast(errMsg(e), "error") });
  return (
    <div className="mx-auto max-w-6xl px-8 py-8">
      <PageHeader title="Jobs" description="Background work: document indexing, schema refreshes, reports, dashboard generation, automations and evaluations."
        actions={<Select aria-label="Filter by status" value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All statuses</option>{["queued", "running", "succeeded", "failed", "cancelled"].map((s) => <option key={s}>{s}</option>)}</Select>} />
      {q.isLoading && <Spinner />}
      <ErrorBox error={q.error} />
      {q.data?.length === 0 && <EmptyState title="No jobs">Jobs appear here when you upload documents, generate reports and more.</EmptyState>}
      {(q.data?.length || 0) > 0 && (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-surface">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500"><tr><th className="px-4 py-2.5">Job</th><th>Status</th><th>Progress</th><th>Attempts</th><th>Created</th><th>Finished</th><th /></tr></thead>
            <tbody>
              {q.data!.map((j) => (
                <tr key={j.id} className="border-t border-slate-100 align-top">
                  <td className="px-4 py-2.5"><div className="font-medium text-slate-800">{j.title || j.kind}</div><div className="text-xs text-slate-400">{j.kind}</div>{j.error && <div className="mt-0.5 text-xs text-red-600">{j.error}</div>}</td>
                  <td className="py-2.5"><StatusBadge status={j.status} /></td>
                  <td className="py-2.5"><div className="h-1.5 w-24 overflow-hidden rounded bg-slate-100"><div className="h-full bg-brand-500" style={{ width: `${j.progress}%` }} /></div><div className="mt-0.5 max-w-48 truncate text-[11px] text-slate-500">{j.progress_message}</div></td>
                  <td className="py-2.5 text-slate-600">{j.attempts}/{j.max_attempts}</td>
                  <td className="py-2.5 text-xs text-slate-500">{fmtDate(j.created_at)}</td>
                  <td className="py-2.5 text-xs text-slate-500">{fmtDate(j.finished_at)}</td>
                  <td className="py-2.5 pr-3 text-right">
                    {j.can_cancel && <Button size="sm" variant="secondary" onClick={() => act.mutate({ id: j.id, a: "cancel" })}>Cancel</Button>}
                    {j.can_retry && <Button size="sm" variant="secondary" onClick={() => act.mutate({ id: j.id, a: "retry" })}>Retry</Button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
