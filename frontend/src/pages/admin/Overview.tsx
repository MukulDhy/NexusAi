import { useMemo } from "react";
import { Badge, Card, StatusBadge } from "../../components/ui";
import { fmtDate, fmtNumber } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { Empty, Load, Meter, Stat, Table, Trend, bucketLabel, dur, lineSpec, ms, pct, useMetric, useMonitor, usd } from "./common";

export default function Overview() {
  const ov = useMetric("/v1/admin/overview");
  return (
    <Load q={ov}>{(o) => (
      <div className="space-y-4">
        <Stats o={o} />
        <Charts />
        <Quota />
        <div className="grid gap-4 lg:grid-cols-2"><Errors /><Policy /></div>
        <Latency />
        <Costs />
        <Operations />
      </div>
    )}</Load>
  );
}

function Stats({ o }: { o: any }) {
  const r = o.runs;
  const fr = r.failure_rate;
  return (
    <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
      <Stat label="AI runs" value={fmtNumber(r.total)} sub={`${r.failed} failed · ${r.cancelled} cancelled`} />
      <Stat label="Failure rate" value={r.total ? pct(fr) : "—"} tone={fr > 0.1 ? "bad" : fr > 0.03 ? "warn" : undefined} />
      <Stat label="p50 / p95 latency" value={`${ms(r.p50_latency_ms)} / ${ms(r.p95_latency_ms)}`} />
      <Stat label="p95 first token" value={ms(r.p95_ttft_ms)} />
      <Stat label="AI cost" value={usd(r.cost_usd, 2)} sub={`avg ${usd(r.avg_cost_usd)}/run`} />
      <Stat label="Tokens in / out" value={`${fmtNumber(r.tokens_in)} / ${fmtNumber(r.tokens_out)}`} sub={`👍 ${o.feedback.positive} · 👎 ${o.feedback.negative}`} />
    </div>
  );
}

function Charts() {
  const q = useMetric("/v1/admin/metrics/timeseries");
  const { range } = useMonitor();
  const pts = useMemo(() => (q.data?.points || []).map((p: any) => ({ ...p, t: bucketLabel(p.t, q.data.bucket), p95_latency_ms: p.p95_latency_ms ?? 0 })), [q.data]);
  if (q.isLoading || q.error) return <Load q={q}>{() => null}</Load>;
  const none = pts.every((p: any) => p.runs === 0);
  return (
    <div className="grid gap-4 lg:grid-cols-2" key={range}>
      <Trend title="Runs and failures" empty={none} spec={lineSpec("bar", "t", ["runs", "failed"], pts)} />
      <Trend title="p95 latency (ms)" empty={none} spec={lineSpec("line", "t", ["p95_latency_ms"], pts)} />
      <Trend title="AI cost (USD)" empty={none} spec={lineSpec("area", "t", ["cost_usd"], pts)} />
      <Trend title="Tokens in / out" empty={none} spec={lineSpec("area", "t", ["tokens_in", "tokens_out"], pts)} />
    </div>
  );
}

function Quota() {
  const q = useMetric("/v1/admin/metrics/operations");
  return (
    <Card title="Usage vs plan limits" actions={q.data && <Badge color="blue">{q.data.plan} plan</Badge>}>
      <Load q={q}>{(d) => (
        <div className="grid gap-x-8 gap-y-3 sm:grid-cols-2 lg:grid-cols-4">
          {d.quota.map((x: any) => (
            <div key={x.metric}>
              <div className="mb-1 flex justify-between text-xs"><span className="capitalize text-slate-600">{x.metric.replace(/_/g, " ")}</span><span className="tabular-nums text-slate-500">{fmtNumber(x.used)} / {fmtNumber(x.limit)}</span></div>
              <Meter pct={x.pct ?? 0} />
            </div>
          ))}
        </div>
      )}</Load>
    </Card>
  );
}

