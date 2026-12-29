// Saves a query of an answer as a dashboard widget. The widget keeps the query, not the numbers, so it can be refreshed.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LayoutDashboard } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { CHART_TYPES } from "./Chart";
import { Button, Modal, Select, errMsg, useToast } from "./ui";

type Props = { messageId: string; sqlId: string; defaultTitle: string; chartType?: string };

/** The button and its dialog. Shows nothing when dashboards are switched off or the user may not create them. */
export function SaveToDashboard({ chartType, ...props }: Props) {
  const { can, feature } = useAuth();
  const [open, setOpen] = useState(false);
  if (!feature("dashboards") || !can("dashboards.create")) return null;
  // Dashboards cannot draw every chart the chat can (radar); those are saved with the type that fits the data.
  const type = chartType && CHART_TYPES.includes(chartType) ? chartType : undefined;
  return (
    <>
      <button type="button" onClick={() => setOpen(true)} className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2 py-1 text-xs text-slate-600 hover:bg-slate-50"><LayoutDashboard className="h-3.5 w-3.5" /> Save to dashboard</button>
      {open && <SaveDialog {...props} chartType={type} onClose={() => setOpen(false)} />}
    </>
  );
}

function SaveDialog({ onClose, messageId, sqlId, defaultTitle, chartType }: Props & { onClose: () => void }) {
  const toast = useToast();
  const nav = useNavigate();
  const qc = useQueryClient();
  const dashes = useQuery<any[]>({ queryKey: ["dashboards"], queryFn: () => api.get("/v1/dashboards") });
  const editable = (dashes.data || []).filter((d) => d.can_edit);
  const [dash, setDash] = useState("");
  const [newName, setNewName] = useState("");
  const [title, setTitle] = useState(defaultTitle.slice(0, 200));
  const m = useMutation({
    mutationFn: async () => {
      let id = dash;
      if (!id) id = (await api.post("/v1/dashboards", { name: newName || "My dashboard" })).id;
      await api.post(`/v1/dashboards/${id}/widgets`, { title, message_id: messageId, sql_id: sqlId, chart_type: chartType });
      return id;
    },
    onSuccess: (id) => {
      toast("Widget added.");
      qc.invalidateQueries({ queryKey: ["dashboards"] });
      onClose();
      nav(`/app/dashboards/${id}`);
    },
    onError: (e) => toast(errMsg(e), "error"),
  });
  return (
    <Modal open onClose={onClose} title="Save to dashboard" footer={<><Button variant="secondary" onClick={onClose}>Cancel</Button><Button onClick={() => m.mutate()} loading={m.isPending}>Save</Button></>}>
      <div className="space-y-3">
        <label className="block text-sm"><span className="mb-1 block font-medium text-slate-700">Widget title</span>
          <input className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" value={title} onChange={(e) => setTitle(e.target.value)} /></label>
        <Select label="Dashboard" value={dash} onChange={(e) => setDash(e.target.value)}>
          <option value="">+ New dashboard</option>
          {editable.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </Select>
        {!dash && <label className="block text-sm"><span className="mb-1 block font-medium text-slate-700">New dashboard name</span>
          <input className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" placeholder="My dashboard" value={newName} onChange={(e) => setNewName(e.target.value)} /></label>}
        <p className="text-xs text-slate-500">The widget stores the validated SQL and re-runs it on refresh, so it always shows current data.</p>
      </div>
    </Modal>
  );
}
