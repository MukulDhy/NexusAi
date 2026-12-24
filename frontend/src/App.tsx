import { lazy, Suspense, type ReactNode } from "react";
import { Navigate, Route, Routes, useLocation, useSearchParams } from "react-router";
import Layout from "./components/Layout";
import { Spinner } from "./components/ui";
import { useAuth } from "./lib/auth";
import { safeNext } from "./lib/api";
import { ForgotPassword, Login, Register, ResetPassword, VerifyEmail } from "./pages/Auth";

// Chat-only build: the other pages stay in src/pages but are not routed.
const Onboarding = lazy(() => import("./pages/Onboarding"));
const Chat = lazy(() => import("./pages/Chat"));
const Settings = lazy(() => import("./pages/Settings"));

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
        <Route path="/" element={<Navigate to="/app/chat" replace />} />
        <Route path="/login" element={<PublicOnly><Login /></PublicOnly>} />
        <Route path="/register" element={<PublicOnly><Register /></PublicOnly>} />
        <Route path="/forgot-password" element={<ForgotPassword />} />
        <Route path="/reset-password" element={<ResetPassword />} />
        <Route path="/verify-email" element={<VerifyEmail />} />
        <Route path="/onboarding" element={<RequireAuth needOrg={false}><Onboarding /></RequireAuth>} />
        <Route path="/app" element={<RequireAuth><Layout /></RequireAuth>}>
          <Route path="chat/:id?" element={<Gate feature="chat"><Chat /></Gate>} />
          <Route path="settings" element={<Settings />} />
          <Route path="*" element={<Navigate to="/app/chat" replace />} />
          <Route index element={<Navigate to="chat" replace />} />
        </Route>
        <Route path="*" element={<div className="p-10 text-center text-slate-500">Page not found. <a className="text-brand-600 underline" href="/">Go home</a></div>} />
      </Routes>
    </Suspense>
  );
}
