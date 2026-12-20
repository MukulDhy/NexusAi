import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bookmark, Download, ShieldAlert, ShieldCheck, ShieldX } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { Badge, Button, ErrorBox, Input, Modal, PageHeader, Select, Spinner, StatusBadge, Tabs, errMsg, useToast } from "../components/ui";
import { useAuth } from "../lib/auth";
import { api, download, fmtDate } from "../lib/api";
import AuditSummary from "./admin/AuditSummary";
import { CopyButton } from "./admin/common";

type Filters = { action: string; actor: string; outcome: string; resource_type: string; request_id: string; q: string; sensitive: string; since: string; until: string };
const EMPTY: Filters = { action: "", actor: "", outcome: "", resource_type: "", request_id: "", q: "", sensitive: "", since: "", until: "" };
const PRESETS: { label: string; f: Partial<Filters> }[] = [
  { label: "Sensitive actions", f: { sensitive: "true" } },
  { label: "Denied or failed", f: { outcome: "denied" } },
  { label: "Sign-ins", f: { action: "auth." } },
  { label: "Access changes", f: { action: "member." } },
  { label: "AI key changes", f: { action: "ai_key." } },
  { label: "Data source changes", f: { action: "connection." } },
  { label: "Exports", f: { q: "exported" } },
  { label: "Deletions", f: { q: "deleted" } },
];
const SAVED_KEY = "nexus.audit.savedFilters";
const loadSaved = (): { name: string; f: Filters }[] => { try { return JSON.parse(localStorage.getItem(SAVED_KEY) || "[]"); } catch { return []; } };

const toLocal = (v: string) => (v ? new Date(v).toISOString() : "");

