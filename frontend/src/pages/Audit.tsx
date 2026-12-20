import { useInfiniteQuery, useMutation } from "@tanstack/react-query";
import { Download, ShieldCheck, ShieldX } from "lucide-react";
import { useState } from "react";
import { Badge, Button, ErrorBox, Input, Modal, PageHeader, Select, Spinner, StatusBadge, errMsg, useToast } from "../components/ui";
import { useAuth } from "../lib/auth";
import { api, download, fmtDate } from "../lib/api";

export default function Audit() {
  const { feature } = useAuth();
  const toast = useToast();
  const [f, setF] = useState({ action: "", actor: "", outcome: "", since: "", until: "" });
  const [applied, setApplied] = useState(f);
  const [detail, setDetail] = useState<any>(null);
  const params = (extra: Record<string, string> = {}) => new URLSearchParams(Object.fromEntries(Object.entries({ ...applied, ...extra }).filter(([, v]) => v))).toString();
  const q = useInfiniteQuery<any>({
    queryKey: ["audit", applied],
    queryFn: ({ pageParam }) => api.get(`/v1/audit?${params(pageParam ? { before_id: String(pageParam) } : {})}`),
    initialPageParam: null,
    getNextPageParam: (last) => last.next_before_id,
  });
  const verify = useMutation({ mutationFn: () => api.get("/v1/audit/verify"), onError: (e) => toast(errMsg(e), "error") });
  const events = (q.data?.pages || []).flatMap((p) => p.events);
  return (
    <div className="mx-auto max-w-7xl px-8 py-8">
      <PageHeader title="Audit log" description="Append-only record of security-relevant actions. Each entry is hash-chained to the previous one, so tampering is detectable."
        actions={<>
          <Button variant="secondary" onClick={() => verify.mutate()} loading={verify.isPending}><ShieldCheck className="h-4 w-4" /> Verify integrity</Button>
          {feature("exports") && <Button variant="secondary" onClick={() => download(`/v1/audit/export?${params()}`, "audit-log.csv").catch((e) => toast(errMsg(e), "error"))}><Download className="h-4 w-4" /> Export CSV</Button>}
        </>} />
      {verify.data && (
        <div className={`mb-4 flex items-center gap-2 rounded-lg p-3 text-sm ${verify.data.valid ? "bg-emerald-50 text-emerald-800" : "bg-red-50 text-red-800"}`}>
          {verify.data.valid ? <ShieldCheck className="h-4 w-4" /> : <ShieldX className="h-4 w-4" />}
          {verify.data.valid ? `Chain intact: ${verify.data.checked} entries verified.` : `Chain broken at entry #${verify.data.broken_at} (${verify.data.checked} checked).`}
        </div>
      )}
      <form onSubmit={(e) => { e.preventDefault(); setApplied(f); }} className="mb-4 grid grid-cols-2 gap-2 md:grid-cols-6">
        <Input placeholder="Action, e.g. query" aria-label="Action" value={f.action} onChange={(e) => setF({ ...f, action: e.target.value })} />
        <Input placeholder="Actor email" aria-label="Actor" value={f.actor} onChange={(e) => setF({ ...f, actor: e.target.value })} />
        <Select aria-label="Outcome" value={f.outcome} onChange={(e) => setF({ ...f, outcome: e.target.value })}><option value="">Any outcome</option><option>success</option><option>failure</option><option>denied</option></Select>
        <Input type="datetime-local" aria-label="Since" value={f.since} onChange={(e) => setF({ ...f, since: e.target.value })} />
        <Input type="datetime-local" aria-label="Until" value={f.until} onChange={(e) => setF({ ...f, until: e.target.value })} />
        <Button>Filter</Button>
      </form>
      {q.isLoading && <Spinner />}
      <ErrorBox error={q.error} />
      <div className="overflow-hidden rounded-xl border border-slate-200 bg-surface">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500"><tr><th className="px-4 py-2.5">Time</th><th>Action</th><th>Actor</th><th>Resource</th><th>Outcome</th><th>IP</th></tr></thead>
          <tbody>
            {events.map((e) => (
              <tr key={e.id} className="cursor-pointer border-t border-slate-100 hover:bg-slate-50" onClick={() => setDetail(e)}>
                <td className="px-4 py-2 text-xs whitespace-nowrap text-slate-500">{fmtDate(e.created_at)}</td>
                <td className="font-mono text-xs">{e.action}</td>
                <td className="text-xs">{e.actor_email || "system"}</td>
                <td className="text-xs text-slate-500">{e.resource_type}{e.resource_id ? ` · ${String(e.resource_id).slice(0, 8)}` : ""}</td>
                <td><StatusBadge status={e.outcome} /></td>
                <td className="text-xs text-slate-500">{e.ip}</td>
              </tr>
            ))}
            {!q.isLoading && events.length === 0 && <tr><td colSpan={6} className="p-6 text-center text-sm text-slate-500">No events match.</td></tr>}
          </tbody>
        </table>
      </div>
      {q.hasNextPage && <div className="mt-3 text-center"><Button variant="secondary" onClick={() => q.fetchNextPage()} loading={q.isFetchingNextPage}>Load more</Button></div>}
      <Modal open={!!detail} onClose={() => setDetail(null)} title={detail?.action || ""} wide>
        {detail && (
          <div className="space-y-2 text-sm">
            <div className="flex flex-wrap gap-2"><StatusBadge status={detail.outcome} /><Badge>{detail.actor_email || "system"}</Badge><Badge>{fmtDate(detail.created_at)}</Badge>{detail.request_id && <Badge>req {detail.request_id}</Badge>}</div>
            <pre className="max-h-96 overflow-auto rounded-lg bg-slate-50 p-3 text-xs">{JSON.stringify(detail.details, null, 2)}</pre>
          </div>
        )}
      </Modal>
    </div>
  );
}
