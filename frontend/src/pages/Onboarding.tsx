import { useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { ArrowRight, BookOpen, CheckCircle2, Database, FileUp, Gauge, Loader2, MessageSquare, Sparkles, XCircle } from "lucide-react";
import { useRef, useState, type DragEvent, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { ConnectionForm, KindTile } from "../components/ConnectionForm";
import { AIKeys } from "../components/AIKeys";
import { Button, ErrorBox, Input, Stepper, errMsg, useToast } from "../components/ui";
import { api, fmtBytes } from "../lib/api";
import { useAuth } from "../lib/auth";

const STEP_DEFS = [
  { id: "workspace", label: "Workspace", feature: "" },
  { id: "ai", label: "Your AI key", feature: "personal_ai_keys" },
  { id: "connect", label: "Connect data", feature: "data_connections" },
  { id: "upload", label: "Upload documents", feature: "documents" },
  { id: "done", label: "Start asking", feature: "" },
];
const ACCEPT = ".pdf,.docx,.md,.markdown,.txt,.csv,.xlsx";

export default function Onboarding() {
  const { me, feature } = useAuth();
  const nav = useNavigate();
  // Steps for features an administrator switched off are skipped.
  const steps = STEP_DEFS.filter((s) => !s.feature || feature(s.feature));
  const [step, setStep] = useState(0);
  const cur = steps[Math.min(step, steps.length - 1)].id;
  const [demo, setDemo] = useState(true);
  return (
    <div className="min-h-full bg-slate-50 bg-grid">
      <header className="mx-auto flex max-w-4xl items-center justify-between px-6 py-5">
        <div className="flex items-center gap-2"><Gauge className="h-6 w-6 text-brand-500" /><span className="text-lg font-semibold">NexusAI</span></div>
        {(me?.organizations.length || 0) > 0 && step === 0 && <button className="text-sm text-slate-500 hover:text-slate-700" onClick={() => nav("/app")}>Back to my workspace</button>}
      </header>
      <main className="mx-auto max-w-4xl px-6 pb-16">
        <div className="mb-6 rounded-2xl border border-slate-200 bg-surface px-5 py-4 shadow-sm"><Stepper steps={steps.map((s) => s.label)} current={step} /></div>
        <div key={step} className="animate-fade-up rounded-2xl border border-slate-200 bg-surface p-7 shadow-sm">
          {cur === "workspace" && <WorkspaceStep demo={demo} setDemo={setDemo} onNext={() => setStep(1)} />}
          {cur === "ai" && <AIKeyStep onNext={() => setStep(step + 1)} />}
          {cur === "connect" && <ConnectStep demo={demo} onNext={() => setStep(step + 1)} />}
          {cur === "upload" && <UploadStep onNext={() => setStep(step + 1)} />}
          {cur === "done" && <DoneStep demo={demo} />}
          {step >= 2 && <div className="mt-6 border-t border-slate-100 pt-4"><button type="button" className="text-sm text-slate-500 hover:text-slate-700" onClick={() => setStep(step - 1)}>← Back</button></div>}
        </div>
      </main>
    </div>
  );
}

function WorkspaceStep({ demo, setDemo, onNext }: { demo: boolean; setDemo: (v: boolean) => void; onNext: () => void }) {
  const [name, setName] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const qc = useQueryClient();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      await api.post("/v1/orgs", { name, with_demo_data: demo });
      await qc.invalidateQueries();
      onNext();
    } catch (e) {
      setErr(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form onSubmit={submit}>
      <h1 className="text-2xl font-semibold text-slate-900">Create your workspace</h1>
      <p className="mt-1 text-sm text-slate-500">A workspace holds your team, databases, policies and insights. Nothing is ever shared across workspaces.</p>
      <div className="mt-6 max-w-md space-y-4">
        <ErrorBox error={err} />
        <Input label="Workspace name" required minLength={2} maxLength={120} autoFocus placeholder="Acme Analytics" value={name} onChange={(e) => setName(e.target.value)} />
      </div>
      <div className="mt-6 grid gap-3 sm:grid-cols-2">
        {[
          { v: true, icon: Sparkles, t: "Start with demo data", d: "A fictional e-commerce company (orders, returns, inventory, campaigns) plus sample policies. Try everything in a minute." },
          { v: false, icon: Database, t: "Start empty", d: "Connect your own database and upload your own policies in the next steps." },
        ].map((o) => (
          <button type="button" key={String(o.v)} onClick={() => setDemo(o.v)} aria-pressed={demo === o.v}
            className={clsx("card-hover rounded-xl border p-4 text-left", demo === o.v ? "border-brand-500 bg-brand-50/50 ring-2 ring-brand-100" : "border-slate-200 bg-surface")}>
            <o.icon className={clsx("h-5 w-5", demo === o.v ? "text-brand-600" : "text-slate-400")} />
            <div className="mt-2 font-medium text-slate-900">{o.t}</div>
            <div className="mt-0.5 text-xs text-slate-500">{o.d}</div>
          </button>
        ))}
      </div>
      <div className="mt-7 flex justify-end"><Button loading={busy} disabled={name.trim().length < 2}>Create workspace <ArrowRight className="h-4 w-4" /></Button></div>
    </form>
  );
}

function ConnectStep({ demo, onNext }: { demo: boolean; onNext: () => void }) {
  const qc = useQueryClient();
  const conns = useQuery<any[]>({ queryKey: ["connections"], queryFn: () => api.get("/v1/connections") });
  const [adding, setAdding] = useState(!demo);
  return (
    <div>
      <h2 className="text-2xl font-semibold text-slate-900">Talk to your database</h2>
      <p className="mt-1 text-sm text-slate-500">Connect PostgreSQL, MySQL, SQL Server or MongoDB with a read-only login, then choose exactly which schemas NexusAI may use.</p>
      {(conns.data || []).length > 0 && (
        <ul className="mt-5 space-y-2">
          {conns.data!.map((c) => (
            <li key={c.id} className="flex items-center gap-3 rounded-xl border border-emerald-200 bg-emerald-50/50 px-4 py-3">
              <KindTile kind={c.kind} size="sm" />
              <div className="flex-1"><div className="text-sm font-medium text-slate-900">{c.name}</div><div className="text-xs text-slate-500">{c.table_count} {c.query_language === "mongo" ? "collections" : "tables"} · {(c.config.schemas || []).join(", ")}</div></div>
              <CheckCircle2 className="h-5 w-5 text-emerald-600" />
            </li>
          ))}
        </ul>
      )}
      <div className="mt-5">
        {adding ? (
          <div className="rounded-xl border border-slate-200 p-5">
            <ConnectionForm cancelLabel={(conns.data || []).length ? "Cancel" : "Skip for now"}
              onCancel={() => ((conns.data || []).length ? setAdding(false) : onNext())}
              onDone={(c) => { qc.invalidateQueries({ queryKey: ["connections"] }); setAdding(false); if (!c) onNext(); }} />
          </div>
        ) : (
          <button type="button" onClick={() => setAdding(true)} className="w-full rounded-xl border-2 border-dashed border-slate-300 p-5 text-sm text-slate-600 hover:border-brand-500 hover:text-brand-700">
            <Database className="mx-auto mb-1 h-5 w-5" /> {demo ? "Connect another database (optional)" : "Connect a database"}
          </button>
        )}
      </div>
      {!adding && <div className="mt-7 flex justify-end"><Button onClick={onNext}>Continue <ArrowRight className="h-4 w-4" /></Button></div>}
    </div>
  );
}

function AIKeyStep({ onNext }: { onNext: () => void }) {
  const { org } = useAuth();
  return (
    <div>
      <h2 className="text-2xl font-semibold text-slate-900">Bring your own AI</h2>
      <p className="mt-1 text-sm text-slate-500">Add your API key for Claude, OpenAI, Gemini, Groq or OpenRouter, or point to your own Ollama server. The key is yours alone: it's encrypted, never shown again, and only used for your own questions.</p>
      <div className="mt-5"><AIKeys /></div>
      <div className="mt-7 flex justify-end gap-2">
        {!org?.ai_enabled && <Button variant="ghost" onClick={onNext}>Skip for now</Button>}
        <Button onClick={onNext}>Continue <ArrowRight className="h-4 w-4" /></Button>
      </div>
    </div>
  );
}

function UploadStep({ onNext }: { onNext: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const ref = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  const [uploading, setUploading] = useState<string[]>([]);
  const docs = useQuery<any>({
    queryKey: ["documents"], queryFn: () => api.get("/v1/documents"),
    refetchInterval: (q) => ((q.state.data as any)?.documents || []).some((d: any) => ["uploaded", "queued", "processing"].includes(d.status)) ? 1500 : false,
  });
  const upload = async (files: FileList | File[]) => {
    for (const f of Array.from(files)) {
      setUploading((u) => [...u, f.name]);
      const form = new FormData();
      form.append("file", f);
      try {
        await api.upload("/v1/documents", form);
      } catch (e) {
        toast(`${f.name}: ${errMsg(e)}`, "error");
      } finally {
        setUploading((u) => u.filter((x) => x !== f.name));
        qc.invalidateQueries({ queryKey: ["documents"] });
      }
    }
  };
  const onDrop = (e: DragEvent) => { e.preventDefault(); setDrag(false); if (e.dataTransfer.files.length) upload(e.dataTransfer.files); };
  const list = docs.data?.documents || [];
  return (
    <div>
      <h2 className="text-2xl font-semibold text-slate-900">Talk to your policies</h2>
      <p className="mt-1 text-sm text-slate-500">Upload policies, contracts, handbooks and reports. Answers cite the exact page and section. PDF, Word, Markdown, text, CSV and Excel.</p>
      <input ref={ref} type="file" multiple accept={ACCEPT} className="hidden" onChange={(e) => e.target.files && upload(e.target.files)} />
      <div onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)} onDrop={onDrop}
        className={clsx("mt-5 flex flex-col items-center justify-center rounded-2xl border-2 border-dashed p-10 text-center transition", drag ? "border-brand-500 bg-brand-50" : "border-slate-300 bg-slate-50/50")}>
        <FileUp className={clsx("h-9 w-9", drag ? "text-brand-600" : "text-slate-400")} />
        <div className="mt-2 font-medium text-slate-800">Drag & drop files here</div>
        <div className="text-xs text-slate-500">or</div>
        <Button className="mt-2" variant="secondary" onClick={() => ref.current?.click()}>Browse files</Button>
      </div>
      {(uploading.length > 0 || list.length > 0) && (
        <ul className="mt-5 divide-y divide-slate-100 rounded-xl border border-slate-200">
          {uploading.map((n) => <li key={n} className="flex items-center gap-3 px-4 py-2.5 text-sm"><Loader2 className="h-4 w-4 animate-spin text-brand-500" />{n}<span className="ml-auto text-xs text-slate-500">uploading…</span></li>)}
          {list.map((d: any) => (
            <li key={d.id} className="flex items-center gap-3 px-4 py-2.5 text-sm">
              {d.status === "indexed" ? <CheckCircle2 className="h-4 w-4 text-emerald-600" /> : d.status === "failed" ? <XCircle className="h-4 w-4 text-red-600" /> : <Loader2 className="h-4 w-4 animate-spin text-brand-500" />}
              <BookOpen className="h-4 w-4 text-slate-400" />
              <span className="truncate">{d.title}</span>
              <span className="ml-auto shrink-0 text-xs text-slate-500">{d.status === "indexed" ? `${d.chunk_count} passages · ${fmtBytes(d.size_bytes)}` : d.status === "failed" ? d.error || "failed" : `${d.progress_message || d.status}${d.progress != null ? ` ${d.progress}%` : ""}`}</span>
            </li>
          ))}
        </ul>
      )}
      <div className="mt-7 flex justify-end gap-2">
        {list.length === 0 && <Button variant="ghost" onClick={onNext}>Skip for now</Button>}
        <Button onClick={onNext} disabled={uploading.length > 0}>Continue <ArrowRight className="h-4 w-4" /></Button>
      </div>
    </div>
  );
}

function DoneStep({ demo }: { demo: boolean }) {
  const nav = useNavigate();
  const { feature } = useAuth();
  const ideas = demo
    ? ["Why did Electronics revenue fall in Q3 2026?", "Which products have the highest return rate, and what does the refund policy say?", "Show monthly revenue by category for 2026"]
    : ["What tables do I have and what do they contain?", "Show the top 10 customers by total order value", "Summarise our refund policy"];
  return (
    <div className="text-center">
      <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-brand-gradient text-white shadow-lg animate-float"><MessageSquare className="h-7 w-7" /></div>
      <h2 className="mt-4 text-2xl font-semibold text-slate-900">You're ready to talk to your data</h2>
      <p className="mx-auto mt-1 max-w-lg text-sm text-slate-500">Ask in plain language. NexusAI plans the investigation, runs read-only queries, reads your policies and cites every source.</p>
      <div className="mx-auto mt-6 grid max-w-2xl gap-2">
        {feature("chat") && ideas.map((q) => (
          <button key={q} onClick={() => nav("/app/chat", { state: { ask: q } })} className="card-hover flex items-center justify-between rounded-xl border border-slate-200 bg-surface px-4 py-3 text-left text-sm text-slate-700 hover:border-brand-500">
            {q} <ArrowRight className="h-4 w-4 text-brand-500" />
          </button>
        ))}
      </div>
      <Button className="mt-6" variant="secondary" onClick={() => nav("/app")}>Go to my workspace</Button>
    </div>
  );
}
