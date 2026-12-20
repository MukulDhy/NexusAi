import { useQuery } from "@tanstack/react-query";
import { ClipboardCopy, Search } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { Badge, Button, Card, EmptyState, ErrorBox, Input, Modal, Select, Spinner, StatusBadge, errMsg, useToast } from "../../components/ui";
import { api, fmtDate, fmtNumber } from "../../lib/api";
import { CopyButton, dur, ms, useMonitor, usd } from "./common";

export default function Runs({ openId, status: initialStatus }: { openId?: string; status?: string }) {
  const { range, auto, go } = useMonitor();
  const [f, setF] = useState({ status: initialStatus || "", intent: "", user: "", q: "", sort: "recent", minLatency: "" });
  const qs = new URLSearchParams({ range, sort: f.sort, ...(f.status && { status: f.status }), ...(f.intent && { intent: f.intent }), ...(f.user && { user: f.user }), ...(f.q && { q: f.q }), ...(f.minLatency && { min_latency_ms: f.minLatency }) });
  const q = useQuery<any[]>({ queryKey: ["admin-runs", qs.toString()], queryFn: () => api.get(`/v1/admin/runs?${qs}`), refetchInterval: auto ? 15000 : false });
  const open = (id: string | null) => go("runs", id ? { run: id } : {});
  return (
    <div>
      <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-6">
        <Select aria-label="Status" value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}><option value="">All statuses</option>{["running", "succeeded", "failed", "cancelled"].map((s) => <option key={s}>{s}</option>)}</Select>
        <Input aria-label="Intent" placeholder="Intent" value={f.intent} onChange={(e) => setF({ ...f, intent: e.target.value })} />
        <Input aria-label="User" placeholder="User email" value={f.user} onChange={(e) => setF({ ...f, user: e.target.value })} />
        <Input aria-label="Request or run id" placeholder="Request / run id" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
        <Input aria-label="Minimum latency in ms" type="number" min={0} placeholder="Min latency (ms)" value={f.minLatency} onChange={(e) => setF({ ...f, minLatency: e.target.value })} />
        <Select aria-label="Sort" value={f.sort} onChange={(e) => setF({ ...f, sort: e.target.value })}><option value="recent">Most recent</option><option value="slowest">Slowest</option><option value="expensive">Most expensive</option></Select>
      </div>
      {q.isLoading && <Spinner />}
      <ErrorBox error={q.error} />
      {q.data?.length === 0 && <EmptyState title="No runs match" icon={<Search className="h-8 w-8" />}>Try a wider time range or clear the filters.</EmptyState>}
      {(q.data?.length || 0) > 0 && (
        <div className="overflow-auto rounded-xl border border-slate-200 bg-surface">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500"><tr><th className="px-4 py-2.5">Started</th><th>Kind</th><th>Intent</th><th>User</th><th>Status</th><th className="text-right">Latency</th><th className="text-right">TTFT</th><th className="text-right">Tokens</th><th className="pr-4 text-right">Cost</th></tr></thead>
            <tbody>
              {q.data!.map((r) => (
                <tr key={r.id} onClick={() => open(r.id)} className="cursor-pointer border-t border-slate-100 hover:bg-slate-50">
                  <td className="px-4 py-2 text-xs whitespace-nowrap text-slate-500">{fmtDate(r.started_at)}</td><td className="text-xs">{r.kind}</td><td className="text-xs">{r.intent || "—"}</td><td className="text-xs">{r.user}</td>
                  <td><StatusBadge status={r.status} /></td><td className="text-right text-xs tabular-nums">{ms(r.latency_ms)}</td><td className="text-right text-xs tabular-nums">{ms(r.ttft_ms)}</td>
                  <td className="text-right text-xs tabular-nums">{fmtNumber(r.tokens_in + r.tokens_out)}</td><td className="pr-4 text-right text-xs tabular-nums">{usd(r.cost_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {openId && <Trace id={openId} onClose={() => open(null)} />}
    </div>
  );
}

function Detail({ label, children }: { label: string; children: any }) {
  return <div><div className="text-[11px] uppercase tracking-wide text-slate-400">{label}</div><div className="text-sm">{children}</div></div>;
}

export function Trace({ id, onClose }: { id: string; onClose: () => void }) {
  const toast = useToast();
  const { go } = useMonitor();
  const q = useQuery<any>({ queryKey: ["trace", id], queryFn: () => api.get(`/v1/admin/runs/${id}`) });
  const [busy, setBusy] = useState(false);
  const t = q.data;
  const copyBundle = async () => {
    setBusy(true);
    try {
      const b = await api.get(`/v1/admin/runs/${id}/bundle`);
      await navigator.clipboard.writeText(JSON.stringify(b, null, 2));
      toast("Debug bundle copied. It contains no answers, result rows, emails or secrets.");
    } catch (e) { toast(errMsg(e), "error"); } finally { setBusy(false); }
  };
  const total = t?.run.latency_ms || Math.max(1, ...(t?.events || []).map((e: any) => e.offset_ms + (e.duration_ms || 0)));
  return (
    <Modal open onClose={onClose} title="Run trace" wide footer={<Button variant="secondary" onClick={copyBundle} loading={busy}><ClipboardCopy className="h-4 w-4" /> Copy debug bundle</Button>}>
      {q.isLoading ? <Spinner /> : q.error ? <ErrorBox error={q.error} /> : (
        <div className="space-y-4 text-sm">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Detail label="Status"><StatusBadge status={t.run.status} /></Detail>
            <Detail label="Kind / intent">{t.run.kind}{t.run.intent ? ` · ${t.run.intent}` : ""}</Detail>
            <Detail label="Latency / first token">{ms(t.run.latency_ms)} / {ms(t.run.ttft_ms)}</Detail>
            <Detail label="Cost / tokens">{usd(t.run.cost_usd)} · {fmtNumber(t.run.tokens_in)}/{fmtNumber(t.run.tokens_out)}</Detail>
            <Detail label="User">{t.user || "—"}</Detail>
            <Detail label="Started">{fmtDate(t.run.started_at)}</Detail>
            <Detail label="Request id">{t.run.request_id ? <span className="font-mono text-xs">{t.run.request_id} <CopyButton text={t.run.request_id} /></span> : "—"}</Detail>
            <Detail label="Run id"><span className="font-mono text-xs">{t.run.id.slice(0, 8)} <CopyButton text={t.run.id} /></span></Detail>
          </div>
          {t.run.error && <ErrorBox error={{ message: t.run.error }} />}

          <div>
            <div className="mb-1 font-medium">Plan and steps</div>
            <div className="flex flex-wrap gap-1.5">
              {t.steps.length === 0 && <span className="text-xs text-slate-500">No steps recorded.</span>}
              {t.steps.map((s: any) => <Badge key={s.id} color={s.status === "failed" ? "red" : s.status === "done" ? "green" : "gray"}>{s.id === "plan" && t.plan?.detail ? `plan → ${t.plan.detail}` : s.id}{s.duration_ms != null ? ` · ${ms(s.duration_ms)}` : ""}</Badge>)}
            </div>
          </div>

          <div>
            <div className="mb-1 font-medium">Timeline</div>
            {t.events.length === 0 ? <p className="text-xs text-slate-500">No tool or model calls were recorded.</p> : t.events.map((e: any, i: number) => (
              <details key={i} className="mb-1 rounded-lg border border-slate-200 p-2" open={e.status === "failed" || e.status === "error"}>
                <summary className="cursor-pointer text-xs">
                  <span className="mr-2 inline-block w-14 text-right tabular-nums text-slate-400">+{ms(e.offset_ms)}</span>
                  <b>{e.kind === "tool" ? e.tool : `${e.task} · ${e.provider}:${e.model}`}</b>
                  {e.kind === "tool" && e.label && <span className="text-slate-500"> · {e.label}</span>} <StatusBadge status={e.status} /> <span className="text-slate-500">{ms(e.duration_ms)}</span>
                  {e.kind === "model" && <span className="text-slate-500"> · {e.tokens_in}/{e.tokens_out} tok · {usd(e.cost_usd)}</span>}
                  {e.error_code && <Badge color="red">{e.error_code}</Badge>} {e.retries > 0 && <Badge color="amber">{e.retries} retr{e.retries > 1 ? "ies" : "y"}</Badge>}
                </summary>
                <div className="mt-2 h-1 rounded bg-slate-100"><div className="h-1 rounded bg-brand-500" style={{ marginLeft: `${Math.min(99, (e.offset_ms / total) * 100)}%`, width: `${Math.max(1, Math.min(100, ((e.duration_ms || 0) / total) * 100))}%` }} /></div>
                {e.query && <div className="mt-2"><div className="mb-0.5 flex items-center justify-between text-[11px] text-slate-500">Query<CopyButton text={e.query} /></div><pre className="max-h-48 overflow-auto rounded bg-ink-900 p-2 text-[11px] text-ink-100">{e.query}</pre></div>}
                {e.error && <p className="mt-2 text-xs text-red-600">{e.error}</p>}
                {e.kind === "tool" && <pre className="mt-2 max-h-48 overflow-auto rounded bg-slate-50 p-2 text-[11px]">{JSON.stringify({ input: e.input, output: { ...e.output, sql: undefined } }, null, 2)}</pre>}
              </details>
            ))}
          </div>

          <div>
            <div className="mb-1 font-medium">Verification</div>
            {Object.keys(t.verification || {}).length === 0 ? <p className="text-xs text-slate-500">Not run for this request.</p> : (
              <div className="flex flex-wrap gap-1.5 text-xs">
                <Badge color={t.verification.invalid_citations?.length ? "amber" : "green"}>{t.verification.invalid_citations?.length || 0} invalid citation(s)</Badge>
                <Badge color={t.verification.unsupported_numbers?.length ? "amber" : "green"}>{t.verification.unsupported_numbers?.length || 0} unsupported number(s)</Badge>
              </div>
            )}
            {t.limitations?.map((l: string, i: number) => <p key={i} className="mt-1 text-xs text-slate-500">Limitation: {l}</p>)}
          </div>

          {(t.related.audit.length > 0 || t.related.jobs.length > 0 || t.related.runs.length > 1) && (
            <Card title="Related to this request">
              <div className="space-y-1 text-xs">
                {t.related.runs.filter((r: any) => r.id !== t.run.id).map((r: any) => <div key={r.id}><button className="text-brand-600 hover:underline" onClick={() => go("runs", { run: r.id })}>Run {r.id.slice(0, 8)}</button> · {r.kind} · <StatusBadge status={r.status} /></div>)}
                {t.related.jobs.map((j: any) => <div key={j.id}><button className="text-brand-600 hover:underline" onClick={() => go("jobs", { job: j.id })}>Job {j.title || j.kind}</button> · <StatusBadge status={j.status} /> {j.error && <span className="text-red-600">{j.error}</span>}</div>)}
                {t.related.audit.map((a: any) => <div key={a.id}><Link className="text-brand-600 hover:underline" to={`/app/audit?event=${a.id}`}>Audit #{a.id}</Link> · <code>{a.action}</code> · <StatusBadge status={a.outcome} /></div>)}
              </div>
            </Card>
          )}
          <p className="text-[11px] text-slate-400">Elapsed {dur((t.run.latency_ms || 0) / 1000)} · offsets are measured from when the run started.</p>
        </div>
      )}
    </Modal>
  );
}
