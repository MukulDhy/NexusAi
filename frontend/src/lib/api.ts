// Typed fetch wrapper. Session is an HttpOnly cookie; mutating requests carry the CSRF header.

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

async function request<T>(method: string, url: string, body?: unknown, opts: { form?: FormData; raw?: boolean } = {}): Promise<T> {
  const headers: Record<string, string> = { "X-Requested-With": "nexus" };
  let payload: BodyInit | undefined;
  if (opts.form) payload = opts.form;
  else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const res = await fetch(url, { method, headers, body: payload, credentials: "same-origin" });
  if (!res.ok) {
    let data: any = null;
    try { data = await res.json(); } catch { /* not json */ }
    if (res.status === 401 && !url.startsWith("/v1/auth/login") && !location.pathname.startsWith("/login")) {
      window.dispatchEvent(new CustomEvent("nexus:unauthorized"));
    }
    throw new ApiError(res.status, data);
  }
  if (opts.raw) return res as unknown as T;
  const ct = res.headers.get("content-type") || "";
  return (ct.includes("application/json") ? res.json() : res.text()) as Promise<T>;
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
  const res = await fetch(url, { credentials: "same-origin" });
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
  | { type: "done"; message_id: string; content: string; payload: any };

/** POST that returns Server-Sent Events; calls onEvent per event. Abortable. */
export async function streamPost(url: string, body: unknown, onEvent: (e: StreamEvent) => void, signal?: AbortSignal) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Requested-With": "nexus" },
    body: JSON.stringify(body ?? {}),
    credentials: "same-origin",
    signal,
  });
  if (!res.ok || !res.body) {
    throw new ApiError(res.status, await res.json().catch(() => null));
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      for (const line of chunk.split("\n")) {
        if (line.startsWith("data: ")) onEvent(JSON.parse(line.slice(6)));
      }
    }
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