function Errors() {
  const { go } = useMonitor();
  const q = useMetric("/v1/admin/metrics/breakdowns");
  return (
    <Card title="Errors by code and tool">
      <Load q={q}>{(d) => (
        <Table head={["Source", "Tool / model", "Code", { l: "Count", right: true }]}
          rows={d.errors.slice(0, 12).map((e: any) => [<Badge key="s">{e.source}</Badge>, e.tool, <code key="c" className="text-xs">{e.code}</code>,
            e.source === "run" ? <button key="n" className="text-brand-600 hover:underline" onClick={() => go("runs", { status: "failed" })}>{e.count}</button> : e.source === "job" ? <button key="n" className="text-brand-600 hover:underline" onClick={() => go("jobs", { status: "failed" })}>{e.count}</button> : e.count])}
          empty="No errors in this period." />
      )}</Load>
    </Card>
  );
}

function Policy() {
  const q = useMetric("/v1/admin/metrics/breakdowns");
  return (
    <Card title="SQL policy rejections" actions={q.data && <Badge color={q.data.policy.total ? "amber" : "gray"}>{q.data.policy.total} blocked</Badge>}>
      <Load q={q}>{(d) => (
        <>
          <p className="mb-2 text-xs text-slate-500">Queries stopped by the read-only guard before reaching your database ({d.policy.ai_generated} AI-generated, {d.policy.manual} manual). Reasons only; SQL and data are never shown here.</p>
          <Table head={["Reason", { l: "Count", right: true }]} rows={d.policy.by_reason.map((r: any) => [r.reason, r.count])} empty="Nothing blocked." />
        </>
      )}</Load>
    </Card>
  );
}

function Latency() {
  const q = useMetric("/v1/admin/metrics/breakdowns");
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card title="Latency by tool"><Load q={q}>{(d) => (
        <Table head={["Tool", { l: "Calls", right: true }, { l: "p50", right: true }, { l: "p95", right: true }, { l: "Failed", right: true }, { l: "Retries", right: true }]}
          rows={d.latency.by_tool.map((t: any) => [t.tool, t.calls, ms(t.p50_ms), ms(t.p95_ms), t.failures, t.retries])} />
      )}</Load></Card>
      <Card title="Latency by intent"><Load q={q}>{(d) => (
        <Table head={["Intent", { l: "Runs", right: true }, { l: "p50", right: true }, { l: "p95", right: true }, { l: "p95 first token", right: true }]}
          rows={d.latency.by_intent.map((t: any) => [t.intent, t.runs, ms(t.p50_ms), ms(t.p95_ms), ms(t.p95_ttft_ms)])} />
      )}</Load></Card>
    </div>
  );
}

function RunLink({ id, children }: { id: string; children: any }) {
  const { go } = useMonitor();
  return <button className="text-brand-600 hover:underline" onClick={() => go("runs", { run: id })}>{children}</button>;
}

function Costs() {
  const q = useMetric("/v1/admin/metrics/breakdowns");
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card title="Cost by model"><Load q={q}>{(d) => (
        <Table head={["Provider", "Model", { l: "Calls", right: true }, { l: "Tokens in/out", right: true }, { l: "Cost", right: true }, { l: "Errors", right: true }]}
          rows={d.cost.by_model.map((m: any) => [m.provider, m.model, m.calls, `${fmtNumber(m.tokens_in)} / ${fmtNumber(m.tokens_out)}`, usd(m.cost_usd), m.errors])} empty="No model calls in this period." />
      )}</Load></Card>
      <Card title="Cost by provider and user"><Load q={q}>{(d) => (
        <div className="space-y-4">
          <Table head={["Provider", { l: "Calls", right: true }, { l: "Cost", right: true }]} rows={d.cost.by_provider.map((m: any) => [m.provider, m.calls, usd(m.cost_usd)])} empty="No model calls in this period." />
          <Table head={["Top users", { l: "Runs", right: true }, { l: "Tokens", right: true }, { l: "Cost", right: true }]} rows={d.cost.top_users.map((u: any) => [u.user, u.runs, fmtNumber(u.tokens), usd(u.cost_usd)])} empty="" />
        </div>
      )}</Load></Card>
      <Card title="Slowest runs"><Load q={q}>{(d) => (
        <Table head={["Started", "Intent", "Status", { l: "Latency", right: true }]} rows={d.slowest_runs.slice(0, 8).map((r: any) => [<RunLink key="a" id={r.id}>{fmtDate(r.started_at)}</RunLink>, r.intent || "—", <StatusBadge key="s" status={r.status} />, ms(r.latency_ms)])} />
      )}</Load></Card>
      <Card title="Most expensive runs"><Load q={q}>{(d) => (
        <Table head={["Started", "User", "Status", { l: "Cost", right: true }]} rows={d.expensive_runs.slice(0, 8).map((r: any) => [<RunLink key="a" id={r.id}>{fmtDate(r.started_at)}</RunLink>, r.user || "—", <StatusBadge key="s" status={r.status} />, usd(r.cost_usd)])} />
      )}</Load></Card>
    </div>
  );
}

