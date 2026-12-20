import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BarChart3, BookOpen, Bot, Gauge, Lock, ShieldCheck } from "lucide-react";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { Button, ErrorBox, Input, Spinner } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";

function AuthShell({ title, subtitle, children }: { title: string; subtitle?: ReactNode; children: ReactNode }) {
  return (
    <div className="flex min-h-full items-center justify-center bg-slate-50 px-4 py-12">
      <div className="w-full max-w-sm">
        <Link to="/" className="mb-8 flex items-center justify-center gap-2">
          <Gauge className="h-7 w-7 text-brand-500" />
          <span className="text-xl font-semibold text-slate-900">NexusAI</span>
        </Link>
        <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
          <h1 className="text-lg font-semibold text-slate-900">{title}</h1>
          {subtitle && <p className="mt-1 text-sm text-slate-500">{subtitle}</p>}
          <div className="mt-5">{children}</div>
        </div>
      </div>
    </div>
  );
}

export function Landing() {
  const features = [
    { icon: Bot, t: "Ask in plain language", d: "Questions become validated, read-only SQL. Every number links back to the query that produced it." },
    { icon: BookOpen, t: "Grounded in your documents", d: "Policies, contracts and reports are indexed with citations to the exact page and section." },
    { icon: BarChart3, t: "Dashboards & reports", d: "Save any answer as a live widget, or generate a multi-section report and export it." },
    { icon: ShieldCheck, t: "Governed by design", d: "Roles, source permissions, approvals for external actions and a tamper-evident audit log." },
  ];
  return (
    <div className="min-h-full bg-white">
      <header className="mx-auto flex max-w-6xl items-center justify-between px-6 py-5">
        <div className="flex items-center gap-2"><Gauge className="h-7 w-7 text-brand-500" /><span className="text-xl font-semibold">NexusAI</span></div>
        <div className="flex items-center gap-2">
          <Link to="/login"><Button variant="ghost">Sign in</Button></Link>
          <Link to="/register"><Button>Get started</Button></Link>
        </div>
      </header>
      <section className="mx-auto max-w-4xl px-6 pt-16 pb-12 text-center">
        <h1 className="text-4xl font-semibold tracking-tight text-slate-900 sm:text-5xl">Answers from your business data, with the evidence attached.</h1>
        <p className="mx-auto mt-5 max-w-2xl text-lg text-slate-600">
          NexusAI connects to your databases and documents, investigates questions with an auditable multi-step agent, and shows the SQL, sources and assumptions behind every answer.
        </p>
        <div className="mt-8 flex justify-center gap-3">
          <Link to="/register"><Button>Create a workspace with demo data</Button></Link>
          <Link to="/login"><Button variant="secondary">Sign in</Button></Link>
        </div>
      </section>
      <section className="mx-auto grid max-w-5xl gap-5 px-6 pb-20 sm:grid-cols-2">
        {features.map((f) => (
          <div key={f.t} className="rounded-xl border border-slate-200 p-5">
            <f.icon className="h-6 w-6 text-brand-500" />
            <div className="mt-3 font-medium text-slate-900">{f.t}</div>
            <p className="mt-1 text-sm text-slate-600">{f.d}</p>
          </div>
        ))}
      </section>
      <footer className="border-t border-slate-100 py-6 text-center text-xs text-slate-400"><Lock className="mr-1 inline h-3 w-3" />Analytical access is read-only. The demo dataset is entirely fictional.</footer>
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
      nav(sp.get("next") || "/app");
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
      nav(invitation ? "/app" : "/onboarding");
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
      nav("/app");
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

