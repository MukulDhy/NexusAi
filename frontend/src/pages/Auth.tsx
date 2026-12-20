import { useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { ArrowRight, BarChart3, BookOpen, Bot, CheckCircle2, Database, FileText, Gauge, Lock, ShieldCheck, Sparkles } from "lucide-react";
import { KindTile } from "../components/ConnectionForm";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { Button, ErrorBox, Input, Spinner } from "../components/ui";
import { api, safeNext } from "../lib/api";
import { useAuth } from "../lib/auth";
import { ThemeToggle } from "../lib/theme";

function AuthShell({ title, subtitle, children }: { title: string; subtitle?: ReactNode; children: ReactNode }) {
  return (
    <div className="grid min-h-full lg:grid-cols-2">
      <aside className="relative hidden overflow-hidden bg-brand-gradient p-10 text-white lg:flex lg:flex-col">
        <div className="absolute inset-0 bg-grid opacity-20" aria-hidden="true" />
        <Link to="/" className="relative flex items-center gap-2"><Gauge className="h-7 w-7" /><span className="text-xl font-semibold">NexusAI</span></Link>
        <div className="relative mt-auto max-w-md">
          <h2 className="text-3xl leading-tight font-semibold">Talk to your database. Talk to your policies. Get answers with proof.</h2>
          <ul className="mt-6 space-y-3 text-sm text-white/90">
            {["Plain-language questions become validated, read-only queries", "Every number links to the query or page it came from", "You decide which schemas, tables and documents are included"].map((t) => (
              <li key={t} className="flex gap-2"><ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" />{t}</li>
            ))}
          </ul>
        </div>
        <div className="relative mt-10 text-xs text-white/60">PostgreSQL · MySQL · SQL Server · MongoDB · PDF · Word · Excel</div>
      </aside>
      <main className="relative flex items-center justify-center bg-surface px-6 py-12">
        <div className="absolute top-4 right-4"><ThemeToggle /></div>
        <div className="w-full max-w-sm animate-fade-up">
          <Link to="/" className="mb-8 flex items-center gap-2 lg:hidden"><Gauge className="h-7 w-7 text-brand-500" /><span className="text-xl font-semibold text-slate-900">NexusAI</span></Link>
          <h1 className="text-2xl font-semibold text-slate-900">{title}</h1>
          {subtitle && <p className="mt-1 text-sm text-slate-500">{subtitle}</p>}
          <div className="mt-6">{children}</div>
        </div>
      </main>
    </div>
  );
}

const DEMO_Q = "Why did Electronics revenue fall in Q3 2026?";
const DEMO_BARS = [{ q: "Q4 25", v: 62 }, { q: "Q1 26", v: 70 }, { q: "Q2 26", v: 78 }, { q: "Q3 26", v: 48 }];

/** Illustrative product demo: a scripted, clearly labelled example conversation. */
function HeroDemo() {
  const [t, setT] = useState(0);
  useEffect(() => {
    const id = setInterval(() => setT((x) => (x >= 120 ? 0 : x + 1)), 80);
    return () => clearInterval(id);
  }, []);
  const typed = DEMO_Q.slice(0, Math.min(DEMO_Q.length, Math.floor(t * 1.2)));
  const phase = t < 40 ? 0 : t < 55 ? 1 : t < 70 ? 2 : t < 82 ? 3 : 4;
  return (
    <div className="relative rounded-2xl border border-slate-200 bg-surface p-5 shadow-2xl shadow-brand-500/10" aria-label="Example conversation (illustrative)">
      <div className="mb-4 flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full bg-red-300" /><span className="h-2.5 w-2.5 rounded-full bg-amber-300" /><span className="h-2.5 w-2.5 rounded-full bg-emerald-300" /><span className="ml-2 text-[11px] text-slate-400">Example · demo dataset</span></div>
      <div className="flex justify-end"><div className={clsx("max-w-[85%] rounded-2xl rounded-br-md bg-brand-500 px-3.5 py-2 text-sm text-white", phase === 0 && "caret")}>{typed || "\u00a0"}</div></div>
      {phase >= 1 && (
        <div className="mt-3 space-y-1 text-xs text-slate-500 animate-fade-up">
          {["Planning: revenue by quarter + supplier documents", "Querying Demo e-commerce (read-only)", "Reading Supplier Agreement — Voltline"].slice(0, phase >= 2 ? 3 : 2).map((s) => (
            <div key={s} className="flex items-center gap-1.5"><CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" />{s}</div>
          ))}
        </div>
      )}
      {phase >= 2 && (
        <pre className="mt-3 overflow-hidden rounded-lg bg-ink-900 p-2.5 text-[11px] leading-relaxed text-ink-100 animate-fade-up">{`SELECT date_trunc('quarter', o.order_date) AS quarter,
       SUM(oi.quantity * oi.unit_price) AS revenue
FROM orders o JOIN order_items oi ON ...
WHERE c.name = 'Electronics' GROUP BY 1`}</pre>
      )}
      {phase >= 3 && (
        <div className="mt-3 rounded-lg border border-slate-100 p-3 animate-fade-up">
          <div className="mb-1 text-[11px] font-medium text-slate-500">Electronics revenue by quarter (index)</div>
          <div className="flex h-24 items-end gap-3" role="img" aria-label="Bar chart: revenue rises through Q2 2026 then drops in Q3 2026">
            {DEMO_BARS.map((b, i) => (
              <div key={b.q} className="flex flex-1 flex-col items-center gap-1">
                <div className="bar-grow w-full rounded-t" style={{ height: `${b.v}%`, background: i === 3 ? "#f47230" : "#257de0", animationDelay: `${i * 80}ms` }} />
                <span className="text-[10px] text-slate-500">{b.q}</span>
              </div>
            ))}
          </div>
        </div>
      )}
      {phase >= 4 && (
        <p className="mt-3 text-sm leading-relaxed text-slate-700 animate-fade-up">
          Electronics revenue fell about 38% in Q3 2026 <span className="cite">Q1</span>, while other categories grew. The Voltline supplier stock-out in July limited headphone inventory <span className="cite">D1</span>.
        </p>
      )}
    </div>
  );
}

export function Landing() {
  const engines = [
    { k: "postgres", t: "PostgreSQL", d: "RDS, Cloud SQL, Supabase, Neon" },
    { k: "mysql", t: "MySQL", d: "MySQL 5.7+ and compatible" },
    { k: "mssql", t: "SQL Server", d: "SQL Server 2017+, Azure SQL" },
    { k: "mongodb", t: "MongoDB", d: "Self-hosted and Atlas" },
  ];
  const steps = [
    { icon: Database, t: "Connect & choose", d: "Add a database with a read-only login and pick exactly which schemas, tables and columns are included." },
    { icon: FileText, t: "Upload your policies", d: "Drop in policies, contracts and reports. They are indexed with page and section references." },
    { icon: Bot, t: "Ask anything", d: "The agent plans, queries, reads and cross-checks, then answers with charts and citations." },
  ];
  return (
    <div className="min-h-full bg-surface">
      <header className="sticky top-0 z-20 border-b border-slate-100 bg-surface/80 backdrop-blur">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
          <div className="flex items-center gap-2"><Gauge className="h-7 w-7 text-brand-500" /><span className="text-xl font-semibold">NexusAI</span></div>
          <nav className="hidden gap-6 text-sm text-slate-600 md:flex"><a href="#how" className="hover:text-slate-900">How it works</a><a href="#sources" className="hover:text-slate-900">Data sources</a><a href="#trust" className="hover:text-slate-900">Security</a></nav>
          <div className="flex items-center gap-2">
            <ThemeToggle />
            <Link to="/login"><Button variant="ghost">Sign in</Button></Link>
            <Link to="/register"><Button>Get started free</Button></Link>
          </div>
        </div>
      </header>
      <section className="relative overflow-hidden">
        <div className="absolute inset-0 bg-grid [mask-image:radial-gradient(ellipse_at_top,black,transparent_70%)]" aria-hidden="true" />
        <div className="relative mx-auto grid max-w-6xl items-center gap-12 px-6 pt-16 pb-20 lg:grid-cols-2">
          <div className="animate-fade-up">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-brand-100 bg-brand-50 px-3 py-1 text-xs font-medium text-brand-700"><Sparkles className="h-3.5 w-3.5" /> AI analyst for your business data</span>
            <h1 className="mt-5 text-5xl leading-[1.05] font-semibold tracking-tight text-slate-900 sm:text-6xl">Talk to your <span className="text-gradient">data.</span><br />Get answers with proof.</h1>
            <p className="mt-5 max-w-xl text-lg text-slate-600">Ask your databases and your company policies anything in plain language. NexusAI runs safe, read-only queries, reads your documents, and shows the SQL and sources behind every number.</p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Link to="/register"><Button className="px-5 py-2.5 text-base">Start with demo data <ArrowRight className="h-4 w-4" /></Button></Link>
              <Link to="/login"><Button variant="secondary" className="px-5 py-2.5 text-base">Sign in</Button></Link>
            </div>
            <div className="mt-6 flex flex-wrap gap-x-5 gap-y-2 text-sm text-slate-500">
              {["Read-only by design", "You choose what's included", "Every answer cited"].map((t) => <span key={t} className="flex items-center gap-1.5"><CheckCircle2 className="h-4 w-4 text-emerald-500" />{t}</span>)}
            </div>
          </div>
          <div className="animate-fade-up" style={{ animationDelay: "120ms" }}><HeroDemo /></div>
        </div>
      </section>

      <section id="how" className="border-t border-slate-100 bg-slate-50/60 py-20">
        <div className="mx-auto max-w-6xl px-6">
          <h2 className="text-center text-3xl font-semibold text-slate-900">From question to evidence in seconds</h2>
          <div className="mt-10 grid gap-5 md:grid-cols-3">
            {steps.map((s, i) => (
              <div key={s.t} className="card-hover rounded-2xl border border-slate-200 bg-surface p-6">
                <div className="flex items-center gap-3"><span className="flex h-10 w-10 items-center justify-center rounded-xl bg-brand-50 text-brand-600"><s.icon className="h-5 w-5" /></span><span className="text-xs font-semibold text-slate-400">STEP {i + 1}</span></div>
                <div className="mt-4 font-semibold text-slate-900">{s.t}</div>
                <p className="mt-1 text-sm text-slate-600">{s.d}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      <section id="sources" className="py-20">
        <div className="mx-auto grid max-w-6xl gap-12 px-6 lg:grid-cols-2">
          <div>
            <h2 className="text-3xl font-semibold text-slate-900">Talk to your database</h2>
            <p className="mt-3 text-slate-600">Connect the databases you already run. Choose the schemas and tables NexusAI may see, hide sensitive columns, and limit sources by role.</p>
            <div className="mt-6 grid gap-3 sm:grid-cols-2">
              {engines.map((e) => (
                <div key={e.k} className="card-hover flex items-center gap-3 rounded-xl border border-slate-200 p-4">
                  <KindTile kind={e.k} />
                  <div><div className="font-medium text-slate-900">{e.t}</div><div className="text-xs text-slate-500">{e.d}</div></div>
                </div>
              ))}
            </div>
          </div>
          <div>
            <h2 className="text-3xl font-semibold text-slate-900">Talk to your organization</h2>
            <p className="mt-3 text-slate-600">Upload policies, contracts, handbooks and reports. NexusAI combines them with live data, so "why" questions get both the numbers and the reasons.</p>
            <div className="mt-6 space-y-3">
              {[{ t: "Refund and Returns Policy.pdf", d: "Section 3 · Refund method and timing" }, { t: "Supplier Agreement — Voltline.docx", d: "Clause 7 · Stock-out remedies" }, { t: "Business Review H1 2026.md", d: "Recommendations" }].map((d) => (
                <div key={d.t} className="flex items-center gap-3 rounded-xl border border-slate-200 p-3">
                  <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-slate-100 text-slate-500"><FileText className="h-4 w-4" /></span>
                  <div className="min-w-0 flex-1"><div className="truncate text-sm font-medium text-slate-800">{d.t}</div><div className="text-xs text-slate-500">{d.d}</div></div>
                  <span className="cite">D</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>

      <section id="trust" className="border-t border-slate-100 bg-ink-900 py-20 text-white">
        <div className="mx-auto max-w-6xl px-6">
          <h2 className="text-3xl font-semibold">Governed from day one</h2>
          <div className="mt-8 grid gap-5 md:grid-cols-4">
            {[
              { icon: Lock, t: "Read-only access", d: "Every query is validated and runs read-only with timeouts and row limits." },
              { icon: ShieldCheck, t: "You decide the scope", d: "Include schemas, tables, columns and documents per role." },
              { icon: BarChart3, t: "No made-up numbers", d: "Figures come from executed queries; unsupported claims are flagged." },
              { icon: BookOpen, t: "Audit everything", d: "Tamper-evident audit log and approvals for external actions." },
            ].map((f) => (
              <div key={f.t} className="rounded-2xl border border-white/10 bg-white/5 p-5">
                <f.icon className="h-5 w-5 text-white/80" />
                <div className="mt-3 font-medium">{f.t}</div>
                <p className="mt-1 text-sm text-white/70">{f.d}</p>
              </div>
            ))}
          </div>
          <div className="mt-12 flex flex-col items-center justify-between gap-4 rounded-2xl bg-brand-gradient p-8 md:flex-row">
            <div><div className="text-2xl font-semibold">Ask your first question in two minutes</div><div className="text-white/80">Create a workspace with a demo company, or connect your own database.</div></div>
            <Link to="/register"><Button variant="secondary" className="px-5 py-2.5 text-base">Get started free <ArrowRight className="h-4 w-4" /></Button></Link>
          </div>
        </div>
      </section>
      <footer className="py-6 text-center text-xs text-slate-400"><Lock className="mr-1 inline h-3 w-3" />Analytical access is read-only. The demo company and its data are entirely fictional.</footer>
    </div>
  );
}

export function Login() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const qc = useQueryClient();
  const nav = useNavigate();
  const [sp] = useSearchParams();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      await api.post("/v1/auth/login", { email, password });
      await qc.invalidateQueries();
      nav(safeNext(sp.get("next")) || "/app", { replace: true });
    } catch (e) {
      setErr(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <AuthShell title="Sign in" subtitle={<>New to NexusAI? <Link className="text-brand-600" to="/register">Create an account</Link></>}>
      <form onSubmit={submit} className="space-y-4">
        <ErrorBox error={err} />
        <Input label="Email" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        <Input label="Password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        <Button className="w-full" loading={busy}>Sign in</Button>
        <div className="text-center text-sm"><Link to="/forgot-password" className="text-slate-500 hover:text-slate-700">Forgot your password?</Link></div>
      </form>
    </AuthShell>
  );
}

export function Register() {
  const [sp] = useSearchParams();
  const invitation = sp.get("invitation") || undefined;
  const [form, setForm] = useState({ full_name: "", email: sp.get("email") || "", password: "" });
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const qc = useQueryClient();
  const nav = useNavigate();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      await api.post("/v1/auth/register", { ...form, invitation_token: invitation });
      await qc.invalidateQueries();
      nav(invitation ? "/app" : "/onboarding", { replace: true });
    } catch (e) {
      setErr(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <AuthShell title="Create your account" subtitle={<>Already have one? <Link className="text-brand-600" to="/login">Sign in</Link></>}>
      <form onSubmit={submit} className="space-y-4">
        <ErrorBox error={err} />
        <Input label="Full name" required autoComplete="name" value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} />
        <Input label="Work email" type="email" required autoComplete="email" value={form.email} readOnly={!!invitation && !!sp.get("email")} onChange={(e) => setForm({ ...form, email: e.target.value })} />
        <Input label="Password" type="password" required autoComplete="new-password" minLength={10} hint="At least 10 characters; avoid common passwords." value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
        <Button className="w-full" loading={busy}>Create account</Button>
      </form>
    </AuthShell>
  );
}

export function ForgotPassword() {
  const [email, setEmail] = useState("");
  const [done, setDone] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await api.post("/v1/auth/password/forgot", { email });
      setDone(true);
    } catch (e) {
      setErr(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <AuthShell title="Reset your password">
      {done ? (
        <p className="text-sm text-slate-600">If an account exists for <b>{email}</b>, we've sent a reset link. It expires in one hour.</p>
      ) : (
        <form onSubmit={submit} className="space-y-4">
          <ErrorBox error={err} />
          <Input label="Email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
          <Button className="w-full" loading={busy}>Send reset link</Button>
        </form>
      )}
      <div className="mt-4 text-center text-sm"><Link to="/login" className="text-brand-600">Back to sign in</Link></div>
    </AuthShell>
  );
}

export function ResetPassword() {
  const [sp] = useSearchParams();
  const [password, setPassword] = useState("");
  const [done, setDone] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      await api.post("/v1/auth/password/reset", { token: sp.get("token") || "", password });
      setDone(true);
    } catch (e) {
      setErr(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <AuthShell title="Choose a new password">
      {done ? (
        <p className="text-sm text-slate-600">Your password was changed and all sessions were signed out. <Link className="text-brand-600" to="/login">Sign in</Link></p>
      ) : (
        <form onSubmit={submit} className="space-y-4">
          <ErrorBox error={err} />
          <Input label="New password" type="password" autoComplete="new-password" required minLength={10} value={password} onChange={(e) => setPassword(e.target.value)} />
          <Button className="w-full" loading={busy}>Set password</Button>
        </form>
      )}
    </AuthShell>
  );
}

export function VerifyEmail() {
  const [sp] = useSearchParams();
  const [state, setState] = useState<"working" | "ok" | "error">("working");
  const [err, setErr] = useState<unknown>(null);
  const qc = useQueryClient();
  useEffect(() => {
    api.post("/v1/auth/verify-email/confirm", { token: sp.get("token") || "" })
      .then(() => { setState("ok"); qc.invalidateQueries({ queryKey: ["me"] }); })
      .catch((e) => { setErr(e); setState("error"); });
  }, [sp, qc]);
  return (
    <AuthShell title="Email verification">
      {state === "working" && <Spinner label="Verifying…" />}
      {state === "ok" && <p className="text-sm text-slate-600">Your email is verified. <Link className="text-brand-600" to="/app">Continue</Link></p>}
      {state === "error" && <ErrorBox error={err} />}
    </AuthShell>
  );
}

export function AcceptInvite() {
  const [sp] = useSearchParams();
  const token = sp.get("token") || "";
  const { me } = useAuth();
  const qc = useQueryClient();
  const nav = useNavigate();
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const prev = useQuery<any>({ queryKey: ["invite", token], queryFn: () => api.get(`/v1/invitations/preview?token=${encodeURIComponent(token)}`), retry: false });
  const accept = async () => {
    setBusy(true);
    try {
      await api.post("/v1/invitations/accept", { token });
      await qc.invalidateQueries();
      nav("/app", { replace: true });
    } catch (e) {
      setErr(e);
    } finally {
      setBusy(false);
    }
  };
  if (prev.isLoading) return <AuthShell title="Invitation"><Spinner /></AuthShell>;
  if (prev.error) return <AuthShell title="Invitation"><ErrorBox error={prev.error} /></AuthShell>;
  const inv = prev.data;
  return (
    <AuthShell title={`Join ${inv.org_name}`} subtitle={<>You've been invited as <b className="capitalize">{inv.role}</b> ({inv.email}).</>}>
      <ErrorBox error={err} />
      {me ? (
        me.user.email === inv.email ? (
          <Button className="mt-2 w-full" onClick={accept} loading={busy}>Accept invitation</Button>
        ) : (
          <p className="text-sm text-slate-600">You're signed in as {me.user.email}. Sign out and sign in as {inv.email} to accept.</p>
        )
      ) : inv.has_account ? (
        <Link to={`/login?next=${encodeURIComponent(`/invite?token=${token}`)}`}><Button className="w-full">Sign in to accept</Button></Link>
      ) : (
        <Link to={`/register?invitation=${encodeURIComponent(token)}&email=${encodeURIComponent(inv.email)}`}><Button className="w-full">Create account & join</Button></Link>
      )}
    </AuthShell>
  );
}

