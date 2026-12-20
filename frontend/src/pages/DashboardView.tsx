import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Download, Maximize2, Minimize2, MoreHorizontal, Plus, RefreshCw, Sparkles, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router";
import { ChartView, CHART_TYPES } from "../components/Chart";
import { BackLink, Badge, Button, EmptyState, ErrorBox, Input, Modal, Select, Spinner, Tabs, Textarea, errMsg, useToast } from "../components/ui";
import { api, download, fmtDate } from "../lib/api";
import { useAuth } from "../lib/auth";

type L = { id: string; x: number; y: number; w: number; h: number };
const ROW = 76;

/** Pack items upward so none overlap (simple vertical compaction on a 12-column grid). */
function compact(items: L[]): L[] {
  const placed: L[] = [];
  const hit = (a: L, b: L) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
  for (const it of [...items].sort((a, b) => a.y - b.y || a.x - b.x)) {
    const n = { ...it, x: Math.max(0, Math.min(12 - it.w, it.x)) };
    n.y = 0;
    while (placed.some((p) => hit(p, n))) n.y++;
    placed.push(n);
  }
  return placed;
}

async function waitJob(id: string, onProgress?: (j: any) => void) {
  for (let i = 0; i < 240; i++) {
    const j = await api.get(`/v1/jobs/${id}`);
    onProgress?.(j);
    if (["succeeded", "failed", "cancelled"].includes(j.status)) return j;
    await new Promise((r) => setTimeout(r, 1500));
  }
  throw new Error("Timed out waiting for the job.");
}

