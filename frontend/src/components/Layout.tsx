import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import {
  Activity, Bell, BookOpen, Bot, ChevronsUpDown, ClipboardCheck, Database, FileText, Gauge, Globe, Home, LayoutDashboard,
  ListChecks, LogOut, Receipt, ScrollText, Settings, ShieldCheck, SlidersHorizontal, Sparkles, Terminal, Timer, Users,
} from "lucide-react";
import { Suspense, useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useNavigate } from "react-router";
import { api, fmtDate } from "../lib/api";
import { useAuth } from "../lib/auth";
import { devlog, useDevlog } from "../lib/devlog";
import { ThemeToggle } from "../lib/theme";
import { DevPanel } from "./DevPanel";
import { Badge, Spinner, useToast } from "./ui";

type Item = { to: string; label: string; icon: any; perm?: string; feature?: string; end?: boolean };
// Items follow the feature switches (backend/config/features.json): turning a module on brings its entry back.
const NAV: { title?: string; items: Item[] }[] = [
  { items: [
    { to: "/app", label: "Home", icon: Home, end: true },
    { to: "/app/chat", label: "Ask NexusAI", icon: Bot, perm: "chat.use", feature: "chat" },
    { to: "/app/research", label: "Research", icon: Globe, perm: "research.use", feature: "research" },
  ] },
  { title: "Knowledge", items: [
    { to: "/app/sources", label: "Data sources", icon: Database, perm: "content.view" },
    { to: "/app/documents", label: "Documents", icon: BookOpen, perm: "content.view", feature: "documents" },
  ] },
  { title: "Insights", items: [
    { to: "/app/dashboards", label: "Dashboards", icon: LayoutDashboard, perm: "content.view", feature: "dashboards" },
    { to: "/app/reports", label: "Reports", icon: FileText, perm: "content.view", feature: "reports" },
    { to: "/app/automations", label: "Automations", icon: Timer, perm: "content.view", feature: "automations" },
  ] },
  { title: "Workspace", items: [
    { to: "/app/approvals", label: "Approvals", icon: ClipboardCheck, perm: "content.view", feature: "approvals" },
    { to: "/app/jobs", label: "Jobs", icon: ListChecks, perm: "jobs.view", feature: "automations" },
    { to: "/app/team", label: "Team", icon: Users, perm: "content.view", feature: "team_invites" },
    { to: "/app/billing", label: "Usage & billing", icon: Receipt, perm: "content.view", feature: "billing" },
    { to: "/app/audit", label: "Audit log", icon: ScrollText, perm: "audit.view", feature: "audit_log" },
    { to: "/app/admin", label: "Monitoring", icon: Activity, perm: "audit.view", feature: "audit_log" },
    { to: "/app/admin-console", label: "Admin console", icon: SlidersHorizontal, perm: "features.manage" },
    { to: "/app/settings", label: "Settings", icon: Settings },
  ] },
];

function WorkspaceSwitcher() {
  const { me, org } = useAuth();
  const [open, setOpen] = useState(false);
  const qc = useQueryClient();
  const nav = useNavigate();
  const toast = useToast();
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const h = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, []);
  const sw = useMutation({
    mutationFn: (id: string) => api.post("/v1/orgs/switch", { org_id: id }),
    onSuccess: async () => {
      setOpen(false);
      // Drop every workspace-scoped cache but keep the session so the shell does not unmount.
      qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "me" && q.queryKey[0] !== "org" });
      await qc.invalidateQueries({ queryKey: ["me"] });
      nav("/app");
    },
    onError: (e: any) => toast(e.message, "error"),
  });
  return (
    <div className="relative" ref={ref}>
      <button onClick={() => setOpen(!open)} className="flex w-full items-center gap-2 rounded-lg border border-slate-200 bg-surface px-2.5 py-2 text-left hover:bg-slate-50" aria-haspopup="listbox" aria-expanded={open}>
        <div className="flex h-7 w-7 items-center justify-center rounded-md bg-brand-gradient text-xs font-bold text-white">{org?.name?.[0]?.toUpperCase() || "N"}</div>
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-medium text-slate-900">{org?.name || "Workspace"}</div>
          <div className="text-xs text-slate-500 capitalize">{org?.role} · {org?.plan}</div>
        </div>
        <ChevronsUpDown className="h-4 w-4 text-slate-400" />
      </button>
      {open && (
        <div className="absolute z-30 mt-1 w-full rounded-lg border border-slate-200 bg-surface py-1 shadow-lg" role="listbox">
          {me?.organizations.map((o) => (
            <button key={o.id} role="option" aria-selected={o.id === me.active_org_id} onClick={() => sw.mutate(o.id)}
              className={clsx("block w-full px-3 py-2 text-left text-sm hover:bg-slate-50", o.id === me.active_org_id && "font-medium text-brand-700")}>
              {o.name} <span className="text-xs text-slate-400 capitalize">· {o.role}</span>
            </button>
          ))}
          <div className="my-1 border-t border-slate-100" />
          <Link to="/onboarding" className="block px-3 py-2 text-sm text-slate-600 hover:bg-slate-50">+ New workspace</Link>
        </div>
      )}
    </div>
  );
}

