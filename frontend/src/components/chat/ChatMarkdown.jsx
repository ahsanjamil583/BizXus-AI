import { inlineChatTokens, parseChatMarkdown } from "./chatMarkdown.js";

function Inline({ text }) {
  return inlineChatTokens(text).map((token, index) => {
    if (token.type === "strong") return <strong key={index}>{token.text}</strong>;
    if (token.type === "em") return <em key={index}>{token.text}</em>;
    if (token.type === "code") return <code key={index} className="rounded bg-slate-200 px-1 text-xs">{token.text}</code>;
    if (token.type === "link") return <a key={index} href={token.href} target="_blank" rel="noopener noreferrer" className="text-brand-700 underline break-all">{token.text}</a>;
    return token.text;
  });
}

export function ChatMarkdown({ text }) {
  return <div className="min-w-0 space-y-2 break-words text-sm leading-relaxed [overflow-wrap:anywhere]">
    {parseChatMarkdown(text).map((block, index) => {
      if (block.type === "heading") { const Heading = `h${Math.min(6, block.level + 2)}`; return <Heading key={index} className="font-bold text-slate-900"><Inline text={block.text} /></Heading>; }
      if (block.type === "list") { const List = block.ordered ? "ol" : "ul"; return <List key={index} start={block.ordered ? block.start : undefined} className={`space-y-1 pl-5 ${block.ordered ? "list-decimal" : "list-disc"}`}>{block.items.map((item, j) => <li key={j}><Inline text={item} /></li>)}</List>; }
      if (block.type === "table") return <div key={index} className="max-w-full overflow-x-auto rounded-lg border border-slate-200" tabIndex={0} role="region" aria-label="Comparison table"><table className="w-full border-collapse text-left text-xs"><thead className="bg-slate-100"><tr>{block.headers.map((cell, j) => <th key={j} scope="col" className="border-b border-slate-200 p-2"><Inline text={cell} /></th>)}</tr></thead><tbody>{block.rows.map((row, j) => <tr key={j}>{row.map((cell, k) => <td key={k} className="border-b border-slate-200 p-2 align-top"><Inline text={cell} /></td>)}</tr>)}</tbody></table></div>;
      if (block.type === "code") return <pre key={index} className="overflow-x-auto whitespace-pre-wrap rounded-lg bg-slate-100 p-2 text-xs"><code>{block.text}</code></pre>;
      return <p key={index} className="whitespace-pre-wrap"><Inline text={block.text} /></p>;
    })}
  </div>;
}
