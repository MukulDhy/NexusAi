import { useQuery } from "@tanstack/react-query";
import { Card, ErrorBox, Spinner, StatusBadge } from "../../components/ui";
import { api, fmtDate, fmtNumber } from "../../lib/api";
import { Stat, Table, dur, ms, pct, useMonitor } from "./common";

export default function PlatformTab() {
  const { auto } = useMonitor();
  const sys = useQuery<any>({ queryKey: ["platform-system"], queryFn: () => api.get("/v1/platform/system"), refetchInterval: auto ? 10000 : false });
  const orgs = useQuery<any>({ queryKey: ["platform-orgs"], queryFn: () => api.get("/v1/platform/orgs") });
  const s = sys.data;
  const cols = orgs.data?.organizations?.[0] ? Object.keys(orgs.data.organizations[0]).filter((k) => k !== "id") : [];
  return (
    <div className="space-y-4">
      {sys.isLoading && <Spinner />}
      <ErrorBox error={sys.error} />
      {s && (
        <>
          <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <Stat label="Uptime" value={dur(s.process.uptime_s)} sub={`${fmtNumber(s.process.requests_total)} requests`} />
            <Stat label="Request p50 / p95" value={`${ms(s.process.p50_ms)} / ${ms(s.process.p95_ms)}`} sub={`last ${s.process.window_requests}`} />
            <Stat label="5xx error rate" value={pct(s.process.error_rate, 2)} sub={`${s.process.errors_5xx || 0} 5xx · ${s.process.errors_4xx || 0} 4xx`} tone={s.process.error_rate > 0.02 ? "bad" : undefined} />
            <Stat label="DB pool" value={s.db_pool.checked_out != null ? `${s.db_pool.checked_out} / ${s.db_pool.size}` : "—"} sub={`overflow ${s.db_pool.overflow ?? "—"}`} />
            <Stat label="Queue" value={`${s.jobs.queued} queued · ${s.jobs.running} running`} sub={`${s.jobs.failed_24h} failed in 24h · ${s.jobs.stale_locks} stale`} tone={s.jobs.stale_locks ? "bad" : undefined} />
            <Stat label="Sign-in failures (24h)" value={s.auth_24h.failed_logins} sub={`${s.auth_24h.lockouts} lockouts`} tone={s.auth_24h.lockouts ? "warn" : undefined} />
          </div>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="Request latency by route group">
              <Table head={["Group", { l: "Requests", right: true }, { l: "p50", right: true }, { l: "p95", right: true }, { l: "5xx", right: true }]}
                rows={s.route_groups.map((g: any) => [<code key="g" className="text-xs">{g.group}</code>, fmtNumber(g.requests), ms(g.p50_ms), ms(g.p95_ms), pct(g.error_rate, 1)])} />
            </Card>
            <Card title="Workers">
              <Table head={["Worker", "State", "Last seen", "Last job"]} rows={s.workers.map((w: any) => [<span key="w" className="font-mono text-xs">{w.worker}</span>, <StatusBadge key="s" status={w.alive ? "active" : "disabled"} />, fmtDate(w.last_seen_at), fmtDate(w.last_job_at)])} empty="No worker heartbeats recorded." />
              <div className="mt-3 text-xs text-slate-500">Log buffer: {s.logs.buffered}/{s.logs.capacity} lines · {Object.entries(s.logs.by_level).map(([k, v]) => `${k} ${v}`).join(" · ")}</div>
            </Card>
          </div>
        </>
      )}
      <Card title="Workspaces (last 30 days)">
        {orgs.isLoading ? <Spinner /> : orgs.error ? <ErrorBox error={orgs.error} /> : (
          <div className="overflow-auto"><table className="w-full text-left text-sm"><thead className="text-xs text-slate-500"><tr>{cols.map((c) => <th key={c} className="px-2 py-1">{c.replace(/_/g, " ")}</th>)}</tr></thead>
            <tbody>{orgs.data.organizations.map((o: any) => <tr key={o.id} className="border-t border-slate-100">{cols.map((c) => <td key={c} className="px-2 py-1.5 text-xs">{typeof o[c] === "number" ? fmtNumber(o[c]) : String(o[c])}</td>)}</tr>)}</tbody></table></div>
        )}
        <p className="mt-2 text-xs text-slate-400">Counts only; workspace content is never shown here.</p>
      </Card>
    </div>
  );
}
