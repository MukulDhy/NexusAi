// Chart rendering. Specs and values come from the backend's executed query results;
// this component only draws them. Palette: validated categorical order (fixed, never cycled),
// single-hue sequential ramp for heatmaps, 2px lines, 4px rounded bar ends, tooltips everywhere,
// legend for >= 2 series, and a table view for every chart.
import { Download, Table2 } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Funnel, FunnelChart, LabelList, Legend, Line, LineChart, Pie, PieChart,
  PolarAngleAxis, PolarGrid, Radar, RadarChart, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis,
} from "recharts";
import { fmtNumber } from "../lib/api";
import { useTheme } from "../lib/theme";

export const SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
// Dark-surface palette: same hue order as SERIES, lighter/saturated steps (>= 4.5:1 on #101a2e), hue-adjacent pairs kept apart.
const SERIES_DARK = ["#5aa2f5", "#ff9560", "#2ed3a8", "#f5c542", "#f59ac2", "#4cc561", "#a08bf5", "#f46d6e"];
const SEQ_LIGHT = ["#e9f2fc", "#c3dbf6", "#8fbcef", "#5a9be6", "#257de0", "#1a5fae", "#10427b"];
// Dark sequential ramp runs dark -> light so "more" is always brighter against the surface.
const SEQ_DARK = ["#16304f", "#1d4a80", "#2563b0", "#3b82d6", "#5a9be6", "#8fbcef", "#c3dbf6"];

/** Theme-aware chart colours; components using it re-render when the theme changes. */
export function useChartTheme() {
  const { resolved } = useTheme();
  const dark = resolved === "dark";
  return useMemo(() => {
    const grid = dark ? "#263450" : "#e2e8f0";
    return {
      dark,
      series: dark ? SERIES_DARK : SERIES,
      seq: dark ? SEQ_DARK : SEQ_LIGHT,
      axis: { stroke: dark ? "#9aa8bd" : "#94a3b8", fill: dark ? "#9aa8bd" : "#64748b", fontSize: 11, tickLine: false, axisLine: false } as const,
      grid,
      cursor: dark ? "#38496a" : "#94a3b8",
      cursorFill: dark ? "rgb(148 163 184 / .12)" : "#f1f5f9",
      surface: dark ? "#101a2e" : "#ffffff",
      label: dark ? "#cbd5e1" : "#334155",
      empty: dark ? "#172238" : "#f8fafc",
    };
  }, [dark]);
}
export const CHART_TYPES = ["kpi", "line", "area", "bar", "pie", "scatter", "funnel", "heatmap", "histogram", "table"];

export type ChartSpec = {
  type: string; title?: string; x?: string; y?: string[]; series?: string; stacked?: boolean; data: Record<string, any>[];
  columns: string[]; kinds?: string[]; forecast?: { step: number; forecast: number; low_80: number; high_80: number }[];
};

const label = (s: string) => s.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
const tick = (v: any) => (typeof v === "number" ? (Math.abs(v) >= 1e7 ? `${(v / 1e7).toFixed(1)}Cr` : Math.abs(v) >= 1e5 ? `${(v / 1e5).toFixed(1)}L` : Math.abs(v) >= 1000 ? `${(v / 1000).toFixed(0)}k` : fmtNumber(v)) : String(v).slice(0, 14));

function TooltipBox({ active, payload, label: l }: any) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-lg border border-slate-200 bg-surface px-3 py-2 text-xs shadow-md">
      {l !== undefined && <div className="mb-1 font-medium text-slate-700">{String(l)}</div>}
      {payload.map((p: any, i: number) => (
        <div key={i} className="flex items-center gap-2 text-slate-600">
          <span className="h-2 w-2 rounded-full" style={{ background: p.color || p.payload?.fill }} />
          <span>{label(String(p.name ?? p.dataKey))}</span>
          <span className="ml-auto font-medium text-slate-900">{fmtNumber(p.value)}</span>
        </div>
      ))}
    </div>
  );
}

/** Pivot long data (x, series, y) to wide rows for multi-series charts. */
function pivot(spec: ChartSpec) {
  if (!spec.series || !spec.x || !spec.y?.[0]) return { rows: spec.data, keys: spec.y || [] };
  const y = spec.y[0];
  const map = new Map<any, Record<string, any>>();
  const keys: string[] = [];
  for (const d of spec.data) {
    const s = String(d[spec.series]);
    if (!keys.includes(s)) keys.push(s);
    const row = map.get(d[spec.x]) || { [spec.x]: d[spec.x] };
    row[s] = d[y];
    map.set(d[spec.x], row);
  }
  return { rows: [...map.values()], keys: keys.slice(0, 8) };
}

