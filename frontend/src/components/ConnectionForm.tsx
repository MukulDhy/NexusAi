// Shared "connect a database" flow used by onboarding and the Data sources page.
// Steps: choose engine -> connection details (+ test) -> choose schemas/databases -> save.
import { useMutation, useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { ArrowLeft, CheckCircle2, Layers, Loader2, XCircle } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useAuth } from "../lib/auth";
import { api } from "../lib/api";
import { Button, ErrorBox, Input, Select, Textarea, Toggle, errMsg, useToast } from "./ui";

export type Kind = {
  kind: string; label: string; default_port: number; query_language: "sql" | "mongo"; dialect: string | null;
  schema_label: string; default_schemas: string[]; fields: string[];
};

// UI defaults used to render the form; the server's /kinds response overrides them.
const KIND_UI: Record<string, Kind & { blurb: string; tile: string; abbr: string }> = {
  postgres: { kind: "postgres", label: "PostgreSQL", default_port: 5432, query_language: "sql", dialect: "postgres", schema_label: "Schemas", default_schemas: ["public"], fields: ["sslmode"], blurb: "Including RDS, Cloud SQL, Supabase, Neon", tile: "bg-[#336791]", abbr: "PG" },
  mysql: { kind: "mysql", label: "MySQL", default_port: 3306, query_language: "sql", dialect: "mysql", schema_label: "Databases", default_schemas: [], fields: ["tls"], blurb: "MySQL 5.7+ and compatible servers", tile: "bg-[#00758f]", abbr: "My" },
  mssql: { kind: "mssql", label: "SQL Server", default_port: 1433, query_language: "sql", dialect: "tsql", schema_label: "Schemas", default_schemas: ["dbo"], fields: ["trust_server_certificate"], blurb: "SQL Server 2017+ and Azure SQL", tile: "bg-[#a91d22]", abbr: "MS" },
  mongodb: { kind: "mongodb", label: "MongoDB", default_port: 27017, query_language: "mongo", dialect: null, schema_label: "Databases", default_schemas: [], fields: ["tls", "auth_source", "srv"], blurb: "Self-hosted or Atlas (read-only aggregation)", tile: "bg-[#13aa52]", abbr: "Mg" },
};

export function KindTile({ kind, size = "md" }: { kind: string; size?: "sm" | "md" }) {
  const k = KIND_UI[kind];
  return (
    <span className={clsx("inline-flex shrink-0 items-center justify-center rounded-lg font-bold text-white", k?.tile || "bg-slate-500", size === "sm" ? "h-7 w-7 text-[10px]" : "h-10 w-10 text-xs")} aria-hidden="true">
      {k?.abbr || kind.slice(0, 2).toUpperCase()}
    </span>
  );
}

export function useKinds() {
  const { feature } = useAuth();
  const q = useQuery<any[]>({ queryKey: ["connection-kinds"], queryFn: () => api.get("/v1/connections/kinds"), staleTime: 300_000 });
  return useMemo(() => {
    const server = new Map((q.data || []).map((k: any) => [k.kind, k]));
    return Object.values(KIND_UI).filter((ui) => feature(`connector.${ui.kind}`))
      .map((ui) => ({ ...ui, ...(server.get(ui.kind) || {}), available: server.has(ui.kind) }));
  }, [q.data, feature]);
}

type Cfg = {
  host: string; port: number; database: string; username: string; password: string; sslmode: string; schemas: string[];
  tls: boolean; trust_server_certificate: boolean; auth_source: string; srv: boolean;
};

function emptyCfg(k?: Kind): Cfg {
  return { host: "", port: k?.default_port || 5432, database: "", username: "", password: "", sslmode: "prefer", schemas: k?.default_schemas || [], tls: false, trust_server_certificate: false, auth_source: "admin", srv: false };
}

