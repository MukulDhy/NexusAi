import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Database, Plus, XCircle } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { Badge, Button, EmptyState, ErrorBox, Input, Modal, PageHeader, Select, Spinner, StatusBadge, Textarea, errMsg, useToast } from "../components/ui";
import { api, fmtDate } from "../lib/api";
import { useAuth } from "../lib/auth";

export const EMPTY_CFG = { host: "", port: 5432, database: "", username: "", password: "", sslmode: "prefer", schemas: ["public"] };

export function ConnectionForm({ initial, onDone, existingId }: { initial?: any; onDone: (c?: any) => void; existingId?: string }) {
  const toast = useToast();
  const [name, setName] = useState(initial?.name || "");
  const [description, setDescription] = useState(initial?.description || "");
  const [cfg, setCfg] = useState<any>({ ...EMPTY_CFG, ...(initial?.config || {}), password: "" });
  const [roles, setRoles] = useState<string[]>(initial?.access_roles || ["analyst", "viewer"]);
  const [test, setTest] = useState<any>(null);
  const [err, setErr] = useState<unknown>(null);
  const testM = useMutation({ mutationFn: () => api.post("/v1/connections/test", { kind: "postgres", config: cfg }), onSuccess: setTest, onError: (e) => setTest({ ok: false, error: errMsg(e) }) });
  const saveM = useMutation({
    mutationFn: () => existingId
      ? api.patch(`/v1/connections/${existingId}`, { name, description, access_roles: roles, config: cfg })
      : api.post("/v1/connections", { name, description, kind: "postgres", access_roles: roles, config: cfg }),
    onSuccess: (c) => { toast(existingId ? "Data source updated." : "Data source connected and schema discovered."); onDone(c); },
    onError: setErr,
  });
  const set = (k: string, v: any) => { setCfg({ ...cfg, [k]: v }); setTest(null); };
  return (
    <div className="space-y-3">
      <ErrorBox error={err} />
      <div className="grid grid-cols-2 gap-3">
        <Input label="Name" required value={name} onChange={(e) => setName(e.target.value)} placeholder="Sales warehouse" />
        <Select label="Type" value="postgres" disabled><option value="postgres">PostgreSQL</option></Select>
      </div>
      <Textarea label="Description (helps the AI choose this source)" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
      <div className="grid grid-cols-3 gap-3">
        <div className="col-span-2"><Input label="Host" required value={cfg.host} onChange={(e) => set("host", e.target.value)} placeholder="db.internal.example.com" /></div>
        <Input label="Port" type="number" value={cfg.port} onChange={(e) => set("port", Number(e.target.value))} />
      </div>
      <div className="grid grid-cols-2 gap-3">
        <Input label="Database" required value={cfg.database} onChange={(e) => set("database", e.target.value)} />
        <Select label="SSL mode" value={cfg.sslmode} onChange={(e) => set("sslmode", e.target.value)}>{["disable", "prefer", "require", "verify-ca", "verify-full"].map((m) => <option key={m}>{m}</option>)}</Select>
      </div>
      <div className="grid grid-cols-2 gap-3">
        <Input label="Username" required autoComplete="off" value={cfg.username} onChange={(e) => set("username", e.target.value)} hint="Use a read-only database role." />
        <Input label="Password" type="password" autoComplete="new-password" value={cfg.password} onChange={(e) => set("password", e.target.value)} hint={existingId ? "Leave blank to keep the stored password." : "Encrypted at rest; never shown again."} />
      </div>
      <Input label="Schemas (comma-separated)" value={cfg.schemas.join(", ")} onChange={(e) => set("schemas", e.target.value.split(",").map((s) => s.trim()).filter(Boolean))} />
      <fieldset>
        <legend className="mb-1 text-sm font-medium text-slate-700">Who can query this source</legend>
        <div className="flex gap-4 text-sm">
          <label className="flex items-center gap-1.5 text-slate-500"><input type="checkbox" checked disabled /> Owners & admins</label>
          {["analyst", "viewer"].map((r) => (
            <label key={r} className="flex items-center gap-1.5 capitalize"><input type="checkbox" checked={roles.includes(r)} onChange={() => setRoles(roles.includes(r) ? roles.filter((x) => x !== r) : [...roles, r])} /> {r}s</label>
          ))}
        </div>
      </fieldset>
      {test && (
        <div className={`flex items-start gap-2 rounded-lg p-2.5 text-sm ${test.ok ? "bg-emerald-50 text-emerald-800" : "bg-red-50 text-red-800"}`}>
          {test.ok ? <CheckCircle2 className="mt-0.5 h-4 w-4" /> : <XCircle className="mt-0.5 h-4 w-4" />}
          <div>{test.ok ? <>Connected as {test.user}{test.latency_ms != null ? ` in ${test.latency_ms} ms` : ""}{test.server_version ? ` · ${String(test.server_version).slice(0, 40)}` : ""}{(test.warnings || []).map((w: string) => <div key={w} className="mt-1 text-amber-800">{w}</div>)}</> : test.error}</div>
        </div>
      )}
      <div className="flex justify-end gap-2 pt-2">
        <Button variant="secondary" onClick={() => onDone()}>Cancel</Button>
        <Button variant="secondary" onClick={() => testM.mutate()} loading={testM.isPending}>Test connection</Button>
        <Button onClick={() => saveM.mutate()} loading={saveM.isPending} disabled={!name || !cfg.host || !cfg.database || !cfg.username}>{existingId ? "Save" : "Connect"}</Button>
      </div>
    </div>
  );
}

