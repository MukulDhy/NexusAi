import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

/** Render answer markdown; turns [Q1]/[D2]/[W1]/[S1-Q1] labels into clickable citation chips. */
export function AnswerMarkdown({ text, onCite }: { text: string; onCite?: (id: string) => void }) {
  const linked = text.replace(/\[((?:S\d+-)?(?:Q|A|D|W)\d+)\]/g, (_, id) => `[${id}](#cite-${id})`);
  return (
    <div className="prose-answer">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ href, children }) => {
            if (href?.startsWith("#cite-")) {
              const id = href.slice(6);
              return (
                <button type="button" className="cite" onClick={() => onCite?.(id)} title={`Show source ${id}`}>
                  {children}
                </button>
              );
            }
            return <a href={href} target="_blank" rel="noopener noreferrer nofollow">{children}</a>;
          },
        }}
      >
        {linked}
      </ReactMarkdown>
    </div>
  );
}
