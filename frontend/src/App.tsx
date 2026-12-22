import { lazy, Suspense, type ReactNode } from "react";
import { Navigate, Route, Routes, useLocation, useSearchParams } from "react-router";
import Layout from "./components/Layout";
import { Spinner } from "./components/ui";
import { useAuth } from "./lib/auth";
import { safeNext } from "./lib/api";
import { AcceptInvite, ForgotPassword, Landing, Login, Register, ResetPassword, VerifyEmail } from "./pages/Auth";

const Onboarding = lazy(() => import("./pages/Onboarding"));
const Home = lazy(() => import("./pages/Home"));
const Chat = lazy(() => import("./pages/Chat"));
const Sources = lazy(() => import("./pages/Sources"));
const SourceDetail = lazy(() => import("./pages/SourceDetail"));
const Documents = lazy(() => import("./pages/Documents"));
const DocumentView = lazy(() => import("./pages/DocumentView"));
const Dashboards = lazy(() => import("./pages/Dashboards"));
const DashboardView = lazy(() => import("./pages/DashboardView"));
const Reports = lazy(() => import("./pages/Reports"));
const ReportView = lazy(() => import("./pages/ReportView"));
const Research = lazy(() => import("./pages/Research"));
const Automations = lazy(() => import("./pages/Automations"));
const Jobs = lazy(() => import("./pages/Jobs"));
const Approvals = lazy(() => import("./pages/Approvals"));
const Team = lazy(() => import("./pages/Team"));
const Billing = lazy(() => import("./pages/Billing"));
const Audit = lazy(() => import("./pages/Audit"));
const Settings = lazy(() => import("./pages/Settings"));
const Admin = lazy(() => import("./pages/Admin"));
const AdminConsole = lazy(() => import("./pages/AdminConsole"));

function RequireAuth({ children, needOrg = true }: { children: ReactNode; needOrg?: boolean }) {
  const { me, loading } = useAuth();
  const loc = useLocation();
  // Pages that don't need a workspace (onboarding) must stay mounted while one loads, or they lose their step.
  if (loading && (needOrg || !me)) return <Spinner />;
  if (!me) return <Navigate to={`/login?next=${encodeURIComponent(loc.pathname + loc.search)}`} replace />;
  if (needOrg && !me.active_org_id) return <Navigate to="/onboarding" replace />;
  return <>{children}</>;
}

/** Shows a panel instead of a page whose feature an administrator has switched off. */
function Gate({ feature, children }: { feature: string; children: ReactNode }) {
  const { feature: on } = useAuth();
  if (on(feature)) return <>{children}</>;
  return (
    <div className="mx-auto max-w-lg px-8 py-20 text-center">
      <h1 className="text-xl font-semibold text-slate-900">Feature disabled by your administrator</h1>
      <p className="mt-2 text-sm text-slate-500">This part of NexusAI has been switched off for your workspace. Ask a workspace admin if you need it.</p>
      <a href="/app" className="mt-4 inline-block text-sm text-brand-600 underline">Back to home</a>
    </div>
  );
}

function PublicOnly({ children }: { children: ReactNode }) {
  const { me, loading } = useAuth();
  const [sp] = useSearchParams();
  if (loading) return <Spinner />;
  if (me) {
    const next = safeNext(sp.get("next"));
    return <Navigate to={me.active_org_id ? next || "/app" : "/onboarding"} replace />;
  }
  return <>{children}</>;
}

export default function App() {
  return (
    <Suspense fallback={<Spinner />}>
      <Routes>
        <Route path="/" element={<PublicOnly><Landing /></PublicOnly>} />
        <Route path="/login" element={<PublicOnly><Login /></PublicOnly>} />
        <Route path="/register" element={<PublicOnly><Register /></PublicOnly>} />
        <Route path="/forgot-password" element={<ForgotPassword />} />
        <Route path="/reset-password" element={<ResetPassword />} />
        <Route path="/verify-email" element={<VerifyEmail />} />
        <Route path="/invite" element={<AcceptInvite />} />
        <Route path="/onboarding" element={<RequireAuth needOrg={false}><Onboarding /></RequireAuth>} />
        <Route path="/app" element={<RequireAuth><Layout /></RequireAuth>}>
          <Route index element={<Home />} />
          <Route path="chat/:id?" element={<Gate feature="chat"><Chat /></Gate>} />
          <Route path="sources" element={<Sources />} />
          <Route path="sources/:id" element={<SourceDetail />} />
          <Route path="documents" element={<Gate feature="documents"><Documents /></Gate>} />
          <Route path="documents/:id" element={<Gate feature="documents"><DocumentView /></Gate>} />
          <Route path="dashboards" element={<Gate feature="dashboards"><Dashboards /></Gate>} />
          <Route path="dashboards/:id" element={<Gate feature="dashboards"><DashboardView /></Gate>} />
          <Route path="reports" element={<Gate feature="reports"><Reports /></Gate>} />
          <Route path="reports/:id" element={<Gate feature="reports"><ReportView /></Gate>} />
          <Route path="research" element={<Gate feature="research"><Research /></Gate>} />
          <Route path="automations" element={<Gate feature="automations"><Automations /></Gate>} />
          <Route path="jobs" element={<Jobs />} />
          <Route path="approvals" element={<Gate feature="approvals"><Approvals /></Gate>} />
          <Route path="team" element={<Team />} />
          <Route path="billing" element={<Gate feature="billing"><Billing /></Gate>} />
          <Route path="audit" element={<Gate feature="audit_log"><Audit /></Gate>} />
          <Route path="settings" element={<Settings />} />
          <Route path="admin" element={<Admin />} />
          <Route path="admin-console" element={<AdminConsole />} />
        </Route>
        <Route path="*" element={<div className="p-10 text-center text-slate-500">Page not found. <a className="text-brand-600 underline" href="/">Go home</a></div>} />
      </Routes>
    </Suspense>
  );
}
