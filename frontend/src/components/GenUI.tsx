// Renders the UI blocks the server validated for an answer (backend/app/ai/genui.py). Unknown types are ignored.
import clsx from "clsx";
import { useState, type FormEvent, type ReactNode } from "react";
import { fmtNumber } from "../lib/api";
import { ChartView, DataTable } from "./Chart";
import { Diagram } from "./Diagram";
import { SaveToDashboard } from "./SaveToDashboard";
import { Button, Input, Select, Textarea } from "./ui";

const TONE_TEXT: Record<string, string> = { good: "text-emerald-600", bad: "text-red-600", warn: "text-amber-600", neutral: "text-slate-900" };
const TONE_EDGE: Record<string, string> = { good: "border-t-emerald-500", bad: "border-t-red-500", warn: "border-t-amber-500", neutral: "border-t-brand-500" };

function Stats({ items }: { items: any[] }) {
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-[repeat(auto-fit,minmax(9rem,1fr))]">
      {items.map((s, i) => (
        <div key={i} className="rounded-lg bg-slate-50 p-3">
          <div className="text-xs text-slate-500">{s.label}</div>
          <div className={clsx("mt-1 text-2xl font-semibold tabular-nums", TONE_TEXT[s.tone])}>{fmtNumber(s.value)}</div>
          {s.detail && <div className="mt-0.5 text-xs text-slate-500">{s.detail}</div>}
        </div>
      ))}
    </div>
  );
}

function Timeline({ items }: { items: any[] }) {
  return (
    <ol className="ml-1.5 border-l-2 border-slate-200">
      {items.map((t, i) => (
        <li key={i} className="relative pb-4 pl-5 last:pb-0">
          <span className="absolute top-1.5 -left-[7px] h-3 w-3 rounded-full border-2 border-surface bg-brand-500" />
          <div className="text-xs font-semibold text-brand-700">{t.when}</div>
          <div className="text-sm font-medium text-slate-900">{t.title}</div>
          {t.detail && <div className="text-sm text-slate-600">{t.detail}</div>}
        </li>
      ))}
    </ol>
  );
}

function Cards({ items }: { items: any[] }) {
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      {items.map((c, i) => (
        <div key={i} className={clsx("rounded-lg border border-t-4 border-slate-200 p-3", TONE_EDGE[c.tone])}>
          <div className="font-medium text-slate-900">{c.title}</div>
          {c.subtitle && <div className="mt-0.5 text-sm text-slate-500">{c.subtitle}</div>}
          {c.points.length > 0 && <ul className="mt-2 list-disc space-y-1 pl-4 text-sm text-slate-700">{c.points.map((p: string, j: number) => <li key={j}>{p}</li>)}</ul>}
        </div>
      ))}
    </div>
  );
}

function Checklist({ items, storageKey }: { items: any[]; storageKey?: string }) {
  const [done, setDone] = useState<number[]>(() => {
    try { return JSON.parse((storageKey && localStorage.getItem(storageKey)) || "[]"); } catch { return []; }
  });
  const toggle = (i: number) => {
    const next = done.includes(i) ? done.filter((x) => x !== i) : [...done, i];
    setDone(next);
    try { if (storageKey) localStorage.setItem(storageKey, JSON.stringify(next)); } catch { /* storage unavailable: ticks last until reload */ }
  };
  return (
    <div>
      <div className="mb-1 text-xs text-slate-500">{done.length} of {items.length} done</div>
      {items.map((t, i) => (
        <label key={i} className="flex cursor-pointer items-start gap-2.5 rounded-lg px-1.5 py-1.5 hover:bg-slate-50">
          <input type="checkbox" className="mt-1" checked={done.includes(i)} onChange={() => toggle(i)} />
          <span>
            <span className={clsx("text-sm", done.includes(i) ? "text-slate-400 line-through" : "text-slate-800")}>{t.title}</span>
            {t.detail && <span className="block text-xs text-slate-500">{t.detail}</span>}
          </span>
        </label>
      ))}
    </div>
  );
}