export default function DashboardView() {
  const { id } = useParams();
  const qc = useQueryClient();
  const nav = useNavigate();
  const toast = useToast();
  const { can, feature } = useAuth();
  const q = useQuery<any>({ queryKey: ["dashboard", id], queryFn: () => api.get(`/v1/dashboards/${id}`) });
  const d = q.data;
  const [layout, setLayout] = useState<L[]>([]);
  const [editLayout, setEditLayout] = useState(false);
  const [adding, setAdding] = useState(false);
  const [gen, setGen] = useState(false);
  const [editW, setEditW] = useState<any>(null);
  const [range, setRange] = useState({ start: "", end: "" });
  const serverLayout = (): L[] => compact((d?.widgets || []).map((w: any) => ({ id: w.id, x: w.layout?.x ?? 0, y: w.layout?.y ?? 0, w: w.layout?.w ?? 6, h: w.layout?.h ?? 4 })));
  // Re-sync from the server, but never clobber an in-progress layout edit on a background refetch.
  useEffect(() => {
    if (d && !editLayout) setLayout(serverLayout());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [d, editLayout]);
  useEffect(() => {
    setRange({ start: d?.date_range?.start || "", end: d?.date_range?.end || "" });
  }, [d?.date_range?.start, d?.date_range?.end]);
  const dl = (url: string, name: string) => download(url, name).catch((e) => toast(errMsg(e), "error"));
  const set = (data: any) => qc.setQueryData(["dashboard", id], data);
  const refresh = useMutation({ mutationFn: () => api.post(`/v1/dashboards/${id}/refresh`), onSuccess: (x) => { set(x); toast("Dashboard refreshed."); }, onError: (e) => toast(errMsg(e), "error") });
  const patch = useMutation({ mutationFn: (body: any) => api.patch(`/v1/dashboards/${id}`, body), onSuccess: (x) => { set(x); qc.invalidateQueries({ queryKey: ["dashboards"] }); }, onError: (e) => toast(errMsg(e), "error") });
  const applyRange = async () => {
    if (range.start && range.end && range.start > range.end) { toast("Start date must be before the end date.", "error"); return; }
    try { await patch.mutateAsync({ date_range: { start: range.start || null, end: range.end || null } }); } catch { return; }
    refresh.mutate();
  };
  const move = (wid: string, dx: number, dy: number, dw: number, dh: number) => {
    setLayout((ls) => {
      const next = ls.map((l) => ({ ...l }));
      const me = next.find((l) => l.id === wid)!;
      const overlapX = (a: L, b: L) => a.x < b.x + b.w && b.x < a.x + a.w;
      me.w = Math.max(3, Math.min(12, me.w + dw));
      me.h = Math.max(2, Math.min(10, me.h + dh));
      me.x = Math.max(0, Math.min(12 - me.w, me.x + dx));
      if (dy < 0) {
        const above = next.filter((o) => o !== me && overlapX(o, me) && o.y + o.h <= me.y).sort((a, b) => b.y - a.y)[0];
        if (above) { me.y = above.y; above.y = above.y + me.h; }
      } else if (dy > 0) {
        const below = next.filter((o) => o !== me && overlapX(o, me) && o.y >= me.y + me.h).sort((a, b) => a.y - b.y)[0];
        if (below) { below.y = me.y; me.y = me.y + below.h; }
      }
      return compact(next);
    });
  };
  const saveLayout = async () => {
    try { await patch.mutateAsync({ layout }); } catch { return; }
    setEditLayout(false);
    toast("Layout saved.");
  };
  const removeWidget = async (wid: string) => {
    if (!confirm("Remove this widget?")) return;
    await api.del(`/v1/dashboards/${id}/widgets/${wid}`).catch((e) => toast(errMsg(e), "error"));
    qc.invalidateQueries({ queryKey: ["dashboards"] });
    q.refetch();
  };
  const del = async () => {
    if (!confirm(`Delete dashboard "${d.name}"?`)) return;
    try { await api.del(`/v1/dashboards/${id}`); } catch (e) { toast(errMsg(e), "error"); return; }
    qc.invalidateQueries({ queryKey: ["dashboards"] });
    nav("/app/dashboards", { replace: true });
  };

  if (q.isLoading) return <Spinner />;
  if (q.error) return <div className="p-8"><ErrorBox error={q.error} /></div>;
  const byId = Object.fromEntries(d.widgets.map((w: any) => [w.id, w]));
  const rows = Math.max(4, ...layout.map((l) => l.y + l.h));
  return (
    <div className="px-8 py-6">
      <BackLink to="/app/dashboards">Dashboards</BackLink>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-semibold text-slate-900">{d.name} <Badge color={d.visibility === "org" ? "blue" : "gray"}>{d.visibility === "org" ? "shared" : "private"}</Badge></h1>
          {d.description && <p className="mt-0.5 text-sm text-slate-500">{d.description}</p>}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1 rounded-lg border border-slate-200 bg-surface px-2 py-1 text-xs">
            <span className="text-slate-500">Date range</span>
            <input aria-label="Start date" type="date" disabled={!d.can_edit} value={range.start} onChange={(e) => setRange({ ...range, start: e.target.value })} className="rounded px-1" />
            <span>–</span>
            <input aria-label="End date" type="date" disabled={!d.can_edit} value={range.end} onChange={(e) => setRange({ ...range, end: e.target.value })} className="rounded px-1" />
            {d.can_edit && <button className="ml-1 font-medium text-brand-600" onClick={applyRange}>Apply</button>}
          </div>
          <Button variant="secondary" size="sm" onClick={() => refresh.mutate()} loading={refresh.isPending}><RefreshCw className="h-3.5 w-3.5" /> Refresh</Button>
          {feature("exports") && <>
          <Button variant="secondary" size="sm" onClick={() => dl(`/v1/dashboards/${id}/export?format=csv`, `${d.name}.csv`)}><Download className="h-3.5 w-3.5" /> CSV</Button>
          <Button variant="secondary" size="sm" onClick={() => dl(`/v1/dashboards/${id}/export?format=json`, `${d.name}.json`)}><Download className="h-3.5 w-3.5" /> JSON</Button>
          </>}
          {d.can_edit && <>
            <Button variant="secondary" size="sm" onClick={() => patch.mutate({ visibility: d.visibility === "org" ? "private" : "org" })}>{d.visibility === "org" ? "Make private" : "Share with workspace"}</Button>
            {editLayout ? <><Button variant="secondary" size="sm" onClick={() => { setEditLayout(false); setLayout(serverLayout()); }}>Cancel</Button><Button size="sm" onClick={saveLayout} loading={patch.isPending}>Save layout</Button></> : <Button variant="secondary" size="sm" onClick={() => setEditLayout(true)}>Edit layout</Button>}
            {can("chat.use") && feature("chat") && <Button variant="secondary" size="sm" onClick={() => setGen(true)}><Sparkles className="h-3.5 w-3.5" /> Generate</Button>}
            <Button size="sm" onClick={() => setAdding(true)}><Plus className="h-3.5 w-3.5" /> Add widget</Button>
            <Button variant="ghost" size="sm" onClick={del} aria-label="Delete dashboard"><Trash2 className="h-3.5 w-3.5" /></Button>
          </>}
        </div>
      </div>
      {d.date_range?.start || d.date_range?.end ? <p className="mb-3 text-xs text-slate-500">Filtered {d.date_range.start || "…"} to {d.date_range.end || "…"} on widgets that have a date column set.</p> : null}
      {d.widgets.length === 0 ? (
        <EmptyState title="This dashboard is empty" action={d.can_edit && <div className="flex gap-2"><Button onClick={() => setAdding(true)}>Add widget</Button>{can("chat.use") && feature("chat") && <Button variant="secondary" onClick={() => setGen(true)}>Generate from a description</Button>}</div>}>Add widgets from SQL or a question, or save charts from chat answers.</EmptyState>
      ) : (
        <div className="grid grid-cols-12 gap-3" style={{ gridTemplateRows: `repeat(${rows}, ${ROW}px)` }}>
          {layout.map((l) => {
            const w = byId[l.id];
            if (!w) return null;
            return (
              <div key={l.id} className={clsx("flex min-h-0 flex-col rounded-xl border bg-surface p-3", editLayout ? "border-brand-500 border-dashed" : "border-slate-200")}
                style={{ gridColumn: `${l.x + 1} / span ${l.w}`, gridRow: `${l.y + 1} / span ${l.h}` }}>
                <div className="mb-1 flex items-start justify-between gap-2">
                  <div className="min-w-0"><div className="truncate text-sm font-medium text-slate-800">{w.title}</div><div className="text-[11px] text-slate-400">Refreshed {fmtDate(w.refreshed_at)}</div></div>
                  {editLayout ? (
                    <div className="flex shrink-0 gap-0.5 text-slate-500">
                      {[[ArrowLeft, -1, 0, 0, 0, "Move left"], [ArrowRight, 1, 0, 0, 0, "Move right"], [ArrowUp, 0, -1, 0, 0, "Move up"], [ArrowDown, 0, 1, 0, 0, "Move down"], [Minimize2, 0, 0, -1, 0, "Narrower"], [Maximize2, 0, 0, 1, 0, "Wider"]].map(([Icon, dx, dy, dw, dh, label]: any) => (
                        <button key={label} aria-label={label} title={label} onClick={() => move(l.id, dx, dy, dw, dh)} className="rounded p-1 hover:bg-slate-100"><Icon className="h-3.5 w-3.5" /></button>
                      ))}
                      <button title="Shorter" aria-label="Shorter" onClick={() => move(l.id, 0, 0, 0, -1)} className="rounded px-1 text-xs hover:bg-slate-100">−h</button>
                      <button title="Taller" aria-label="Taller" onClick={() => move(l.id, 0, 0, 0, 1)} className="rounded px-1 text-xs hover:bg-slate-100">+h</button>
                    </div>
                  ) : d.can_edit && (
                    <div className="flex shrink-0 gap-0.5">
                      <button aria-label="Widget settings" title="Settings" onClick={() => setEditW(w)} className="rounded p-1 text-slate-400 hover:bg-slate-100"><MoreHorizontal className="h-4 w-4" /></button>
                      <button aria-label="Remove widget" title="Remove" onClick={() => removeWidget(w.id)} className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-red-600"><Trash2 className="h-3.5 w-3.5" /></button>
                    </div>
                  )}
                </div>
                <div className="min-h-0 flex-1 overflow-auto">
                  {w.result?.error ? <div className="rounded-lg bg-red-50 p-2 text-xs text-red-700">{w.result.error}</div>
                    : w.result?.chart ? <ChartView spec={w.result.chart} height={Math.max(120, l.h * ROW - 110)} allowTypeChange={false} />
                    : <div className="text-xs text-slate-400">No data yet. Refresh to load.</div>}
                </div>
              </div>
            );
          })}
        </div>
      )}
      {adding && <AddWidget dashId={id!} onClose={() => setAdding(false)} onAdded={() => { setAdding(false); qc.invalidateQueries({ queryKey: ["dashboards"] }); q.refetch(); }} />}
      {gen && <GenerateModal dashId={id!} onClose={() => setGen(false)} onDone={() => { setGen(false); qc.invalidateQueries({ queryKey: ["dashboards"] }); q.refetch(); }} />}
      {editW && <WidgetSettings dashId={id!} w={editW} onClose={() => setEditW(null)} onSaved={() => { setEditW(null); q.refetch(); }} />}
    </div>
  );
}

function AddWidget({ dashId, onClose, onAdded }: { dashId: string; onClose: () => void; onAdded: () => void }) {
  const toast = useToast();
  const { org } = useAuth();
  const conns = useQuery<any[]>({ queryKey: ["connections"], queryFn: () => api.get("/v1/connections") });
  const active = (conns.data || []).filter((c) => c.status === "active");
  const [mode, setMode] = useState(org?.ai_enabled ? "question" : "sql");
  const [f, setF] = useState({ title: "", connection_id: "", question: "", sql: "", chart_type: "", date_column: "" });
  useEffect(() => { if (!f.connection_id && active[0]) setF((x) => ({ ...x, connection_id: active[0].id })); }, [active, f.connection_id]);
  const m = useMutation({
    mutationFn: () => api.post(`/v1/dashboards/${dashId}/widgets`, {
      title: f.title || f.question.slice(0, 120) || "Widget", connection_id: f.connection_id, chart_type: f.chart_type || null, date_column: f.date_column,
      ...(mode === "sql" ? { sql: f.sql } : { question: f.question }),
    }),
    onSuccess: () => { toast("Widget added."); onAdded(); },
    onError: (e) => toast(errMsg(e), "error"),
  });
  return (
    <Modal open onClose={onClose} title="Add widget" wide footer={<><Button variant="secondary" onClick={onClose}>Cancel</Button><Button onClick={() => m.mutate()} loading={m.isPending} disabled={!f.connection_id || (mode === "sql" ? !f.sql : !f.question)}>Add widget</Button></>}>
      <Tabs value={mode} onChange={setMode} tabs={[{ id: "question", label: "From a question" }, { id: "sql", label: "From SQL" }]} />
      <div className="space-y-3">
        <div className="grid grid-cols-2 gap-3">
          <Select label="Data source" value={f.connection_id} onChange={(e) => setF({ ...f, connection_id: e.target.value })}>{active.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</Select>
          <Input label="Title" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} placeholder="Monthly revenue" />
        </div>
        {mode === "question" ? (
          <>
            <Textarea label="Question" rows={2} value={f.question} onChange={(e) => setF({ ...f, question: e.target.value })} placeholder="Monthly revenue for 2026 by category" />
            {!org?.ai_enabled && <p className="text-xs text-amber-700">No AI model is set up for you, so questions can't be converted to SQL. Add your key in Settings → AI keys, or use the SQL tab.</p>}
          </>
        ) : (
          <Textarea label="SQL (single SELECT)" rows={6} className="font-mono" value={f.sql} onChange={(e) => setF({ ...f, sql: e.target.value })} placeholder="SELECT date_trunc('month', order_date)::date AS month, COUNT(*) AS orders FROM orders GROUP BY 1 ORDER BY 1" />
        )}
        <div className="grid grid-cols-2 gap-3">
          <Select label="Chart type" value={f.chart_type} onChange={(e) => setF({ ...f, chart_type: e.target.value })}><option value="">Automatic</option>{CHART_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}</Select>
          <Input label="Date column for range filter (optional)" value={f.date_column} onChange={(e) => setF({ ...f, date_column: e.target.value })} placeholder="month" />
        </div>
      </div>
    </Modal>
  );
}

function WidgetSettings({ dashId, w, onClose, onSaved }: { dashId: string; w: any; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const [f, setF] = useState({ title: w.title, chart_type: w.chart?.type || "", date_column: w.date_column || "" });
  const cols: string[] = w.result?.columns || [];
  const m = useMutation({ mutationFn: () => api.patch(`/v1/dashboards/${dashId}/widgets/${w.id}`, { ...f, chart_type: f.chart_type || null }), onSuccess: onSaved, onError: (e) => toast(errMsg(e), "error") });
  return (
    <Modal open onClose={onClose} title="Widget settings" footer={<><Button variant="secondary" onClick={onClose}>Cancel</Button><Button onClick={() => m.mutate()} loading={m.isPending}>Save</Button></>}>
      <div className="space-y-3">
        <Input label="Title" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} />
        <Select label="Chart type" value={f.chart_type} onChange={(e) => setF({ ...f, chart_type: e.target.value })}><option value="">Automatic</option>{CHART_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}</Select>
        <Select label="Date column (used by the dashboard date range)" value={f.date_column} onChange={(e) => setF({ ...f, date_column: e.target.value })}><option value="">None</option>{cols.map((c) => <option key={c}>{c}</option>)}</Select>
        <details className="text-xs text-slate-500"><summary className="cursor-pointer">SQL</summary><pre className="mt-1 max-h-48 overflow-auto rounded bg-slate-50 p-2">{w.sql}</pre></details>
      </div>
    </Modal>
  );
}

function GenerateModal({ dashId, onClose, onDone }: { dashId: string; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const [prompt, setPrompt] = useState("");
  const [progress, setProgress] = useState<any>(null);
  const m = useMutation({
    mutationFn: async () => {
      const { job_id } = await api.post(`/v1/dashboards/${dashId}/generate`, { prompt });
      return waitJob(job_id, setProgress);
    },
    onSuccess: (j) => {
      if (j.status === "succeeded") { toast(`Added ${j.result?.widgets_added ?? 0} widget(s)${j.result?.failed ? `; ${j.result.failed} could not be built` : ""}.`); onDone(); }
      else toast(j.error || `Generation ${j.status}.`, "error");
    },
    onError: (e) => toast(errMsg(e), "error"),
  });
  return (
    <Modal open onClose={onClose} title="Generate dashboard widgets" footer={<><Button variant="secondary" onClick={onClose}>Close</Button><Button onClick={() => m.mutate()} loading={m.isPending} disabled={prompt.length < 5}>Generate</Button></>}>
      <Textarea label="Describe the dashboard" rows={3} value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder="An executive sales overview: monthly revenue trend, revenue by category, top 10 products, return rate by category" />
      <p className="mt-2 text-xs text-slate-500">NexusAI plans widgets, writes validated SQL for each and adds the ones that run successfully. Runs as a background job.</p>
      {m.isPending && progress && <div className="mt-3 text-sm text-slate-600">{progress.progress_message || progress.status} ({progress.progress}%)</div>}
    </Modal>
  );
}
