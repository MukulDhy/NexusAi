// Theme (Light / Dark / System). Default is Dark. The choice is stored in localStorage under
// "nexus-theme" and applied before first paint by an inline script in index.html; this module
// keeps the <html> class, color-scheme and theme-color meta in sync afterwards.
import { Monitor, Moon, Sun } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

export type ThemeChoice = "light" | "dark" | "system";
const KEY = "nexus-theme";
const DEFAULT: ThemeChoice = "dark";
const THEME_COLOR = { light: "#f8fafc", dark: "#0a0f1d" };

function readChoice(): ThemeChoice {
  try {
    const v = localStorage.getItem(KEY);
    return v === "light" || v === "dark" || v === "system" ? v : DEFAULT;
  } catch {
    return DEFAULT;
  }
}
const systemDark = () => typeof matchMedia === "function" && matchMedia("(prefers-color-scheme: dark)").matches;
const resolve = (c: ThemeChoice): "light" | "dark" => (c === "system" ? (systemDark() ? "dark" : "light") : c);

function apply(r: "light" | "dark") {
  const el = document.documentElement;
  el.classList.toggle("dark", r === "dark");
  el.style.colorScheme = r;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", THEME_COLOR[r]);
}

type Ctx = { choice: ThemeChoice; resolved: "light" | "dark"; setChoice: (c: ThemeChoice) => void };
const ThemeCtx = createContext<Ctx>({ choice: DEFAULT, resolved: "dark", setChoice: () => {} });

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [choice, setChoiceState] = useState<ThemeChoice>(readChoice);
  const [resolved, setResolved] = useState<"light" | "dark">(() => resolve(readChoice()));

  useEffect(() => {
    const update = () => setResolved(resolve(choice));
    update();
    if (choice !== "system") return;
    const mq = matchMedia("(prefers-color-scheme: dark)");
    mq.addEventListener("change", update);
    return () => mq.removeEventListener("change", update);
  }, [choice]);

  useEffect(() => apply(resolved), [resolved]);

  // Keep several open tabs in step.
  useEffect(() => {
    const onStorage = (e: StorageEvent) => { if (e.key === KEY) setChoiceState(readChoice()); };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  const setChoice = useCallback((c: ThemeChoice) => {
    try { localStorage.setItem(KEY, c); } catch { /* private mode: keep in memory only */ }
    setChoiceState(c);
  }, []);
  const value = useMemo(() => ({ choice, resolved, setChoice }), [choice, resolved, setChoice]);
  return <ThemeCtx.Provider value={value}>{children}</ThemeCtx.Provider>;
}

export const useTheme = () => useContext(ThemeCtx);

const OPTIONS: { v: ThemeChoice; label: string; icon: typeof Sun }[] = [
  { v: "light", label: "Light", icon: Sun },
  { v: "dark", label: "Dark", icon: Moon },
  { v: "system", label: "System", icon: Monitor },
];

/** Three-way segmented toggle. */
export function ThemeToggle({ className = "" }: { className?: string }) {
  const { choice, setChoice } = useTheme();
  return (
    <div role="radiogroup" aria-label="Theme" className={`inline-flex items-center rounded-lg border border-slate-200 bg-surface p-0.5 ${className}`}>
      {OPTIONS.map(({ v, label, icon: Icon }) => (
        <button key={v} type="button" role="radio" aria-checked={choice === v} aria-label={`${label} theme`} title={`${label} theme`}
          onClick={() => setChoice(v)}
          className={`rounded-md p-1.5 transition focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-500 ${choice === v ? "bg-brand-50 text-brand-700" : "text-slate-500 hover:text-slate-900"}`}>
          <Icon className="h-3.5 w-3.5" />
        </button>
      ))}
    </div>
  );
}