function Operations() {
  const { feature } = useAuth();
  const { go } = useMonitor();
  const q = useMetric("/v1/admin/metrics/operations");
  return (
    <Load q={q}>{(d) => {
      const j = d.jobs;
      return (
        <div className="space-y-4">
          <h3 className="text-sm font-semibold text-slate-700">Operations</h3>
          <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <Stat label="Jobs queued / running" value={`${j.queued} / ${j.running}`} sub={j.queued ? `oldest waiting ${dur(j.oldest_queued_age_s)}` : "queue is empty"} tone={j.oldest_queued_age_s > 300 ? "warn" : undefined} />
            <Stat label="Jobs failed" value={j.failed} sub={`${j.retried} retried`} tone={j.failed ? "warn" : undefined} />
            <Stat label="Stale locks" value={j.stale_locks} sub="running > 15 min" tone={j.stale_locks ? "bad" : "good"} />
            <Stat label="Approvals pending" value={d.approvals.pending} sub={`${d.approvals.expired} expired`} />
            <Stat label="Automations" value={d.automations.success_rate == null ? "—" : pct(d.automations.success_rate, 0)} sub="run success rate" />
            <Stat label="Documents" value={`${d.documents.indexed} indexed`} sub={`${d.documents.failed} failed · avg ${dur(d.documents.avg_index_s)}`} tone={d.documents.failed ? "warn" : undefined} />
          </div>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="Data connections" actions={<button className="text-xs text-brand-600 hover:underline" onClick={() => go("health")}>Health checks →</button>}>
              <Table head={["Source", "Health", { l: "Last latency", right: true }, { l: "Fails 24h", right: true }]}
                rows={d.connectors.map((c: any) => [<span key="n" title={c.message}>{c.name} <span className="text-xs text-slate-400">{c.kind}</span></span>, <StatusBadge key="h" status={c.health} />, ms(c.last_latency_ms), c.failures_24h])} empty="No data sources connected." />
            </Card>
            <Card title="Jobs by kind"><Table head={["Kind", { l: "Total", right: true }, { l: "Failed", right: true }, { l: "Avg run", right: true }]} rows={j.by_kind.map((k: any) => [k.kind, k.total, k.failed, dur(k.avg_s)])} /></Card>
            {d.auth && feature("audit_log") && (
              <Card title="Sign-in activity (members)">
                <div className="grid grid-cols-3 gap-3 text-sm">
                  <Stat label="Sign-ins" value={d.auth.logins} /><Stat label="Failed sign-ins" value={d.auth.failed_logins} tone={d.auth.failed_logins > 5 ? "warn" : undefined} />
                  <Stat label="Lockouts" value={d.auth.lockouts} tone={d.auth.lockouts ? "bad" : undefined} />
                </div>
              </Card>
            )}
          </div>
          {!d.quota.length && <Empty>No quota data.</Empty>}
        </div>
      );
    }}</Load>
  );
}
