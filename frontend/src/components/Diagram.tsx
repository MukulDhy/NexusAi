// Mermaid diagrams. The library is large, so it loads only when a diagram is shown.
import { Code2, Download } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { useTheme } from "../lib/theme";
import { saveBlob } from "./Chart";

// mermaid.initialize is global, so renders run one at a time.
let queue: Promise<unknown> = Promise.resolve();

function draw(id: string, code: string, dark: boolean): Promise<string> {
  const job = queue.then(async () => {
    const { default: mermaid } = await import("mermaid");
    mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme: dark ? "dark" : "default", suppressErrorRendering: true, fontFamily: "inherit" });
    return (await mermaid.render(id, code)).svg;
  });
  queue = job.catch(() => {});
  return job;
}

export function Diagram({ code, title }: { code: string; title: string }) {
  const dark = useTheme().resolved === "dark";
  const id = "dg" + useId().replace(/[^a-zA-Z0-9]/g, "");
  const [svg, setSvg] = useState("");
  const [failed, setFailed] = useState(false);
  const [showCode, setShowCode] = useState(false);
  useEffect(() => {
    let live = true;
    setFailed(false);
    draw(id, code, dark).then((s) => live && setSvg(s)).catch(() => live && setFailed(true));
    return () => { live = false; };
  }, [id, code, dark]);
  const btn = "inline-flex items-center gap-1 rounded-md border border-slate-200 px-2 py-1 text-xs text-slate-600 hover:bg-slate-50";
  return (
    <div>
      <div className="mb-2 flex gap-1.5">
        <button className={btn} aria-pressed={showCode} onClick={() => setShowCode(!showCode)}><Code2 className="h-3.5 w-3.5" /> Code</button>
        {svg && !failed && <button className={btn} onClick={() => saveBlob(svg, "image/svg+xml", `${title || "diagram"}.svg`)}><Download className="h-3.5 w-3.5" /> SVG</button>}
      </div>
      {failed && <div className="mb-2 rounded-lg bg-amber-50 p-2.5 text-xs text-amber-900">This diagram has a syntax error and can't be drawn. Use Regenerate below to try again.</div>}
      {(showCode || failed) && <pre className="mb-2 max-h-60 overflow-auto rounded-lg bg-ink-900 p-3 text-xs text-ink-100">{code}</pre>}
      {!failed && (svg
        // Mermaid sanitises its output in strict mode: no scripts, no HTML from labels, no click handlers.
        ? <div role="img" aria-label={title} className="flex justify-center overflow-auto [&_svg]:h-auto [&_svg]:max-w-full" dangerouslySetInnerHTML={{ __html: svg }} />
        : <div className="skeleton h-40" />)}
    </div>
  );
}
