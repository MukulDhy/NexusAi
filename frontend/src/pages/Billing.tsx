import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { AlertTriangle, Check } from "lucide-react";
import { useMemo } from "react";
import { ChartView } from "../components/Chart";
import { Badge, Button, Card, ErrorBox, PageHeader, Spinner, errMsg, useToast } from "../components/ui";
import { api, fmtDate, fmtNumber } from "../lib/api";
import { useAuth } from "../lib/auth";

const METRICS: [string, string, (v: number) => string][] = [
  ["members", "Members", (v) => fmtNumber(v)], ["connections", "Data sources", (v) => fmtNumber(v)], ["storage_mb", "Document storage", (v) => `${v.toFixed(1)} MB`],
  ["ai_requests", "AI requests this month", (v) => fmtNumber(v)], ["reports", "Reports this month", (v) => fmtNumber(v)], ["automations", "Active automations", (v) => fmtNumber(v)],
  ["research", "Research requests this month", (v) => fmtNumber(v)], ["monthly_budget_usd", "AI spend this month", (v) => `$${v.toFixed(2)}`],
];

export default function Billing() {
  const { can, refresh } = useAuth();
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery<any>({ queryKey: ["billing"], queryFn: () => api.get("/v1/billing") });
  const change = useMutation({
    mutationFn: (plan: string) => api.post("/v1/billing/plan", { plan, idempotency_key: crypto.randomUUID() }),
    onSuccess: () => { toast("Plan changed."); qc.invalidateQueries({ queryKey: ["billing"] }); refresh(); },
    onError: (e) => toast(errMsg(e), "error"),
  });
  const spend = useMemo(() => {
    const by: Record<string, number> = {};
    for (const d of q.data?.daily || []) by[d.date] = (by[d.date] || 0) + d.cost_usd;
    const data = Object.entries(by).map(([date, cost_usd]) => ({ date, cost_usd: Math.round(cost_usd * 10000) / 10000 }));
    return { type: data.length > 1 ? "bar" : "table", x: "date", y: ["cost_usd"], data, columns: ["date", "cost_usd"], kinds: ["date", "number"] };
  }, [q.data]);
  if (q.isLoading) return <Spinner />;
  if (q.error) return <div className="p-8"><ErrorBox error={q.error} /></div>;
  const b = q.data;
  return (
    <div className="mx-auto max-w-6xl px-8 py-8">
      <PageHeader title="Usage & billing" description={<>Current plan: <b>{b.plan_name}</b>. No payment processor is configured on this deployment, so plan changes are recorded but not charged.</>} />
      {b.warnings.map((w: string) => <div key={w} className="mb-2 flex items-center gap-2 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900"><AlertTriangle className="h-4 w-4" /> {w}</div>)}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {METRICS.map(([k, label, fmt]) => {
          const used = Number(b.usage[k] ?? 0);
          const lim = b.limits[k];
          const pct = lim ? Math.min(100, (used / lim) * 100) : 0;
          return (
            <div key={k} className="rounded-xl border border-slate-200 bg-surface p-4">
              <div className="text-xs text-slate-500">{label}</div>
              <div className="mt-1 text-lg font-semibold text-slate-900 tabular-nums">{fmt(used)} <span className="text-sm font-normal text-slate-400">/ {lim ? fmt(lim) : "∞"}</span></div>
              <div className="mt-2 h-1.5 overflow-hidden rounded bg-slate-100"><div className={clsx("h-full", pct >= 90 ? "bg-red-500" : pct >= 80 ? "bg-amber-500" : "bg-brand-500")} style={{ width: `${pct}%` }} /></div>
            </div>
          );
        })}
      </div>
      <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <Card title="AI spend, last 30 days (USD)">{spend.data.length ? <ChartView spec={spend as any} height={220} allowTypeChange={false} /> : <p className="text-sm text-slate-500">No usage yet.</p>}</Card>
        <Card title="By model, last 30 days">
          {b.by_model.length === 0 ? <p className="text-sm text-slate-500">No model calls yet.</p> : (
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-slate-500"><tr><th className="pb-1">Model</th><th className="text-right">Calls</th><th className="text-right">Tokens in/out</th><th className="text-right">Cost</th><th className="text-right">Avg latency</th></tr></thead>
              <tbody>{b.by_model.map((m: any) => <tr key={m.provider + m.model} className="border-t border-slate-100"><td className="py-1.5">{m.model}</td><td className="text-right tabular-nums">{m.calls}</td><td className="text-right tabular-nums">{fmtNumber(m.tokens_in)} / {fmtNumber(m.tokens_out)}</td><td className="text-right tabular-nums">${m.cost_usd.toFixed(4)}</td><td className="text-right tabular-nums">{m.avg_latency_ms} ms</td></tr>)}</tbody>
            </table>
          )}
        </Card>
      </div>
      <h2 className="mt-8 mb-3 text-lg font-semibold">Plans</h2>
      <div className="grid gap-4 md:grid-cols-3">
        {b.plans.map((p: any) => (
          <div key={p.code} className={clsx("rounded-xl border bg-surface p-5", p.code === b.plan ? "border-brand-500 ring-2 ring-brand-100" : "border-slate-200")}>
            <div className="flex items-center justify-between"><span className="font-semibold">{p.name}</span>{p.code === b.plan && <Badge color="blue">Current</Badge>}</div>
            <div className="mt-1 text-2xl font-semibold">{p.price_cents ? `$${(p.price_cents / 100).toFixed(0)}` : "Free"}<span className="text-sm font-normal text-slate-500">{p.price_cents ? " / month" : ""}</span></div>
            <ul className="mt-3 space-y-1 text-sm text-slate-600">
              {METRICS.map(([k, label, fmt]) => <li key={k} className="flex items-center gap-1.5"><Check className="h-3.5 w-3.5 text-emerald-600" />{p.limits[k] ? fmt(p.limits[k]) : "Unlimited"} {label.toLowerCase().replace(" this month", "/mo")}</li>)}
            </ul>
            {can("billing.manage") && p.code !== b.plan && <Button className="mt-4 w-full" variant="secondary" onClick={() => confirm(`Switch to ${p.name}?`) && change.mutate(p.code)} loading={change.isPending}>Switch to {p.name}</Button>}
          </div>
        ))}
      </div>
      {b.history.length > 0 && (
        <Card className="mt-6" title="Billing history">
          <ul className="divide-y divide-slate-100 text-sm">{b.history.map((h: any) => <li key={h.id} className="flex justify-between py-2"><span>{h.description}</span><span className="text-xs text-slate-500">{fmtDate(h.created_at)}</span></li>)}</ul>
        </Card>
      )}
    </div>
  );
}
