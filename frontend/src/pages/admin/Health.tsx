import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CircleAlert, XCircle } from "lucide-react";
import { useState } from "react";
import { Badge, Button, Card, Modal, Spinner, StatusBadge, errMsg, useToast } from "../../components/ui";
import { api, fmtDate } from "../../lib/api";
import { Empty, Load, Table, ms, useMetric, useMonitor } from "./common";

const ICON = { pass: <CheckCircle2 className="h-5 w-5 text-emerald-600" />, warn: <CircleAlert className="h-5 w-5 text-amber-600" />, fail: <XCircle className="h-5 w-5 text-red-600" /> } as const;
const COLOR = { pass: "green", warn: "amber", fail: "red" } as const;

export default function Health() {
  const { auto } = useMonitor();
  const q = useQuery<any>({ queryKey: ["health"], queryFn: () => api.get("/v1/admin/health"), refetchInterval: auto ? 15000 : false });
  const ops = useMetric("/v1/admin/metrics/operations");
  const [hist, setHist] = useState<string | null>(null);
  const qc = useQueryClient();
  const toast = useToast();
  const check = useMutation({ mutationFn: (id: string) => api.post(`/v1/connections/${id}/check`), onSuccess: () => { qc.invalidateQueries({ queryKey: ["monitor"] }); qc.invalidateQueries({ queryKey: ["conn-history"] }); }, onError: (e) => toast(errMsg(e), "error") });
  return (
    <div className="space-y-4">
      <Card title="System health" actions={q.data && <Badge color={COLOR[q.data.status as keyof typeof COLOR]}>{q.data.status === "pass" ? "All checks passing" : q.data.status === "warn" ? "Needs attention" : "Action required"}</Badge>}>
        <Load q={q}>{(d) => (
          <div className="divide-y divide-slate-100">
            {d.checks.map((c: any) => (
              <div key={c.id} className="flex gap-3 py-2.5">
                <div className="pt-0.5">{ICON[c.status as keyof typeof ICON]}</div>
                <div className="min-w-0">
                  <div className="text-sm font-medium text-slate-900">{c.label} <span className="ml-1 text-xs font-normal uppercase text-slate-400">{c.status}</span></div>
                  <div className="text-sm text-slate-600">{c.message}</div>
                  {c.hint && c.status !== "pass" && <div className="mt-0.5 text-xs text-slate-500"><b>How to fix:</b> {c.hint}</div>}
                </div>
              </div>
            ))}
            <p className="pt-2 text-xs text-slate-400">Checked {fmtDate(d.checked_at)}</p>
          </div>
        )}</Load>
      </Card>
      <Card title="Data connection health">
        <Load q={ops}>{(d) => (
          <Table head={["Source", "Status", "Last check", { l: "Latency", right: true }, { l: "Checks / failures (24h)", right: true }, ""]}
            rows={d.connectors.map((c: any) => [<span key="n">{c.name} <span className="text-xs text-slate-400">{c.kind}</span></span>,
              <span key="s"><StatusBadge status={c.health} />{c.message && <span className="ml-2 text-xs text-red-600">{c.message}</span>}</span>, fmtDate(c.last_checked_at), ms(c.last_latency_ms), `${c.checks_24h} / ${c.failures_24h}`,
              <span key="a" className="flex justify-end gap-1"><Button size="sm" variant="secondary" loading={check.isPending && check.variables === c.id} onClick={() => check.mutate(c.id)}>Check now</Button><Button size="sm" variant="secondary" onClick={() => setHist(c.id)}>History</Button></span>])}
            empty="No data sources connected." />
        )}</Load>
      </Card>
      {hist && <History id={hist} onClose={() => setHist(null)} />}
    </div>
  );
}

function History({ id, onClose }: { id: string; onClose: () => void }) {
  const q = useQuery<any>({ queryKey: ["conn-history", id], queryFn: () => api.get(`/v1/admin/connections/${id}/health-history`) });
  return (
    <Modal open onClose={onClose} title={q.data ? `${q.data.connection.name}: connection history` : "Connection history"} wide>
      {q.isLoading ? <Spinner /> : q.data?.checks.length === 0 ? <Empty>No checks recorded yet. Use “Check now”.</Empty> : (
        <Table head={["When", "Result", { l: "Latency", right: true }, "Source", "Message"]}
          rows={(q.data?.checks || []).map((c: any) => [fmtDate(c.checked_at), <StatusBadge key="s" status={c.ok ? "ok" : "error"} />, ms(c.latency_ms), c.source, <span key="m" className="text-xs text-red-600">{c.message}</span>])} />
      )}
    </Modal>
  );
}
