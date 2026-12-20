import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Badge, Card, ErrorBox, PageHeader, Spinner, Tabs, Toggle, errMsg, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";

type WsFeature = {
  key: string; label: string; description: string; group: string; parent: string | null;
  enabled: boolean; platform_enabled: boolean; workspace_enabled: boolean; disabled_by: "platform" | "workspace" | null;
};
type PlatFeature = { key: string; label: string; description: string; group: string; parent: string | null; enabled: boolean; file_default: boolean; overridden: boolean };

function groups<T extends { group: string }>(list: T[]) {
  const m = new Map<string, T[]>();
  list.forEach((f) => m.set(f.group, [...(m.get(f.group) || []), f]));
  return [...m.entries()];
}

export default function AdminConsole() {
  const { me, can } = useAuth();
  const [tab, setTab] = useState("features");
  const tabs = [{ id: "features", label: "Workspace features" }];
  if (me?.user.is_platform_admin) tabs.push({ id: "platform", label: "Platform features" });
  if (!can("features.manage")) return <div className="p-10 text-center text-slate-500">Only workspace owners and admins can open the admin console.</div>;
  return (
    <div className="mx-auto max-w-4xl px-8 py-8">
      <PageHeader title="Admin console" description="Choose which features are active. A feature switched off here disappears from the app and its API returns “feature disabled”. Audit events are always recorded." />
      <Tabs value={tab} onChange={setTab} tabs={tabs} />
      {tab === "features" && <WorkspaceFeatures />}
      {tab === "platform" && <PlatformFeatures />}
    </div>
  );
}

function useSave<T>(url: string, queryKey: string[]) {
  const qc = useQueryClient();
  const toast = useToast();
  return useMutation({
    mutationFn: (changes: Record<string, boolean | null>) => api.put<T>(url, { features: changes }),
    onSuccess: (data) => {
      qc.setQueryData(queryKey, data);
      qc.invalidateQueries({ queryKey: ["org"] }); // re-evaluate navigation and buttons everywhere
      toast("Feature settings saved.");
    },
    onError: (e) => toast(errMsg(e), "error"),
  });
}

function WorkspaceFeatures() {
  const q = useQuery<{ features: WsFeature[]; can_manage: boolean }>({ queryKey: ["features"], queryFn: () => api.get("/v1/features") });
  const save = useSave<{ features: WsFeature[]; can_manage: boolean }>("/v1/features/workspace", ["features"]);
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  const all = q.data!.features;
  return (
    <div className="space-y-4">
      {groups(all).map(([group, items]) => (
        <Card key={group} title={group}>
          <ul className="divide-y divide-slate-100">
            {items.map((f) => {
              const forcedOff = f.disabled_by === "platform";
              const parentOff = !!f.parent && !all.find((x) => x.key === f.parent)?.enabled && f.workspace_enabled;
              return (
                <li key={f.key} className={`flex items-center justify-between gap-4 py-3 ${f.parent ? "pl-6" : ""}`}>
                  <div className="min-w-0">
                    <div className="flex items-center gap-2 text-sm font-medium text-slate-900">
                      {f.label}
                      {forcedOff && <Badge color="red">Disabled by platform</Badge>}
                      {!forcedOff && f.disabled_by === "workspace" && <Badge color="amber">Off</Badge>}
                      {parentOff && !forcedOff && <Badge>Needs {all.find((x) => x.key === f.parent)?.label}</Badge>}
                    </div>
                    <div className="text-xs text-slate-500">{f.description}</div>
                  </div>
                  <Toggle label={f.workspace_enabled && !forcedOff ? "On" : "Off"} checked={f.workspace_enabled && !forcedOff} disabled={forcedOff || save.isPending}
                    onChange={(v) => save.mutate({ [f.key]: v })} />
                </li>
              );
            })}
          </ul>
        </Card>
      ))}
    </div>
  );
}

function PlatformFeatures() {
  const q = useQuery<{ features: PlatFeature[]; config_file: string }>({ queryKey: ["platform-features"], queryFn: () => api.get("/v1/platform/features") });
  const save = useSave<{ features: PlatFeature[]; config_file: string }>("/v1/platform/features", ["platform-features"]);
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  return (
    <div className="space-y-4">
      <p className="rounded-lg bg-amber-50 p-3 text-xs text-amber-900">
        These switches apply to <b>every workspace</b> and override their choices. Defaults come from <code>{q.data!.config_file}</code>; a change made here overrides the file until you reset it.
      </p>
      {groups(q.data!.features).map(([group, items]) => (
        <Card key={group} title={group}>
          <ul className="divide-y divide-slate-100">
            {items.map((f) => (
              <li key={f.key} className={`flex items-center justify-between gap-4 py-3 ${f.parent ? "pl-6" : ""}`}>
                <div className="min-w-0">
                  <div className="flex items-center gap-2 text-sm font-medium text-slate-900">
                    {f.label}
                    {f.overridden && <Badge color="violet">Overridden (file: {f.file_default ? "on" : "off"})</Badge>}
                  </div>
                  <div className="text-xs text-slate-500">{f.description}</div>
                </div>
                <div className="flex items-center gap-3">
                  {f.overridden && <button className="text-xs text-brand-600 hover:underline" disabled={save.isPending} onClick={() => save.mutate({ [f.key]: null })}>Reset</button>}
                  <Toggle label={f.enabled ? "On" : "Off"} checked={f.enabled} disabled={save.isPending} onChange={(v) => save.mutate({ [f.key]: v })} />
                </div>
              </li>
            ))}
          </ul>
        </Card>
      ))}
    </div>
  );
}