function configBody(kind: Kind, cfg: Cfg) {
  const body: Record<string, any> = { host: cfg.host, port: cfg.port, database: cfg.database, username: cfg.username, password: cfg.password, schemas: cfg.schemas };
  if (kind.fields.includes("sslmode")) body.sslmode = cfg.sslmode;
  if (kind.fields.includes("tls")) body.tls = cfg.tls;
  if (kind.fields.includes("trust_server_certificate")) body.trust_server_certificate = cfg.trust_server_certificate;
  if (kind.fields.includes("auth_source")) body.auth_source = cfg.auth_source;
  if (kind.fields.includes("srv")) body.srv = cfg.srv;
  return body;
}

type Step = "kind" | "details" | "schemas";

export function ConnectionForm({ initial, existingId, onDone, onCancel, cancelLabel = "Cancel" }: {
  initial?: any; existingId?: string; onDone: (c?: any) => void; onCancel?: () => void; cancelLabel?: string;
}) {
  const toast = useToast();
  const kinds = useKinds();
  const [step, setStep] = useState<Step>(initial ? "details" : "kind");
  const [kindId, setKindId] = useState<string>(initial?.kind || "postgres");
  const kind = kinds.find((k) => k.kind === kindId) || kinds[0];
  const [name, setName] = useState(initial?.name || "");
  const [description, setDescription] = useState(initial?.description || "");
  const [cfg, setCfg] = useState<Cfg>(() => ({ ...emptyCfg(kind), ...(initial?.config || {}), password: "" }));
  const [roles, setRoles] = useState<string[]>(initial?.access_roles || ["analyst", "viewer"]);
  const [test, setTest] = useState<any>(null);
  const [available, setAvailable] = useState<{ name: string; table_count: number | null }[] | null>(null);
  const [err, setErr] = useState<unknown>(null);

  const pickKind = (id: string) => {
    const k = kinds.find((x) => x.kind === id)!;
    setKindId(id);
    setCfg({ ...emptyCfg(k), host: cfg.host, username: cfg.username, database: cfg.database });
    setTest(null);
    setStep("details");
  };
  const set = (k: keyof Cfg, v: any) => { setCfg((c) => ({ ...c, [k]: v })); setTest(null); setAvailable(null); };

  const testM = useMutation({
    mutationFn: () => api.post("/v1/connections/test", { kind: kind.kind, config: configBody(kind, cfg) }),
    onSuccess: setTest, onError: (e: any) => setTest({ ok: false, error: e.details?.length ? e.details.map((d: any) => `${d.field}: ${d.issue}`).join("; ") : errMsg(e) }),
  });
  const discover = useMutation({
    // Editing a saved source without retyping its password: list schemas with the stored credentials.
    mutationFn: () => existingId && !cfg.password
      ? api.get(`/v1/connections/${existingId}/available-schemas`)
      : api.post("/v1/connections/schemas", { kind: kind.kind, config: configBody(kind, cfg) }),
    onSuccess: (r: any) => {
      const list = r.schemas || [];
      setAvailable(list);
      const names = list.map((s: any) => s.name);
      const defaults = (cfg.schemas.length ? cfg.schemas : kind.schema_label === "Databases" && cfg.database ? [cfg.database] : kind.default_schemas).filter((s: string) => names.includes(s));
      setCfg((c) => ({ ...c, schemas: defaults.length ? defaults : names.slice(0, 1) }));
      setStep("schemas");
    },
    onError: (e) => setErr(e),
  });
  const save = useMutation({
    mutationFn: () => existingId
      ? api.patch(`/v1/connections/${existingId}`, { name, description, access_roles: roles, config: configBody(kind, cfg) })
      : api.post("/v1/connections", { name, description, kind: kind.kind, access_roles: roles, config: configBody(kind, cfg) }),
    onSuccess: (c) => { toast(existingId ? "Data source updated." : `${kind.label} connected. Schema discovered for ${cfg.schemas.length} ${kind.schema_label.toLowerCase()}.`); onDone(c); },
    onError: setErr,
  });

  useEffect(() => { setErr(null); }, [step]);
  const canProceed = !!name && !!cfg.host && (kind.kind === "mongodb" || !!cfg.database) && (!!cfg.username || kind.kind === "mongodb");
  const cancel = onCancel || (() => onDone());

  if (step === "kind") {
    return (
      <div>
        <p className="mb-3 text-sm text-slate-600">Which database do you want NexusAI to talk to? Access is always read-only.</p>
        <div className="grid gap-3 sm:grid-cols-2">
          {kinds.map((k) => (
            <button key={k.kind} type="button" onClick={() => pickKind(k.kind)}
              className="card-hover flex items-start gap-3 rounded-xl border border-slate-200 bg-surface p-4 text-left focus-visible:ring-2 focus-visible:ring-brand-500 focus-visible:outline-none">
              <KindTile kind={k.kind} />
              <span>
                <span className="block font-medium text-slate-900">{k.label}</span>
                <span className="block text-xs text-slate-500">{k.blurb}</span>
                {!k.available && <span className="mt-1 block text-[11px] text-amber-700">Not enabled on this server yet</span>}
              </span>
            </button>
          ))}
        </div>
        <div className="mt-4 flex justify-end"><Button variant="secondary" onClick={cancel}>{cancelLabel}</Button></div>
      </div>
    );
  }

  if (step === "schemas") {
    const toggle = (s: string) => setCfg((c) => ({ ...c, schemas: c.schemas.includes(s) ? c.schemas.filter((x) => x !== s) : [...c.schemas, s] }));
    return (
      <div className="space-y-4">
        <div className="flex items-start gap-3 rounded-xl bg-brand-50 p-3 text-sm text-brand-900">
          <Layers className="mt-0.5 h-4 w-4 shrink-0" />
          <div>Choose which {kind.schema_label.toLowerCase()} NexusAI may see. Only these are discovered and included in questions. You can refine individual tables and columns later under <b>Access</b>.</div>
        </div>
        <ErrorBox error={err} />
        {available && available.length === 0 && <p className="text-sm text-slate-500">No {kind.schema_label.toLowerCase()} visible to this user.</p>}
        <div className="flex items-center justify-between text-xs text-slate-500">
          <span>{cfg.schemas.length} of {available?.length || 0} selected</span>
          <span className="space-x-3">
            <button type="button" className="text-brand-600" onClick={() => setCfg((c) => ({ ...c, schemas: (available || []).map((s) => s.name) }))}>Select all</button>
            <button type="button" className="text-brand-600" onClick={() => setCfg((c) => ({ ...c, schemas: [] }))}>Clear</button>
          </span>
        </div>
        <div className="grid max-h-72 gap-2 overflow-y-auto sm:grid-cols-2">
          {(available || []).map((s) => (
            <label key={s.name} className={clsx("flex cursor-pointer items-center justify-between gap-2 rounded-lg border px-3 py-2 text-sm transition", cfg.schemas.includes(s.name) ? "border-brand-500 bg-brand-50/60" : "border-slate-200 hover:bg-slate-50")}>
              <span className="flex items-center gap-2"><input type="checkbox" checked={cfg.schemas.includes(s.name)} onChange={() => toggle(s.name)} /> <span className="font-medium">{s.name}</span></span>
              {s.table_count != null && <span className="text-xs text-slate-500">{s.table_count} {kind.query_language === "mongo" ? "collections" : "tables"}</span>}
            </label>
          ))}
        </div>
        <div className="flex justify-between pt-2">
          <Button variant="ghost" onClick={() => setStep("details")}><ArrowLeft className="h-4 w-4" /> Back</Button>
          <div className="flex gap-2">
            <Button variant="secondary" onClick={cancel}>{cancelLabel}</Button>
            <Button onClick={() => save.mutate()} loading={save.isPending} disabled={cfg.schemas.length === 0}>{existingId ? "Save" : "Connect & discover"}</Button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-3">
        <KindTile kind={kind.kind} />
        <div className="flex-1"><div className="font-medium text-slate-900">{kind.label}</div><div className="text-xs text-slate-500">{kind.query_language === "mongo" ? "Questions become read-only aggregation pipelines." : "Questions become validated, read-only SQL."}</div></div>
        {!existingId && <button type="button" className="text-xs text-brand-600" onClick={() => setStep("kind")}>Change</button>}
      </div>
      <ErrorBox error={err} />
      <Input label="Name" required value={name} onChange={(e) => setName(e.target.value)} placeholder={`${kind.label} production replica`} />
      <Textarea label="Description (helps the AI choose this source)" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Orders, customers and payments for the online store" />
      <div className="grid grid-cols-3 gap-3">
        <div className="col-span-2"><Input label={cfg.srv ? "Cluster host (SRV)" : "Host"} required value={cfg.host} onChange={(e) => set("host", e.target.value)} placeholder={cfg.srv ? "cluster0.abcde.mongodb.net" : "db.internal.example.com"} /></div>
        <Input label="Port" type="number" min={1} max={65535} disabled={cfg.srv} value={cfg.port} onChange={(e) => set("port", Number(e.target.value))} />
      </div>
      <div className="grid grid-cols-2 gap-3">
        <Input label={kind.kind === "mongodb" ? "Default database" : "Database"} required={kind.kind !== "mongodb"} value={cfg.database} onChange={(e) => set("database", e.target.value)} />
        {kind.fields.includes("sslmode") && (
          <Select label="SSL mode" value={cfg.sslmode} onChange={(e) => set("sslmode", e.target.value)}>{["disable", "prefer", "require", "verify-ca", "verify-full"].map((m) => <option key={m}>{m}</option>)}</Select>
        )}
        {kind.fields.includes("auth_source") && <Input label="Auth database" value={cfg.auth_source} onChange={(e) => set("auth_source", e.target.value)} />}
      </div>
      <div className="grid grid-cols-2 gap-3">
        <Input label="Username" autoComplete="off" value={cfg.username} onChange={(e) => set("username", e.target.value)} hint="Use a read-only login." />
        <Input label="Password" type="password" autoComplete="new-password" value={cfg.password} onChange={(e) => set("password", e.target.value)} hint={existingId ? "Leave blank to keep the stored password." : "Encrypted at rest; never shown again."} />
      </div>
      <div className="flex flex-wrap gap-5">
        {kind.fields.includes("tls") && <Toggle label="Use TLS" checked={cfg.tls} onChange={(v) => set("tls", v)} />}
        {kind.fields.includes("trust_server_certificate") && <Toggle label="Trust server certificate" checked={cfg.trust_server_certificate} onChange={(v) => set("trust_server_certificate", v)} />}
        {kind.fields.includes("srv") && <Toggle label="Atlas / SRV connection" checked={cfg.srv} onChange={(v) => set("srv", v)} />}
      </div>
      <fieldset>
        <legend className="mb-1 text-sm font-medium text-slate-700">Who can query this source</legend>
        <div className="flex gap-4 text-sm">
          <label className="flex items-center gap-1.5 text-slate-500"><input type="checkbox" checked disabled /> Owners & admins</label>
          {["analyst", "viewer"].map((r) => (
            <label key={r} className="flex items-center gap-1.5 capitalize"><input type="checkbox" checked={roles.includes(r)} onChange={() => setRoles(roles.includes(r) ? roles.filter((x) => x !== r) : [...roles, r])} /> {r}s</label>
          ))}
        </div>
      </fieldset>
      {(testM.isPending || test) && (
        <div className={clsx("flex items-start gap-2 rounded-lg p-2.5 text-sm", testM.isPending ? "bg-slate-50 text-slate-600" : test?.ok ? "bg-emerald-50 text-emerald-800" : "bg-red-50 text-red-800")} role="status">
          {testM.isPending ? <Loader2 className="mt-0.5 h-4 w-4 animate-spin" /> : test?.ok ? <CheckCircle2 className="mt-0.5 h-4 w-4" /> : <XCircle className="mt-0.5 h-4 w-4" />}
          <div>
            {testM.isPending ? "Testing connection…" : test?.ok ? <>Connected{test.user ? ` as ${test.user}` : ""}{test.latency_ms != null ? ` in ${test.latency_ms} ms` : ""}{test.server_version ? ` · ${String(test.server_version).slice(0, 50)}` : ""}</> : test?.error}
            {(test?.warnings || []).map((w: string) => <div key={w} className="mt-1 text-amber-800">{w}</div>)}
          </div>
        </div>
      )}
      <div className="flex flex-wrap justify-end gap-2 pt-2">
        <Button variant="secondary" onClick={cancel}>{cancelLabel}</Button>
        <Button variant="secondary" onClick={() => testM.mutate()} loading={testM.isPending} disabled={!cfg.host}>Test connection</Button>
        <Button onClick={() => discover.mutate()} loading={discover.isPending} disabled={!canProceed}>Next: choose {kind.schema_label.toLowerCase()}</Button>
      </div>
    </div>
  );
}

/** Edit which schemas/databases of a saved connection are included (Access tab). */
export function IncludedSchemas({ connId, label, manage, onSaved }: { connId: string; label: string; manage: boolean; onSaved: () => void }) {
  const toast = useToast();
  const q = useQuery<any>({ queryKey: ["available-schemas", connId], queryFn: () => api.get(`/v1/connections/${connId}/available-schemas`), retry: false });
  const [sel, setSel] = useState<string[] | null>(null);
  useEffect(() => { if (q.data) setSel(q.data.selected || []); }, [q.data]);
  const save = useMutation({
    mutationFn: () => api.patch(`/v1/connections/${connId}`, { schemas: sel }),
    onSuccess: () => { toast(`Included ${label.toLowerCase()} updated and schema re-discovered.`); q.refetch(); onSaved(); },
    onError: (e) => toast(errMsg(e), "error"),
  });
  const dirty = q.data && sel && JSON.stringify([...sel].sort()) !== JSON.stringify([...(q.data.selected || [])].sort());
  return (
    <div className="rounded-xl border border-slate-200 bg-surface">
      <div className="flex items-center justify-between gap-3 border-b border-slate-100 px-4 py-3">
        <div><div className="font-medium text-slate-900">Included {label.toLowerCase()}</div><div className="text-xs text-slate-500">Only these are discovered and available to questions, dashboards and reports.</div></div>
        {manage && <Button size="sm" onClick={() => save.mutate()} loading={save.isPending} disabled={!dirty || !sel?.length}>Save</Button>}
      </div>
      <div className="p-4">
        {q.isLoading && <div className="flex gap-2"><div className="skeleton h-9 w-32" /><div className="skeleton h-9 w-32" /><div className="skeleton h-9 w-32" /></div>}
        {q.error ? <ErrorBox error={q.error} /> : null}
        <div className="flex flex-wrap gap-2">
          {(q.data?.schemas || []).map((s: any) => {
            const on = !!sel?.includes(s.name);
            return (
              <label key={s.name} className={clsx("flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-1.5 text-sm transition", on ? "border-brand-500 bg-brand-50 text-brand-800" : "border-slate-200 text-slate-600 hover:bg-slate-50", !manage && "cursor-default")}>
                <input type="checkbox" disabled={!manage} checked={on} onChange={() => setSel((x) => (x || []).includes(s.name) ? (x || []).filter((y) => y !== s.name) : [...(x || []), s.name])} />
                {s.name}{s.table_count != null && <span className="text-xs text-slate-400">{s.table_count}</span>}
              </label>
            );
          })}
        </div>
      </div>
    </div>
  );
}
