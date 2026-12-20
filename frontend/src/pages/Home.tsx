import { useQuery } from "@tanstack/react-query";
import { ArrowRight, BookOpen, Bot, Database, FileText, LayoutDashboard, Send } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { Badge, Card, StatusBadge } from "../components/ui";
import { api, fmtDate } from "../lib/api";
import { useAuth } from "../lib/auth";

const STARTERS = [
  "What was total revenue by category in Q3 2026 compared with Q2?",
  "Why did Electronics revenue fall in Q3 2026?",
  "Which products have the highest return rate, and what does the refund policy say about them?",
  "How did the Monsoon Mega Sale perform against its budget?",
];

export default function Home() {
  const { me, org, can } = useAuth();
  const nav = useNavigate();
  const [q, setQ] = useState("");
  const conns = useQuery<any[]>({ queryKey: ["connections"], queryFn: () => api.get("/v1/connections") });
  const docs = useQuery<any>({ queryKey: ["documents"], queryFn: () => api.get("/v1/documents") });
  const convs = useQuery<any[]>({ queryKey: ["conversations"], queryFn: () => api.get("/v1/conversations"), enabled: can("chat.use") });
  const dashes = useQuery<any[]>({ queryKey: ["dashboards"], queryFn: () => api.get("/v1/dashboards") });
  const reports = useQuery<any[]>({ queryKey: ["reports"], queryFn: () => api.get("/v1/reports") });
  const ask = (text: string) => nav("/app/chat", { state: { ask: text } });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (q.trim()) ask(q.trim());
  };
  return (
    <div className="mx-auto max-w-6xl px-8 py-8">
      <h1 className="text-2xl font-semibold text-slate-900">Good to see you, {me?.user.full_name.split(" ")[0]}</h1>
      <p className="mt-1 text-sm text-slate-500">{org?.name} · ask a question, or pick up where you left off.</p>
      {can("chat.use") && (
        <form onSubmit={submit} className="mt-6 flex gap-2 rounded-2xl border border-slate-200 bg-white p-2 shadow-sm focus-within:ring-2 focus-within:ring-brand-100">
          <Bot className="mt-2 ml-2 h-5 w-5 text-brand-500" />
          <input aria-label="Ask a question" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask about revenue, customers, policies…" className="flex-1 bg-transparent px-2 py-2 text-sm outline-none" />
          <button className="rounded-xl bg-brand-500 p-2 text-white hover:bg-brand-600" aria-label="Ask"><Send className="h-4 w-4" /></button>
        </form>
      )}
      {can("chat.use") && (
        <div className="mt-3 flex flex-wrap gap-2">
          {STARTERS.map((s) => (
            <button key={s} onClick={() => ask(s)} className="rounded-full border border-slate-200 bg-white px-3 py-1.5 text-xs text-slate-600 hover:border-brand-500 hover:text-brand-700">{s}</button>
          ))}
        </div>
      )}
      <div className="mt-8 grid gap-4 sm:grid-cols-4">
        {[
          { label: "Data sources", value: conns.data?.length, icon: Database, to: "/app/sources" },
          { label: "Documents", value: docs.data?.documents.length, icon: BookOpen, to: "/app/documents" },
          { label: "Dashboards", value: dashes.data?.length, icon: LayoutDashboard, to: "/app/dashboards" },
          { label: "Reports", value: reports.data?.length, icon: FileText, to: "/app/reports" },
        ].map((s) => (
          <Link key={s.label} to={s.to} className="rounded-xl border border-slate-200 bg-white p-4 hover:border-brand-500">
            <s.icon className="h-5 w-5 text-slate-400" />
            <div className="mt-3 text-2xl font-semibold text-slate-900 tabular-nums">{s.value ?? "—"}</div>
            <div className="text-sm text-slate-500">{s.label}</div>
          </Link>
        ))}
      </div>
      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        {can("chat.use") && (
          <Card title="Recent conversations" actions={<Link to="/app/chat" className="text-xs text-brand-600">All <ArrowRight className="inline h-3 w-3" /></Link>}>
            {(convs.data || []).length === 0 ? <p className="text-sm text-slate-500">No conversations yet.</p> : (
              <ul className="-my-1">
                {convs.data!.slice(0, 6).map((c) => (
                  <li key={c.id}><Link to={`/app/chat/${c.id}`} className="flex justify-between gap-3 rounded-lg px-2 py-1.5 text-sm hover:bg-slate-50"><span className="truncate">{c.title}</span><span className="shrink-0 text-xs text-slate-400">{fmtDate(c.updated_at)}</span></Link></li>
                ))}
              </ul>
            )}
          </Card>
        )}
        <Card title="Data sources" actions={<Link to="/app/sources" className="text-xs text-brand-600">Manage <ArrowRight className="inline h-3 w-3" /></Link>}>
          {(conns.data || []).length === 0 ? <p className="text-sm text-slate-500">No data sources connected.</p> : (
            <ul className="space-y-2">
              {conns.data!.map((c) => (
                <li key={c.id} className="flex items-center justify-between text-sm">
                  <Link to={`/app/sources/${c.id}`} className="font-medium text-slate-800 hover:text-brand-700">{c.name} {c.is_demo && <Badge color="violet">demo</Badge>}</Link>
                  <span className="flex items-center gap-2 text-xs text-slate-500">{c.table_count} tables <StatusBadge status={c.status === "active" ? c.health : c.status} /></span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  );
}
