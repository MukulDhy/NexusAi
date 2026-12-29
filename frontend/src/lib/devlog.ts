// In-memory log for the developer panel: every API call from this tab, plus the trace of the question being answered.
// Nothing is stored in the browser beyond this tab, and it is cleared on sign-out.
import { useSyncExternalStore } from "react";

export type ApiCall = { id: number; at: number; method: string; url: string; status?: number; ms?: number; requestId?: string; request?: unknown; response?: unknown; error?: string };
export type TraceEntry = { id: number; kind: string; title: string; status: string; at_ms: number; ms?: number; request?: any; response?: any };
type State = { open: boolean; calls: ApiCall[]; live: { messageId?: string; running: boolean; entries: TraceEntry[] } | null; focus: string | null };

const KEY = "nexus:dev-panel";
const MAX_CALLS = 150;
const SECRET = /password|secret|authorization|cookie|api_?key$|(^|_)token$/i;

const wasOpen = () => { try { return localStorage.getItem(KEY) === "1"; } catch { return false; } };
let state: State = { open: wasOpen(), calls: [], live: null, focus: null };
let nextId = 1;
const listeners = new Set<() => void>();
const set = (patch: Partial<State>) => { state = { ...state, ...patch }; listeners.forEach((l) => l()); };

export const useDevlog = () => useSyncExternalStore((l) => { listeners.add(l); return () => { listeners.delete(l); }; }, () => state);

/** Copy of a value with passwords, keys and tokens replaced. */
export function redact(v: unknown): unknown {
  if (Array.isArray(v)) return v.map(redact);
  if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, SECRET.test(k) && x ? "[hidden]" : redact(x)]));
  return v;
}
// Links in emails carry one-time tokens in the query string.
const cleanUrl = (u: string) => u.replace(/([?&][^=&]*(?:token|key|secret)[^=&]*=)[^&]*/gi, "$1[hidden]");
const isAuth = (u: string) => u.startsWith("/v1/auth/");

export const devlog = {
  toggle(open = !state.open) {
    try { localStorage.setItem(KEY, open ? "1" : "0"); } catch { /* private mode */ }
    set({ open });
  },
  begin(method: string, url: string, request?: unknown): number {
    const id = nextId++;
    const call: ApiCall = { id, at: Date.now(), method, url: cleanUrl(url), request: isAuth(url) ? undefined : redact(request) };
    set({ calls: [...state.calls.slice(1 - MAX_CALLS), call] });
    return id;
  },
  finish(id: number, url: string, patch: Partial<ApiCall>) {
    if (isAuth(url)) delete patch.response;
    set({ calls: state.calls.map((c) => (c.id === id ? { ...c, ...patch, ms: Date.now() - c.at } : c)) });
  },
  clearCalls: () => set({ calls: [] }),
  /** A new question started: follow it. */
  startRun: () => set({ live: { running: true, entries: [] }, focus: null }),
  entry(e: Partial<TraceEntry> & { id: number }) {
    if (!state.live) return;
    const entries = [...state.live.entries];
    const i = entries.findIndex((x) => x.id === e.id);
    if (i >= 0) entries[i] = { ...entries[i], ...e };
    else entries.push(e as TraceEntry);
    set({ live: { ...state.live, entries } });
  },
  endRun(messageId?: string) {
    if (state.live) set({ live: { ...state.live, running: false, messageId: messageId ?? state.live.messageId } });
  },
  /** Show the saved trace of an earlier answer. */
  show: (messageId: string | null) => set({ focus: messageId }),
  reset: () => set({ calls: [], live: null, focus: null }),
};
