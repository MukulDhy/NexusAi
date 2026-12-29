// Typed fetch wrapper. Session is an HttpOnly cookie; mutating requests carry the CSRF header.

import { devlog } from "./devlog";

export class ApiError extends Error {
  status: number;
  code: string;
  requestId?: string;
  details: any[];
  constructor(status: number, body: any) {
    super(body?.message || `Request failed (${status})`);
    this.status = status;
    this.code = body?.code || "error";
    this.requestId = body?.request_id;
    this.details = body?.details || [];
  }
}

export const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** fetch() that also records the call for the developer panel. */
async function tracked(method: string, url: string, init: RequestInit, sent?: unknown) {
  const id = devlog.begin(method, url, sent);
  try {
    const res = await fetch(url, { method, credentials: "same-origin", ...init });
    const requestId = res.headers.get("x-request-id") || undefined;
    return { res, done: (response?: unknown) => devlog.finish(id, url, { status: res.status, requestId, response }) };
  } catch (e) {
    devlog.finish(id, url, { error: errText(e) });
    throw e;
  }
}

async function request<T>(method: string, url: string, body?: unknown, opts: { form?: FormData; raw?: boolean } = {}): Promise<T> {
  const headers: Record<string, string> = { "X-Requested-With": "nexus" };
  let payload: BodyInit | undefined;
  if (opts.form) payload = opts.form;
  else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const { res, done } = await tracked(method, url, { headers, body: payload }, opts.form ? "(file upload)" : body);
  if (!res.ok) {
    let data: any = null;
    try { data = await res.json(); } catch { /* not json */ }
    done(data);
    if (res.status === 401 && !url.startsWith("/v1/auth/login") && !location.pathname.startsWith("/login")) {
      window.dispatchEvent(new CustomEvent("nexus:unauthorized"));
    }
    throw new ApiError(res.status, data);
  }
  if (opts.raw) { done(); return res as unknown as T; }
  const ct = res.headers.get("content-type") || "";
  const data = await (ct.includes("application/json") ? res.json() : res.text());
  done(data);
  return data as T;
}

export const api = {
  get: <T = any>(url: string) => request<T>("GET", url),
  post: <T = any>(url: string, body?: unknown) => request<T>("POST", url, body ?? {}),
  patch: <T = any>(url: string, body?: unknown) => request<T>("PATCH", url, body ?? {}),
  put: <T = any>(url: string, body?: unknown) => request<T>("PUT", url, body ?? {}),
  del: <T = any>(url: string) => request<T>("DELETE", url),
  upload: <T = any>(url: string, form: FormData) => request<T>("POST", url, undefined, { form }),
};

/** Download a file from an authenticated endpoint. */
export async function download(url: string, filename: string) {
  const { res, done } = await tracked("GET", url, {});
  done("(file download)");
  if (!res.ok) throw new ApiError(res.status, await res.json().catch(() => null));
  const blob = await res.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
}

export type StreamEvent =
  | { type: "run"; run_id: string }
  | { type: "step"; id: string; label: string; status: string; detail?: string; duration_ms?: number }
  | { type: "token"; text: string }
  | { type: "artifact"; kind: string; data: any }
  | { type: "trace"; entry: any }
  | { type: "done"; message_id: string; content: string; payload: any };

/** POST that returns Server-Sent Events; calls onEvent per event. Abortable. */
export async function streamPost(url: string, body: unknown, onEvent: (e: StreamEvent) => void, signal?: AbortSignal) {
  const { res, done: record } = await tracked("POST", url, {
    headers: { "Content-Type": "application/json", "X-Requested-With": "nexus" },
    body: JSON.stringify(body ?? {}),
    signal,
  }, body);
  if (!res.ok || !res.body) {
    const data = await res.json().catch(() => null);
    record(data);
    throw new ApiError(res.status, data);
  }
  // The panel shows what the stream contained: how many events of each type, and the final one in full.
  const events: Record<string, number> = {};
  let final: unknown;
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        for (const line of chunk.split("\n")) {
          if (!line.startsWith("data: ")) continue;
          const e: StreamEvent = JSON.parse(line.slice(6));
          events[e.type] = (events[e.type] || 0) + 1;
          if (e.type === "done") final = e;
          onEvent(e);
        }
      }
    }
  } finally {
    record({ stream_events: events, final });
  }
}

export function fmtDate(s?: string | null) {
  if (!s) return "—";
  const d = new Date(s);
  return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function fmtNumber(v: unknown, digits = 2) {
  if (typeof v !== "number") return v == null ? "—" : String(v);
  return v.toLocaleString("en-IN", { maximumFractionDigits: Math.abs(v) >= 100 ? 0 : digits });
}

export function fmtBytes(n: number) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

/** Only allow same-origin relative paths for post-login redirects (prevents open redirects). */
export function safeNext(next: string | null | undefined): string | null {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) return null;
  return next;
}