export function DataTable({ columns, rows, max = 200 }: { columns: string[]; rows: any[][]; max?: number }) {
  return (
    <div className="max-h-80 overflow-auto rounded-lg border border-slate-200">
      <table className="w-full text-left text-xs">
        <thead className="sticky top-0 bg-slate-50">
          <tr>{columns.map((c) => <th key={c} className="border-b border-slate-200 px-2.5 py-1.5 font-medium text-slate-600">{label(c)}</th>)}</tr>
        </thead>
        <tbody>
          {rows.slice(0, max).map((r, i) => (
            <tr key={i} className="odd:bg-surface even:bg-slate-50/50">
              {r.map((v, j) => <td key={j} className={`border-b border-slate-100 px-2.5 py-1 ${typeof v === "number" ? "text-right tabular-nums" : ""}`}>{typeof v === "number" ? fmtNumber(v) : v === null ? "—" : String(v)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length > max && <div className="px-2.5 py-1.5 text-xs text-slate-500">Showing {max} of {rows.length} rows</div>}
    </div>
  );
}

export function toCSV(columns: string[], rows: any[][]) {
  const esc = (v: any) => (v == null ? "" : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
  return [columns.map(esc).join(","), ...rows.map((r) => r.map(esc).join(","))].join("\n");
}

export function saveBlob(content: BlobPart, type: string, name: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([content], { type }));
  a.download = name;
  a.click();
}

function Kpi({ spec }: { spec: ChartSpec }) {
  const d = spec.data[0] || {};
  return (
    <div className="flex flex-wrap gap-6 py-2">
      {(spec.y || []).map((k) => (
        <div key={k}>
          <div className="text-xs font-medium tracking-wide text-slate-500 uppercase">{label(k)}</div>
          <div className="mt-1 text-3xl font-semibold text-slate-900 tabular-nums">{fmtNumber(d[k])}</div>
        </div>
      ))}
    </div>
  );
}

function Heatmap({ spec }: { spec: ChartSpec }) {
  const T = useChartTheme();
  const SEQ = T.seq;
  const x = spec.x!, s = spec.series!, y = spec.y![0];
  const xs = [...new Set(spec.data.map((d) => d[x]))];
  const ss = [...new Set(spec.data.map((d) => d[s]))];
  const vals = spec.data.map((d) => Number(d[y]) || 0);
  const min = Math.min(...vals), max = Math.max(...vals);
  const color = (v: number) => SEQ[Math.min(SEQ.length - 1, Math.floor(((v - min) / (max - min || 1)) * (SEQ.length - 1)))];
  const lookup = new Map(spec.data.map((d) => [`${d[x]}|${d[s]}`, d[y]]));
  return (
    <div className="overflow-auto">
      <table className="text-[11px]">
        <thead><tr><th />{xs.map((v) => <th key={String(v)} className="px-1 font-normal text-slate-500">{String(v).slice(0, 10)}</th>)}</tr></thead>
        <tbody>
          {ss.map((sv) => (
            <tr key={String(sv)}>
              <td className="pr-2 text-right text-slate-600">{String(sv)}</td>
              {xs.map((xv) => {
                const v = lookup.get(`${xv}|${sv}`);
                return <td key={String(xv)} title={`${sv} · ${xv}: ${fmtNumber(v)}`} className="h-7 min-w-9 border-2 border-surface" style={{ background: v == null ? T.empty : color(Number(v)) }} />;
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <div className="mt-2 flex items-center gap-1 text-[11px] text-slate-500">{fmtNumber(min)}{SEQ.map((c) => <span key={c} className="h-2 w-5" style={{ background: c }} />)}{fmtNumber(max)}</div>
    </div>
  );
}

export function ChartView({ spec, height = 280, allowTypeChange = true, onTypeChange }: { spec: ChartSpec; height?: number; allowTypeChange?: boolean; onTypeChange?: (t: string) => void }) {
  const [view, setView] = useState<"chart" | "table">(spec.type === "table" ? "table" : "chart");
  const [type, setType] = useState(spec.type);
  const ref = useRef<HTMLDivElement>(null);
  const T = useChartTheme();
  const rows = useMemo(() => spec.data.map((d) => spec.columns.map((c) => d[c])), [spec]);
  const eff: ChartSpec = { ...spec, type };
  const changeType = (t: string) => {
    setType(t);
    setView(t === "table" ? "table" : "chart");
    onTypeChange?.(t);
  };
  const canDraw = (t: string) => {
    const nums = (spec.kinds || []).filter((k) => k === "number").length;
    if (t === "table") return true;
    if (t === "kpi") return spec.data.length === 1;
    if (!spec.x || !spec.y?.length) return false;
    if (t === "heatmap") return !!spec.series;
    if (t === "scatter") return nums >= 2;
    return true;
  };

  const downloadPng = () => {
    const svg = ref.current?.querySelector("svg");
    if (!svg) return;
    const xml = new XMLSerializer().serializeToString(svg);
    const img = new Image();
    img.onload = () => {
      const c = document.createElement("canvas");
      c.width = svg.clientWidth * 2;
      c.height = svg.clientHeight * 2;
      const g = c.getContext("2d")!;
      g.fillStyle = T.surface;
      g.fillRect(0, 0, c.width, c.height);
      g.drawImage(img, 0, 0, c.width, c.height);
      c.toBlob((b) => b && saveBlob(b, "image/png", `${spec.title || "chart"}.png`));
    };
    img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(xml);
  };

  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center gap-1.5">
        {allowTypeChange && (
          <select aria-label="Chart type" value={type} onChange={(e) => changeType(e.target.value)} className="rounded-md border border-slate-200 bg-surface px-2 py-1 text-xs">
            {(spec.type === "radar" ? ["radar", ...CHART_TYPES] : CHART_TYPES).filter(canDraw).map((t) => <option key={t} value={t}>{label(t)}</option>)}
          </select>
        )}
        <button onClick={() => setView(view === "chart" ? "table" : "chart")} className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2 py-1 text-xs text-slate-600 hover:bg-slate-50">
          <Table2 className="h-3.5 w-3.5" /> {view === "chart" ? "Data" : "Chart"}
        </button>
        <button onClick={() => saveBlob(toCSV(spec.columns, rows), "text/csv", `${spec.title || "data"}.csv`)} className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2 py-1 text-xs text-slate-600 hover:bg-slate-50">
          <Download className="h-3.5 w-3.5" /> CSV
        </button>
        {view === "chart" && !["kpi", "table", "heatmap"].includes(type) && (
          <button onClick={downloadPng} className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2 py-1 text-xs text-slate-600 hover:bg-slate-50">
            <Download className="h-3.5 w-3.5" /> PNG
          </button>
        )}
      </div>
      <div ref={ref}>{view === "table" || type === "table" ? <DataTable columns={spec.columns} rows={rows} /> : <Drawing spec={eff} height={height} />}</div>
    </div>
  );
}

function Drawing({ spec, height }: { spec: ChartSpec; height: number }) {
  const T = useChartTheme();
  const SERIES = T.series, AXIS = T.axis;
  const GRID = <CartesianGrid stroke={T.grid} strokeDasharray="0" vertical={false} />;
  if (spec.type === "kpi") return <Kpi spec={spec} />;
  if (spec.type === "heatmap") return <Heatmap spec={spec} />;
  const x = spec.x!;
  const { rows, keys } = pivot(spec);
  const multi = keys.length >= 2;
  const legend = multi ? <Legend iconType="circle" iconSize={8} wrapperStyle={{ fontSize: 12 }} formatter={(v) => <span className="text-slate-600">{label(String(v))}</span>} /> : null;

  if (spec.type === "line" || spec.type === "area") {
    const data = [...rows];
    if (spec.forecast?.length && keys.length === 1) {
      const last = data[data.length - 1];
      data[data.length - 1] = { ...last, forecast: last[keys[0]] };
      spec.forecast.forEach((f) => data.push({ [x]: `+${f.step}`, forecast: f.forecast }));
    }
    const C = spec.type === "line" ? LineChart : AreaChart;
    return (
      <ResponsiveContainer width="100%" height={height}>
        <C data={data} margin={{ top: 8, right: 16, left: 4, bottom: 0 }}>
          {GRID}
          <XAxis dataKey={x} {...AXIS} tickFormatter={(v) => String(v).slice(0, 10)} minTickGap={24} />
          <YAxis {...AXIS} tickFormatter={tick} width={52} />
          <Tooltip content={<TooltipBox />} cursor={{ stroke: T.cursor, strokeWidth: 1 }} />
          {legend}
          {keys.map((k, i) =>
            spec.type === "line" ? (
              <Line key={k} type="monotone" dataKey={k} stroke={SERIES[i]} strokeWidth={2} dot={false} activeDot={{ r: 4, strokeWidth: 2, stroke: T.surface }} />
            ) : (
              <Area key={k} type="monotone" dataKey={k} stackId={spec.stacked ? "s" : undefined} stroke={SERIES[i]} strokeWidth={2} fill={SERIES[i]} fillOpacity={0.12} />
            ),
          )}
          {spec.forecast?.length && keys.length === 1 && spec.type === "line" ? (
            <Line dataKey="forecast" name="Forecast (linear trend)" stroke={SERIES[0]} strokeDasharray="5 4" strokeWidth={2} dot={false} />
          ) : null}
        </C>
      </ResponsiveContainer>
    );
  }
  if (spec.type === "bar" || spec.type === "histogram") {
    const horizontal = rows.length > 8 && spec.type === "bar";
    return (
      <ResponsiveContainer width="100%" height={horizontal ? Math.max(height, rows.length * 26) : height}>
        <BarChart data={rows} layout={horizontal ? "vertical" : "horizontal"} margin={{ top: 8, right: 16, left: 4, bottom: 0 }} barCategoryGap={spec.type === "histogram" ? 1 : "20%"} barGap={2}>
          <CartesianGrid stroke={T.grid} vertical={horizontal} horizontal={!horizontal} />
          {horizontal ? (
            <>
              <XAxis type="number" {...AXIS} tickFormatter={tick} />
              <YAxis type="category" dataKey={x} {...AXIS} width={140} tickFormatter={(v) => String(v).slice(0, 22)} />
            </>
          ) : (
            <>
              <XAxis dataKey={x} {...AXIS} tickFormatter={(v) => String(v).slice(0, 12)} interval="preserveStartEnd" />
              <YAxis {...AXIS} tickFormatter={tick} width={52} />
            </>
          )}
          <Tooltip content={<TooltipBox />} cursor={{ fill: T.cursorFill }} />
          {legend}
          {keys.map((k, i) => (
            <Bar key={k} dataKey={k} fill={SERIES[i]} stackId={spec.stacked ? "s" : undefined} radius={spec.stacked ? 0 : horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0]} maxBarSize={44} />
          ))}
        </BarChart>
      </ResponsiveContainer>
    );
  }
  if (spec.type === "pie") {
    const y = keys[0];
    return (
      <ResponsiveContainer width="100%" height={height}>
        <PieChart>
          <Tooltip content={<TooltipBox />} />
          <Pie data={rows} dataKey={y} nameKey={x} innerRadius="55%" outerRadius="85%" paddingAngle={1} stroke={T.surface} strokeWidth={2}>
            {rows.map((_, i) => <Cell key={i} fill={SERIES[i % 8]} />)}
          </Pie>
          <Legend iconType="circle" iconSize={8} wrapperStyle={{ fontSize: 12 }} formatter={(v) => <span className="text-slate-600">{String(v)}</span>} />
        </PieChart>
      </ResponsiveContainer>
    );
  }
  if (spec.type === "radar") {
    return (
      <ResponsiveContainer width="100%" height={Math.max(height, 320)}>
        <RadarChart data={rows} outerRadius="72%">
          <PolarGrid stroke={T.grid} />
          <PolarAngleAxis dataKey={x} tick={{ fill: T.axis.fill, fontSize: 11 }} />
          <Tooltip content={<TooltipBox />} />
          {legend}
          {keys.map((k, i) => <Radar key={k} dataKey={k} stroke={SERIES[i]} strokeWidth={2} fill={SERIES[i]} fillOpacity={0.12} />)}
        </RadarChart>
      </ResponsiveContainer>
    );
  }
  if (spec.type === "funnel") {
    const y = keys[0];
    return (
      <ResponsiveContainer width="100%" height={height}>
        <FunnelChart>
          <Tooltip content={<TooltipBox />} />
          <Funnel data={rows.map((r, i) => ({ ...r, fill: SERIES[i % 8] }))} dataKey={y} nameKey={x} isAnimationActive={false}>
            <LabelList position="right" fill={T.label} stroke="none" dataKey={x} fontSize={12} />
          </Funnel>
        </FunnelChart>
      </ResponsiveContainer>
    );
  }
  if (spec.type === "scatter") {
    const y = keys[0];
    return (
      <ResponsiveContainer width="100%" height={height}>
        <ScatterChart margin={{ top: 8, right: 16, left: 4, bottom: 0 }}>
          {GRID}
          <XAxis dataKey={x} type="number" name={label(x)} {...AXIS} tickFormatter={tick} />
          <YAxis dataKey={y} type="number" name={label(y)} {...AXIS} tickFormatter={tick} width={52} />
          <Tooltip content={<TooltipBox />} />
          <Scatter data={rows} fill={SERIES[0]} stroke={T.surface} strokeWidth={2} shape="circle" />
        </ScatterChart>
      </ResponsiveContainer>
    );
  }
  return <DataTable columns={spec.columns} rows={spec.data.map((d) => spec.columns.map((c) => d[c]))} />;
}
