import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pause, Play, Plus, Timer, Trash2, Zap } from "lucide-react";
import { useState } from "react";
import { Badge, Button, EmptyState, ErrorBox, Input, Modal, PageHeader, Select, Spinner, StatusBadge, Textarea, errMsg, useToast } from "../components/ui";
import { api, fmtDate } from "../lib/api";
import { useAuth } from "../lib/auth";

const PRESETS = [
  { label: "Every day at 08:00", cron: "0 8 * * *" },
  { label: "Every Monday at 09:00", cron: "0 9 * * 1" },
  { label: "First day of the month at 07:00", cron: "0 7 1 * *" },
  { label: "Every 6 hours", cron: "0 */6 * * *" },
];

export default function Automations() {
  const { can, feature } = useAuth();
  const manage = can("automations.manage");
  const qc = useQueryClient();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [hist, setHist] = useState<any>(null);
  const list = useQuery<any[]>({ queryKey: ["automations"], queryFn: () => api.get("/v1/automations") });
  const refresh = () => qc.invalidateQueries({ queryKey: ["automations"] });
  const act = useMutation({
    mutationFn: ({ id, action }: { id: string; action: string }) => (action === "delete" ? api.del(`/v1/automations/${id}`) : api.post(`/v1/automations/${id}/${action}`)),
    onSuccess: (r, v) => { refresh(); qc.invalidateQueries({ queryKey: ["approvals"] }); toast(v.action === "run" ? "Run queued." : v.action === "activate" && r?.status === "pending_approval" ? "Activation needs approval; request sent." : "Done."); },
    onError: (e) => toast(errMsg(e), "error"),
  });
  return (
    <div className="mx-auto max-w-6xl px-8 py-8">
      <PageHeader title="Automations" description="Scheduled reports and metric alerts. Activating an automation requires approval, and each scheduled occurrence runs exactly once."
        actions={manage && <Button onClick={() => setOpen(true)}><Plus className="h-4 w-4" /> New automation</Button>} />
      {list.isLoading && <Spinner />}
      <ErrorBox error={list.error} />
      {list.data?.length === 0 && <EmptyState icon={<Timer className="h-8 w-8" />} title="No automations">Schedule a weekly report or alert when a metric crosses a threshold.</EmptyState>}
      <div className="space-y-3">
        {(list.data || []).map((a) => (
          <div key={a.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-surface p-4">
            <div>
              <div className="flex items-center gap-2 font-medium text-slate-900">{a.kind === "report" ? <Timer className="h-4 w-4 text-brand-500" /> : <Zap className="h-4 w-4 text-amber-500" />}{a.name} <StatusBadge status={a.status} />{a.last_status && <StatusBadge status={a.last_status} />}</div>
              <div className="mt-1 text-xs text-slate-500">
                <code className="rounded bg-slate-100 px-1">{a.schedule}</code> · {a.kind === "report" ? "Report" : `Alert when ${a.config.column} is ${a.config.comparison} ${a.config.threshold}`} · next {fmtDate(a.next_run_at)} · last {fmtDate(a.last_run_at)} · {a.recipients.length} recipient(s){a.notify_email ? " + email" : ""}
              </div>
            </div>
            <div className="flex gap-2">
              <Button size="sm" variant="secondary" onClick={() => setHist(a)}>History</Button>
              {manage && <>
                {a.status === "active" ? <Button size="sm" variant="secondary" onClick={() => act.mutate({ id: a.id, action: "pause" })}><Pause className="h-3.5 w-3.5" /> Pause</Button>
                  : a.status !== "pending_approval" && feature("approvals") && <Button size="sm" variant="secondary" onClick={() => act.mutate({ id: a.id, action: "activate" })}><Play className="h-3.5 w-3.5" /> Activate</Button>}
                {a.status === "active" && <Button size="sm" variant="secondary" onClick={() => act.mutate({ id: a.id, action: "run" })}>Run now</Button>}
                <Button size="sm" variant="ghost" aria-label="Delete automation" onClick={() => confirm(`Delete "${a.name}"?`) && act.mutate({ id: a.id, action: "delete" })}><Trash2 className="h-3.5 w-3.5" /></Button>
              </>}
            </div>
          </div>
        ))}
      </div>
      {open && <NewAutomation onClose={() => setOpen(false)} onDone={() => { setOpen(false); refresh(); }} />}
      {hist && <History a={hist} onClose={() => setHist(null)} />}
    </div>
  );
}

function History({ a, onClose }: { a: any; onClose: () => void }) {
  const q = useQuery<any[]>({ queryKey: ["automation-history", a.id], queryFn: () => api.get(`/v1/automations/${a.id}/history`) });
  return (
    <Modal open onClose={onClose} title={`History: ${a.name}`} wide>
      {q.isLoading ? <Spinner /> : q.data?.length === 0 ? <p className="text-sm text-slate-500">No runs yet.</p> : (
        <table className="w-full text-left text-sm">
          <thead className="text-xs text-slate-500"><tr><th className="py-1">Occurrence</th><th>Status</th><th>Result</th></tr></thead>
          <tbody>{q.data?.map((j) => <tr key={j.id} className="border-t border-slate-100"><td className="py-1.5 text-xs">{j.occurrence}</td><td><StatusBadge status={j.status} /></td><td className="text-xs text-slate-500">{j.error || JSON.stringify(j.result || {}).slice(0, 120)}</td></tr>)}</tbody>
        </table>
      )}
    </Modal>
  );
}

function NewAutomation({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const { me } = useAuth();
  const members = useQuery<any[]>({ queryKey: ["members"], queryFn: () => api.get("/v1/org/members") });
  const conns = useQuery<any[]>({ queryKey: ["connections"], queryFn: () => api.get("/v1/connections") });
  const [f, setF] = useState<any>({ name: "", kind: "report", schedule: "0 9 * * 1", notify_email: false, recipients: [me?.user.id], prompt: "", connection_id: "", sql: "", threshold: "", comparison: "below", column: "" });
  const m = useMutation({
    mutationFn: () => api.post("/v1/automations", {
      name: f.name, kind: f.kind, schedule: f.schedule, notify_email: f.notify_email, recipients: f.recipients.filter(Boolean),
      config: f.kind === "report" ? { prompt: f.prompt, kind: "custom" } : { connection_id: f.connection_id || conns.data?.[0]?.id, sql: f.sql, threshold: Number(f.threshold), comparison: f.comparison, column: f.column || undefined },
    }),
    onSuccess: () => { toast("Automation created as a draft. Activate it to request approval."); onDone(); },
    onError: (e) => toast(errMsg(e), "error"),
  });
  const toggleR = (id: string) => setF({ ...f, recipients: f.recipients.includes(id) ? f.recipients.filter((x: string) => x !== id) : [...f.recipients, id] });
  return (
    <Modal open onClose={onClose} title="New automation" wide footer={<><Button variant="secondary" onClick={onClose}>Cancel</Button><Button onClick={() => m.mutate()} loading={m.isPending} disabled={!f.name.trim() || (f.kind === "report" ? f.prompt.trim().length < 10 : !f.sql.trim() || f.threshold === "" || !(f.connection_id || conns.data?.length))}>Create draft</Button></>}>
      <div className="space-y-3">
        <div className="grid grid-cols-2 gap-3">
          <Input label="Name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
          <Select label="Type" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="report">Scheduled report</option><option value="metric_alert">Metric alert</option></Select>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <Input label="Schedule (cron, UTC)" value={f.schedule} onChange={(e) => setF({ ...f, schedule: e.target.value })} hint="Minimum interval: 1 hour." />
          <Select label="Preset" value="" onChange={(e) => e.target.value && setF({ ...f, schedule: e.target.value })}><option value="">Choose a preset…</option>{PRESETS.map((p) => <option key={p.cron} value={p.cron}>{p.label}</option>)}</Select>
        </div>
        {f.kind === "report" ? (
          <Textarea label="Report brief" rows={4} value={f.prompt} onChange={(e) => setF({ ...f, prompt: e.target.value })} placeholder="Weekly sales summary: revenue vs prior week by category, top products, return rate, notable anomalies." />
        ) : (
          <>
            <Select label="Data source" value={f.connection_id} onChange={(e) => setF({ ...f, connection_id: e.target.value })}>{(conns.data || []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</Select>
            <Textarea label="Metric SQL (returns one row)" rows={4} className="font-mono" value={f.sql} onChange={(e) => setF({ ...f, sql: e.target.value })} placeholder="SELECT SUM(on_hand) AS units FROM inventory WHERE product_id = 101" />
            <div className="grid grid-cols-3 gap-3">
              <Input label="Column (default: last)" value={f.column} onChange={(e) => setF({ ...f, column: e.target.value })} />
              <Select label="Alert when" value={f.comparison} onChange={(e) => setF({ ...f, comparison: e.target.value })}><option value="below">Below</option><option value="above">Above</option></Select>
              <Input label="Threshold" type="number" value={f.threshold} onChange={(e) => setF({ ...f, threshold: e.target.value })} />
            </div>
          </>
        )}
        <fieldset>
          <legend className="mb-1 text-sm font-medium text-slate-700">Notify</legend>
          <div className="flex flex-wrap gap-x-4 gap-y-1">{(members.data || []).map((mm) => <label key={mm.user_id} className="flex items-center gap-1.5 text-sm"><input type="checkbox" checked={f.recipients.includes(mm.user_id)} onChange={() => toggleR(mm.user_id)} />{mm.full_name}</label>)}</div>
          <label className="mt-2 flex items-center gap-1.5 text-sm"><input type="checkbox" checked={f.notify_email} onChange={(e) => setF({ ...f, notify_email: e.target.checked })} /> Also send email <Badge>members only</Badge></label>
        </fieldset>
      </div>
    </Modal>
  );
}
