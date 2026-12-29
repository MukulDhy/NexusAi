import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, ExternalLink, KeyRound, Trash2 } from "lucide-react";
import { useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Badge, Button, Card, Input, SkeletonRows, errMsg, useToast } from "./ui";

type Provider = { provider: string; label: string; needs_key: boolean; base_url: string; custom_base_url: boolean; fast: string; smart: string; key_url: string };
type SavedKey = { id: string; provider: string; label: string; key_hint: string; base_url: string; model_fast: string; model_smart: string; is_active: boolean; updated_at: string };

const BLURB: Record<string, string> = {
  anthropic: "Claude models from Anthropic.",
  openai: "GPT models from OpenAI.",
  gemini: "Gemini models from Google AI Studio.",
  groq: "Open models such as GPT-OSS, served very fast. Low plans allow few tokens per minute.",
  openrouter: "One key for hundreds of models from many providers.",
  ollama: "Open models running on your own machine or server. No key needed.",
};

export function AIKeys() {
  const providers = useQuery<Provider[]>({ queryKey: ["ai-providers"], queryFn: () => api.get("/v1/me/ai-keys/providers") });
  const keys = useQuery<SavedKey[]>({ queryKey: ["ai-keys"], queryFn: () => api.get("/v1/me/ai-keys") });
  const [open, setOpen] = useState<string | null>(null);
  if (providers.isLoading || keys.isLoading) return <Card><SkeletonRows rows={5} /></Card>;
  const byProvider = Object.fromEntries((keys.data || []).map((k) => [k.provider, k]));
  const active = (keys.data || []).find((k) => k.is_active);
  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-brand-100 bg-brand-50/60 p-4 text-sm text-slate-700">
        <div className="flex items-center gap-2 font-medium text-slate-900"><KeyRound className="h-4 w-4 text-brand-600" /> Your personal AI keys</div>
        <p className="mt-1">Keys you add here belong only to you. They power your own questions, reports and dashboards in every workspace you belong to. Other members can't see or use them. Keys are encrypted and never shown again after saving.</p>
        <p className="mt-2 text-xs text-slate-500">{active ? <>Currently using <b>{active.label}</b>: {active.model_smart || active.model_fast}.</> : "No key is active yet. Add one below to turn on AI answers."}</p>
      </div>
      {(providers.data || []).map((p) => (
        <ProviderCard key={p.provider} p={p} saved={byProvider[p.provider]} open={open === p.provider} onToggle={() => setOpen(open === p.provider ? null : p.provider)} />
      ))}
    </div>
  );
}

