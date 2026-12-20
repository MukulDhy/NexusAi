import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Badge, Card, ErrorBox, Input, Select, Spinner } from "../../components/ui";
import { api } from "../../lib/api";
import { CopyButton, Empty, useMonitor } from "./common";

const LEVEL_COLOR: Record<string, string> = { ERROR: "red", CRITICAL: "red", WARNING: "amber", INFO: "blue", DEBUG: "gray" };

/** Platform admins only: recent server log lines from the API process's in-memory ring buffer. */
export default function Logs({ initialRequestId = "" }: { initialRequestId?: string }) {
  const { auto } = useMonitor();
  const [f, setF] = useState({ level: "", q: "", request_id: initialRequestId, logger: "" });
  const qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v) as [string, string][]);
  const q = useQuery<any>({ queryKey: ["logs", qs.toString()], queryFn: () => api.get(`/v1/platform/logs?limit=300&${qs}`), refetchInterval: auto ? 5000 : false });
  return (
    <div className="space-y-3">
      <p className="text-sm text-slate-500">Recent lines from this API server's memory (secrets and email addresses are redacted before they are stored; the buffer resets on restart). For history, use your log platform: the same lines are written to stdout as JSON.</p>
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        <Select aria-label="Minimum level" value={f.level} onChange={(e) => setF({ ...f, level: e.target.value })}><option value="">All levels</option><option>INFO</option><option>WARNING</option><option>ERROR</option></Select>
        <Input aria-label="Search text" placeholder="Search text" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
        <Input aria-label="Request id" placeholder="Request id" className="font-mono" value={f.request_id} onChange={(e) => setF({ ...f, request_id: e.target.value.trim() })} />
        <Input aria-label="Logger prefix" placeholder="Logger, e.g. nexus.jobs" value={f.logger} onChange={(e) => setF({ ...f, logger: e.target.value.trim() })} />
      </div>
      {q.isLoading && <Spinner />}
      <ErrorBox error={q.error} />
      {q.data && (
        <Card title={`${q.data.lines.length} line${q.data.lines.length === 1 ? "" : "s"}`} actions={<span className="text-xs text-slate-400">buffer {q.data.buffered}/{q.data.capacity}</span>}>
          {q.data.lines.length === 0 ? <Empty>No log lines match.</Empty> : (
            <div className="max-h-[32rem] overflow-auto font-mono text-[11px]">
              {q.data.lines.map((l: any, i: number) => (
                <div key={i} className="border-b border-slate-100 py-1">
                  <span className="text-slate-400">{l.ts.slice(11, 19)}</span>{" "}<Badge color={LEVEL_COLOR[l.level] || "gray"}>{l.level}</Badge>{" "}
                  <span className="text-slate-500">{l.logger}</span> <span className="text-slate-800">{l.msg}</span>
                  {l.request_id && <button className="ml-2 text-brand-600 hover:underline" onClick={() => setF({ ...f, request_id: l.request_id })}>{l.request_id}</button>}
                  {l.exc && <details className="ml-4"><summary className="cursor-pointer text-slate-500">traceback <CopyButton text={l.exc} /></summary><pre className="mt-1 overflow-auto whitespace-pre-wrap text-red-700">{l.exc}</pre></details>}
                </div>
              ))}
            </div>
          )}
        </Card>
      )}
      {q.data?.note && <p className="text-xs text-slate-400">{q.data.note}</p>}
    </div>
  );
}
