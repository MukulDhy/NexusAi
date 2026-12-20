import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";
import { Badge, Button, Card, ErrorBox, Input, Modal, PageHeader, Select, Spinner, errMsg, useToast } from "../components/ui";
import { api, fmtDate } from "../lib/api";
import { useAuth } from "../lib/auth";

const RANK: Record<string, number> = { owner: 4, admin: 3, analyst: 2, viewer: 1 };
const ROLE_HELP: Record<string, string> = {
  owner: "Everything, including billing and deleting the workspace.",
  admin: "Manage members (below admin), data sources, documents, AI settings, approvals, audit.",
  analyst: "Ask questions, create dashboards and reports, run research.",
  viewer: "View shared dashboards, reports and permitted documents.",
};

export default function Team() {
  const { can, org, refresh, feature } = useAuth();
  const manage = can("members.manage");
  const qc = useQueryClient();
  const nav = useNavigate();
  const toast = useToast();
  const [inviting, setInviting] = useState(false);
  const [inv, setInv] = useState({ email: "", role: "analyst" });
  const members = useQuery<any[]>({ queryKey: ["members"], queryFn: () => api.get("/v1/org/members") });
  const invites = useQuery<any[]>({ queryKey: ["invitations"], queryFn: () => api.get("/v1/org/invitations"), enabled: manage });
  const myRank = RANK[org?.role || "viewer"];
  const assignable = Object.keys(RANK).filter((r) => org?.role === "owner" || RANK[r] < myRank);
  const r = () => { qc.invalidateQueries({ queryKey: ["members"] }); qc.invalidateQueries({ queryKey: ["invitations"] }); };
  const invite = useMutation({ mutationFn: () => api.post("/v1/org/invitations", inv), onSuccess: () => { toast(`Invitation sent to ${inv.email}.`); setInviting(false); setInv({ email: "", role: "analyst" }); r(); }, onError: (e) => toast(errMsg(e), "error") });
  const role = useMutation({ mutationFn: ({ id, role }: any) => api.patch(`/v1/org/members/${id}`, { role }), onSuccess: () => { r(); refresh(); }, onError: (e) => toast(errMsg(e), "error") });
  const remove = useMutation({
    mutationFn: (m: any) => api.del(`/v1/org/members/${m.id}`),
    onSuccess: async (_, m: any) => { if (m.is_you) { await refresh(); nav("/onboarding"); } else r(); },
    onError: (e) => toast(errMsg(e), "error"),
  });
  const revoke = useMutation({ mutationFn: (id: string) => api.del(`/v1/org/invitations/${id}`), onSuccess: r, onError: (e) => toast(errMsg(e), "error") });
  return (
    <div className="mx-auto max-w-5xl px-8 py-8">
      <PageHeader title="Team" description="Members of this workspace and their roles." actions={manage && feature("team_invites") && <Button onClick={() => setInviting(true)}><Plus className="h-4 w-4" /> Invite member</Button>} />
      {members.isLoading && <Spinner />}
      <ErrorBox error={members.error} />
      <Card title={`Members (${members.data?.length ?? 0})`}>
        <table className="w-full text-left text-sm">
          <thead className="text-xs text-slate-500"><tr><th className="pb-2">Name</th><th>Role</th><th>Joined</th><th /></tr></thead>
          <tbody>
            {(members.data || []).map((m) => {
              const canEdit = manage && !m.is_you && (org?.role === "owner" || RANK[m.role] < myRank);
              return (
                <tr key={m.id} className="border-t border-slate-100">
                  <td className="py-2.5"><div className="font-medium text-slate-800">{m.full_name} {m.is_you && <Badge>you</Badge>}</div><div className="text-xs text-slate-500">{m.email}</div></td>
                  <td>{canEdit ? <select aria-label={`Role for ${m.full_name}`} value={m.role} onChange={(e) => role.mutate({ id: m.id, role: e.target.value })} className="rounded-md border border-slate-200 px-2 py-1 text-sm capitalize">{assignable.map((x) => <option key={x} value={x}>{x}</option>)}</select> : <span className="capitalize">{m.role}</span>}</td>
                  <td className="text-xs text-slate-500">{fmtDate(m.joined_at)}</td>
                  <td className="text-right">
                    {(canEdit || m.is_you) && <Button size="sm" variant="ghost" onClick={() => confirm(m.is_you ? "Leave this workspace?" : `Remove ${m.full_name}?`) && remove.mutate(m)}><Trash2 className="h-3.5 w-3.5" /> {m.is_you ? "Leave" : "Remove"}</Button>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Card>
      {manage && (invites.data?.length || 0) > 0 && (
        <Card className="mt-4" title="Pending invitations">
          <ul className="divide-y divide-slate-100">
            {invites.data!.map((i) => (
              <li key={i.id} className="flex items-center justify-between py-2 text-sm">
                <span>{i.email} <Badge>{i.role}</Badge> <span className="text-xs text-slate-400">expires {fmtDate(i.expires_at)}</span></span>
                <Button size="sm" variant="ghost" onClick={() => revoke.mutate(i.id)}>Revoke</Button>
              </li>
            ))}
          </ul>
        </Card>
      )}
      <Card className="mt-4" title="Roles">
        <dl className="grid gap-2 text-sm sm:grid-cols-2">{Object.entries(ROLE_HELP).map(([k, v]) => <div key={k}><dt className="font-medium capitalize">{k}</dt><dd className="text-slate-500">{v}</dd></div>)}</dl>
      </Card>
      <Modal open={inviting} onClose={() => setInviting(false)} title="Invite a member" footer={<><Button variant="secondary" onClick={() => setInviting(false)}>Cancel</Button><Button onClick={() => invite.mutate()} loading={invite.isPending} disabled={!inv.email}>Send invitation</Button></>}>
        <div className="space-y-3">
          <Input label="Email" type="email" value={inv.email} onChange={(e) => setInv({ ...inv, email: e.target.value })} />
          <Select label="Role" value={inv.role} onChange={(e) => setInv({ ...inv, role: e.target.value })}>{assignable.map((x) => <option key={x} value={x} className="capitalize">{x}</option>)}</Select>
          <p className="text-xs text-slate-500">{ROLE_HELP[inv.role]} The invitation link expires in 7 days.</p>
        </div>
      </Modal>
    </div>
  );
}