export default function Audit() {
  const { feature } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [sp, setSp] = useSearchParams();
  const [view, setView] = useState("events");
  const fromUrl = (): Filters => ({ ...EMPTY, ...Object.fromEntries(Object.keys(EMPTY).map((k) => [k, sp.get(k) || ""])) });
  const [f, setF] = useState<Filters>(fromUrl);
  const [applied, setApplied] = useState<Filters>(f);
  const [saved, setSaved] = useState(loadSaved);
  const eventId = sp.get("event");
  useEffect(() => { const u = fromUrl(); setF(u); setApplied(u); /* eslint-disable-next-line */ }, [Object.keys(EMPTY).map((k) => sp.get(k) || "").join("|")]);

  const apply = (next: Filters) => {
    setF(next); setApplied(next);
    const p: Record<string, string> = {}; Object.entries(next).forEach(([k, v]) => v && (p[k] = v));
    setSp(p, { replace: true });
  };
  const params = (extra: Record<string, string> = {}) => new URLSearchParams(Object.entries({ ...applied, since: toLocal(applied.since), until: toLocal(applied.until), ...extra }).filter(([, v]) => v) as [string, string][]).toString();
  const q = useInfiniteQuery<any>({
    queryKey: ["audit", applied],
    queryFn: ({ pageParam }) => api.get(`/v1/audit?${params(pageParam ? { before_id: String(pageParam) } : {})}`),
    initialPageParam: null, getNextPageParam: (last) => last.next_before_id,
  });
  const facets = useQuery<any>({ queryKey: ["audit-facets"], queryFn: () => api.get("/v1/audit/facets"), staleTime: 60000 });
  const status = useQuery<any>({ queryKey: ["audit-status"], queryFn: () => api.get("/v1/audit/status") });
  const verify = useMutation({ mutationFn: () => api.post("/v1/audit/verify"), onSuccess: () => qc.invalidateQueries({ queryKey: ["audit-status"] }), onError: (e) => toast(errMsg(e), "error") });
  const events = (q.data?.pages || []).flatMap((p) => p.events);
  const exportAs = (format: "csv" | "json") => download(`/v1/audit/export?${params({ format })}`, `audit-log.${format}`).then(() => qc.invalidateQueries({ queryKey: ["audit"] })).catch((e) => toast(errMsg(e), "error"));
  const saveCurrent = () => {
    const name = window.prompt("Name this filter");
    if (!name) return;
    const next = [...saved.filter((s) => s.name !== name), { name, f: applied }];
    setSaved(next); localStorage.setItem(SAVED_KEY, JSON.stringify(next));
  };
  const removeSaved = (name: string) => { const next = saved.filter((s) => s.name !== name); setSaved(next); localStorage.setItem(SAVED_KEY, JSON.stringify(next)); };
  const active = Object.values(applied).some(Boolean);

  const lv = status.data?.last_verification;
  const badge = verify.data || lv;
  return (
    <div className="mx-auto max-w-7xl px-8 py-8">
      <PageHeader title="Audit log" description="Append-only record of security-relevant actions. Each entry is hash-chained to the previous one, so tampering is detectable."
        actions={<>
          {feature("exports") && <>
            <Button variant="secondary" onClick={() => exportAs("csv")}><Download className="h-4 w-4" /> CSV</Button>
            <Button variant="secondary" onClick={() => exportAs("json")}><Download className="h-4 w-4" /> JSON</Button>
          </>}
        </>} />
      <div className={`mb-4 flex flex-wrap items-center gap-3 rounded-lg border p-3 text-sm ${!badge ? "border-slate-200 bg-surface text-slate-600" : badge.valid ? "border-emerald-200 bg-emerald-50 text-emerald-800" : "border-red-200 bg-red-50 text-red-800"}`}>
        {!badge ? <ShieldAlert className="h-4 w-4" /> : badge.valid ? <ShieldCheck className="h-4 w-4" /> : <ShieldX className="h-4 w-4" />}
        <span>
          {!badge ? "Integrity has not been verified yet." : badge.valid ? `Chain intact: ${badge.checked} entries verified.` : `Chain broken at entry #${badge.broken_at} (${badge.checked} checked). Preserve this log and contact your security team.`}
          {badge?.verified_at && <span className="ml-1 opacity-80">Last verified {fmtDate(badge.verified_at)}{badge.verified_by ? ` by ${badge.verified_by}` : ""}.</span>}
          {status.data && badge && status.data.latest_event_id && !verify.data && <span className="ml-1 opacity-80">{status.data.events} events now.</span>}
        </span>
        <Button size="sm" variant="secondary" className="ml-auto" onClick={() => verify.mutate()} loading={verify.isPending}>Verify now</Button>
      </div>
      <Tabs value={view} onChange={setView} tabs={[{ id: "events", label: "Events" }, { id: "summary", label: "Activity summary" }]} />
      {view === "summary" ? <SummaryView onPick={(a) => { apply({ ...EMPTY, action: a }); setView("events"); }} /> : (
        <>
          <div className="mb-2 flex flex-wrap items-center gap-1.5">
            <span className="text-xs text-slate-500">Quick filters:</span>
            {PRESETS.map((p) => <button key={p.label} onClick={() => apply({ ...EMPTY, ...p.f })} className="rounded-full border border-slate-200 bg-surface px-2.5 py-0.5 text-xs text-slate-600 hover:border-brand-500 hover:text-brand-700">{p.label}</button>)}
            {saved.map((s) => <span key={s.name} className="inline-flex items-center rounded-full border border-brand-100 bg-brand-50 text-xs text-brand-700"><button className="px-2.5 py-0.5" onClick={() => apply(s.f)}><Bookmark className="mr-1 inline h-3 w-3" />{s.name}</button><button aria-label={`Remove ${s.name}`} className="pr-2 text-brand-700/60 hover:text-red-600" onClick={() => removeSaved(s.name)}>×</button></span>)}
          </div>
          <form onSubmit={(e) => { e.preventDefault(); apply(f); }} className="mb-4 grid grid-cols-2 gap-2 md:grid-cols-4 lg:grid-cols-5">
            <Input placeholder="Search anything…" aria-label="Free text" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
            <Input placeholder="Action starts with, e.g. query" aria-label="Action" list="audit-actions" value={f.action} onChange={(e) => setF({ ...f, action: e.target.value })} />
            <datalist id="audit-actions">{(facets.data?.actions || []).map((a: string) => <option key={a} value={a} />)}</datalist>
            <Input placeholder="Actor email" aria-label="Actor" value={f.actor} onChange={(e) => setF({ ...f, actor: e.target.value })} />
            <Select aria-label="Resource type" value={f.resource_type} onChange={(e) => setF({ ...f, resource_type: e.target.value })}><option value="">Any resource</option>{(facets.data?.resource_types || []).map((r: string) => <option key={r}>{r}</option>)}</Select>
            <Select aria-label="Outcome" value={f.outcome} onChange={(e) => setF({ ...f, outcome: e.target.value })}><option value="">Any outcome</option><option>success</option><option>failure</option><option>denied</option></Select>
            <Input type="datetime-local" aria-label="Since" value={f.since} onChange={(e) => setF({ ...f, since: e.target.value })} />
            <Input type="datetime-local" aria-label="Until" value={f.until} onChange={(e) => setF({ ...f, until: e.target.value })} />
            <Input placeholder="Request id" aria-label="Request id" className="font-mono" value={f.request_id} onChange={(e) => setF({ ...f, request_id: e.target.value.trim() })} />
            <label className="flex items-center gap-2 text-sm text-slate-600"><input type="checkbox" checked={f.sensitive === "true"} onChange={(e) => setF({ ...f, sensitive: e.target.checked ? "true" : "" })} /> Sensitive only</label>
            <div className="flex gap-2"><Button>Filter</Button>{active && <Button type="button" variant="secondary" onClick={() => apply(EMPTY)}>Clear</Button>}{active && <Button type="button" variant="secondary" onClick={saveCurrent} title="Save this filter"><Bookmark className="h-4 w-4" /></Button>}</div>
          </form>
          {q.isLoading && <Spinner />}
          <ErrorBox error={q.error} />
          <div className="overflow-auto rounded-xl border border-slate-200 bg-surface">
            <table className="w-full text-left text-sm">
              <thead className="bg-slate-50 text-xs text-slate-500"><tr><th className="px-4 py-2.5">Time</th><th>Action</th><th>Actor</th><th>Resource</th><th>Outcome</th><th>IP</th></tr></thead>
              <tbody>
                {events.map((e) => (
                  <tr key={e.id} className="cursor-pointer border-t border-slate-100 hover:bg-slate-50" onClick={() => setSp((p) => { p.set("event", String(e.id)); return p; })}>
                    <td className="px-4 py-2 text-xs whitespace-nowrap text-slate-500">{fmtDate(e.created_at)}</td>
                    <td className="font-mono text-xs">{e.action}{e.sensitive && <span className="ml-1.5 align-middle"><Badge color="amber">sensitive</Badge></span>}</td>
                    <td className="text-xs">{e.actor_email || "system"}</td>
                    <td className="text-xs text-slate-500">{e.resource_type}{e.resource_id ? ` · ${String(e.resource_id).slice(0, 8)}` : ""}</td>
                    <td><StatusBadge status={e.outcome} /></td>
                    <td className="text-xs text-slate-500">{e.ip}</td>
                  </tr>
                ))}
                {!q.isLoading && events.length === 0 && <tr><td colSpan={6} className="p-6 text-center text-sm text-slate-500">No events match these filters.</td></tr>}
              </tbody>
            </table>
          </div>
          {q.hasNextPage && <div className="mt-3 text-center"><Button variant="secondary" onClick={() => q.fetchNextPage()} loading={q.isFetchingNextPage}>Load more</Button></div>}
        </>
      )}
      {eventId && <EventDrawer id={eventId} onClose={() => setSp((p) => { p.delete("event"); return p; })} onOpen={(id) => setSp((p) => { p.set("event", String(id)); return p; })} onFilter={(patch) => { apply({ ...EMPTY, ...patch }); setView("events"); }} />}
    </div>
  );
}