function Notifications() {
  const [open, setOpen] = useState(false);
  const qc = useQueryClient();
  const nav = useNavigate();
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    const k = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", h);
    document.addEventListener("keydown", k);
    return () => { document.removeEventListener("mousedown", h); document.removeEventListener("keydown", k); };
  }, [open]);
  const q = useQuery<any[]>({ queryKey: ["notifications"], queryFn: () => api.get("/v1/notifications"), refetchInterval: 30_000 });
  const unread = (q.data || []).filter((n) => !n.read).length;
  const readAll = useMutation({ mutationFn: () => api.post("/v1/notifications/read-all"), onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }) });
  const openOne = async (n: any) => {
    if (!n.read) await api.post(`/v1/notifications/${n.id}/read`).catch(() => {});
    qc.invalidateQueries({ queryKey: ["notifications"] });
    setOpen(false);
    if (n.link) nav(n.link.startsWith("http") ? new URL(n.link).pathname : n.link);
  };
  return (
    <div className="relative" ref={ref}>
      <button onClick={() => setOpen(!open)} aria-expanded={open} className="relative rounded-lg p-2 text-slate-500 hover:bg-slate-100" aria-label={`Notifications${unread ? `, ${unread} unread` : ""}`}>
        <Bell className="h-5 w-5" />
        {unread > 0 && <span className="absolute top-1 right-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-red-600 px-1 text-[10px] font-semibold text-white">{unread}</span>}
      </button>
      {open && (
        <div className="absolute right-0 z-30 mt-1 w-80 rounded-xl border border-slate-200 bg-surface shadow-lg">
          <div className="flex items-center justify-between border-b border-slate-100 px-3 py-2">
            <span className="text-sm font-medium">Notifications</span>
            {unread > 0 && <button className="text-xs text-brand-600" onClick={() => readAll.mutate()}>Mark all read</button>}
          </div>
          <div className="max-h-96 overflow-auto">
            {(q.data || []).length === 0 && <div className="p-4 text-sm text-slate-500">You're all caught up.</div>}
            {(q.data || []).map((n) => (
              <button key={n.id} onClick={() => openOne(n)} className={clsx("block w-full border-b border-slate-50 px-3 py-2.5 text-left hover:bg-slate-50", !n.read && "bg-brand-50/40")}>
                <div className="text-sm font-medium text-slate-800">{n.title}</div>
                {n.body && <div className="line-clamp-2 text-xs text-slate-500">{n.body}</div>}
                <div className="mt-0.5 text-[11px] text-slate-400">{fmtDate(n.created_at)}</div>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

export default function Layout() {
  const { me, org, can, feature } = useAuth();
  const qc = useQueryClient();
  const nav = useNavigate();
  const dev = useDevlog().open;
  const devAllowed = feature("developer_panel") && can("ai.configure");
  const pending = useQuery<any[]>({ queryKey: ["approvals", "pending"], queryFn: () => api.get("/v1/approvals?status=pending"), refetchInterval: 60_000, enabled: can("content.view") && feature("approvals") });
  const logout = async () => {
    await api.post("/v1/auth/logout").catch(() => {});
    // Tell the app first: clearing the cache alone leaves the old user on screen, and /login then sends them back.
    qc.setQueryData(["me"], null);
    qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "me" });
    devlog.reset(); // the next person to sign in on this tab must not see these calls
    nav("/login", { replace: true });
  };
  return (
    <div className="flex h-full">
      <aside className="flex w-60 shrink-0 flex-col border-r border-slate-200 bg-slate-50/80">
        <Link to="/app" className="flex items-center gap-2.5 px-4 py-4">
          <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-brand-gradient text-white shadow-md shadow-brand-500/20"><Gauge className="h-4.5 w-4.5" /></span>
          <span className="text-lg font-semibold tracking-tight text-slate-900">Nexus<span className="text-gradient">AI</span></span>
        </Link>
        <div className="px-3"><WorkspaceSwitcher /></div>
        <nav className="mt-3 flex-1 overflow-y-auto px-3 pb-4" aria-label="Main">
          {NAV.map((g, i) => {
            const items = g.items.filter((it) => (!it.perm || can(it.perm)) && (!it.feature || feature(it.feature)));
            if (!items.length) return null;
            return (
              <div key={i} className="mt-3">
                {g.title && <div className="px-2 pb-1 text-[11px] font-semibold tracking-wider text-slate-400 uppercase">{g.title}</div>}
                {items.map((it) => (
                  <NavLink key={it.to} to={it.to} end={it.end}
                    className={({ isActive }) => clsx("relative flex items-center gap-2.5 rounded-lg px-2 py-1.5 text-sm transition-colors", isActive ? "bg-surface font-medium text-brand-700 shadow-sm ring-1 ring-slate-200 before:absolute before:top-1.5 before:bottom-1.5 before:-left-3 before:w-1 before:rounded-r before:bg-brand-500" : "text-slate-600 hover:bg-surface hover:text-slate-900")}>
                    <it.icon className="h-4 w-4" />
                    <span className="flex-1">{it.label}</span>
                    {it.to === "/app/approvals" && (pending.data?.length || 0) > 0 && <Badge color="amber">{pending.data!.length}</Badge>}
                  </NavLink>
                ))}
              </div>
            );
          })}
        </nav>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center justify-end gap-2 border-b border-slate-200 bg-surface/90 px-5 backdrop-blur">
          {can("chat.use") && feature("chat") && (
            <Link to="/app/chat" className="mr-auto inline-flex items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-1.5 text-sm text-slate-500 transition hover:border-brand-500 hover:bg-surface hover:text-slate-800">
              <Sparkles className="h-4 w-4 text-brand-500" /> Ask anything about your data or documents…
            </Link>
          )}
          {!org?.ai_enabled && feature("personal_ai_keys") && <Link to="/app/settings?tab=ai-keys" title="Add your own API key to turn on AI answers"><Badge color="amber">Add your AI key</Badge></Link>}
          {me?.user.is_platform_admin && <Badge color="violet"><ShieldCheck className="h-3 w-3" /> Platform admin</Badge>}
          {devAllowed && <button onClick={() => devlog.toggle()} aria-pressed={dev} title="Prompts, SQL, results and API calls" className={clsx("inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs", dev ? "border-brand-500 bg-brand-50 font-medium text-brand-700" : "border-slate-200 text-slate-600 hover:bg-slate-100")}><Terminal className="h-3.5 w-3.5" /> Developer</button>}
          <ThemeToggle />
          <Notifications />
          <div className="mx-1 h-6 w-px bg-slate-200" />
          <Link to="/app/settings" className="flex items-center gap-2 rounded-lg px-1.5 py-1 text-sm text-slate-700 hover:bg-slate-100 hover:text-slate-900">
            <span className="flex h-7 w-7 items-center justify-center rounded-full bg-brand-100 text-xs font-semibold text-brand-700" aria-hidden="true">{me?.user.full_name?.split(" ").map((w) => w[0]).slice(0, 2).join("").toUpperCase()}</span>
            <span className="hidden sm:inline">{me?.user.full_name}</span>
          </Link>
          <button onClick={logout} className="rounded-lg p-2 text-slate-500 hover:bg-slate-100" aria-label="Sign out" title="Sign out"><LogOut className="h-4 w-4" /></button>
        </header>
        {me && !me.user.email_verified && <VerifyBanner />}
        <main className="min-h-0 flex-1 overflow-y-auto">
          <Suspense fallback={<Spinner />}><Outlet /></Suspense>
        </main>
      </div>
      {dev && devAllowed && <DevPanel />}
    </div>
  );
}

function VerifyBanner() {
  const toast = useToast();
  const m = useMutation({ mutationFn: () => api.post("/v1/auth/verify-email/request"), onSuccess: () => toast("Verification email sent."), onError: (e: any) => toast(e.message, "error") });
  return (
    <div className="flex items-center justify-between border-b border-amber-200 bg-amber-50 px-5 py-2 text-sm text-amber-900">
      <span>Please verify your email address.</span>
      <button className="font-medium underline" onClick={() => m.mutate()} disabled={m.isPending}>Resend verification email</button>
    </div>
  );
}
