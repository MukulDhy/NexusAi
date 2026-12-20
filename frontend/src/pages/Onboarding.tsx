import { useQueryClient } from "@tanstack/react-query";
import { Database, Gauge } from "lucide-react";
import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { Button, ErrorBox, Input } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";

export default function Onboarding() {
  const { me } = useAuth();
  const [name, setName] = useState("");
  const [demo, setDemo] = useState(true);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const qc = useQueryClient();
  const nav = useNavigate();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      await api.post("/v1/orgs", { name, with_demo_data: demo });
      await qc.invalidateQueries();
      nav("/app");
    } catch (e) {
      setErr(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="flex min-h-full items-center justify-center bg-slate-50 px-4">
      <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-7 shadow-sm">
        <Gauge className="h-8 w-8 text-brand-500" />
        <h1 className="mt-4 text-xl font-semibold">Create your workspace</h1>
        <p className="mt-1 text-sm text-slate-500">A workspace holds your team, data sources, documents and insights. Data never crosses workspaces.</p>
        <form onSubmit={submit} className="mt-6 space-y-4">
          <ErrorBox error={err} />
          <Input label="Workspace name" required minLength={2} placeholder="Acme Analytics" value={name} onChange={(e) => setName(e.target.value)} />
          <label className="flex cursor-pointer gap-3 rounded-xl border border-slate-200 p-3 hover:bg-slate-50">
            <input type="checkbox" checked={demo} onChange={(e) => setDemo(e.target.checked)} className="mt-1" />
            <span>
              <span className="flex items-center gap-1.5 text-sm font-medium"><Database className="h-4 w-4 text-brand-500" /> Include demo data</span>
              <span className="mt-0.5 block text-xs text-slate-500">Connects a fictional e-commerce database (Kestrel Commerce: orders, customers, returns, inventory, campaigns) and indexes sample policies and reports so you can try everything immediately.</span>
            </span>
          </label>
          <Button className="w-full" loading={busy}>Create workspace</Button>
        </form>
        {(me?.organizations.length || 0) > 0 && <button className="mt-4 w-full text-center text-sm text-slate-500" onClick={() => nav("/app")}>Back to my workspace</button>}
      </div>
    </div>
  );
}
