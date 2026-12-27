import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { AIKeys } from "../components/AIKeys";
import { Badge, Button, Card, Input, PageHeader, Select, Tabs, Toggle, errMsg, useToast } from "../components/ui";
import { api, fmtDate } from "../lib/api";
import { useAuth } from "../lib/auth";

export default function Settings() {
  const { can, feature } = useAuth();
  const [params, setParams] = useSearchParams();
  const requested = params.get("tab") || "profile";
  const setTab = (t: string) => setParams({ tab: t }, { replace: true });
  const tabs = [{ id: "profile", label: "Profile" }, ...(feature("personal_ai_keys") ? [{ id: "ai-keys", label: "AI keys" }] : []), { id: "security", label: "Security" }, { id: "workspace", label: "Workspace" }];
  if (can("ai.configure")) tabs.push({ id: "ai", label: "AI & research" });
  tabs.push({ id: "mailbox", label: "Dev mailbox" });
  const tab = tabs.some((t) => t.id === requested) ? requested : "profile";
  return (
    <div className="mx-auto max-w-3xl px-8 py-8">
      <PageHeader title="Settings" />
      <Tabs value={tab} onChange={setTab} tabs={tabs} />
      {tab === "profile" && <Profile />}
      {tab === "ai-keys" && <AIKeys />}
      {tab === "security" && <Security />}
      {tab === "workspace" && <Workspace />}
      {tab === "ai" && <AISettings />}
      {tab === "mailbox" && <Mailbox />}
    </div>
  );
}

function Profile() {
  const { me, refresh } = useAuth();
  const toast = useToast();
  const [name, setName] = useState(me?.user.full_name || "");
  const m = useMutation({ mutationFn: () => api.patch("/v1/auth/profile", { full_name: name }), onSuccess: () => { toast("Profile saved."); refresh(); }, onError: (e) => toast(errMsg(e), "error") });
  return (
    <Card title="Profile">
      <div className="space-y-3">
        <Input label="Full name" value={name} onChange={(e) => setName(e.target.value)} />
        <Input label="Email" value={me?.user.email || ""} disabled hint={me?.user.email_verified ? "Verified" : "Not verified"} />
        <div className="flex justify-end"><Button onClick={() => m.mutate()} loading={m.isPending}>Save</Button></div>
      </div>
    </Card>
  );
}

