import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { ArrowRight, BookOpen, Database, FileText, Globe, LayoutDashboard, MessageSquare, Plus, Send, Sparkles } from "lucide-react";
import { useState, type FormEvent, type KeyboardEvent } from "react";
import { Link, useNavigate } from "react-router";
import { KindTile } from "../components/ConnectionForm";
import { Skeleton, StatusBadge } from "../components/ui";
import { api, fmtDate } from "../lib/api";
import { useAuth } from "../lib/auth";

const STARTERS: { group: string; icon: any; items: string[] }[] = [
  { group: "Talk to your database", icon: Database, items: ["What was total revenue by category in Q3 2026 compared with Q2?", "Show monthly orders for 2026 as a line chart"] },
  { group: "Talk to your policies", icon: BookOpen, items: ["What does our refund policy say about electronics?", "What are the stock-out remedies in the Voltline supplier agreement?"] },
  { group: "Connect the dots", icon: Sparkles, items: ["Why did Electronics revenue fall in Q3 2026?", "Which products have the highest return rate, and what does the policy say about them?"] },
];

export default function Home() {
  const { me, org, can, feature } = useAuth();
  const chatOn = can("chat.use") && feature("chat");
  const nav = useNavigate();
  const [q, setQ] = useState("");
  const [sources, setSources] = useState<string[]>([]);
  const conns = useQuery<any[]>({ queryKey: ["connections"], queryFn: () => api.get("/v1/connections") });
  const docs = useQuery<any>({ queryKey: ["documents"], queryFn: () => api.get("/v1/documents"), enabled: feature("documents") });
  const convs = useQuery<any[]>({ queryKey: ["conversations"], queryFn: () => api.get("/v1/conversations"), enabled: chatOn });
  const dashes = useQuery<any[]>({ queryKey: ["dashboards"], queryFn: () => api.get("/v1/dashboards"), enabled: feature("dashboards") });
  const reports = useQuery<any[]>({ queryKey: ["reports"], queryFn: () => api.get("/v1/reports"), enabled: feature("reports") });
  const active = (conns.data || []).filter((c) => c.status === "active");
  const docCount = (docs.data?.documents || []).filter((d: any) => d.status === "indexed").length;
  const webOn = !!(org?.web_research_available && org?.settings.web_research_enabled);
  const ask = (text: string) => nav("/app/chat", { state: { ask: text, sources } });
  const submit = (e?: FormEvent) => { e?.preventDefault(); if (q.trim()) ask(q.trim()); };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); } };
  const toggle = (id: string) => setSources((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  const hour = new Date().getHours();
  const greet = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";

  return (
    <div className="mx-auto max-w-6xl px-8 py-8">
      <section className="relative overflow-hidden rounded-3xl bg-brand-gradient p-8 text-white shadow-xl shadow-brand-500/10">
        <div className="absolute inset-0 bg-grid opacity-20" aria-hidden="true" />
        <div className="relative">
          <div className="text-sm text-white/80">{greet}, {me?.user.full_name.split(" ")[0]}</div>
          <h1 className="mt-1 text-3xl font-semibold tracking-tight">Talk to {org?.name || "your organization"}</h1>
          <p className="mt-1 text-sm text-white/80">Ask about your data and your policies. Every answer comes with the query and sources behind it.</p>
          {chatOn && (
            <form onSubmit={submit} className="mt-6 rounded-2xl bg-surface p-2 text-slate-800 shadow-lg">
              <textarea aria-label="Ask a question" rows={2} value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={onKey}
                placeholder="e.g. Which region grew fastest last quarter, and why?" className="block w-full resize-none rounded-xl px-3 py-2 text-[15px] outline-none" />
              <div className="flex flex-wrap items-center gap-1.5 px-2 pb-1">
                <span className="mr-1 text-xs text-slate-500">Use:</span>
                <button type="button" onClick={() => setSources([])} className={clsx("rounded-full border px-2.5 py-1 text-xs transition", sources.length === 0 ? "border-brand-500 bg-brand-50 text-brand-700" : "border-slate-200 text-slate-600 hover:bg-slate-50")}>All sources</button>
                {active.map((c) => (
                  <button type="button" key={c.id} onClick={() => toggle(c.id)} aria-pressed={sources.includes(c.id)} className={clsx("inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition", sources.includes(c.id) ? "border-brand-500 bg-brand-50 text-brand-700" : "border-slate-200 text-slate-600 hover:bg-slate-50")}>
                    <Database className="h-3 w-3" />{c.name}
                  </button>
                ))}
                {feature("documents") && <button type="button" onClick={() => toggle("docs")} aria-pressed={sources.includes("docs")} className={clsx("inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition", sources.includes("docs") ? "border-brand-500 bg-brand-50 text-brand-700" : "border-slate-200 text-slate-600 hover:bg-slate-50")}>
                  <BookOpen className="h-3 w-3" />Policies & documents{docCount ? ` (${docCount})` : ""}
                </button>}
                {webOn && (
                  <button type="button" onClick={() => toggle("web")} aria-pressed={sources.includes("web")} className={clsx("inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition", sources.includes("web") ? "border-brand-500 bg-brand-50 text-brand-700" : "border-slate-200 text-slate-600 hover:bg-slate-50")}>
                    <Globe className="h-3 w-3" />Web
                  </button>
                )}
                <button className="ml-auto inline-flex items-center gap-1.5 rounded-xl bg-brand-500 px-3.5 py-2 text-sm font-medium text-white hover:bg-brand-600 disabled:opacity-50" disabled={!q.trim()}><Send className="h-4 w-4" /> Ask</button>
              </div>
            </form>
          )}
        </div>
      </section>

      {chatOn && (
        <section className="mt-6 grid gap-4 md:grid-cols-3">
          {STARTERS.map((g) => (
            <div key={g.group} className="rounded-2xl border border-slate-200 bg-surface p-4">
              <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-slate-800"><g.icon className="h-4 w-4 text-brand-500" />{g.group}</div>
              <div className="space-y-1.5">
                {g.items.map((s) => (
                  <button key={s} onClick={() => ask(s)} className="group flex w-full items-start justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-sm text-slate-600 hover:bg-brand-50 hover:text-brand-800">
                    {s}<ArrowRight className="mt-0.5 h-3.5 w-3.5 shrink-0 opacity-0 transition group-hover:opacity-100" />
                  </button>
                ))}
              </div>
            </div>
          ))}
        </section>
      )}

      <section className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {[
          { label: "Data sources", value: conns.data?.length, icon: Database, to: "/app/sources", loading: conns.isLoading, on: true },
          { label: "Indexed documents", value: docs.data ? docCount : undefined, icon: BookOpen, to: "/app/documents", loading: docs.isLoading, on: feature("documents") },
          { label: "Dashboards", value: dashes.data?.length, icon: LayoutDashboard, to: "/app/dashboards", loading: dashes.isLoading, on: feature("dashboards") },
          { label: "Reports", value: reports.data?.length, icon: FileText, to: "/app/reports", loading: reports.isLoading, on: feature("reports") },
        ].filter((s) => s.on).map((s) => (
          <Link key={s.label} to={s.to} className="card-hover rounded-2xl border border-slate-200 bg-surface p-4 hover:border-brand-500">
            <s.icon className="h-5 w-5 text-slate-400" />
            {s.loading ? <Skeleton className="mt-3 h-8 w-12" /> : <div className="mt-3 text-2xl font-semibold text-slate-900 tabular-nums">{s.value ?? "—"}</div>}
            <div className="text-sm text-slate-500">{s.label}</div>
          </Link>
        ))}
      </section>

      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        {chatOn && (
          <div className="rounded-2xl border border-slate-200 bg-surface">
            <div className="flex items-center justify-between border-b border-slate-100 px-4 py-3"><span className="font-medium text-slate-900">Recent conversations</span><Link to="/app/chat" className="text-xs text-brand-600">New chat <Plus className="inline h-3 w-3" /></Link></div>
            <div className="p-2">
              {convs.isLoading && <div className="space-y-2 p-2"><Skeleton className="h-6" /><Skeleton className="h-6" /><Skeleton className="h-6" /></div>}
              {convs.data?.length === 0 && <p className="p-3 text-sm text-slate-500">No conversations yet. Ask your first question above.</p>}
              {(convs.data || []).slice(0, 6).map((c) => (
                <Link key={c.id} to={`/app/chat/${c.id}`} className="flex items-center justify-between gap-3 rounded-lg px-3 py-2 text-sm hover:bg-slate-50">
                  <span className="flex min-w-0 items-center gap-2"><MessageSquare className="h-4 w-4 shrink-0 text-slate-400" /><span className="truncate">{c.title}</span></span>
                  <span className="shrink-0 text-xs text-slate-400">{fmtDate(c.updated_at)}</span>
                </Link>
              ))}
            </div>
          </div>
        )}
        <div className="rounded-2xl border border-slate-200 bg-surface">
          <div className="flex items-center justify-between border-b border-slate-100 px-4 py-3"><span className="font-medium text-slate-900">Connected sources</span><Link to="/app/sources" className="text-xs text-brand-600">Manage <ArrowRight className="inline h-3 w-3" /></Link></div>
          <div className="p-2">
            {conns.isLoading && <div className="space-y-2 p-2"><Skeleton className="h-10" /><Skeleton className="h-10" /></div>}
            {(conns.data || []).map((c) => (
              <Link key={c.id} to={`/app/sources/${c.id}`} className="flex items-center gap-3 rounded-lg px-3 py-2 hover:bg-slate-50">
                <KindTile kind={c.kind} size="sm" />
                <div className="min-w-0 flex-1"><div className="truncate text-sm font-medium text-slate-800">{c.name}</div><div className="text-xs text-slate-500">{c.table_count} {c.query_language === "mongo" ? "collections" : "tables"} · {(c.config.schemas || []).join(", ")}</div></div>
                <StatusBadge status={c.status === "active" ? c.health : c.status} />
              </Link>
            ))}
            {feature("documents") && <Link to="/app/documents" className="flex items-center gap-3 rounded-lg px-3 py-2 hover:bg-slate-50">
              <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-slate-100 text-slate-500"><BookOpen className="h-4 w-4" /></span>
              <div className="flex-1"><div className="text-sm font-medium text-slate-800">Policies & documents</div><div className="text-xs text-slate-500">{docCount} indexed · upload more</div></div>
            </Link>}
            {conns.data?.length === 0 && can("connections.manage") && feature("data_connections") && <Link to="/app/sources" className="m-2 block rounded-lg border-2 border-dashed border-slate-300 p-3 text-center text-sm text-slate-600 hover:border-brand-500">+ Connect a database</Link>}
          </div>
        </div>
      </div>
    </div>
  );
}