/** Submitting sends the filled-in values as the user's next chat message. */
function GeneratedForm({ block, onSubmit }: { block: any; onSubmit?: (text: string) => void }) {
  const [values, setValues] = useState<Record<number, string>>(() => Object.fromEntries(block.fields.map((f: any, i: number) => {
    // A select can only start on one of its own options; a slider always has a position.
    if (f.kind === "select" && !f.options.includes(String(f.value))) return [i, ""];
    if (f.kind === "multiselect") return [i, f.options.includes(String(f.value)) ? String(f.value) : ""];
    return [i, String(f.value ?? (f.kind === "range" ? f.min : ""))];
  })));
  const [missing, setMissing] = useState("");
  const set = (i: number, v: string) => { setMissing(""); setValues({ ...values, [i]: v }); };
  const picked = (i: number) => (values[i] || "").split("\n").filter(Boolean);
  const needed = (f: any) => f.required !== false; // forms saved before "required" existed have no such key
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const empty = block.fields.find((f: any, i: number) => needed(f) && !(values[i] || "").trim());
    if (empty) return setMissing(empty.label);
    onSubmit?.(`${block.title}\n${block.fields.map((f: any, i: number) => [f.label, picked(i).join(", ")]).filter((x: string[]) => x[1]).map((x: string[]) => `- ${x[0]}: ${x[1]}`).join("\n")}`);
  };
  return (
    <form onSubmit={submit}>
      <fieldset disabled={!onSubmit} className="grid gap-3 disabled:opacity-60 sm:grid-cols-2">
        {block.fields.map((f: any, i: number) => f.kind === "select" && f.options.length ? (
          <Select key={i} label={f.label} required={needed(f)} value={values[i] || ""} onChange={(e) => set(i, e.target.value)}>
            <option value="" disabled={needed(f)}>{needed(f) ? "Choose…" : "Any"}</option>
            {f.options.map((o: string) => <option key={o}>{o}</option>)}
          </Select>
        ) : f.kind === "multiselect" ? (
          <fieldset key={i} className="sm:col-span-2">
            <legend className="mb-1 text-sm font-medium text-slate-700">{f.label}</legend>
            <div className="flex flex-wrap gap-1.5">
              {f.options.map((o: string) => {
                const on = picked(i).includes(o);
                return <button type="button" key={o} aria-pressed={on} onClick={() => set(i, (on ? picked(i).filter((x) => x !== o) : [...picked(i), o]).join("\n"))} className={clsx("rounded-full border px-3 py-1 text-xs", on ? "border-brand-500 bg-brand-50 font-medium text-brand-700" : "border-slate-300 text-slate-600 hover:bg-slate-50")}>{o}</button>;
              })}
            </div>
          </fieldset>
        ) : f.kind === "range" ? (
          <label key={i} className="block">
            <span className="mb-1 flex justify-between text-sm font-medium text-slate-700">{f.label}<output className="tabular-nums">{fmtNumber(Number(values[i]))}</output></span>
            <input type="range" className="w-full accent-brand-500" min={f.min} max={f.max} step={f.step || "any"} value={values[i]} onChange={(e) => set(i, e.target.value)} />
          </label>
        ) : f.kind === "textarea" ? (
          <div key={i} className="sm:col-span-2"><Textarea label={f.label} rows={3} required={needed(f)} maxLength={2000} placeholder={f.placeholder} value={values[i] || ""} onChange={(e) => set(i, e.target.value)} /></div>
        ) : (
          <Input key={i} label={f.label} required={needed(f)} min={f.min ?? undefined} max={f.max ?? undefined} maxLength={500} type={f.kind === "select" ? "text" : f.kind} step="any" placeholder={f.placeholder} value={values[i] || ""} onChange={(e) => set(i, e.target.value)} />
        ))}
        {missing && <p role="alert" className="text-sm text-red-600 sm:col-span-2">Fill in “{missing}” to continue.</p>}
        <div className="sm:col-span-2"><Button size="sm">{block.submit_label}</Button></div>
      </fieldset>
    </form>
  );
}

function body(b: any, storageKey?: string, onSubmit?: (text: string) => void): ReactNode {
  switch (b.type) {
    case "chart": return <ChartView spec={b.spec} />;
    case "diagram": return <Diagram code={b.code} title={b.title} />;
    case "stats": return <Stats items={b.items} />;
    case "table": return <DataTable columns={b.columns} rows={b.rows} />;
    case "timeline": return <Timeline items={b.items} />;
    case "cards": return <Cards items={b.items} />;
    case "checklist": return <Checklist items={b.items} storageKey={storageKey} />;
    case "form": return <GeneratedForm block={b} onSubmit={onSubmit} />;
    default: return null;
  }
}

export function GenUI({ blocks, messageId, onSubmit }: { blocks: any[]; messageId?: string; onSubmit?: (text: string) => void }) {
  return (
    <>
      {blocks.map((b) => {
        const content = body(b, messageId && `nexus-check-${messageId}-${b.id}`, onSubmit);
        return content && (
          <section key={b.id} aria-label={b.title || b.type} className="animate-fade-up mt-3 rounded-xl border border-slate-200 bg-surface p-4">
            {b.title && <h3 className="mb-2 text-sm font-semibold text-slate-900">{b.title}</h3>}
            {content}
            {b.note && <p className="mt-2 text-xs text-slate-500">{b.note}</p>}
            {b.origin === "query" && (
              <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                <p className="text-xs text-slate-500">Values come directly from query {b.source}.</p>
                {messageId && <SaveToDashboard messageId={messageId} sqlId={b.source} defaultTitle={b.title || "Chart"} chartType={b.spec?.type} />}
              </div>
            )}
            {b.origin === "ai" && <p className="mt-2 text-xs text-amber-700">Includes figures the AI calculated or estimated. Check them before relying on them.</p>}
          </section>
        );
      })}
    </>
  );
}
