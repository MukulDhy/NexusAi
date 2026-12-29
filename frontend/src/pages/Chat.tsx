import { useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { Bot, Database, FileText, GitBranch, Globe, LineChart, ListChecks, PieChart, Pencil, Plus, Search, Send, SlidersHorizontal, Square, Trash2 } from "lucide-react";
import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { AnswerActions, AnswerBody, Steps, type Step } from "../components/Answer";
import { Brief } from "../components/Brief";
import { GenUI } from "../components/GenUI";
import { AnswerMarkdown } from "../components/Markdown";
import { Button, ErrorBox, Modal, Spinner, errMsg, useToast } from "../components/ui";
import { api, streamPost, type StreamEvent } from "../lib/api";
import { useAuth } from "../lib/auth";
import { devlog, useDevlog } from "../lib/devlog";

type Live = { convId: string; runId?: string; steps: Step[]; text: string; artifacts: any[]; question: string; error?: string };

const IDEAS = [
  { icon: PieChart, title: "Pie chart", ask: "Make a pie chart of my monthly budget: rent 1200, food 450, transport 180, savings 300, fun 170" },
  { icon: GitBranch, title: "Flowchart", ask: "Draw a flowchart of an online order, from checkout to delivery, including failed payments and returns" },
  { icon: ListChecks, title: "Checklist", ask: "Give me a checklist for launching a small online store" },
];
const DATA_IDEAS = [
  { icon: LineChart, title: "Numbers from your data", ask: "Give me total sales this year, by month" },
  { icon: Database, title: "What can I ask about?", ask: "What tables do I have and what is in them?" },
];

function SourcePicker({ value, onChange }: { value: string[]; onChange: (v: string[]) => void }) {
  const { org, feature } = useAuth();
  const [open, setOpen] = useState(false);
  const conns = useQuery<any[]>({ queryKey: ["connections"], queryFn: () => api.get("/v1/connections") });
  const active = (conns.data || []).filter((c) => c.status === "active");
  const webAvailable = feature("research") && org?.web_research_available && org?.settings.web_research_enabled;
  const toggle = (id: string) => onChange(value.includes(id) ? value.filter((x) => x !== id) : [...value, id]);
  const label = value.length === 0 ? "All sources" : `${value.length} source${value.length === 1 ? "" : "s"}`;
  if (!active.length && !feature("documents") && !feature("research")) return <span />; // nothing to choose from
  return (
    <div className="relative">
      <button type="button" onClick={() => setOpen(!open)} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 py-1 text-xs text-slate-600 hover:bg-slate-50" aria-expanded={open}>
        <SlidersHorizontal className="h-3.5 w-3.5" /> {label}
      </button>
      {open && (
        <div className="absolute bottom-full left-0 z-20 mb-1 w-72 rounded-xl border border-slate-200 bg-surface p-2 shadow-lg">
          <div className="px-2 pt-1 pb-2 text-xs text-slate-500">Limit which sources NexusAI may use. Leave all unchecked to let the agent choose.</div>
          {active.map((c) => (
            <label key={c.id} className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-slate-50">
              <input type="checkbox" checked={value.includes(c.id)} onChange={() => toggle(c.id)} /><Database className="h-3.5 w-3.5 text-slate-400" />{c.name}
            </label>
          ))}
          {feature("documents") && <label className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-slate-50">
            <input type="checkbox" checked={value.includes("docs")} onChange={() => toggle("docs")} /><FileText className="h-3.5 w-3.5 text-slate-400" />Documents
          </label>}
          {feature("research") && <label className={clsx("flex items-center gap-2 rounded-lg px-2 py-1.5 text-sm", webAvailable ? "cursor-pointer hover:bg-slate-50" : "opacity-50")} title={webAvailable ? "" : "Web research is disabled for this workspace or no search provider is configured."}>
            <input type="checkbox" disabled={!webAvailable} checked={value.includes("web")} onChange={() => toggle("web")} /><Globe className="h-3.5 w-3.5 text-slate-400" />Web research
          </label>}
          <div className="mt-1 flex justify-between border-t border-slate-100 px-2 pt-2">
            <button className="text-xs text-slate-500" onClick={() => onChange([])}>Clear</button>
            <button className="text-xs font-medium text-brand-600" onClick={() => setOpen(false)}>Done</button>
          </div>
        </div>
      )}
    </div>
  );
}

function ConversationList({ activeId }: { activeId?: string }) {
  const { open: devOpen } = useDevlog();
  const [q, setQ] = useState("");
  const nav = useNavigate();
  const qc = useQueryClient();
  const toast = useToast();
  const list = useQuery<any[]>({ queryKey: ["conversations", q], queryFn: () => api.get(`/v1/conversations${q ? `?q=${encodeURIComponent(q)}` : ""}`) });
  const [rename, setRename] = useState<any>(null);
  const remove = async (id: string) => {
    if (!confirm("Delete this conversation?")) return;
    try {
      await api.del(`/v1/conversations/${id}`);
      qc.invalidateQueries({ queryKey: ["conversations"] });
      if (id === activeId) nav("/app/chat");
    } catch (e) {
      toast(errMsg(e), "error");
    }
  };
  const saveRename = async () => {
    try {
      await api.patch(`/v1/conversations/${rename.id}`, { title: rename.title });
      qc.invalidateQueries({ queryKey: ["conversations"] });
      qc.invalidateQueries({ queryKey: ["conversation", rename.id] });
      setRename(null);
    } catch (e) {
      toast(errMsg(e), "error");
    }
  };
  return (
    <div className={clsx("hidden w-64 shrink-0 flex-col border-r border-slate-200 bg-surface", devOpen ? "2xl:flex" : "md:flex")}>
      <div className="space-y-2 p-3">
        <Button className="w-full" onClick={() => nav("/app/chat")}><Plus className="h-4 w-4" /> New conversation</Button>
        <div className="relative">
          <Search className="absolute top-2.5 left-2.5 h-3.5 w-3.5 text-slate-400" />
          <input aria-label="Search conversations" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search" className="w-full rounded-lg border border-slate-200 py-1.5 pr-2 pl-8 text-sm outline-none focus:border-brand-500" />
        </div>
      </div>
      <div className="flex-1 overflow-y-auto px-2 pb-3">
        {list.isLoading && <Spinner />}
        {(list.data || []).map((c) => (
          <div key={c.id} className={clsx("group flex items-center rounded-lg", c.id === activeId ? "bg-brand-50" : "hover:bg-slate-50")}>
            <button onClick={() => nav(`/app/chat/${c.id}`)} className={clsx("min-w-0 flex-1 truncate px-2.5 py-2 text-left text-sm", c.id === activeId ? "font-medium text-brand-700" : "text-slate-700")}>{c.title}</button>
            <button aria-label="Rename" onClick={() => setRename({ id: c.id, title: c.title })} className="hidden p-1 text-slate-400 group-hover:block hover:text-slate-600"><Pencil className="h-3.5 w-3.5" /></button>
            <button aria-label="Delete" onClick={() => remove(c.id)} className="mr-1 hidden p-1 text-slate-400 group-hover:block hover:text-red-600"><Trash2 className="h-3.5 w-3.5" /></button>
          </div>
        ))}
        {list.data?.length === 0 && <div className="px-2 py-4 text-center text-xs text-slate-400">{q ? "No matches." : "No conversations yet."}</div>}
      </div>
      <Modal open={!!rename} onClose={() => setRename(null)} title="Rename conversation" footer={<><Button variant="secondary" onClick={() => setRename(null)}>Cancel</Button><Button onClick={saveRename} disabled={!rename?.title?.trim()}>Save</Button></>}>
        <input className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" value={rename?.title || ""} onChange={(e) => setRename({ ...rename, title: e.target.value })} />
      </Modal>
    </div>
  );
}

export default function Chat() {
  const { id } = useParams();
  const nav = useNavigate();
  const loc = useLocation();
  const qc = useQueryClient();
  const toast = useToast();
  const { org, can, feature } = useAuth();
  const [input, setInput] = useState("");
  const [live, setLive] = useState<Live | null>(null);
  const [draftSources, setDraftSources] = useState<string[]>([]);
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const autoAsked = useRef(false);
  const conv = useQuery<any>({ queryKey: ["conversation", id], queryFn: () => api.get(`/v1/conversations/${id}`), enabled: !!id });
  const conns = useQuery<any[]>({ queryKey: ["connections"], queryFn: () => api.get("/v1/connections") });
  const ideas = conns.data?.some((c) => c.status === "active") ? [...DATA_IDEAS, IDEAS[1], IDEAS[2]] : IDEAS;
  const messages: any[] = conv.data?.messages || [];
  const sources: string[] = id ? conv.data?.source_ids || [] : draftSources;

  useEffect(() => () => abortRef.current?.abort(), []);
  // Switching conversations must not carry over an open edit box.
  useEffect(() => { setEditing(null); }, [id]);
  // Only show the in-flight answer inside the conversation it belongs to.
  const liveHere = live && live.convId === id ? live : null;

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length, liveHere?.text, liveHere?.steps.length]);

  const runStream = async (convId: string, url: string, body: unknown, question: string) => {
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setLive({ convId, steps: [], text: "", artifacts: [], question });
    devlog.startRun();
    let messageId: string | undefined;
    try {
      await streamPost(url, body, (e: StreamEvent) => {
        if (e.type === "trace") return devlog.entry(e.entry);
        if (e.type === "done") messageId = e.message_id;
        setLive((prev) => {
          if (!prev) return prev;
          if (e.type === "run") return { ...prev, runId: e.run_id };
          if (e.type === "step") {
            const i = prev.steps.findIndex((s) => s.id === e.id);
            const steps = [...prev.steps];
            if (i >= 0) steps[i] = { ...steps[i], ...e };
            else steps.push(e);
            return { ...prev, steps };
          }
          if (e.type === "token") return { ...prev, text: prev.text + e.text };
          if (e.type === "artifact") return { ...prev, artifacts: [...prev.artifacts, e] };
          return prev;
        });
      }, ctrl.signal);
    } catch (e: any) {
      if (e?.name !== "AbortError") toast(errMsg(e), "error");
    } finally {
      abortRef.current = null;
      devlog.endRun(messageId);
      await qc.invalidateQueries({ queryKey: ["conversation", convId] });
      qc.invalidateQueries({ queryKey: ["conversations"] });
      setLive(null);
    }
  };

  const send = async (text: string, srcOverride?: string[]) => {
    const q = text.trim();
    if (!q || live) return;
    setInput("");
    let convId = id;
    const hadConv = !!convId;
    try {
      if (!convId) {
        const c = await api.post("/v1/conversations", { source_ids: srcOverride ?? draftSources });
        convId = c.id as string;
        qc.setQueryData(["conversation", convId], { ...c, messages: [] });
        nav(`/app/chat/${convId}`, { replace: true });
      }
      qc.setQueryData(["conversation", convId], (old: any) => old && { ...old, messages: [...old.messages, { id: `tmp-${Date.now()}`, role: "user", content: q, payload: {} }] });
      await runStream(convId!, `/v1/conversations/${convId}/messages`, { content: q }, q);
    } catch (e) {
      if (!hadConv && !convId) setInput(q);
      toast(errMsg(e), "error");
    }
  };

  useEffect(() => {
    const st = (loc.state as any) || {};
    if (st.ask && !id && !autoAsked.current) {
      autoAsked.current = true;
      if (st.sources) setDraftSources(st.sources);
      send(st.ask, st.sources);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const regenerate = async () => {
    if (!id || live) return;
    const lastUser = [...messages].reverse().find((m) => m.role === "user");
    qc.setQueryData(["conversation", id], (old: any) => {
      const idx = old.messages.lastIndexOf(lastUser);
      return { ...old, messages: old.messages.slice(0, idx + 1) };
    });
    await runStream(id, `/v1/conversations/${id}/regenerate`, {}, lastUser?.content || "");
  };

  const saveEdit = async () => {
    if (!id || !editing || live) return;
    const { id: mid, text } = editing;
    setEditing(null);
    qc.setQueryData(["conversation", id], (old: any) => {
      const idx = old.messages.findIndex((m: any) => m.id === mid);
      return { ...old, messages: [...old.messages.slice(0, idx), { ...old.messages[idx], content: text }] };
    });
    await runStream(id, `/v1/conversations/${id}/messages/${mid}/edit`, { content: text }, text);
  };

  const cancel = async () => {
    if (!live) return;
    if (live.runId) await api.post(`/v1/runs/${live.runId}/cancel`).catch(() => {});
    // The server finishes the run and emits "done"; abort only if it does not respond promptly.
    setTimeout(() => abortRef.current?.abort(), 6000);
  };

  const setSources = async (v: string[]) => {
    if (!id) return setDraftSources(v);
    qc.setQueryData(["conversation", id], (old: any) => ({ ...old, source_ids: v }));
    await api.patch(`/v1/conversations/${id}`, { source_ids: v }).catch((e) => toast(errMsg(e), "error"));
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send(input);
    }
  };

  const lastAssistant = [...messages].reverse().find((m) => m.role === "assistant");
  // The developer panel follows the newest answer of the open conversation; a click on an older answer overrides it.
  useEffect(() => {
    if (!live && id && lastAssistant) devlog.show(lastAssistant.id);
  }, [id, lastAssistant?.id, !live]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="flex h-full">
      <ConversationList activeId={id} />
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex-1 overflow-y-auto">
          <div className="mx-auto max-w-3xl px-6 py-6">
            {id && conv.isLoading && <Spinner />}
            {conv.error && <ErrorBox error={conv.error} />}
            {!id && !liveHere && (
              <div className="py-16 text-center">
                <Bot className="mx-auto h-10 w-10 text-brand-500" />
                <h1 className="mt-3 text-xl font-semibold text-slate-900">What would you like to see?</h1>
                <p className="mt-1 text-sm text-slate-500">Ask about your databases and documents, or anything else. If you leave out the period, it uses this year to date and says so.</p>
                {!org?.ai_enabled && <p className="mx-auto mt-4 max-w-md rounded-lg bg-amber-50 p-3 text-xs text-amber-900">No AI model is set up for you yet. <Link className="font-medium underline" to="/app/settings?tab=ai-keys">Add your API key</Link> (Claude, OpenAI, Gemini, Groq, OpenRouter or Ollama) to get answers.</p>}
                {!conns.isLoading && !conns.data?.length && feature("data_connections") && can("connections.manage") && <p className="mt-4 text-sm"><Link className="font-medium text-brand-600 underline" to="/app/sources">Connect a database</Link> to ask about your own numbers.</p>}
                <div className="mx-auto mt-8 grid max-w-2xl gap-3 text-left sm:grid-cols-2">
                  {ideas.map((i) => (
                    <button key={i.title} disabled={!!live || !org?.ai_enabled} onClick={() => send(i.ask)} className="card-hover rounded-xl border border-slate-200 bg-surface p-4 text-left hover:border-brand-500 disabled:pointer-events-none disabled:opacity-60">
                      <span className="flex items-center gap-2 text-sm font-medium text-slate-900"><i.icon className="h-4 w-4 text-brand-500" />{i.title}</span>
                      <span className="mt-1 block text-xs text-slate-500">{i.ask}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
            {messages.map((m) =>
              m.role === "user" ? (
                <div key={m.id} className="group mb-5 flex justify-end">
                  {editing?.id === m.id ? (
                    <div className="w-full max-w-xl">
                      <textarea autoFocus className="w-full rounded-xl border border-brand-500 p-3 text-sm" rows={3} value={editing?.text ?? ""} onChange={(e) => setEditing({ id: m.id, text: e.target.value })} />
                      <div className="mt-1 flex justify-end gap-2"><Button size="sm" variant="secondary" onClick={() => setEditing(null)}>Cancel</Button><Button size="sm" onClick={saveEdit}>Save & resubmit</Button></div>
                    </div>
                  ) : (
                    <>
                      {!live && !m.id.startsWith("tmp-") && <button aria-label="Edit question" onClick={() => setEditing({ id: m.id, text: m.content })} className="mr-2 hidden self-center p-1 text-slate-400 group-hover:block hover:text-slate-600"><Pencil className="h-3.5 w-3.5" /></button>}
                      <div className="max-w-xl rounded-2xl rounded-br-md bg-brand-500 px-4 py-2.5 text-sm whitespace-pre-wrap text-white">{m.content}</div>
                    </>
                  )}
                </div>
              ) : (
                <div key={m.id} className="mb-7">
                  <Steps steps={m.payload?.steps || []} />
                  {m.payload?.status === "cancelled" && <div className="mb-1 text-xs text-slate-500">Stopped.</div>}
                  <AnswerBody content={m.content} payload={m.payload} messageId={m.id} onSuggest={m === lastAssistant && !live ? (x) => send(x) : undefined} />
                  <AnswerActions msg={m} isLast={m === lastAssistant && !live} onRegenerate={regenerate} />
                </div>
              ),
            )}
            {liveHere && liveHere.question && !messages.some((m) => m.role === "user" && m.content === liveHere.question) && (
              <div className="mb-5 flex justify-end"><div className="max-w-xl rounded-2xl rounded-br-md bg-brand-500 px-4 py-2.5 text-sm whitespace-pre-wrap text-white">{liveHere.question}</div></div>
            )}
            {liveHere && (
              <div className="mb-7">
                <Steps steps={liveHere.steps} live />
                {liveHere.artifacts.filter((a) => a.kind === "brief").map((a, i) => <Brief key={i} brief={a.data} />)}
                {liveHere.text ? <AnswerMarkdown text={liveHere.text} /> : <div className="typing flex gap-1 py-2 text-2xl leading-none text-slate-400"><span>•</span><span>•</span><span>•</span></div>}
                {liveHere.artifacts.filter((a) => a.kind === "ui").map((a, i) => <GenUI key={i} blocks={a.data} />)}
                {liveHere.artifacts.filter((a) => a.kind === "sql").map((a) => (
                  <div key={a.data.id} className="mt-2 rounded-lg border border-slate-200 bg-surface px-3 py-2 text-xs text-slate-600">
                    <b className="text-brand-700">[{a.data.id}]</b> {a.data.question} — {a.data.status === "ok" ? `${a.data.row_count} rows` : a.data.error || a.data.status}
                  </div>
                ))}
              </div>
            )}
            <div ref={bottomRef} />
          </div>
        </div>
        <div className="border-t border-slate-200 bg-surface px-6 py-3">
          <div className="mx-auto max-w-3xl">
            <div className="rounded-2xl border border-slate-300 focus-within:border-brand-500 focus-within:ring-2 focus-within:ring-brand-100">
              <textarea aria-label="Message" rows={2} value={input} onChange={(e) => setInput(e.target.value)} onKeyDown={onKey} maxLength={8000}
                placeholder="Ask anything, or describe a chart or diagram…  (Shift+Enter for a new line)" className="block w-full resize-none rounded-2xl px-4 pt-3 text-sm outline-none" />
              <div className="flex items-center justify-between px-3 pb-2">
                <SourcePicker value={sources} onChange={setSources} />
                {live ? (
                  <Button size="sm" variant="secondary" onClick={cancel}><Square className="h-3.5 w-3.5" /> Stop</Button>
                ) : (
                  <Button size="sm" onClick={() => send(input)} disabled={!input.trim()}><Send className="h-3.5 w-3.5" /> Send</Button>
                )}
              </div>
            </div>
            <div className="mt-1.5 text-center text-[11px] text-slate-400">AI answers can be wrong. Check important figures before acting on them.</div>
          </div>
        </div>
      </div>
    </div>
  );
}
