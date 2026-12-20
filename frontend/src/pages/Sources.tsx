import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Database, Plus, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { ConnectionForm, KindTile } from "../components/ConnectionForm";
import { Badge, Button, EmptyState, ErrorBox, Modal, PageHeader, SkeletonRows, StatusBadge } from "../components/ui";
import { api, fmtDate } from "../lib/api";
import { useAuth } from "../lib/auth";

export default function Sources() {
  const { can, feature } = useAuth();
  const nav = useNavigate();
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const list = useQuery<any[]>({ queryKey: ["connections"], queryFn: () => api.get("/v1/connections") });
  return (
    <div className="mx-auto max-w-6xl px-8 py-8">
      <PageHeader title="Data sources" description="Databases NexusAI can talk to: PostgreSQL, MySQL, SQL Server and MongoDB. Access is read-only and limited to the schemas, tables and columns you include."
        actions={can("connections.manage") && feature("data_connections") && <Button onClick={() => setAdding(true)}><Plus className="h-4 w-4" /> Connect database</Button>} />
      <div className="mb-6 flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50/60 px-4 py-2.5 text-sm text-emerald-900">
        <ShieldCheck className="h-4 w-4" /> Every query is checked before it runs: one read-only statement, only included objects, time and row limits, fully audited.
      </div>
      {list.isLoading && <SkeletonRows rows={3} />}
      <ErrorBox error={list.error} />
      {list.data?.length === 0 && <EmptyState icon={<Database className="h-8 w-8" />} title="No data sources yet" action={can("connections.manage") && feature("data_connections") && <Button onClick={() => setAdding(true)}>Connect a database</Button>}>Connect a database with a read-only login to start asking questions in plain language.</EmptyState>}
      <div className="grid gap-4 md:grid-cols-2">
        {(list.data || []).map((c, i) => (
          <Link key={c.id} to={`/app/sources/${c.id}`} style={{ animationDelay: `${i * 40}ms` }} className="card-hover animate-fade-up rounded-xl border border-slate-200 bg-surface p-5 hover:border-brand-500">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-3">
                <KindTile kind={c.kind} />
                <div>
                  <div className="flex items-center gap-2 font-medium text-slate-900">{c.name}{c.is_demo && <Badge color="violet">demo</Badge>}</div>
                  <div className="text-xs text-slate-500">{c.kind_label} · {c.config.host}{c.config.database ? `/${c.config.database}` : ""}</div>
                </div>
              </div>
              <div className="flex gap-1.5">{c.status !== "active" && <StatusBadge status={c.status} />}<StatusBadge status={c.health} /></div>
            </div>
            {c.description && <p className="mt-3 line-clamp-2 text-sm text-slate-500">{c.description}</p>}
            <div className="mt-3 flex flex-wrap gap-1.5">
              {(c.config.schemas || []).slice(0, 6).map((s: string) => <Badge key={s} color="blue">{s}</Badge>)}
            </div>
            <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
              <span>{c.table_count} {c.query_language === "mongo" ? "collections" : "tables"}</span><span>Schema v{c.schema_version ?? "—"}</span><span>Synced {fmtDate(c.last_synced_at)}</span>
            </div>
          </Link>
        ))}
      </div>
      <Modal open={adding} onClose={() => setAdding(false)} title="Connect a database" wide>
        <ConnectionForm onDone={(c) => { setAdding(false); qc.invalidateQueries({ queryKey: ["connections"] }); if (c) nav(`/app/sources/${c.id}`); }} />
      </Modal>
    </div>
  );
}
