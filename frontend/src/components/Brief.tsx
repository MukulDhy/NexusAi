// Shows how the server read a question (backend/app/ai/brief.py) and lets the user change it.
import { CalendarDays, Database, Filter, Layers, Ruler, SlidersHorizontal } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Button, Input, Select } from "./ui";

export type BriefData = {
  goal: string; metric: string; breakdown: string; filters: string[]; assumptions: string[]; alternatives: string[];
  breakdowns: string[]; sources: string[];
  period: { mode: string; label: string; start: string | null; end: string | null; applied?: boolean } | null;
};

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const nice = (s: string) => new Date(`${s}T00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });

function presets(): { label: string; start: string; end: string }[] {
  const n = new Date();
  const y = n.getFullYear(), m = n.getMonth(), d = n.getDate();
  const span = (label: string, a: Date, b: Date) => ({ label, start: iso(a), end: iso(b) });
  return [
    span("This year to date", new Date(y, 0, 1), n),
    span("Last year", new Date(y - 1, 0, 1), new Date(y - 1, 11, 31)),
    span("Last 12 months", new Date(y - 1, m, d + 1), n),
    span("This month", new Date(y, m, 1), n),
    span("Last month", new Date(y, m - 1, 1), new Date(y, m, 0)),
    span("Last 30 days", new Date(y, m, d - 29), n),
  ];
}

function Adjust({ brief, onAsk }: { brief: BriefData; onAsk: (text: string) => void }) {
  const options = presets();
  const p = brief.period;
  const current = p && (p.mode === "default" ? options[0] : options.find((o) => o.start === p.start && o.end === p.end));
  const [period, setPeriod] = useState(!p ? "keep" : current ? current.label : "custom");
  const [start, setStart] = useState(p?.start || "");
  const [end, setEnd] = useState(p?.end || "");
  const [by, setBy] = useState("");
  const [extra, setExtra] = useState("");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const o = options.find((x) => x.label === period);
    const when = o ? `${o.label} (${o.start} to ${o.end})` : period === "custom" ? `${start} to ${end}` : period === "all" ? "All time, every year in the data" : "";
    onAsk([brief.goal, when && `- Period: ${when}`, by.trim() && `- Split by: ${by.trim()}`, extra.trim() && `- Also: ${extra.trim()}`].filter(Boolean).join("\n"));
  };
  return (
    <form onSubmit={submit} className="mt-3 grid gap-3 border-t border-slate-200 pt-3 sm:grid-cols-2">
      <Select label="Period" value={period} onChange={(e) => setPeriod(e.target.value)}>
        {!p && <option value="keep">Not used</option>}
        {options.map((o) => <option key={o.label}>{o.label}</option>)}
        <option value="all">All time</option>
        <option value="custom">Custom dates</option>
      </Select>
      <Select label="Split by" value={brief.breakdowns.includes(by) || !by ? by : ""} onChange={(e) => setBy(e.target.value)}>
        <option value="">{brief.breakdown ? `As now (${brief.breakdown})` : "No split"}</option>
        {brief.breakdowns.map((b) => <option key={b}>{b}</option>)}
      </Select>
      {period === "custom" && <>
        <Input label="From" type="date" required max={end || undefined} value={start} onChange={(e) => setStart(e.target.value)} />
        <Input label="To" type="date" required min={start || undefined} value={end} onChange={(e) => setEnd(e.target.value)} />
      </>}
      <div className="sm:col-span-2"><Input label="Anything else (optional)" maxLength={500} placeholder="e.g. only the north region, top 5, as a bar chart" value={extra} onChange={(e) => setExtra(e.target.value)} /></div>
      <div className="sm:col-span-2"><Button size="sm">Ask again</Button></div>
    </form>
  );
}

export function Brief({ brief: b, onAsk }: { brief: BriefData; onAsk?: (text: string) => void }) {
  const [open, setOpen] = useState(false);
  const p = b.period;
  const dates = p?.start && p.end ? `${nice(p.start)} – ${nice(p.end)}` : "";
  const facts = [
    p && { icon: CalendarDays, name: "Period", text: [p.label, dates].filter(Boolean).join(", "), note: p.applied === false ? "not applied" : p.mode === "default" ? "assumed" : "" },
    b.metric && { icon: Ruler, name: "Metric", text: b.metric },
    b.breakdown && { icon: Layers, name: "Split by", text: b.breakdown },
    b.filters.length > 0 && { icon: Filter, name: "Filters", text: b.filters.join(", ") },
    b.sources.length > 0 && { icon: Database, name: "Source", text: b.sources.join(", ") },
  ].filter(Boolean) as { icon: any; name: string; text: string; note?: string }[];
  return (
    <section aria-label="How your question was read" className="mb-3 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600">
      <div className="flex items-start justify-between gap-3">
        <div className="text-sm text-slate-800">{b.goal}</div>
        {onAsk && <button aria-expanded={open} onClick={() => setOpen(!open)} className="inline-flex shrink-0 items-center gap-1 rounded-md border border-slate-300 bg-surface px-2 py-1 text-slate-700 hover:border-brand-500"><SlidersHorizontal className="h-3.5 w-3.5" /> Adjust</button>}
      </div>
      <dl className="mt-2 flex flex-wrap gap-x-4 gap-y-1.5">
        {facts.map((f) => (
          <div key={f.name} className="flex items-start gap-1">
            <f.icon className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden="true" />
            <dt className="text-slate-500">{f.name}:</dt>
            <dd className="font-medium text-slate-700">{f.text}{f.note && <span className="ml-1 rounded bg-amber-50 px-1 font-normal text-amber-900">{f.note}</span>}</dd>
          </div>
        ))}
      </dl>
      {open && onAsk && <Adjust brief={b} onAsk={onAsk} />}
      {onAsk && b.alternatives.length > 0 && (
        <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
          <span className="text-slate-500">Did you mean:</span>
          {b.alternatives.map((a) => <button key={a} onClick={() => onAsk(a)} className="rounded-full border border-slate-300 bg-surface px-2.5 py-0.5 text-left text-slate-700 hover:border-brand-500 hover:text-brand-700">{a}</button>)}
        </div>
      )}
    </section>
  );
}