function Security() {
  const toast = useToast();
  const qc = useQueryClient();
  const nav = useNavigate();
  const [pw, setPw] = useState({ current_password: "", new_password: "" });
  const sessions = useQuery<any[]>({ queryKey: ["sessions"], queryFn: () => api.get("/v1/auth/sessions") });
  const change = useMutation({ mutationFn: () => api.post("/v1/auth/password/change", pw), onSuccess: () => { toast("Password changed. Other sessions were signed out."); setPw({ current_password: "", new_password: "" }); sessions.refetch(); }, onError: (e) => toast(errMsg(e), "error") });
  const revoke = useMutation({ mutationFn: (id: string) => api.del(`/v1/auth/sessions/${id}`), onSuccess: () => sessions.refetch(), onError: (e) => toast(errMsg(e), "error") });
  const all = useMutation({ mutationFn: () => api.post("/v1/auth/logout-all"), onSuccess: () => { qc.clear(); qc.setQueryData(["me"], null); nav("/login", { replace: true }); }, onError: (e) => toast(errMsg(e), "error") });
  return (
    <div className="space-y-4">
      <Card title="Change password">
        <div className="space-y-3">
          <Input label="Current password" type="password" autoComplete="current-password" value={pw.current_password} onChange={(e) => setPw({ ...pw, current_password: e.target.value })} />
          <Input label="New password" type="password" autoComplete="new-password" value={pw.new_password} onChange={(e) => setPw({ ...pw, new_password: e.target.value })} hint="At least 10 characters." />
          <div className="flex justify-end"><Button onClick={() => change.mutate()} loading={change.isPending} disabled={!pw.current_password || pw.new_password.length < 10}>Change password</Button></div>
        </div>
      </Card>
      <Card title="Active sessions" actions={<Button size="sm" variant="secondary" onClick={() => confirm("Sign out everywhere, including this browser?") && all.mutate()}>Sign out everywhere</Button>}>
        <ul className="divide-y divide-slate-100 text-sm">
          {(sessions.data || []).map((s) => (
            <li key={s.id} className="flex items-center justify-between gap-3 py-2">
              <div className="min-w-0"><div className="truncate text-slate-800">{s.user_agent || "Unknown device"} {s.current && <Badge color="green">this device</Badge>}</div><div className="text-xs text-slate-500">{s.ip} · last active {fmtDate(s.last_seen_at)}</div></div>
              {!s.current && <Button size="sm" variant="ghost" onClick={() => revoke.mutate(s.id)}>Revoke</Button>}
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}

function Workspace() {
  const { org, can, refresh } = useAuth();
  const toast = useToast();
  const nav = useNavigate();
  const qc = useQueryClient();
  const [name, setName] = useState(org?.name || "");
  const [ret, setRet] = useState<string>(org?.settings.data_retention_days ? String(org.settings.data_retention_days) : "");
  const owner = can("org.manage");
  const save = useMutation({
    mutationFn: () => api.patch("/v1/org", { name, ...(ret ? { data_retention_days: Number(ret) } : {}) }),
    onSuccess: () => { toast("Workspace saved."); refresh(); }, onError: (e) => toast(errMsg(e), "error"),
  });
  const del = useMutation({ mutationFn: () => api.del("/v1/org"), onSuccess: async () => { await qc.invalidateQueries(); nav("/onboarding"); }, onError: (e) => toast(errMsg(e), "error") });
  return (
    <div className="space-y-4">
      <Card title="Workspace">
        <div className="space-y-3">
          <Input label="Name" disabled={!owner} value={name} onChange={(e) => setName(e.target.value)} />
          <Input label="Conversation & run retention (days)" type="number" min={7} max={3650} disabled={!owner} value={ret} onChange={(e) => setRet(e.target.value)} hint="Leave blank to keep indefinitely. Older conversations, runs and traces are purged daily. Audit logs are retained." />
          {owner && <div className="flex justify-end"><Button onClick={() => save.mutate()} loading={save.isPending}>Save</Button></div>}
        </div>
      </Card>
      {owner && (
        <Card title={<span className="text-red-700">Danger zone</span>}>
          <div className="flex items-center justify-between gap-3">
            <p className="text-sm text-slate-600">Delete this workspace for all members. Its data is purged by the retention job.</p>
            <Button variant="danger" onClick={() => prompt(`Type the workspace name "${org?.name}" to confirm`) === org?.name && del.mutate()}>Delete workspace</Button>
          </div>
        </Card>
      )}
    </div>
  );
}

function AISettings() {
  const { org, refresh } = useAuth();
  const toast = useToast();
  const ai = org?.settings.ai || {};
  const [f, setF] = useState({ model_fast: ai.model_fast || "", model_smart: ai.model_smart || "", monthly_budget_usd: ai.monthly_budget_usd ?? "" });
  const [web, setWeb] = useState(!!org?.settings.web_research_enabled);
  useEffect(() => setWeb(!!org?.settings.web_research_enabled), [org]);
  const [suggest, setSuggest] = useState(!!org?.settings.suggestions_enabled);
  useEffect(() => setSuggest(!!org?.settings.suggestions_enabled), [org]);
  const save = useMutation({
    mutationFn: () => api.patch("/v1/org", { web_research_enabled: web, suggestions_enabled: suggest, ai: { model_fast: f.model_fast, model_smart: f.model_smart, monthly_budget_usd: f.monthly_budget_usd === "" ? null : Number(f.monthly_budget_usd) } }),
    onSuccess: () => { toast("AI settings saved."); refresh(); }, onError: (e) => toast(errMsg(e), "error"),
  });
  const models = org?.available_models || [];
  return (
    <div className="space-y-4">
      <Card title="Deployment models">
        <p className="mb-3 text-xs text-slate-500">Members who add their own key under <Link className="text-brand-600 underline" to="/app/settings?tab=ai-keys">AI keys</Link> always use it. These settings only apply to members without a personal key, when the server operator has configured a shared model.</p>
        {models.length === 0 ? <p className="text-sm text-slate-600">No shared model is configured on this server, so each member uses their own key.</p> : (
          <div className="space-y-3">
            <Select label="Fast model (planning, grading, titles)" value={f.model_fast} onChange={(e) => setF({ ...f, model_fast: e.target.value })}><option value="">Deployment default ({org?.model_defaults.fast})</option>{models.map((m) => <option key={m}>{m}</option>)}</Select>
            <Select label="Smart model (SQL, synthesis, reports)" value={f.model_smart} onChange={(e) => setF({ ...f, model_smart: e.target.value })}><option value="">Deployment default ({org?.model_defaults.smart})</option>{models.map((m) => <option key={m}>{m}</option>)}</Select>
          </div>
        )}
        <div className="mt-3"><Input label="Monthly AI budget override (USD)" type="number" min={0} value={f.monthly_budget_usd} onChange={(e) => setF({ ...f, monthly_budget_usd: e.target.value })} hint="Requests are refused once the month's spend reaches the lower of this and the plan budget." /></div>
      </Card>
      <Card title="Web research">
        <Toggle label="Allow the agent to search the public web" checked={web} disabled={!org?.web_research_available} onChange={setWeb} />
        <p className="mt-2 text-xs text-slate-500">{org?.web_research_available ? "Only short search queries are sent to the search provider. Internal data and document text never are." : "No search provider is configured on this deployment."}</p>
      </Card>
      <Card title="Suggested questions">
        <Toggle label="Suggest other questions with each answer" checked={suggest} onChange={setSuggest} />
        <p className="mt-2 text-xs text-slate-500">Uses one extra AI call per answer. When this is off, the AI is not asked for suggestions.</p>
      </Card>
      <div className="flex justify-end"><Button onClick={() => save.mutate()} loading={save.isPending}>Save AI settings</Button></div>
    </div>
  );
}

function Mailbox() {
  const q = useQuery<any[]>({ queryKey: ["mailbox"], queryFn: () => api.get("/v1/dev/mailbox"), retry: false });
  if (q.error) return <p className="text-sm text-slate-500">The development mailbox is only available in non-production deployments using the console mailer.</p>;
  return (
    <Card title="Emails sent to you (development only)">
      {(q.data || []).length === 0 ? <p className="text-sm text-slate-500">No emails.</p> : (
        <ul className="divide-y divide-slate-100">
          {q.data!.map((m, i) => (
            <li key={i} className="py-3">
              <div className="flex justify-between text-sm"><span className="font-medium">{m.subject}</span><span className="text-xs text-slate-500">{fmtDate(m.created_at)} · {m.status}</span></div>
              <pre className="mt-1 text-xs whitespace-pre-wrap text-slate-600">{m.body.split(/(https?:\/\/\S+)/).map((p: string, j: number) => (/^https?:\/\//.test(p) ? <a key={j} className="text-brand-600 underline" href={p.replace(/^https?:\/\/[^/]+/, "")}>{p}</a> : p))}</pre>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
