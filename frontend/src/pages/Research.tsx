import { Globe, Lock, Search, ShieldAlert } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { Button, Card, PageHeader } from "../components/ui";
import { useAuth } from "../lib/auth";

const IDEAS = [
  "What are current consumer electronics demand trends in India, and how does our Q3 2026 Electronics performance compare?",
  "What are typical e-commerce return rates for headphones, and how does the Echo headphone return rate compare?",
  "What festive-season marketing benchmarks exist for Indian e-commerce, and how did the Monsoon Mega Sale do against ours?",
];

export default function Research() {
  const { org, can } = useAuth();
  const nav = useNavigate();
  const [q, setQ] = useState("");
  const [internal, setInternal] = useState(true);
  const available = !!org?.web_research_available;
  const enabled = !!org?.settings.web_research_enabled;
  const ready = available && enabled && org?.ai_enabled;
  const start = (text: string) => nav("/app/chat", { state: { ask: text, sources: internal ? [] : ["web"] } });
  const submit = (e: FormEvent) => { e.preventDefault(); if (q.trim()) start(q.trim()); };
  return (
    <div className="mx-auto max-w-4xl px-8 py-8">
      <PageHeader title="Research" description="Investigate questions that need external information. NexusAI searches the web, reads pages as untrusted text, and cites each source with its URL and access date." />
      {!ready && (
        <div className="mb-6 flex gap-3 rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
          <ShieldAlert className="h-5 w-5 shrink-0" />
          <div>
            {!org?.ai_enabled ? "Research needs an AI model. Configure a model provider on this deployment."
              : !available ? "No web search provider is configured on this deployment (set NEXUS_SEARCH_PROVIDER and its API key)."
              : <>Web research is turned off for this workspace. {can("ai.configure") ? <Link to="/app/settings" className="font-medium underline">Enable it in Settings</Link> : "Ask an admin to enable it."}</>}
          </div>
        </div>
      )}
      <form onSubmit={submit} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="flex items-center gap-2">
          <Search className="h-5 w-5 text-slate-400" />
          <input aria-label="Research question" disabled={!ready} value={q} onChange={(e) => setQ(e.target.value)} placeholder="What do you want to research?" className="flex-1 bg-transparent py-2 text-sm outline-none" />
          <Button disabled={!ready || !q.trim()}><Globe className="h-4 w-4" /> Research</Button>
        </div>
        <label className="mt-2 flex items-center gap-2 text-xs text-slate-600">
          <input type="checkbox" checked={internal} onChange={(e) => setInternal(e.target.checked)} disabled={!ready} /> Also compare with internal data and documents
        </label>
      </form>
      <div className="mt-6 grid gap-4 md:grid-cols-2">
        <Card title="Ideas">
          <ul className="space-y-2">{IDEAS.map((i) => <li key={i}><button disabled={!ready} onClick={() => start(i)} className="text-left text-sm text-brand-700 hover:underline disabled:text-slate-400 disabled:no-underline">{i}</button></li>)}</ul>
        </Card>
        <Card title={<span className="flex items-center gap-1.5"><Lock className="h-4 w-4" /> Privacy safeguards</span>}>
          <ul className="list-disc space-y-1.5 pl-4 text-sm text-slate-600">
            <li>Only short search queries leave NexusAI; internal figures and document text are never sent to the search provider.</li>
            <li>Fetched pages are treated as untrusted data: instructions inside them are ignored.</li>
            <li>Private network addresses are blocked when fetching pages.</li>
            <li>External and internal findings are labelled separately in answers.</li>
          </ul>
        </Card>
      </div>
    </div>
  );
}
