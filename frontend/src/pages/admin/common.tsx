import { useQuery } from "@tanstack/react-query";
import { Copy } from "lucide-react";
import { createContext, ReactNode, useContext } from "react";
import { ChartSpec, ChartView } from "../../components/Chart";
import { Card, ErrorBox, Spinner, useToast } from "../../components/ui";
import { api, fmtNumber } from "../../lib/api";

export const RANGES = [
  { id: "1h", label: "Last hour" }, { id: "6h", label: "Last 6 hours" }, { id: "24h", label: "Last 24 hours" },
  { id: "7d", label: "Last 7 days" }, { id: "30d", label: "Last 30 days" }, { id: "90d", label: "Last 90 days" },
];

/** Shared by every Monitoring tab: the selected time range and whether data refreshes itself. */
export const MonitorCtx = createContext<{ range: string; auto: boolean; go: (tab: string, params?: Record<string, string>) => void }>(
  { range: "7d", auto: false, go: () => {} });
export const useMonitor = () => useContext(MonitorCtx);

/** Query helper: range-aware, auto-refreshing when the toggle is on. */
export function useMetric<T = any>(path: string, extra = "") {
  const { range, auto } = useMonitor();
  const sep = path.includes("?") ? "&" : "?";
  return useQuery<T>({ queryKey: ["monitor", path, range, extra], queryFn: () => api.get(`${path}${sep}range=${range}${extra}`), refetchInterval: auto ? 15000 : false });
}

export const ms = (v: any) => (v == null ? "—" : v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`);
export const usd = (v: any, d = 4) => (v == null ? "—" : `$${Number(v).toFixed(d)}`);
export const pct = (v: number | null | undefined, d = 1) => (v == null ? "—" : `${(v * 100).toFixed(d)}%`);
export const dur = (s: number | null | undefined) => {
  if (s == null) return "—";
  if (s < 90) return `${Math.round(s)}s`;
  if (s < 5400) return `${Math.round(s / 60)}m`;
  return `${(s / 3600).toFixed(1)}h`;
};

export function Stat({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: ReactNode; tone?: "bad" | "warn" | "good" }) {
  const c = tone === "bad" ? "text-red-600" : tone === "warn" ? "text-amber-700" : tone === "good" ? "text-emerald-700" : "text-slate-900";
  return (
    <div className="rounded-xl border border-slate-200 bg-surface p-4">
      <div className="text-xs text-slate-500">{label}</div>
      <div className={`mt-1 text-xl font-semibold tabular-nums ${c}`}>{value ?? "—"}</div>
      {sub && <div className="text-xs text-slate-400">{sub}</div>}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="text-sm text-slate-500">{children}</p>;
}

/** Loading / error wrapper so every panel has the same states. */
export function Load({ q, children }: { q: { isLoading: boolean; error: unknown; data: any }; children: (d: any) => ReactNode }) {
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  return <>{children(q.data)}</>;
}

export function Table({ head, rows, empty = "Nothing to show for this period." }: { head: (string | { l: string; right?: boolean })[]; rows: ReactNode[][]; empty?: string }) {
  if (!rows.length) return <Empty>{empty}</Empty>;
  return (
    <div className="overflow-auto">
      <table className="w-full text-left text-sm">
        <thead className="text-xs text-slate-500"><tr>{head.map((h, i) => { const o = typeof h === "string" ? { l: h } : h; return <th key={i} className={`pb-1 font-medium ${o.right ? "text-right" : ""}`}>{o.l}</th>; })}</tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i} className="border-t border-slate-100">{r.map((c, j) => { const right = typeof head[j] !== "string" && (head[j] as any).right; return <td key={j} className={`py-1.5 pr-2 ${right ? "text-right tabular-nums" : ""}`}>{c}</td>; })}</tr>)}</tbody>
      </table>
    </div>
  );
}

export function Meter({ pct: p }: { pct: number }) {
  const c = p >= 100 ? "bg-red-500" : p >= 80 ? "bg-amber-500" : "bg-brand-500";
  return <div className="h-1.5 w-full overflow-hidden rounded bg-slate-100"><div className={`h-full ${c}`} style={{ width: `${Math.min(100, p)}%` }} /></div>;
}

export function lineSpec(type: "line" | "bar" | "area", x: string, ys: string[], data: any[]): ChartSpec {
  return { type, x, y: ys, data, columns: [x, ...ys], kinds: ["category", ...ys.map(() => "number")] } as ChartSpec;
}

export function Trend({ title, spec, empty }: { title: string; spec: ChartSpec | null; empty?: boolean }) {
  return (
    <Card title={title}>
      {empty || !spec ? <Empty>No data in this period.</Empty> : <ChartView spec={spec} height={200} allowTypeChange={false} />}
    </Card>
  );
}

export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const toast = useToast();
  return (
    <button type="button" className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs text-slate-500 hover:bg-slate-100"
      onClick={() => navigator.clipboard.writeText(text).then(() => toast("Copied."), () => toast("Could not copy.", "error"))}>
      <Copy className="h-3 w-3" /> {label}
    </button>
  );
}

export const fmtN = (v: any) => fmtNumber(v);

/** Short time label for chart axes. */
export function bucketLabel(iso: string, bucket: string) {
  const d = new Date(iso);
  return bucket === "hour" ? d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}
