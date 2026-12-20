import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LayoutDashboard, Plus } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { Badge, Button, EmptyState, ErrorBox, Input, Modal, PageHeader, Select, Spinner, Textarea, errMsg, useToast } from "../components/ui";
import { api, fmtDate } from "../lib/api";
import { useAuth } from "../lib/auth";

export default function Dashboards() {
  const { can } = useAuth();
  const nav = useNavigate();
  const qc = useQueryClient();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ name: "", description: "", visibility: "private" });
  const list = useQuery<any[]>({ queryKey: ["dashboards"], queryFn: () => api.get("/v1/dashboards") });
  const create = useMutation({
    mutationFn: () => api.post("/v1/dashboards", form),
    onSuccess: (d) => { qc.invalidateQueries({ queryKey: ["dashboards"] }); nav(`/app/dashboards/${d.id}`); },
    onError: (e) => toast(errMsg(e), "error"),
  });
  const openNew = () => { setForm({ name: "", description: "", visibility: "private" }); setOpen(true); };
  return (
    <div className="mx-auto max-w-6xl px-8 py-8">
      <PageHeader title="Dashboards" description="Live widgets backed by validated, read-only queries." actions={can("dashboards.create") && <Button onClick={openNew}><Plus className="h-4 w-4" /> New dashboard</Button>} />
      {list.isLoading && <Spinner />}
      <ErrorBox error={list.error} />
      {list.data?.length === 0 && <EmptyState icon={<LayoutDashboard className="h-8 w-8" />} title="No dashboards yet" action={can("dashboards.create") && <Button onClick={openNew}>Create a dashboard</Button>}>Create one here, generate one from a description, or save any chart from a chat answer.</EmptyState>}
      <div className="grid gap-4 md:grid-cols-3">
        {(list.data || []).map((d) => (
          <Link key={d.id} to={`/app/dashboards/${d.id}`} className="rounded-xl border border-slate-200 bg-surface p-5 hover:border-brand-500">
            <div className="flex items-start justify-between"><span className="font-medium text-slate-900">{d.name}</span><Badge color={d.visibility === "org" ? "blue" : "gray"}>{d.visibility === "org" ? "shared" : "private"}</Badge></div>
            {d.description && <p className="mt-1 line-clamp-2 text-sm text-slate-500">{d.description}</p>}
            <div className="mt-3 text-xs text-slate-400">{d.widget_count} widgets · updated {fmtDate(d.updated_at)}</div>
          </Link>
        ))}
      </div>
      <Modal open={open} onClose={() => setOpen(false)} title="New dashboard" footer={<><Button variant="secondary" onClick={() => setOpen(false)}>Cancel</Button><Button onClick={() => create.mutate()} loading={create.isPending} disabled={!form.name}>Create</Button></>}>
        <div className="space-y-3">
          <Input label="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          <Textarea label="Description" rows={2} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
          <Select label="Visibility" value={form.visibility} onChange={(e) => setForm({ ...form, visibility: e.target.value })}><option value="private">Private to me</option><option value="org">Shared with workspace</option></Select>
        </div>
      </Modal>
    </div>
  );
}
