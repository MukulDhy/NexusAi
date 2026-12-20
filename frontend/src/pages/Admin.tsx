import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { Badge, Button, Modal, PageHeader, Select, Spinner, Tabs, errMsg, useToast } from "../components/ui";
import { api, fmtDate } from "../lib/api";
import { useAuth } from "../lib/auth";
import AuditSummary from "./admin/AuditSummary";
import Health from "./admin/Health";
import Logs from "./admin/Logs";
import Lookup from "./admin/Lookup";
import Overview from "./admin/Overview";
import PlatformTab from "./admin/PlatformTab";
import Runs from "./admin/Runs";
import { MonitorCtx, RANGES } from "./admin/common";
import { JobsTable } from "./Jobs";

export default function Admin() {
  const { can, me, feature } = useAuth();
  const [sp, setSp] = useSearchParams();
  const [range, setRange] = useState("7d");
  const [auto, setAuto] = useState(false);
  const platform = !!me?.user.is_platform_admin;
  const tabs = [{ id: "overview", label: "Overview" }, { id: "runs", label: "Runs & traces" }, { id: "jobs", label: "Jobs" }, { id: "health", label: "Health" }, { id: "lookup", label: "Request lookup" }];
  if (feature("audit_log")) tabs.push({ id: "audit", label: "Audit summary" });
  if (platform) tabs.push({ id: "logs", label: "Logs" });
  if (can("ai.configure") && feature("evaluations")) tabs.push({ id: "evals", label: "Evaluations" });
  if (platform) tabs.push({ id: "platform", label: "Platform" });
  const requested = sp.get("tab") || "overview";
  const tab = tabs.some((t) => t.id === requested) ? requested : "overview";
  const ctx = useMemo(() => ({
    range, auto,
    // Deep links: every tab and the record it has open live in the URL, so back/forward and shared links work.
    go: (t: string, params: Record<string, string> = {}) => setSp({ tab: t, ...params }),
  }), [range, auto, setSp]);
  const timeBased = ["overview", "runs", "audit"].includes(tab);
  const [days, setDays] = useState(7);
  return (
    <MonitorCtx.Provider value={ctx}>
      <div className="mx-auto max-w-7xl px-8 py-8">
        <PageHeader title="Monitoring" description="Quality, latency, cost, failures and system health: find what went wrong and why."
          actions={<>
            {tab !== "audit" && timeBased && (
              <Select aria-label="Time range" value={range} onChange={(e) => setRange(e.target.value)} className="w-40">{RANGES.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}</Select>
            )}
            {tab === "audit" && <Select aria-label="Time range" value={String(days)} onChange={(e) => setDays(Number(e.target.value))} className="w-40"><option value="1">Last 24 hours</option><option value="7">Last 7 days</option><option value="30">Last 30 days</option><option value="90">Last 90 days</option></Select>}
            <Button variant={auto ? "primary" : "secondary"} aria-pressed={auto} onClick={() => setAuto(!auto)} title="Refresh data automatically every 15 seconds">
              <RefreshCw className={`h-4 w-4 ${auto ? "animate-spin [animation-duration:3s]" : ""}`} /> Auto-refresh {auto ? "on" : "off"}
            </Button>
          </>} />
        <Tabs value={tab} onChange={(t) => setSp({ tab: t })} tabs={tabs} />
        {tab === "overview" && <Overview />}
        {tab === "runs" && <Runs openId={sp.get("run") || undefined} status={sp.get("status") || undefined} key={sp.get("status") || "all"} />}
        {tab === "jobs" && <JobsTable initialStatus={sp.get("status") || ""} key={sp.get("status") || "all"} openId={sp.get("job") || undefined} auto={auto}
          onOpen={(id) => setSp(id ? { tab: "jobs", job: id } : { tab: "jobs" })} />}
        {tab === "health" && <Health />}
        {tab === "lookup" && <Lookup initial={sp.get("q") || ""} />}
        {tab === "audit" && <AuditSummary days={days} linkToLog />}
        {tab === "logs" && <Logs initialRequestId={sp.get("request_id") || ""} />}
        {tab === "evals" && <Evals />}
        {tab === "platform" && <PlatformTab />}
        <p className="mt-6 text-xs text-slate-400">Need the full event trail? <Link className="text-brand-600 hover:underline" to="/app/audit">Open the audit log</Link>.</p>
      </div>
    </MonitorCtx.Provider>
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
