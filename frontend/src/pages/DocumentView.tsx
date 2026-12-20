import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { Download } from "lucide-react";
import { useEffect } from "react";
import { useParams, useSearchParams } from "react-router";
import { BackLink, Button, ErrorBox, PageHeader, Spinner, StatusBadge, errMsg, useToast } from "../components/ui";
import { api, download, fmtDate } from "../lib/api";

export default function DocumentView() {
  const { id } = useParams();
  const [sp] = useSearchParams();
  const toast = useToast();
  const chunk = sp.get("chunk");
  const q = useQuery<any>({ queryKey: ["document-content", id], queryFn: () => api.get(`/v1/documents/${id}/content`) });
  useEffect(() => {
    if (!chunk || !q.data) return;
    const t = setTimeout(() => document.getElementById(`chunk-${chunk}`)?.scrollIntoView({ behavior: "smooth", block: "center" }), 50);
    return () => clearTimeout(t);
  }, [chunk, q.data]);
  if (q.isLoading) return <Spinner />;
  if (q.error) return <div className="p-8"><ErrorBox error={q.error} /></div>;
  const d = q.data.document;
  const sections = q.data.chunks.reduce((acc: any[], c: any) => {
    const key = `${c.page ?? ""}|${c.section}`;
    if (!acc.length || acc[acc.length - 1].key !== key) acc.push({ key, page: c.page, section: c.section, chunks: [c] });
    else acc[acc.length - 1].chunks.push(c);
    return acc;
  }, []);
  return (
    <div className="mx-auto max-w-4xl px-8 py-8">
      <BackLink to="/app/documents">Documents</BackLink>
      <PageHeader title={d.title} description={<span className="flex items-center gap-2">{d.filename} · version {d.version} · {d.chunk_count} chunks · indexed {fmtDate(d.indexed_at)} <StatusBadge status={d.status} /></span>}
        actions={<Button variant="secondary" onClick={() => download(`/v1/documents/${d.id}/download`, d.filename).catch((e) => toast(errMsg(e), "error"))}><Download className="h-4 w-4" /> Original</Button>} />
      {d.status !== "indexed" && <p className="mb-4 text-sm text-slate-500">This document is not indexed{d.error ? `: ${d.error}` : "."}</p>}
      <div className="rounded-xl border border-slate-200 bg-surface p-6">
        {sections.map((s: any) => (
          <section key={s.key} className="mb-5">
            <div className="mb-1 text-xs font-semibold tracking-wide text-slate-400 uppercase">{s.page ? `Page ${s.page} · ` : ""}{s.section}</div>
            {s.chunks.map((c: any) => (
              <p id={`chunk-${c.id}`} key={c.id} className={clsx("rounded-md p-1 text-sm leading-relaxed whitespace-pre-wrap text-slate-700", chunk === c.id && "bg-amber-100 ring-2 ring-amber-300")}>{c.text}</p>
            ))}
          </section>
        ))}
      </div>
    </div>
  );
}
