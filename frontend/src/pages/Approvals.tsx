import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ClipboardCheck } from "lucide-react";
import { useState } from "react";
import { Button, EmptyState, ErrorBox, Modal, PageHeader, Spinner, StatusBadge, Tabs, errMsg, useToast } from "../components/ui";
import { api, fmtDate } from "../lib/api";
import { useAuth } from "../lib/auth";

export default function Approvals() {
  const { can, me, org } = useAuth();
  const [tab, setTab] = useState("pending");
  const [decide, setDecide] = useState<{ a: any; decision: "approve" | "reject" } | null>(null);
  const [note, setNote] = useState("");
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery<any[]>({ queryKey: ["approvals", tab], queryFn: () => api.get(`/v1/approvals${tab === "pending" ? "?status=pending" : ""}`) });
  const refresh = () => { for (const k of ["approvals", "automations", "reports"]) qc.invalidateQueries({ queryKey: [k] }); };
  const m = useMutation({
    mutationFn: () => api.post(`/v1/approvals/${decide!.a.id}`, { decision: decide!.decision, note }),
    onSuccess: (a) => { toast(a.status === "approved" ? (a.executed_at ? "Approved and executed." : "Approved.") : "Rejected."); setDecide(null); setNote(""); refresh(); },
    onError: (e) => { toast(errMsg(e), "error"); refresh(); },
  });
  const cancel = useMutation({ mutationFn: (id: string) => api.post(`/v1/approvals/${id}/cancel`), onSuccess: refresh, onError: (e) => toast(errMsg(e), "error") });
  return (
    <div className="mx-auto max-w-5xl px-8 py-8">
      <PageHeader title="Approvals" description="External or consequential actions (emailing reports, activating automations) wait here until an owner or admin decides. Expired, rejected or cancelled requests never execute." />
      <Tabs value={tab} onChange={setTab} tabs={[{ id: "pending", label: "Pending" }, { id: "all", label: "All" }]} />
      {q.isLoading && <Spinner />}
      <ErrorBox error={q.error} />
      {q.data?.length === 0 && <EmptyState icon={<ClipboardCheck className="h-8 w-8" />} title={tab === "pending" ? "Nothing waiting for approval" : "No approval requests yet"} />}
      <div className="space-y-3">
        {(q.data || []).map((a) => (
          <div key={a.id} className="rounded-xl border border-slate-200 bg-surface p-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="flex items-center gap-2 font-medium text-slate-900">{a.title} <StatusBadge status={a.status} /></div>
                <div className="mt-0.5 text-xs text-slate-500">Requested by {a.requested_by} · {fmtDate(a.created_at)}{a.status === "pending" ? ` · expires ${fmtDate(a.expires_at)}` : ""}{a.decided_by ? ` · decided by ${a.decided_by} ${fmtDate(a.decided_at)}` : ""}{a.executed_at ? ` · executed ${fmtDate(a.executed_at)}` : ""}</div>
              </div>
              {a.status === "pending" && (
                <div className="flex gap-2">
                  {a.requested_by === me?.user.email && <Button size="sm" variant="secondary" onClick={() => cancel.mutate(a.id)}>Cancel request</Button>}
                  {can("approvals.decide") && (a.requested_by !== me?.user.email || org?.role === "owner") && <>
                    <Button size="sm" variant="secondary" onClick={() => { setNote(""); setDecide({ a, decision: "reject" }); }}>Reject</Button>
                    <Button size="sm" onClick={() => { setNote(""); setDecide({ a, decision: "approve" }); }}>Approve</Button>
                  </>}
                </div>
              )}
            </div>
            {a.reason && <p className="mt-2 text-sm text-slate-600">{a.reason}</p>}
            <dl className="mt-3 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
              {a.destination && <div><dt className="text-xs text-slate-500">Destination</dt><dd className="text-slate-800">{a.destination}</dd></div>}
              {Object.entries(a.details || {}).filter(([k]) => !["report_id", "automation_id", "recipients", "destination"].includes(k)).map(([k, v]) => (
                <div key={k}><dt className="text-xs text-slate-500">{k.replace(/_/g, " ")}</dt><dd className="truncate text-slate-800">{typeof v === "object" ? JSON.stringify(v) : String(v)}</dd></div>
              ))}
            </dl>
            {a.risks?.length > 0 && (
              <div className="mt-3 rounded-lg bg-amber-50 p-2.5 text-xs text-amber-900">
                <div className="mb-1 flex items-center gap-1 font-semibold"><AlertTriangle className="h-3.5 w-3.5" /> Risks</div>
                <ul className="list-disc pl-4">{a.risks.map((r: string) => <li key={r}>{r}</li>)}</ul>
              </div>
            )}
            {a.decision_note && <p className="mt-2 text-xs text-slate-500">Note: {a.decision_note}</p>}
          </div>
        ))}
      </div>
      <Modal open={!!decide} onClose={() => setDecide(null)} title={decide?.decision === "approve" ? "Approve request" : "Reject request"}
        footer={<><Button variant="secondary" onClick={() => setDecide(null)}>Cancel</Button><Button variant={decide?.decision === "approve" ? "primary" : "danger"} onClick={() => m.mutate()} loading={m.isPending}>{decide?.decision === "approve" ? "Approve & execute" : "Reject"}</Button></>}>
        <p className="mb-3 text-sm text-slate-600">{decide?.a.title}</p>
        <textarea className="h-20 w-full rounded-lg border border-slate-300 p-2 text-sm" placeholder="Note (optional, recorded in the audit log)" value={note} onChange={(e) => setNote(e.target.value)} />
      </Modal>
    </div>
  );
}