function SummaryView({ onPick }: { onPick: (a: string) => void }) {
  const [days, setDays] = useState(7);
  return (
    <div>
      <div className="mb-3 flex justify-end"><Select aria-label="Period" value={String(days)} onChange={(e) => setDays(Number(e.target.value))} className="w-40"><option value="1">Last 24 hours</option><option value="7">Last 7 days</option><option value="30">Last 30 days</option><option value="90">Last 90 days</option></Select></div>
      <AuditSummary days={days} onPickAction={onPick} />
    </div>
  );
}

const RESOURCE_LINK: Record<string, (id: string) => string> = {
  run: (id) => `/app/admin?tab=runs&run=${id}`, job: (id) => `/app/admin?tab=jobs&job=${id}`,
  connection: (id) => `/app/sources/${id}`, document: (id) => `/app/documents/${id}`, dashboard: (id) => `/app/dashboards/${id}`, report: (id) => `/app/reports/${id}`,
};

function Val({ v }: { v: any }) {
  return <code className="break-all text-xs">{v === undefined || v === null ? "—" : typeof v === "object" ? JSON.stringify(v) : String(v)}</code>;
}

function EventDrawer({ id, onClose, onOpen, onFilter }: { id: string; onClose: () => void; onOpen: (id: number) => void; onFilter: (p: Partial<Filters>) => void }) {
  const q = useQuery<any>({ queryKey: ["audit-event", id], queryFn: () => api.get(`/v1/audit/${id}`) });
  const e = q.data;
  return (
    <Modal open onClose={onClose} title={e?.action || "Audit event"} wide>
      {q.isLoading ? <Spinner /> : q.error ? <ErrorBox error={q.error} /> : (
        <div className="space-y-3 text-sm">
          <div className="flex flex-wrap gap-2"><StatusBadge status={e.outcome} /><Badge>{e.actor_email || "system"}</Badge><Badge>{fmtDate(e.created_at)}</Badge>{e.ip && <Badge>{e.ip}</Badge>}{e.sensitive && <Badge color="amber">sensitive</Badge>}</div>
          <dl className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
            <div><dt className="text-slate-400">Event</dt><dd className="font-mono">#{e.id}</dd></div>
            <div><dt className="text-slate-400">Request id</dt><dd className="font-mono">{e.request_id ? <>{e.request_id} <CopyButton text={e.request_id} /> <button className="ml-1 text-brand-600 hover:underline" onClick={() => onFilter({ request_id: e.request_id })}>filter</button></> : "—"}</dd></div>
            <div><dt className="text-slate-400">Resource</dt><dd>{e.resource_type || "—"} {e.resource_id && (RESOURCE_LINK[e.resource_type] ? <Link className="font-mono text-brand-600 hover:underline" to={RESOURCE_LINK[e.resource_type](e.resource_id)}>{e.resource_id.slice(0, 8)} →</Link> : <span className="font-mono">{e.resource_id}</span>)}</dd></div>
            <div><dt className="text-slate-400">Chain hash</dt><dd className="truncate font-mono" title={e.hash}>{e.hash.slice(0, 16)}… <span className="text-slate-400">← {e.prev_hash ? e.prev_hash.slice(0, 8) : "start"}</span></dd></div>
          </dl>
          {e.diff.length > 0 && (
            <div>
              <div className="mb-1 font-medium">What changed</div>
              <table className="w-full text-left text-xs"><thead className="text-slate-500"><tr><th className="pb-1">Field</th><th>Before</th><th>After</th></tr></thead>
                <tbody>{e.diff.map((d: any) => <tr key={d.field} className="border-t border-slate-100"><td className="py-1 pr-3 font-mono">{d.field}</td><td className="pr-3 text-red-700"><Val v={d.before} /></td><td className="text-emerald-700"><Val v={d.after} /></td></tr>)}</tbody></table>
            </div>
          )}
          <details open={e.diff.length === 0}><summary className="cursor-pointer text-xs font-medium text-slate-600">Details</summary><pre className="mt-1 max-h-72 overflow-auto rounded-lg bg-slate-50 p-3 text-xs">{JSON.stringify(e.details, null, 2)}</pre></details>
          {(e.run_ids.length > 0 || e.job_ids.length > 0) && (
            <div className="flex flex-wrap gap-3 text-xs">
              {e.run_ids.map((r: string) => <Link key={r} className="text-brand-600 hover:underline" to={`/app/admin?tab=runs&run=${r}`}>Open run {r.slice(0, 8)} trace →</Link>)}
              {e.job_ids.map((j: string) => <Link key={j} className="text-brand-600 hover:underline" to={`/app/admin?tab=jobs&job=${j}`}>Open job {j.slice(0, 8)} →</Link>)}
            </div>
          )}
          {e.related_events.length > 0 && (
            <div><div className="mb-1 font-medium">Same request ({e.related_events.length})</div>
              <div className="space-y-0.5 text-xs">{e.related_events.map((r: any) => <div key={r.id}><button className="font-mono text-brand-600 hover:underline" onClick={() => onOpen(r.id)}>{r.action}</button> <span className="text-slate-400">{fmtDate(r.created_at)}</span> <StatusBadge status={r.outcome} /></div>)}</div></div>
          )}
        </div>
      )}
    </Modal>
  );
}
