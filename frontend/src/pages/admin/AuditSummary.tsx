import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { Badge, Card, ErrorBox, Spinner, StatusBadge } from "../../components/ui";
import { api, fmtDate } from "../../lib/api";
import { Stat, Table, Trend, lineSpec } from "./common";

/** Activity summary for a period: events per day, top actors/actions, sensitive actions, sign-in activity. */
export default function AuditSummary({ days, onPickAction, linkToLog }: { days: number; onPickAction?: (a: string) => void; linkToLog?: boolean }) {
  const q = useQuery<any>({ queryKey: ["audit-summary", days], queryFn: () => api.get(`/v1/audit/summary?days=${days}`) });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  const s = q.data;
  const pick = (a: string) => (onPickAction ? <button className="font-mono text-xs text-brand-600 hover:underline" onClick={() => onPickAction(a)}>{a}</button> : <Link className="font-mono text-xs text-brand-600 hover:underline" to={`/app/audit?action=${a}`}>{a}</Link>);
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <Stat label="Events" value={s.total} /><Stat label="Denied" value={s.by_outcome.denied || 0} tone={s.by_outcome.denied ? "warn" : undefined} />
        <Stat label="Failures" value={s.by_outcome.failure || 0} tone={s.by_outcome.failure ? "warn" : undefined} />
        <Stat label="Sensitive actions" value={s.sensitive.total} /><Stat label="Failed sign-ins" value={s.auth.failed_logins} tone={s.auth.failed_logins > 5 ? "warn" : undefined} />
        <Stat label="Lockouts" value={s.auth.lockouts} tone={s.auth.lockouts ? "bad" : undefined} />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Trend title="Events per day" empty={!s.per_day.length} spec={lineSpec("bar", "date", ["events", "denied", "failure"], s.per_day)} />
        <Card title="Sensitive actions" actions={linkToLog && <Link to="/app/audit?sensitive=true" className="text-xs text-brand-600 hover:underline">Open in audit log →</Link>}>
          <Table head={["Action", { l: "Events", right: true }]} rows={s.sensitive.by_action.map((a: any) => [pick(a.action), a.events])} empty="No sensitive actions in this period." />
        </Card>
        <Card title="Top actors"><Table head={["Actor", { l: "Events", right: true }]} rows={s.top_actors.map((a: any) => [a.actor, a.events])} empty="No activity." /></Card>
        <Card title="Top actions"><Table head={["Action", { l: "Events", right: true }]} rows={s.top_actions.map((a: any) => [pick(a.action), a.events])} empty="No activity." /></Card>
        {s.sensitive.recent.length > 0 && (
          <Card title="Latest sensitive events" className="lg:col-span-2">
            <Table head={["When", "Action", "Actor", "Outcome"]} rows={s.sensitive.recent.slice(0, 10).map((e: any) => [fmtDate(e.created_at), <Link key="a" className="font-mono text-xs text-brand-600 hover:underline" to={`/app/audit?event=${e.id}`}>{e.action}</Link>, e.actor_email || "system", <StatusBadge key="o" status={e.outcome} />])} />
          </Card>
        )}
      </div>
      <p className="text-xs text-slate-400">Sign-in figures cover this workspace's members. Failed attempts for unknown email addresses are not recorded. <Badge color="gray">{s.auth.logins} sign-ins</Badge></p>
    </div>
  );
}