export default function Sources() {
  const { can } = useAuth();
  const nav = useNavigate();
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const list = useQuery<any[]>({ queryKey: ["connections"], queryFn: () => api.get("/v1/connections") });
  return (
    <div className="mx-auto max-w-6xl px-8 py-8">
      <PageHeader title="Data sources" description="Databases NexusAI can query. All access is read-only, limited to the tables and columns you allow."
        actions={can("connections.manage") && <Button onClick={() => setAdding(true)}><Plus className="h-4 w-4" /> Add data source</Button>} />
      {list.isLoading && <Spinner />}
      <ErrorBox error={list.error} />
      {list.data?.length === 0 && <EmptyState icon={<Database className="h-8 w-8" />} title="No data sources yet" action={can("connections.manage") && <Button onClick={() => setAdding(true)}>Connect a database</Button>}>Connect a PostgreSQL database with a read-only user to start asking questions.</EmptyState>}
      <div className="grid gap-4 md:grid-cols-2">
        {(list.data || []).map((c) => (
          <Link key={c.id} to={`/app/sources/${c.id}`} className="rounded-xl border border-slate-200 bg-white p-5 hover:border-brand-500">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2">
                <Database className="h-5 w-5 text-brand-500" />
                <span className="font-medium text-slate-900">{c.name}</span>
                {c.is_demo && <Badge color="violet">demo</Badge>}
              </div>
              <div className="flex gap-1.5">{c.status !== "active" && <StatusBadge status={c.status} />}<StatusBadge status={c.health} /></div>
            </div>
            {c.description && <p className="mt-2 line-clamp-2 text-sm text-slate-500">{c.description}</p>}
            <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
              <span>{c.kind_label}</span><span>{c.config.host}/{c.config.database}</span><span>{c.table_count} tables</span>
              <span>Schema v{c.schema_version ?? "—"}</span><span>Synced {fmtDate(c.last_synced_at)}</span>
            </div>
          </Link>
        ))}
      </div>
      <Modal open={adding} onClose={() => setAdding(false)} title="Add data source" wide>
        <ConnectionForm onDone={(c) => { setAdding(false); qc.invalidateQueries({ queryKey: ["connections"] }); if (c) nav(`/app/sources/${c.id}`); }} />
      </Modal>
    </div>
  );
}
