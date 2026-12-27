import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import {
  AlertTriangle, Check, CheckCircle2, ChevronDown, ChevronRight, CircleDashed, Code2, Copy, Download, ExternalLink, FileText, Globe,
  LayoutDashboard, Loader2, RefreshCw, Terminal, ThumbsDown, ThumbsUp, XCircle,
} from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { api, download } from "../lib/api";
import { useAuth } from "../lib/auth";
import { devlog } from "../lib/devlog";
import { Brief } from "./Brief";
import { ChartView, DataTable } from "./Chart";
import { GenUI } from "./GenUI";
import { AnswerMarkdown } from "./Markdown";
import { Button, Modal, Select, errMsg, useToast } from "./ui";

export type Step = { id: string; label: string; status: string; detail?: string; duration_ms?: number };

export function Steps({ steps, live }: { steps: Step[]; live?: boolean }) {
  const [open, setOpen] = useState(!!live);
  if (!steps.length) return null;
  const shown = open || live;
  const total = steps.reduce((a, s) => a + (s.duration_ms || 0), 0);
  return (
    <div className="mb-2 text-xs">
      <button onClick={() => setOpen(!open)} className="flex items-center gap-1 text-slate-500 hover:text-slate-700">
        {shown ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        {live ? "Working…" : `${steps.length} steps${total ? ` · ${(total / 1000).toFixed(1)}s` : ""}`}
      </button>
      {shown && (
        <ol className="mt-1.5 space-y-1 border-l border-slate-200 pl-3">
          {steps.map((s) => (
            <li key={s.id} className="flex items-start gap-1.5 text-slate-600">
              {s.status === "running" ? <Loader2 className="mt-0.5 h-3.5 w-3.5 animate-spin text-brand-500" />
                : s.status === "done" ? <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 text-emerald-600" />
                : s.status === "error" || s.status === "failed" ? <XCircle className="mt-0.5 h-3.5 w-3.5 text-red-600" />
                : s.status === "skipped" ? <CircleDashed className="mt-0.5 h-3.5 w-3.5 text-slate-400" />
                : <AlertTriangle className="mt-0.5 h-3.5 w-3.5 text-amber-600" />}
              <span>{s.label}{s.detail ? <span className="text-slate-400"> — {s.detail}</span> : null}</span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

export function SqlArtifact({ q, messageId, highlight, charted }: { q: any; messageId?: string; highlight?: boolean; charted?: boolean }) {
  const [showSql, setShowSql] = useState(false);
  // When a generated visual already draws this query, its rows stay folded away.
  const [showData, setShowData] = useState(!charted);
  const [save, setSave] = useState(false);
  const { feature } = useAuth();
  return (
    <div id={`art-${q.id}`} className={clsx("mt-3 rounded-xl border bg-surface p-3", highlight ? "border-brand-500 ring-2 ring-brand-100" : "border-slate-200")}>
      <div className="mb-2 flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="text-xs font-semibold text-brand-700">[{q.id}] <span className="font-normal text-slate-500">{q.connection_name}</span></div>
          <div className="text-sm font-medium text-slate-800">{q.question}</div>
        </div>
        <div className="flex gap-1.5">
          {charted && <button aria-expanded={showData} onClick={() => setShowData(!showData)} className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2 py-1 text-xs text-slate-600 hover:bg-slate-50">{showData ? "Hide data" : "Show data"}</button>}
          {q.sql && <button onClick={() => setShowSql(!showSql)} className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2 py-1 text-xs text-slate-600 hover:bg-slate-50"><Code2 className="h-3.5 w-3.5" /> SQL</button>}
          {messageId && q.status === "ok" && q.sql && feature("dashboards") && <button onClick={() => setSave(true)} className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2 py-1 text-xs text-slate-600 hover:bg-slate-50"><LayoutDashboard className="h-3.5 w-3.5" /> Save to dashboard</button>}
        </div>
      </div>
      {showSql && <pre className="mb-2 max-h-60 overflow-auto rounded-lg bg-ink-900 p-3 text-xs text-ink-100">{q.sql || "—"}</pre>}
      {q.status !== "ok" ? (
        <div className="rounded-lg bg-red-50 p-2.5 text-sm text-red-800">This query could not be completed: {q.error || q.status}{q.attempts > 1 ? ` (after ${q.attempts} attempts)` : ""}</div>
      ) : !showData ? null : charted ? (
        <DataTable columns={q.columns} rows={q.rows} />
      ) : q.chart ? (
        <ChartView spec={q.chart} />
      ) : (
        <DataTable columns={q.columns} rows={q.rows} />
      )}
      {q.status === "ok" && (
        <div className="mt-2 text-[11px] text-slate-500">
          {q.row_count} row{q.row_count === 1 ? "" : "s"}{q.truncated ? " (truncated)" : ""}{q.duration_ms ? ` · ${q.duration_ms} ms` : ""}{q.attempts > 1 ? ` · repaired after ${q.attempts - 1} failed attempt(s)` : ""}
        </div>
      )}
      {q.assumptions?.length > 0 && <div className="mt-1 text-[11px] text-slate-500">Assumptions: {q.assumptions.join("; ")}</div>}
      {save && messageId && <SaveToDashboard open onClose={() => setSave(false)} messageId={messageId} sqlId={q.id} defaultTitle={q.question} />}
    </div>
  );
}

function SaveToDashboard({ open, onClose, messageId, sqlId, defaultTitle }: { open: boolean; onClose: () => void; messageId: string; sqlId: string; defaultTitle: string }) {
  const toast = useToast();
  const nav = useNavigate();
  const qc = useQueryClient();
  const dashes = useQuery<any[]>({ queryKey: ["dashboards"], queryFn: () => api.get("/v1/dashboards") });
  const editable = (dashes.data || []).filter((d) => d.can_edit);
  const [dash, setDash] = useState("");
  const [newName, setNewName] = useState("");
  const [title, setTitle] = useState(defaultTitle.slice(0, 200));
  const m = useMutation({
    mutationFn: async () => {
      let id = dash;
      if (!id) id = (await api.post("/v1/dashboards", { name: newName || "My dashboard" })).id;
      await api.post(`/v1/dashboards/${id}/widgets`, { title, message_id: messageId, sql_id: sqlId });
      return id;
    },
    onSuccess: (id) => {
      toast("Widget added.");
      qc.invalidateQueries({ queryKey: ["dashboards"] });
      onClose();
      nav(`/app/dashboards/${id}`);
    },
    onError: (e) => toast(errMsg(e), "error"),
  });
  return (
    <Modal open={open} onClose={onClose} title="Save to dashboard" footer={<><Button variant="secondary" onClick={onClose}>Cancel</Button><Button onClick={() => m.mutate()} loading={m.isPending}>Save</Button></>}>
      <div className="space-y-3">
        <label className="block text-sm"><span className="mb-1 block font-medium text-slate-700">Widget title</span>
          <input className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" value={title} onChange={(e) => setTitle(e.target.value)} /></label>
        <Select label="Dashboard" value={dash} onChange={(e) => setDash(e.target.value)}>
          <option value="">+ New dashboard</option>
          {editable.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </Select>
        {!dash && <label className="block text-sm"><span className="mb-1 block font-medium text-slate-700">New dashboard name</span>
          <input className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" placeholder="My dashboard" value={newName} onChange={(e) => setNewName(e.target.value)} /></label>}
        <p className="text-xs text-slate-500">The widget stores the validated SQL and re-runs it on refresh, so it always shows current data.</p>
      </div>
    </Modal>
  );
}

export function CitationPanel({ cite, onClose }: { cite: any; onClose: () => void }) {
  const { feature } = useAuth();
  if (!cite) return null;
  const isWeb = !!cite.url;
  return (
    <Modal open onClose={onClose} title={`Source ${cite.id}`} wide>
      <div className="text-sm">
        <div className="flex items-center gap-2 font-medium text-slate-900">{isWeb ? <Globe className="h-4 w-4" /> : <FileText className="h-4 w-4" />}{cite.title}</div>
        <div className="mt-0.5 text-xs text-slate-500">
          {isWeb ? <>{cite.url}{cite.published ? ` · published ${cite.published}` : ""}{cite.accessed_at ? ` · accessed ${cite.accessed_at.slice(0, 10)}` : ""}</> : <>{cite.page ? `Page ${cite.page} · ` : ""}{cite.section}</>}
        </div>
        <blockquote className="mt-3 max-h-80 overflow-auto rounded-lg border-l-4 border-brand-500 bg-slate-50 p-3 text-[13px] whitespace-pre-wrap text-slate-700">{cite.snippet}</blockquote>
        <div className="mt-4">
          {isWeb ? (
            <a href={cite.url} target="_blank" rel="noopener noreferrer nofollow" className="inline-flex items-center gap-1 text-brand-600">Open page <ExternalLink className="h-3.5 w-3.5" /></a>
          ) : feature("documents") && (
            <Link to={`/app/documents/${cite.document_id}?chunk=${cite.chunk_id}`} className="inline-flex items-center gap-1 text-brand-600">Open in document viewer <ExternalLink className="h-3.5 w-3.5" /></Link>
          )}
        </div>
      </div>
    </Modal>
  );
}

export function useCitationHandler(payload: any) {
  const [cite, setCite] = useState<any>(null);
  const [hl, setHl] = useState<string | null>(null);
  const onCite = (id: string) => {
    const local = id;
    if (/^(S\d+-)?Q\d+$/.test(local) || /^A\d+$/.test(local)) {
      const target = /^A\d+$/.test(local) ? (payload?.analysis || []).find((a: any) => a.id === local)?.source : local;
      if (target) {
        setHl(target);
        document.getElementById(`art-${target}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
        setTimeout(() => setHl(null), 2500);
      }
      return;
    }
    const c = [...(payload?.citations || []), ...(payload?.web || [])].find((x: any) => x.id === local);
    if (c) setCite(c);
  };
  return { cite, setCite, hl, onCite };
}

function Analysis({ items }: { items: any[] }) {
  if (!items?.length) return null;
  return (
    <div className="mt-3 rounded-xl border border-slate-200 bg-surface p-3 text-xs">
      <div className="mb-1.5 font-semibold text-slate-700">Statistical analysis</div>
      <ul className="space-y-1.5 text-slate-600">
        {items.map((a) => (
          <li key={a.id}><span className="font-semibold text-brand-700">[{a.id}]</span> <span className="capitalize">{a.kind}</span> on {a.source}: {summarize(a)}</li>
        ))}
      </ul>
    </div>
  );
}
function summarize(a: any) {
  const r = a.result || {};
  const f = (v: any) => (typeof v === "number" ? v.toLocaleString("en-IN", { maximumFractionDigits: 2 }) : String(v));
  if (a.kind === "trend") {
    const parts = [`${r.metric}: ${r.trend_direction} over ${r.periods} periods (${r.first_period} → ${r.last_period})`];
    if (r.change_first_to_last_pct != null) parts.push(`${r.change_first_to_last_pct}% first to last`);
    if (r.last_period_change_pct != null) parts.push(`${r.last_period_change_pct}% in the last period`);
    if (r.anomalies?.length) parts.push(`anomalies: ${r.anomalies.slice(0, 3).map((x: any) => `${x.period} (${x.direction}, z=${x.z})`).join(", ")}`);
    return parts.join("; ");
  }
  if (a.kind === "forecast") return `${r.metric}: ${r.method}; next ${r.horizon} periods ${(r.predictions || []).map((p: any) => f(p.forecast)).join(", ")} (based on ${r.based_on_periods} periods)`;
  if (a.kind === "describe") return Object.entries(r).slice(0, 3).map(([k, v]: any) => `${k}: mean ${f(v.mean)}, median ${f(v.median)}, range ${f(v.min)}–${f(v.max)}`).join("; ");
  return JSON.stringify(r).slice(0, 160);
}

export function AnswerBody({ content, payload, messageId, onSuggest }: { content: string; payload: any; messageId?: string; onSuggest?: (s: string) => void }) {
  const { cite, setCite, hl, onCite } = useCitationHandler(payload);
  const suggest = !!useAuth().org?.settings.suggestions_enabled; // also hides those saved with older answers
  const p = payload || {};
  const ui: any[] = p.ui || [];
  return (
    <div>
      {p.brief && <Brief brief={suggest ? p.brief : { ...p.brief, alternatives: [] }} onAsk={onSuggest} />}
      <AnswerMarkdown text={content} onCite={onCite} />
      <GenUI blocks={ui} messageId={messageId} onSubmit={onSuggest} />
      {(p.sql || []).map((q: any) => <SqlArtifact key={q.id} q={q} messageId={messageId} highlight={hl === q.id} charted={ui.some((b) => b.source === q.id)} />)}
      <Analysis items={p.analysis} />
      {(p.citations?.length > 0 || p.web?.length > 0) && (
        <div className="mt-3">
          <div className="mb-1 text-xs font-semibold text-slate-600">Sources</div>
          <div className="flex flex-wrap gap-1.5">
            {[...(p.citations || []), ...(p.web || [])].map((c: any) => (
              <button key={c.id} onClick={() => setCite(c)} className="inline-flex max-w-xs items-center gap-1 rounded-lg border border-slate-200 bg-surface px-2 py-1 text-xs text-slate-600 hover:border-brand-500">
                <span className="font-semibold text-brand-700">{c.id}</span>
                {c.url ? <Globe className="h-3 w-3" /> : <FileText className="h-3 w-3" />}
                <span className="truncate">{c.title}{c.page ? ` p.${c.page}` : ""}</span>
              </button>
            ))}
          </div>
        </div>
      )}
      {(p.assumptions?.length > 0 || p.limitations?.length > 0 || p.verification?.unsupported_numbers?.length > 0 || p.verification?.invalid_citations?.length > 0) && (
        <div className="mt-3 rounded-lg bg-amber-50 p-2.5 text-xs text-amber-900">
          {p.assumptions?.length > 0 && <div><b>Assumptions:</b> {p.assumptions.join("; ")}</div>}
          {p.limitations?.length > 0 && <div className="mt-0.5"><b>Limitations:</b> {p.limitations.join("; ")}</div>}
          {p.verification?.unsupported_numbers?.length > 0 && <div className="mt-0.5"><b>Check:</b> these figures could not be matched to retrieved evidence: {p.verification.unsupported_numbers.join(", ")}</div>}
          {p.verification?.invalid_citations?.length > 0 && <div className="mt-0.5"><b>Removed citations</b> to non-existent sources: {p.verification.invalid_citations.join(", ")}</div>}
        </div>
      )}
      {suggest && onSuggest && p.suggestions?.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1.5">
          {p.suggestions.map((s: string) => <button key={s} onClick={() => onSuggest(s)} className="rounded-full border border-brand-100 bg-brand-50 px-3 py-1 text-xs text-brand-700 hover:bg-brand-100">{s}</button>)}
        </div>
      )}
      <CitationPanel cite={cite} onClose={() => setCite(null)} />
    </div>
  );
}

export function AnswerActions({ msg, isLast, onRegenerate }: { msg: any; isLast: boolean; onRegenerate: () => void }) {
  const { can, feature } = useAuth();
  const toast = useToast();
  const [fb, setFb] = useState<number | null>(msg.feedback ?? null);
  const [copied, setCopied] = useState(false);
  const [askWhy, setAskWhy] = useState(false);
  const [comment, setComment] = useState("");
  const send = async (value: number, c = "") => {
    try {
      await api.post(`/v1/messages/${msg.id}/feedback`, { value, comment: c });
      setFb(value || null);
      if (value) toast("Thanks for the feedback.");
    } catch (e) {
      toast(errMsg(e), "error");
    }
  };
  const u = msg.payload?.usage;
  return (
    <div className="mt-2 flex flex-wrap items-center gap-1 text-slate-400">
      <button title="Copy" aria-label="Copy answer" className="rounded p-1 hover:bg-slate-100 hover:text-slate-600" onClick={() => { navigator.clipboard.writeText(msg.content).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); }).catch(() => toast("Could not copy to the clipboard.", "error")); }}>{copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}</button>
      {feature("exports") && <button title="Export as Markdown" aria-label="Export as Markdown" className="rounded p-1 hover:bg-slate-100 hover:text-slate-600" onClick={() => download(`/v1/messages/${msg.id}/export`, "answer.md").catch((e) => toast(errMsg(e), "error"))}><Download className="h-4 w-4" /></button>}
      <button title="Helpful" aria-label="Mark helpful" aria-pressed={fb === 1} className={clsx("rounded p-1 hover:bg-slate-100", fb === 1 ? "text-emerald-600" : "hover:text-slate-600")} onClick={() => send(fb === 1 ? 0 : 1)}><ThumbsUp className="h-4 w-4" /></button>
      <button title="Not helpful" aria-label="Mark not helpful" aria-pressed={fb === -1} className={clsx("rounded p-1 hover:bg-slate-100", fb === -1 ? "text-red-600" : "hover:text-slate-600")} onClick={() => (fb === -1 ? send(0) : setAskWhy(true))}><ThumbsDown className="h-4 w-4" /></button>
      {isLast && <button title="Regenerate" aria-label="Regenerate answer" className="rounded p-1 hover:bg-slate-100 hover:text-slate-600" onClick={onRegenerate}><RefreshCw className="h-4 w-4" /></button>}
      {feature("developer_panel") && can("ai.configure") && <button title="Show what happened behind this answer" aria-label="Show developer log" className="rounded p-1 hover:bg-slate-100 hover:text-slate-600" onClick={() => { devlog.show(msg.id); devlog.toggle(true); }}><Terminal className="h-4 w-4" /></button>}
      {u && (u.model_calls > 0) && <span className="ml-2 text-[11px]">{u.model_calls} model call{u.model_calls === 1 ? "" : "s"} · {(u.tokens_in + u.tokens_out).toLocaleString()} tokens · ${u.cost_usd.toFixed(4)}</span>}
      <Modal open={askWhy} onClose={() => setAskWhy(false)} title="What went wrong?" footer={<><Button variant="secondary" onClick={() => setAskWhy(false)}>Cancel</Button><Button onClick={() => { send(-1, comment); setAskWhy(false); }}>Send feedback</Button></>}>
        <textarea className="h-24 w-full rounded-lg border border-slate-300 p-2 text-sm" placeholder="Optional: wrong numbers, missing context, wrong source…" value={comment} onChange={(e) => setComment(e.target.value)} />
      </Modal>
    </div>
  );
}