function ProviderCard({ p, saved, open, onToggle }: { p: Provider; saved?: SavedKey; open: boolean; onToggle: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const { refresh } = useAuth();
  const done = () => { qc.invalidateQueries({ queryKey: ["ai-keys"] }); refresh(); };
  const activate = useMutation({ mutationFn: (v: boolean) => api.patch(`/v1/me/ai-keys/${saved!.id}`, { is_active: v }), onSuccess: done, onError: (e) => toast(errMsg(e), "error") });
  const remove = useMutation({ mutationFn: () => api.del(`/v1/me/ai-keys/${saved!.id}`), onSuccess: () => { toast(`${p.label} key removed.`); done(); }, onError: (e) => toast(errMsg(e), "error") });
  return (
    <Card>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2 font-medium text-slate-900">
            {p.label}
            {saved?.is_active && <Badge color="green"><CheckCircle2 className="mr-1 inline h-3 w-3" />In use</Badge>}
            {saved && !saved.is_active && <Badge>Saved</Badge>}
          </div>
          <p className="text-sm text-slate-500">{BLURB[p.provider]}</p>
          {saved && <p className="mt-1 text-xs text-slate-500">{saved.key_hint && <>Key {saved.key_hint} · </>}{saved.base_url && <>{saved.base_url} · </>}Fast: {saved.model_fast || "—"} · Smart: {saved.model_smart || "—"}</p>}
        </div>
        <div className="flex items-center gap-2">
          {saved && !saved.is_active && <Button size="sm" variant="secondary" loading={activate.isPending} onClick={() => activate.mutate(true)}>Use this</Button>}
          {saved?.is_active && <Button size="sm" variant="ghost" loading={activate.isPending} onClick={() => activate.mutate(false)}>Stop using</Button>}
          {saved && <Button size="sm" variant="ghost" aria-label={`Remove ${p.label} key`} onClick={() => confirm(`Remove your ${p.label} key?`) && remove.mutate()}><Trash2 className="h-4 w-4" /></Button>}
          <Button size="sm" variant={saved ? "secondary" : "primary"} onClick={onToggle}>{open ? "Close" : saved ? "Change" : p.needs_key ? "Add key" : "Set up"}</Button>
        </div>
      </div>
      {open && <KeyForm p={p} saved={saved} onSaved={() => { done(); onToggle(); }} />}
    </Card>
  );
}

function KeyForm({ p, saved, onSaved }: { p: Provider; saved?: SavedKey; onSaved: () => void }) {
  const toast = useToast();
  const [apiKey, setApiKey] = useState("");
  const [baseUrl, setBaseUrl] = useState(saved?.base_url || (p.custom_base_url ? p.base_url : ""));
  const [fast, setFast] = useState(saved?.model_fast || p.fast);
  const [smart, setSmart] = useState(saved?.model_smart || p.smart);
  const [models, setModels] = useState<string[] | null>(null);
  const creds = { provider: p.provider, api_key: apiKey, ...(p.custom_base_url ? { base_url: baseUrl } : {}) };
  const check = useMutation({
    mutationFn: () => (saved && !apiKey && p.needs_key ? api.get(`/v1/me/ai-keys/${saved.id}/models`) : api.post("/v1/me/ai-keys/models", creds)),
    onSuccess: (r: any) => { setModels(r.models); toast(r.models.length ? `Key works. ${r.models.length} models available.` : "Key works."); },
    onError: (e) => { setModels(null); toast(errMsg(e), "error"); },
  });
  const save = useMutation({
    mutationFn: () => saved && !apiKey && p.needs_key
      ? api.patch(`/v1/me/ai-keys/${saved.id}`, { model_fast: fast, model_smart: smart, is_active: true, ...(p.custom_base_url ? { base_url: baseUrl } : {}) })
      : api.post("/v1/me/ai-keys", { ...creds, model_fast: fast, model_smart: smart, activate: true }),
    onSuccess: () => { toast(`${p.label} is now your AI provider.`); onSaved(); },
    onError: (e) => toast(errMsg(e), "error"),
  });
  const listId = `models-${p.provider}`;
  const canCheck = !p.needs_key || apiKey || saved;
  return (
    <div className="mt-4 space-y-3 border-t border-slate-100 pt-4">
      {p.needs_key && (
        <div>
          <Input label="API key" type="password" autoComplete="off" value={apiKey} onChange={(e) => { setApiKey(e.target.value); setModels(null); }}
            placeholder={saved?.key_hint ? `Saved (${saved.key_hint}). Leave blank to keep it.` : "Paste your key"} />
          <a className="mt-1 inline-flex items-center gap-1 text-xs text-brand-600 hover:underline" href={p.key_url} target="_blank" rel="noreferrer">Get a {p.label} key <ExternalLink className="h-3 w-3" /></a>
        </div>
      )}
      {p.custom_base_url && <Input label="Server address" value={baseUrl} onChange={(e) => { setBaseUrl(e.target.value); setModels(null); }} hint="Where your Ollama server is reachable from the NexusAI server, e.g. http://localhost:11434/v1" />}
      <div className="flex items-center gap-2">
        <Button variant="secondary" size="sm" onClick={() => check.mutate()} loading={check.isPending} disabled={!canCheck}>Check key & load models</Button>
        {models && <span className="text-xs text-green-700">Connected</span>}
      </div>
      <datalist id={listId}>{(models || []).map((m) => <option key={m} value={m} />)}</datalist>
      <div className="grid gap-3 sm:grid-cols-2">
        <Input label="Fast model" list={listId} value={fast} onChange={(e) => setFast(e.target.value)} placeholder={models?.[0] || "model id"} hint="Planning, grading, titles. A cheaper model works well." />
        <Input label="Smart model" list={listId} value={smart} onChange={(e) => setSmart(e.target.value)} placeholder={models?.[0] || "model id"} hint="SQL, answers and reports. Use your strongest model." />
      </div>
      <div className="flex justify-end">
        <Button onClick={() => save.mutate()} loading={save.isPending} disabled={!(fast || smart) || (p.needs_key && !apiKey && !saved)}>Save and use {p.label}</Button>
      </div>
    </div>
  );
}
