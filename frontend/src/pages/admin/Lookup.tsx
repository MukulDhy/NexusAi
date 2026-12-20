import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { Badge, Button, Card, ErrorBox, Input, Spinner, StatusBadge } from "../../components/ui";
import { api, fmtDate } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { CopyButton, Empty, useMonitor } from "./common";

/** Paste a request id (the "Reference" shown with an error, or an X-Request-ID header) or a run/job id. */
export default function Lookup({ initial = "" }: { initial?: string }) {
  const { go } = useMonitor();
  const { me } = useAuth();
  const [text, setText] = useState(initial);
  const [term, setTerm] = useState(initial);
  useEffect(() => { setText(initial); setTerm(initial); }, [initial]);
  const q = useQuery<any>({ queryKey: ["lookup", term], enabled: term.trim().length >= 3, queryFn: () => api.get(`/v1/admin/lookup?q=${encodeURIComponent(term.trim())}`) });
  const platform = !!me?.user.is_platform_admin;
  const pq = useQuery<any>({ queryKey: ["plookup", term], enabled: platform && term.trim().length >= 3, queryFn: () => api.get(`/v1/platform/lookup?q=${encodeURIComponent(term.trim())}`) });
  const d = q.data;
  const empty = d && !d.runs.length && !d.jobs.length && !d.audit.length && !(d.logs || []).length;
  return (
    <div className="space-y-4">
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); setTerm(text); go("lookup", text ? { q: text } : {}); }}>
        <Input aria-label="Request, run or job id" placeholder="Paste a request id (e.g. 3fa85f6457174562) or a run / job id" value={text} onChange={(e) => setText(e.target.value)} className="font-mono" />
        <Button><Search className="h-4 w-4" /> Look up</Button>
      </form>
      <p className="text-xs text-slate-500">Every API response carries an <code>X-Request-ID</code> header, and errors show the same value as “Reference”. This finds the runs, jobs and audit events it caused in this workspace.</p>
      {q.isFetching && <Spinner />}
      <ErrorBox error={q.error} />
      {d?.note && <Badge color="amber">{d.note}</Badge>}
      {empty && !d.note && <Empty>Nothing in this workspace is tied to “{d.query}”. It may belong to another workspace, be older than request-id tracking, or be mistyped.</Empty>}
      {d && !empty && (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card title={`Runs (${d.runs.length})`}>{d.runs.length === 0 ? <Empty>None.</Empty> : d.runs.map((r: any) => (
            <div key={r.id} className="flex items-center justify-between py-1 text-sm"><button className="text-brand-600 hover:underline" onClick={() => go("runs", { run: r.id })}>{r.kind}{r.intent ? ` · ${r.intent}` : ""} <span className="text-xs text-slate-400">{fmtDate(r.started_at)}</span></button><StatusBadge status={r.status} /></div>))}</Card>
          <Card title={`Jobs (${d.jobs.length})`}>{d.jobs.length === 0 ? <Empty>None.</Empty> : d.jobs.map((j: any) => (
            <div key={j.id} className="py-1 text-sm"><div className="flex items-center justify-between"><button className="text-brand-600 hover:underline" onClick={() => go("jobs", { job: j.id })}>{j.title || j.kind}</button><StatusBadge status={j.status} /></div>{j.error && <div className="text-xs text-red-600">{j.error}</div>}</div>))}</Card>
          <Card title={`Audit events (${d.audit.length})`}>{d.audit.length === 0 ? <Empty>None (or the audit log is switched off).</Empty> : d.audit.map((a: any) => (
            <div key={a.id} className="flex items-center justify-between py-1 text-sm"><Link className="font-mono text-xs text-brand-600 hover:underline" to={`/app/audit?event=${a.id}`}>{a.action}</Link><span className="flex items-center gap-2 text-xs text-slate-500">{a.actor_email}<StatusBadge status={a.outcome} /></span></div>))}</Card>
          {d.logs_available && <LogLines lines={d.logs} />}
        </div>
      )}
      {platform && pq.data && (pq.data.runs.length + pq.data.jobs.length + pq.data.audit.length > 0) && (
        <Card title="Across all workspaces (platform admin)"><div className="space-y-1 text-xs">
          {[...pq.data.runs.map((r: any) => ({ ...r, what: `run ${r.kind}` })), ...pq.data.jobs.map((r: any) => ({ ...r, what: `job ${r.kind}` })), ...pq.data.audit.map((r: any) => ({ ...r, what: `audit ${r.action}` }))].map((r, i) => (
            <div key={i} className="flex gap-2"><Badge>{r.org || "no workspace"}</Badge><span>{r.what}</span><StatusBadge status={r.status || r.outcome} /></div>))}
        </div></Card>
      )}
      {d?.request_id && <div className="text-xs text-slate-500">Request id <span className="font-mono">{d.request_id}</span> <CopyButton text={d.request_id} /></div>}
    </div>
  );
}

export function LogLines({ lines }: { lines: any[] }) {
  return (
    <Card title={`Server log lines (${lines.length})`} className="lg:col-span-2">
      {lines.length === 0 ? <Empty>No buffered log lines for this request (the buffer is in memory and resets on restart).</Empty> : (
        <pre className="max-h-72 overflow-auto rounded bg-ink-900 p-3 text-[11px] leading-relaxed text-ink-100">{lines.map((l) => `${l.ts} ${l.level.padEnd(7)} ${l.logger}: ${l.msg}${l.exc ? "\n" + l.exc : ""}`).join("\n")}</pre>
      )}
    </Card>
  );
}
