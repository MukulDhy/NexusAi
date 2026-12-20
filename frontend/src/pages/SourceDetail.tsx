import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { Key, Link2, Lock, Play, Plus, RefreshCw, Search, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router";
import { ChartView, DataTable } from "../components/Chart";
import { BackLink, Badge, Button, Card, EmptyState, ErrorBox, Input, Modal, PageHeader, Select, Spinner, StatusBadge, Tabs, Textarea, Toggle, errMsg, useToast } from "../components/ui";
import { api, fmtDate, fmtNumber } from "../lib/api";
import { useAuth } from "../lib/auth";
import { ConnectionForm, IncludedSchemas, KindTile } from "../components/ConnectionForm";

export default function SourceDetail() {
  const { id } = useParams();
  const { can } = useAuth();
  const nav = useNavigate();
  const qc = useQueryClient();
  const toast = useToast();
  const [tab, setTab] = useState("schema");
  const [editing, setEditing] = useState(false);
  const [version, setVersion] = useState<number | undefined>();
  const schema = useQuery<any>({ queryKey: ["schema", id, version], queryFn: () => api.get(`/v1/connections/${id}/schema${version ? `?version=${version}` : ""}`), placeholderData: keepPreviousData });
  const manage = can("connections.manage");
  const c = schema.data?.connection;
  const refresh = () => { qc.invalidateQueries({ queryKey: ["schema", id] }); qc.invalidateQueries({ queryKey: ["connections"] }); };

  const check = useMutation({ mutationFn: () => api.post(`/v1/connections/${id}/check`), onSuccess: (r) => { toast(r.ok ? "Connection healthy." : `Check failed: ${r.error}`, r.ok ? "ok" : "error"); refresh(); }, onError: (e) => toast(errMsg(e), "error") });
  const sync = useMutation({
    mutationFn: () => api.post(`/v1/connections/${id}/refresh`),
    onSuccess: async (r) => {
      toast("Schema refresh queued.");
      try {
        for (let i = 0; i < 30; i++) {
          await new Promise((res) => setTimeout(res, 1500));
          const j = await api.get(`/v1/jobs/${r.job_id}`);
          if (["succeeded", "failed", "cancelled"].includes(j.status)) {
            toast(j.status === "succeeded" ? "Schema refreshed." : `Refresh ${j.status}: ${j.error || ""}`, j.status === "succeeded" ? "ok" : "error");
            break;
          }
        }
      } catch (e) {
        toast(errMsg(e), "error");
      }
      setVersion(undefined);
      refresh();
    },
    onError: (e) => toast(errMsg(e), "error"),
  });
  const setStatus = useMutation({ mutationFn: (status: string) => api.patch(`/v1/connections/${id}`, { status }), onSuccess: refresh, onError: (e) => toast(errMsg(e), "error") });
  const remove = useMutation({ mutationFn: () => api.del(`/v1/connections/${id}`), onSuccess: () => { qc.invalidateQueries({ queryKey: ["connections"] }); nav("/app/sources", { replace: true }); }, onError: (e) => toast(errMsg(e), "error") });

  if (schema.isLoading) return <Spinner />;
  if (schema.error) return <div className="p-8"><ErrorBox error={schema.error} /></div>;
  return (
    <div className="mx-auto max-w-7xl px-8 py-8">
      <BackLink to="/app/sources">Data sources</BackLink>
      <PageHeader title={<span className="flex items-center gap-3"><KindTile kind={c.kind} size="sm" />{c.name}</span>}
        description={<span className="flex flex-wrap items-center gap-2">{c.kind_label} · {c.config.host}:{c.config.port}/{c.config.database} · <StatusBadge status={c.health} /> {c.is_demo && <Badge color="violet">demo</Badge>} {c.status !== "active" && <StatusBadge status={c.status} />}</span>}
        actions={manage && <>
          <Toggle label={c.status === "active" ? "Enabled" : "Disabled"} checked={c.status === "active"} onChange={(v) => setStatus.mutate(v ? "active" : "disabled")} />
          <Button variant="secondary" onClick={() => check.mutate()} loading={check.isPending}>Check health</Button>
          <Button variant="secondary" onClick={() => sync.mutate()} loading={sync.isPending}><RefreshCw className="h-4 w-4" /> Refresh schema</Button>
          {!c.is_demo && <Button variant="secondary" onClick={() => setEditing(true)}>Edit connection</Button>}
          <Button variant="danger" onClick={() => confirm(`Delete "${c.name}"? Dashboards using it will stop refreshing.`) && remove.mutate()}><Trash2 className="h-4 w-4" /></Button>
        </>} />
      {c.health === "error" && c.health_message && <div className="mb-4"><ErrorBox error={{ message: `Last health check failed: ${c.health_message}` }} /></div>}
      <Tabs value={tab} onChange={setTab} tabs={[{ id: "schema", label: `Schema (${schema.data.tables.length})` }, { id: "query", label: "Query runner" }, { id: "glossary", label: `Glossary (${schema.data.notes.length})` }, { id: "versions", label: `Versions (${schema.data.versions.length})` }, { id: "access", label: "Access" }]} />
      {tab === "schema" && <SchemaExplorer data={schema.data} version={version} setVersion={setVersion} />}
      {tab === "query" && <QueryRunner connId={id!} disabled={c.status !== "active"} conn={c} tables={schema.data.tables} />}
      {tab === "glossary" && <Glossary connId={id!} notes={schema.data.notes} tables={schema.data.tables} manage={manage} onChange={refresh} />}
      {tab === "versions" && <Versions versions={schema.data.versions} onView={(v) => { setVersion(v); setTab("schema"); }} />}
      {tab === "access" && (
        <div className="space-y-4">
          <IncludedSchemas connId={c.id} label={c.schema_label || "Schemas"} manage={manage} onSaved={refresh} />
          <AccessEditor key={schema.data.version ?? 0} conn={c} tables={schema.data.tables} manage={manage} onSaved={refresh} />
        </div>
      )}
      <Modal open={editing} onClose={() => setEditing(false)} title="Edit connection" wide>
        <ConnectionForm initial={c} existingId={c.id} onDone={(x) => { setEditing(false); if (x) refresh(); }} />
      </Modal>
    </div>
  );
}

function SchemaExplorer({ data, version, setVersion }: { data: any; version?: number; setVersion: (v?: number) => void }) {
  const [q, setQ] = useState("");
  const [sel, setSel] = useState<string | null>(data.tables[0] ? `${data.tables[0].schema}.${data.tables[0].name}` : null);
  const needle = q.trim().toLowerCase();
  const tables = data.tables.filter((t: any) => !needle || `${t.schema}.${t.name}`.toLowerCase().includes(needle) || t.columns.some((c: any) => c.name.toLowerCase().includes(needle)));
  const t = data.tables.find((x: any) => `${x.schema}.${x.name}` === sel);
  const notesFor = (target: string) => data.notes.filter((n: any) => n.target === target);
  if (!data.tables.length) return <EmptyState title="No schema discovered yet">Refresh the schema to discover tables.</EmptyState>;
  return (
    <div className="grid gap-4 lg:grid-cols-[280px_1fr]">
      <div className="rounded-xl border border-slate-200 bg-surface">
        <div className="border-b border-slate-100 p-2">
          <div className="relative"><Search className="absolute top-2.5 left-2.5 h-3.5 w-3.5 text-slate-400" /><input aria-label="Search tables and columns" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search tables & columns" className="w-full rounded-lg border border-slate-200 py-1.5 pr-2 pl-8 text-sm outline-none" /></div>
          {version && <div className="mt-2 flex items-center justify-between rounded-md bg-amber-50 px-2 py-1 text-xs text-amber-800">Viewing version {version}<button className="underline" onClick={() => setVersion(undefined)}>latest</button></div>}
        </div>
        <ul className="max-h-[60vh] overflow-y-auto p-1">
          {tables.map((x: any) => {
            const fq = `${x.schema}.${x.name}`;
            return (
              <li key={fq}>
                <button onClick={() => setSel(fq)} className={clsx("flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-sm", sel === fq ? "bg-brand-50 text-brand-700" : "hover:bg-slate-50", !x.permitted && "text-slate-400")}>
                  <span className="truncate">{x.schema !== "public" && <span className="text-slate-400">{x.schema}.</span>}{x.name}</span>
                  <span className="flex shrink-0 items-center gap-1 text-[11px] text-slate-400">{!x.permitted && <Lock className="h-3 w-3" />}{x.row_estimate != null ? fmtNumber(x.row_estimate) : ""}</span>
                </button>
              </li>
            );
          })}
        </ul>
      </div>
      {t && (
        <Card title={<span>{t.schema}.{t.name} {!t.permitted && <Badge color="gray"><Lock className="h-3 w-3" /> not permitted</Badge>}</span>} actions={<span className="text-xs text-slate-500">~{fmtNumber(t.row_estimate)} rows · {t.columns.length} columns</span>}>
          {t.description && <p className="mb-3 text-sm text-slate-600">{t.description}</p>}
          {notesFor(`${t.schema}.${t.name}`).map((n: any) => <p key={n.id} className="mb-2 rounded-lg bg-brand-50 p-2 text-sm text-brand-900"><b>Glossary:</b> {n.description}</p>)}
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-slate-500"><tr><th className="py-1.5">Column</th><th>Type</th><th>Nullable</th><th>Notes</th></tr></thead>
            <tbody>
              {t.columns.map((col: any) => {
                const fk = t.foreign_keys.find((f: any) => (f.columns || [f.column]).includes(col.name));
                const notes = notesFor(`${t.schema}.${t.name}.${col.name}`);
                return (
                  <tr key={col.name} className={clsx("border-t border-slate-100", !col.permitted && "text-slate-400")}>
                    <td className="py-1.5 font-medium">
                      <span className="inline-flex items-center gap-1">{col.pk && <Key className="h-3 w-3 text-amber-500" aria-label="primary key" />}{col.name}{!col.permitted && <Lock className="h-3 w-3" aria-label="not permitted" />}</span>
                    </td>
                    <td className="font-mono text-xs">{col.type}</td>
                    <td className="text-xs">{col.nullable ? "yes" : "no"}</td>
                    <td className="text-xs text-slate-500">
                      {fk && <span className="mr-2 inline-flex items-center gap-1"><Link2 className="h-3 w-3" />{fk.ref_table || fk.references_table}.{(fk.ref_columns || fk.references_columns || [])[0] ?? ""}</span>}
                      {col.description}{notes.map((n: any) => <span key={n.id} className="text-brand-700"> {n.description}</span>)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
}

function exampleQuery(conn: any, tables: any[]): string {
  const t = tables.find((x: any) => x.permitted) || tables[0];
  if (conn.query_language === "mongo") {
    return JSON.stringify({ collection: t?.name || "orders", pipeline: [{ $match: {} }, { $limit: 20 }] }, null, 2);
  }
  if (conn.is_demo) return "SELECT c.name AS category, COUNT(*) AS products\nFROM products p\nJOIN categories c ON c.category_id = p.category_id\nGROUP BY 1\nORDER BY 2 DESC";
  if (!t) return "SELECT 1";
  if (conn.dialect === "tsql") return `SELECT TOP 20 *\nFROM [${t.schema}].[${t.name}]`;
  if (conn.dialect === "mysql") return `SELECT *\nFROM \`${t.schema}\`.\`${t.name}\`\nLIMIT 20`;
  return `SELECT *\nFROM "${t.schema}"."${t.name}"\nLIMIT 20`;
}

function QueryRunner({ connId, disabled, conn, tables }: { connId: string; disabled: boolean; conn: any; tables: any[] }) {
  const mongo = conn.query_language === "mongo";
  const [sql, setSql] = useState(() => exampleQuery(conn, tables));
  const run = useMutation({ mutationFn: () => api.post(`/v1/connections/${connId}/query`, { sql }) });
  const res: any = run.data;
  const label = mongo ? "Aggregation pipeline (JSON)" : `SQL · ${conn.dialect === "tsql" ? "T-SQL" : conn.dialect === "mysql" ? "MySQL" : "PostgreSQL"}`;
  return (
    <div className="space-y-4">
      <Card title={label} actions={<Button size="sm" onClick={() => run.mutate()} loading={run.isPending} disabled={disabled || !sql.trim()}><Play className="h-3.5 w-3.5" /> Run</Button>}>
        <textarea aria-label={mongo ? "MongoDB query" : "SQL query"} spellCheck={false} value={sql} onChange={(e) => setSql(e.target.value)} onKeyDown={(e) => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && !disabled && !run.isPending && sql.trim()) run.mutate(); }}
          className="h-44 w-full rounded-lg border border-slate-200 bg-ink-900 p-3 font-mono text-[13px] text-ink-100 outline-none" />
        <p className="mt-2 text-xs text-slate-500">
          {mongo
            ? <>Format: {"{"}"collection": "name", "pipeline": [ stages ]{"}"}. Read-only stages only ($match, $group, $project, $sort, $limit, $lookup, $unwind…); $out, $merge, $where and server-side JavaScript are rejected. </>
            : <>Only a single SELECT is allowed. </>}
          Queries run read-only with a timeout and row limit, restricted to included {mongo ? "collections and fields" : "tables and columns"}. Every execution is audited. Ctrl+Enter to run.
        </p>
      </Card>
      <ErrorBox error={run.error} />
      {res && (
        <Card title={`Result · ${res.row_count} rows${res.truncated ? " (truncated)" : ""} · ${res.duration_ms} ms`}>
          {res.chart && res.chart.type !== "table" ? <ChartView spec={res.chart} /> : <DataTable columns={res.columns} rows={res.rows} />}
          {res.sql && <details className="mt-3 text-xs text-slate-500"><summary className="cursor-pointer">Executed {mongo ? "pipeline" : "SQL"} (after policy rewrite)</summary><pre className="mt-1 overflow-auto rounded bg-slate-50 p-2">{res.sql}</pre></details>}
        </Card>
      )}
    </div>
  );
}

function Glossary({ connId, notes, tables, manage, onChange }: { connId: string; notes: any[]; tables: any[]; manage: boolean; onChange: () => void }) {
  const toast = useToast();
  const [edit, setEdit] = useState<any>(null);
  const save = useMutation({
    mutationFn: () => {
      const body = { kind: edit.kind, target: edit.target, description: edit.description, sql_hint: edit.sql_hint || "" };
      return edit.id ? api.put(`/v1/connections/${connId}/notes/${edit.id}`, body) : api.post(`/v1/connections/${connId}/notes`, body);
    },
    onSuccess: () => { setEdit(null); onChange(); },
    onError: (e) => toast(errMsg(e), "error"),
  });
  const del = async (n: any) => {
    if (!confirm("Delete this glossary entry?")) return;
    await api.del(`/v1/connections/${connId}/notes/${n.id}`).catch((e) => toast(errMsg(e), "error"));
    onChange();
  };
  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <p className="text-sm text-slate-500">Business definitions the AI uses when writing SQL, e.g. "net revenue excludes returns" or "active customer = ordered in last 90 days".</p>
        {manage && <Button size="sm" onClick={() => setEdit({ kind: "metric", target: "", description: "", sql_hint: "" })}><Plus className="h-3.5 w-3.5" /> Add entry</Button>}
      </div>
      {notes.length === 0 ? <EmptyState title="No glossary entries">Add metric definitions and table descriptions to improve answer accuracy.</EmptyState> : (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-surface">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500"><tr><th className="px-3 py-2">Kind</th><th>Target</th><th>Definition</th><th>SQL hint</th><th /></tr></thead>
            <tbody>
              {notes.map((n) => (
                <tr key={n.id} className="border-t border-slate-100 align-top">
                  <td className="px-3 py-2"><Badge color={n.kind === "metric" ? "blue" : "gray"}>{n.kind}</Badge></td>
                  <td className="py-2 font-medium">{n.target}</td>
                  <td className="py-2 text-slate-600">{n.description}</td>
                  <td className="py-2 font-mono text-xs text-slate-500">{n.sql_hint}</td>
                  <td className="py-2 pr-3 text-right whitespace-nowrap">{manage && <><button className="text-xs text-brand-600" onClick={() => setEdit(n)}>Edit</button> <button className="ml-2 text-xs text-red-600" onClick={() => del(n)}>Delete</button></>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Modal open={!!edit} onClose={() => setEdit(null)} title={edit?.id ? "Edit glossary entry" : "New glossary entry"} footer={<><Button variant="secondary" onClick={() => setEdit(null)}>Cancel</Button><Button onClick={() => save.mutate()} loading={save.isPending} disabled={!edit?.target?.trim() || !edit?.description?.trim()}>Save</Button></>}>
        {edit && (
          <div className="space-y-3">
            <Select label="Kind" value={edit.kind} onChange={(e) => setEdit({ ...edit, kind: e.target.value })}><option value="metric">Metric</option><option value="table">Table</option><option value="column">Column</option></Select>
            <Input label={edit.kind === "metric" ? "Metric name" : edit.kind === "table" ? "Table (schema.table)" : "Column (schema.table.column)"} value={edit.target} list="glossary-targets" onChange={(e) => setEdit({ ...edit, target: e.target.value })} />
            <datalist id="glossary-targets">{tables.flatMap((t) => [`${t.schema}.${t.name}`, ...t.columns.map((c: any) => `${t.schema}.${t.name}.${c.name}`)]).map((x) => <option key={x} value={x} />)}</datalist>
            <Textarea label="Definition" rows={3} value={edit.description} onChange={(e) => setEdit({ ...edit, description: e.target.value })} />
            <Textarea label="SQL hint (optional)" rows={2} className="font-mono" value={edit.sql_hint} onChange={(e) => setEdit({ ...edit, sql_hint: e.target.value })} />
          </div>
        )}
      </Modal>
    </div>
  );
}

function Versions({ versions, onView }: { versions: any[]; onView: (v: number) => void }) {
  return (
    <div className="space-y-3">
      {versions.map((v) => {
        const d = v.diff || {};
        const changes = d.initial ? ["Initial discovery"] : [
          ...(d.added_tables || []).map((x: string) => `+ table ${x}`), ...(d.removed_tables || []).map((x: string) => `− table ${x}`),
          ...(d.added_columns || []).map((x: string) => `+ column ${x}`), ...(d.removed_columns || []).map((x: string) => `− column ${x}`),
          ...(d.type_changes || []).map((x: any) => `~ ${x.column}: ${x.from} → ${x.to}`),
        ];
        return (
          <div key={v.version} className="rounded-xl border border-slate-200 bg-surface p-4">
            <div className="flex items-center justify-between"><div className="font-medium">Version {v.version} <span className="text-sm font-normal text-slate-500">· {fmtDate(v.created_at)}</span></div><Button size="sm" variant="secondary" onClick={() => onView(v.version)}>View schema</Button></div>
            <ul className="mt-2 font-mono text-xs text-slate-600">{changes.length ? changes.map((c) => <li key={c}>{c}</li>) : <li>No structural changes</li>}</ul>
          </div>
        );
      })}
    </div>
  );
}

function AccessEditor({ conn, tables, manage, onSaved }: { conn: any; tables: any[]; manage: boolean; onSaved: () => void }) {
  const toast = useToast();
  const initial = useMemo(() => {
    const allowed = conn.allowed?.tables || {};
    const restricted = Object.keys(allowed).length > 0;
    const m: Record<string, { on: boolean; cols: string[] | "*" }> = {};
    for (const t of tables) {
      const fq = `${t.schema}.${t.name}`;
      const a = allowed[fq];
      m[fq] = restricted ? { on: !!a, cols: !a || a.includes("*") ? "*" : a } : { on: true, cols: "*" };
    }
    return { restricted, m };
  }, [conn, tables]);
  const [restricted, setRestricted] = useState(initial.restricted);
  const [m, setM] = useState(initial.m);
  const [roles, setRoles] = useState<string[]>(conn.access_roles);
  const [open, setOpen] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => {
      const tablesOut: Record<string, string[]> = {};
      if (restricted) for (const [fq, v] of Object.entries(m)) if (v.on) tablesOut[fq] = v.cols === "*" ? ["*"] : v.cols;
      if (restricted && Object.keys(tablesOut).length === 0) throw new Error("Allow at least one table, or turn restrictions off.");
      return api.patch(`/v1/connections/${conn.id}`, { allowed: { tables: tablesOut }, access_roles: roles });
    },
    onSuccess: () => { toast("Access settings saved."); onSaved(); },
    onError: (e) => toast(errMsg(e), "error"),
  });
  return (
    <div className="space-y-4">
      <Card title="Roles">
        <div className="flex gap-4 text-sm">
          <label className="flex items-center gap-1.5 text-slate-500"><input type="checkbox" checked disabled /> Owners & admins</label>
          {["analyst", "viewer"].map((r) => (
            <label key={r} className="flex items-center gap-1.5 capitalize"><input type="checkbox" disabled={!manage} checked={roles.includes(r)} onChange={() => setRoles(roles.includes(r) ? roles.filter((x) => x !== r) : [...roles, r])} /> {r}s</label>
          ))}
        </div>
      </Card>
      <Card title="Table & column allow-list" actions={manage && <Toggle label="Restrict to selected tables" checked={restricted} onChange={setRestricted} />}>
        {!restricted ? <p className="text-sm text-slate-500">All discovered tables and columns are queryable (still read-only). Turn on restrictions to hide sensitive tables or columns from the AI and from users.</p> : (
          <ul className="divide-y divide-slate-100">
            {tables.map((t) => {
              const fq = `${t.schema}.${t.name}`;
              const v = m[fq];
              return (
                <li key={fq} className="py-2">
                  <div className="flex items-center justify-between">
                    <label className="flex items-center gap-2 text-sm font-medium"><input type="checkbox" disabled={!manage} checked={v.on} onChange={() => setM({ ...m, [fq]: { ...v, on: !v.on } })} /> {fq}</label>
                    {v.on && <button className="text-xs text-brand-600" onClick={() => setOpen(open === fq ? null : fq)}>{v.cols === "*" ? "All columns" : `${v.cols.length} of ${t.columns.length} columns`} ▾</button>}
                  </div>
                  {open === fq && v.on && (
                    <div className="mt-2 ml-6 flex flex-wrap gap-x-4 gap-y-1">
                      {t.columns.map((c: any) => {
                        const checked = v.cols === "*" || v.cols.includes(c.name);
                        const toggle = () => {
                          const cur = v.cols === "*" ? t.columns.map((x: any) => x.name) : v.cols;
                          const next = checked ? cur.filter((x: string) => x !== c.name) : [...cur, c.name];
                          setM({ ...m, [fq]: { ...v, cols: next.length === t.columns.length ? "*" : next } });
                        };
                        return <label key={c.name} className="flex items-center gap-1.5 text-xs"><input type="checkbox" disabled={!manage} checked={checked} onChange={toggle} />{c.name}</label>;
                      })}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </Card>
      {manage && <div className="flex justify-end"><Button onClick={() => save.mutate()} loading={save.isPending}>Save access settings</Button></div>}
    </div>
  );
}
