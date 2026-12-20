import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ChartView } from "../components/Chart";
import { Badge, Button, Card, ErrorBox, Modal, PageHeader, Select, Spinner, StatusBadge, Tabs, errMsg, useToast } from "../components/ui";
import { api, fmtDate, fmtNumber } from "../lib/api";
import { useAuth } from "../lib/auth";

export default function Admin() {
  const { can, me, feature } = useAuth();
  const [tab, setTab] = useState("overview");
  const tabs = [{ id: "overview", label: "Overview" }, { id: "runs", label: "Runs & traces" }];
  if (can("ai.configure") && feature("evaluations")) tabs.push({ id: "evals", label: "Evaluations" });
  if (me?.user.is_platform_admin) tabs.push({ id: "platform", label: "Platform" });
  return (
    <div className="mx-auto max-w-7xl px-8 py-8">
      <PageHeader title="Monitoring" description="AI quality, latency, cost and failures for this workspace." />
      <Tabs value={tab} onChange={setTab} tabs={tabs} />
      {tab === "overview" && <Overview />}
      {tab === "runs" && <Runs />}
      {tab === "evals" && <Evals />}
      {tab === "platform" && <Platform />}
    </div>
  );
}

function Stat({ label, value, sub }: { label: string; value: any; sub?: string }) {
  return <div className="rounded-xl border border-slate-200 bg-surface p-4"><div className="text-xs text-slate-500">{label}</div><div className="mt-1 text-xl font-semibold text-slate-900 tabular-nums">{value ?? "—"}</div>{sub && <div className="text-xs text-slate-400">{sub}</div>}</div>;
}
const ms = (v: any) => (v == null ? "—" : v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${v} ms`);

function Overview() {
  const [days, setDays] = useState(7);
  const q = useQuery<any>({ queryKey: ["admin-overview", days], queryFn: () => api.get(`/v1/admin/overview?days=${days}`) });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  const o = q.data;
  const r = o.runs;
  const daily = { type: o.daily.length > 1 ? "line" : "table", x: "date", y: ["runs"], data: o.daily, columns: ["date", "runs", "avg_latency_ms", "cost_usd"], kinds: ["date", "number", "number", "number"] };
  return (
    <div className="space-y-4">
      <div className="flex justify-end"><Select aria-label="Period" value={String(days)} onChange={(e) => setDays(Number(e.target.value))} className="w-36"><option value="1">Last 24 hours</option><option value="7">Last 7 days</option><option value="30">Last 30 days</option><option value="90">Last 90 days</option></Select></div>
      <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <Stat label="AI runs" value={fmtNumber(r.total)} sub={`${r.failed} failed · ${r.cancelled} cancelled`} />
        <Stat label="Failure rate" value={r.total ? `${((r.failed / r.total) * 100).toFixed(1)}%` : "—"} />
        <Stat label="p50 / p95 latency" value={`${ms(r.p50_latency_ms)} / ${ms(r.p95_latency_ms)}`} />
        <Stat label="p95 time to first token" value={ms(r.p95_ttft_ms)} />
        <Stat label="AI cost" value={`$${r.cost_usd.toFixed(2)}`} sub={`avg $${r.avg_cost_usd.toFixed(4)}/run`} />
        <Stat label="Feedback" value={`👍 ${o.feedback.positive} · 👎 ${o.feedback.negative}`} />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Runs per day">{o.daily.length ? <ChartView spec={daily as any} height={220} allowTypeChange={false} /> : <p className="text-sm text-slate-500">No runs in this period.</p>}</Card>
        <Card title="Tools">
          {o.tools.length === 0 ? <p className="text-sm text-slate-500">No tool calls in this period.</p> : (
            <table className="w-full text-left text-sm"><thead className="text-xs text-slate-500"><tr><th className="pb-1">Tool</th><th className="text-right">Calls</th><th className="text-right">Failures</th><th className="text-right">Avg duration</th></tr></thead>
              <tbody>{o.tools.map((t: any) => <tr key={t.tool} className="border-t border-slate-100"><td className="py-1.5">{t.tool}</td><td className="text-right tabular-nums">{t.calls}</td><td className="text-right tabular-nums">{t.failures} ({t.calls ? ((t.failures / t.calls) * 100).toFixed(0) : 0}%)</td><td className="text-right tabular-nums">{ms(t.avg_ms)}</td></tr>)}</tbody></table>
          )}
        </Card>
        <Card title="Intents">{Object.keys(r.by_intent).length === 0 ? <p className="text-sm text-slate-500">—</p> : <div className="flex flex-wrap gap-2">{Object.entries(r.by_intent).map(([k, v]: any) => <Badge key={k}>{k || "unknown"}: {v}</Badge>)}</div>}</Card>
        <Card title="Background jobs">{Object.keys(o.jobs).length === 0 ? <p className="text-sm text-slate-500">—</p> : <div className="flex flex-wrap gap-2">{Object.entries(o.jobs).map(([k, v]: any) => <span key={k} className="flex items-center gap-1"><StatusBadge status={k} /> {v}</span>)}</div>}</Card>
        <Card title="Workspace">{Object.entries(o.counts).map(([k, v]: any) => <div key={k} className="flex justify-between py-0.5 text-sm"><span className="text-slate-500 capitalize">{k}</span><span className="tabular-nums">{v}</span></div>)}</Card>
        <Card title="API process (since start)"><pre className="max-h-48 overflow-auto text-xs text-slate-600">{JSON.stringify(o.process, null, 2)}</pre></Card>
      </div>
    </div>
  );
}

function Runs() {
  const [status, setStatus] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const q = useQuery<any[]>({ queryKey: ["admin-runs", status], queryFn: () => api.get(`/v1/admin/runs${status ? `?status=${status}` : ""}`) });
  return (
    <div>
      <div className="mb-3 flex justify-end"><Select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)} className="w-40"><option value="">All statuses</option>{["running", "succeeded", "failed", "cancelled"].map((s) => <option key={s}>{s}</option>)}</Select></div>
      {q.isLoading && <Spinner />}
      <ErrorBox error={q.error} />
      <div className="overflow-hidden rounded-xl border border-slate-200 bg-surface">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500"><tr><th className="px-4 py-2.5">Started</th><th>Kind</th><th>Intent</th><th>User</th><th>Status</th><th className="text-right">Latency</th><th className="text-right">TTFT</th><th className="text-right">Tokens</th><th className="pr-4 text-right">Cost</th></tr></thead>
          <tbody>
            {(q.data || []).map((r) => (
              <tr key={r.id} onClick={() => setOpen(r.id)} className="cursor-pointer border-t border-slate-100 hover:bg-slate-50">
                <td className="px-4 py-2 text-xs text-slate-500">{fmtDate(r.started_at)}</td><td className="text-xs">{r.kind}</td><td className="text-xs">{r.intent || "—"}</td><td className="text-xs">{r.user}</td>
                <td><StatusBadge status={r.status} /></td><td className="text-right text-xs tabular-nums">{ms(r.latency_ms)}</td><td className="text-right text-xs tabular-nums">{ms(r.ttft_ms)}</td>
                <td className="text-right text-xs tabular-nums">{fmtNumber(r.tokens_in + r.tokens_out)}</td><td className="pr-4 text-right text-xs tabular-nums">${r.cost_usd.toFixed(4)}</td>
              </tr>
            ))}
            {q.data?.length === 0 && <tr><td colSpan={9} className="p-6 text-center text-sm text-slate-500">No runs.</td></tr>}
          </tbody>
        </table>
      </div>
      {open && <Trace id={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

function Trace({ id, onClose }: { id: string; onClose: () => void }) {
  const q = useQuery<any>({ queryKey: ["trace", id], queryFn: () => api.get(`/v1/admin/runs/${id}`) });
  const t = q.data;
  return (
    <Modal open onClose={onClose} title="Run trace" wide>
      {q.isLoading ? <Spinner /> : q.error ? <ErrorBox error={q.error} /> : (
        <div className="space-y-4 text-sm">
          <div className="flex flex-wrap gap-2"><StatusBadge status={t.run.status} /><Badge>{t.run.kind}</Badge>{t.run.intent && <Badge>{t.run.intent}</Badge>}<Badge>{ms(t.run.latency_ms)}</Badge><Badge>${Number(t.run.cost_usd).toFixed(4)}</Badge></div>
          {t.run.error && <ErrorBox error={{ message: t.run.error }} />}
          <div>
            <div className="mb-1 font-medium">Tool calls</div>
            {t.tool_calls.length === 0 ? <p className="text-xs text-slate-500">None.</p> : t.tool_calls.map((c: any, i: number) => (
              <details key={i} className="mb-1 rounded-lg border border-slate-200 p-2">
                <summary className="cursor-pointer text-xs"><b>{c.tool}</b> · {c.label} · <StatusBadge status={c.status} /> · {ms(c.duration_ms)}</summary>
                <pre className="mt-1 max-h-60 overflow-auto rounded bg-slate-50 p-2 text-[11px]">{JSON.stringify({ input: c.input, output: c.output, error: c.error }, null, 2)}</pre>
              </details>
            ))}
          </div>
          <div>
            <div className="mb-1 font-medium">Model calls</div>
            <table className="w-full text-left text-xs"><thead className="text-slate-500"><tr><th>Task</th><th>Model</th><th>Prompt</th><th className="text-right">Tokens</th><th className="text-right">Latency</th><th className="text-right">Cost</th><th /></tr></thead>
              <tbody>{t.model_calls.map((c: any, i: number) => <tr key={i} className="border-t border-slate-100"><td className="py-1">{c.task}</td><td>{c.model}</td><td>{c.prompt_version}</td><td className="text-right">{c.tokens_in}/{c.tokens_out}</td><td className="text-right">{ms(c.latency_ms)}</td><td className="text-right">${Number(c.cost_usd).toFixed(4)}</td><td>{c.ok ? "" : <span className="text-red-600" title={c.error}>error</span>}</td></tr>)}</tbody></table>
          </div>
        </div>
      )}
    </Modal>
  );
}

function Evals() {
  const qc = useQueryClient();
  const toast = useToast();
  const [open, setOpen] = useState<string | null>(null);
  const list = useQuery<any[]>({ queryKey: ["evals"], queryFn: () => api.get("/v1/admin/evals"), refetchInterval: 5000 });
  const run = useMutation({ mutationFn: () => api.post("/v1/admin/evals", {}), onSuccess: () => { toast("Evaluation queued. Results appear here when the job finishes."); qc.invalidateQueries({ queryKey: ["evals"] }); }, onError: (e) => toast(errMsg(e), "error") });
  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <p className="text-sm text-slate-500">Versioned test suites: SQL-policy enforcement, retrieval recall, NL→SQL accuracy against gold queries, cited document answers and agent routing. Model suites are skipped when no model is configured.</p>
        <Button onClick={() => run.mutate()} loading={run.isPending}>Run evaluations</Button>
      </div>
      {list.isLoading && <Spinner />}
      <div className="space-y-2">
        {(list.data || []).map((e) => (
          <button key={e.id} onClick={() => setOpen(e.id)} className="flex w-full items-center justify-between rounded-xl border border-slate-200 bg-surface p-3 text-left hover:border-brand-500">
            <div><div className="text-sm font-medium">{e.suite} <span className="font-normal text-slate-500">· dataset {e.dataset_version} · {e.model || "no model"}</span></div><div className="text-xs text-slate-500">{fmtDate(e.created_at)}</div></div>
            <div className="flex flex-wrap justify-end gap-1">{Object.entries(e.summary || {}).slice(0, 6).map(([k, v]: any) => <Badge key={k} color={typeof v === "object" && v?.skipped ? "gray" : "blue"}>{k}: {typeof v === "object" ? (v.skipped ? "skipped" : v.score != null ? `${Math.round(v.score * 100)}%` : `${v.passed ?? "?"}/${v.total ?? "?"}`) : String(v)}</Badge>)}</div>
          </button>
        ))}
        {list.data?.length === 0 && <p className="text-sm text-slate-500">No evaluation runs yet.</p>}
      </div>
      {open && <EvalDetail id={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

function EvalDetail({ id, onClose }: { id: string; onClose: () => void }) {
  const q = useQuery<any>({ queryKey: ["eval", id], queryFn: () => api.get(`/v1/admin/evals/${id}`) });
  return (
    <Modal open onClose={onClose} title="Evaluation results" wide>
      {q.isLoading ? <Spinner /> : (
        <div className="space-y-3 text-sm">
          <pre className="rounded-lg bg-slate-50 p-3 text-xs">{JSON.stringify(q.data?.summary, null, 2)}</pre>
          <details><summary className="cursor-pointer text-xs text-slate-600">Per-case results</summary><pre className="mt-1 max-h-96 overflow-auto rounded-lg bg-slate-50 p-3 text-[11px]">{JSON.stringify(q.data?.results, null, 2)}</pre></details>
        </div>
      )}
    </Modal>
  );
}

function Platform() {
  const q = useQuery<any[]>({ queryKey: ["platform-orgs"], queryFn: () => api.get("/v1/platform/orgs") });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  const cols = q.data?.[0] ? Object.keys(q.data[0]).filter((k) => k !== "id") : [];
  return (
    <div>
      <p className="mb-3 text-sm text-slate-500">Operational counts across all workspaces. Content is never shown here.</p>
      <div className="overflow-auto rounded-xl border border-slate-200 bg-surface">
        <table className="w-full text-left text-sm"><thead className="bg-slate-50 text-xs text-slate-500"><tr>{cols.map((c) => <th key={c} className="px-3 py-2">{c.replace(/_/g, " ")}</th>)}</tr></thead>
          <tbody>{q.data!.map((o) => <tr key={o.id} className="border-t border-slate-100">{cols.map((c) => <td key={c} className="px-3 py-1.5 text-xs">{typeof o[c] === "number" ? fmtNumber(o[c]) : String(o[c])}</td>)}</tr>)}</tbody></table>
      </div>
    </div>
  );
}
