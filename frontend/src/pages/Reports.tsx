import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, Plus } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { Badge, Button, EmptyState, ErrorBox, Input, Modal, PageHeader, Select, Spinner, StatusBadge, Textarea, errMsg, useToast } from "../components/ui";
import { api, fmtDate } from "../lib/api";
import { useAuth } from "../lib/auth";

const KIND_LABEL: Record<string, string> = {
  daily: "Daily business summary", weekly: "Weekly performance", monthly_financial: "Monthly financial", customer: "Customer analysis",
  product: "Product performance", market_research: "Market research", inventory: "Inventory review", executive: "Executive summary", custom: "Custom",
};

export default function Reports() {
  const { can, org } = useAuth();
  const nav = useNavigate();
  const qc = useQueryClient();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ title: "", kind: "executive", prompt: "" });
  const list = useQuery<any[]>({
    queryKey: ["reports"], queryFn: () => api.get("/v1/reports"),
    refetchInterval: (q) => ((q.state.data as any[]) || []).some((r) => r.status === "generating") ? 2500 : false,
  });
  const templates = useQuery<any[]>({ queryKey: ["report-templates"], queryFn: () => api.get("/v1/reports/templates") });
  const create = useMutation({
    mutationFn: () => api.post("/v1/reports", f),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["reports"] }); nav(`/app/reports/${r.id}`); },
    onError: (e) => toast(errMsg(e), "error"),
  });
  const pick = (kind: string) => {
    const t = templates.data?.find((x) => x.kind === kind);
    setF({ kind, title: KIND_LABEL[kind] || "", prompt: kind === "custom" ? "" : t?.prompt || "" });
    setOpen(true);
  };
  return (
    <div className="mx-auto max-w-6xl px-8 py-8">
      <PageHeader title="Reports" description="Multi-section reports investigated by the agent, with charts and citations. Export to Markdown, HTML or Word."
        actions={can("reports.create") && <Button onClick={() => pick("custom")} disabled={!org?.ai_enabled}><Plus className="h-4 w-4" /> New report</Button>} />
      {can("reports.create") && (
        <div className="mb-6">
          <div className="mb-2 text-sm font-medium text-slate-700">Start from a template</div>
          <div className="flex flex-wrap gap-2">
            {(templates.data || []).map((t) => <button key={t.kind} disabled={!org?.ai_enabled} onClick={() => pick(t.kind)} className="rounded-lg border border-slate-200 bg-surface px-3 py-2 text-sm hover:border-brand-500 disabled:opacity-50">{KIND_LABEL[t.kind] || t.kind}</button>)}
          </div>
          {!org?.ai_enabled && <p className="mt-2 text-xs text-amber-700">Report generation needs an AI model. Add your API key in Settings → AI keys.</p>}
        </div>
      )}
      {list.isLoading && <Spinner />}
      <ErrorBox error={list.error} />
      {list.data?.length === 0 && <EmptyState icon={<FileText className="h-8 w-8" />} title="No reports yet">Generate a report from a template or your own brief.</EmptyState>}
      {(list.data?.length || 0) > 0 && (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-surface">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500"><tr><th className="px-4 py-2.5">Report</th><th>Type</th><th>Status</th><th>Visibility</th><th>Updated</th></tr></thead>
            <tbody>
              {list.data!.map((r) => (
                <tr key={r.id} className="border-t border-slate-100">
                  <td className="px-4 py-2.5"><Link className="font-medium text-slate-800 hover:text-brand-700" to={`/app/reports/${r.id}`}>{r.title}</Link></td>
                  <td className="text-slate-600">{KIND_LABEL[r.kind] || r.kind}</td>
                  <td><StatusBadge status={r.status} />{r.status === "generating" && r.progress != null && <span className="ml-2 text-xs text-slate-500">{r.progress}%</span>}</td>
                  <td><Badge color={r.visibility === "org" ? "blue" : "gray"}>{r.visibility === "org" ? "shared" : "private"}</Badge></td>
                  <td className="text-xs text-slate-500">{fmtDate(r.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Modal open={open} onClose={() => setOpen(false)} title="New report" wide footer={<><Button variant="secondary" onClick={() => setOpen(false)}>Cancel</Button><Button onClick={() => create.mutate()} loading={create.isPending} disabled={f.prompt.trim().length < 10}>Generate report</Button></>}>
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-3">
            <Input label="Title" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} />
            <Select label="Type" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>{Object.entries(KIND_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>
          </div>
          <Textarea label="Brief: what should the report cover?" rows={6} value={f.prompt} onChange={(e) => setF({ ...f, prompt: e.target.value })} placeholder="Analyse Q3 2026 performance by category, explain the Electronics decline using supplier documents, and recommend actions." />
          <p className="text-xs text-slate-500">The agent plans sections, runs read-only queries and document searches for each, then writes an executive summary. This runs in the background and counts toward your AI usage.</p>
        </div>
      </Modal>
    </div>
  );
}
