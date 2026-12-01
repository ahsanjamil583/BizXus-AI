// Restricted Markdown grammar for untrusted assistant messages. No HTML, images,
// arbitrary protocols, or HTML interpretation. React renders the returned strings as text.
export function safeChatHref(value) {
  // eslint-disable-next-line no-control-regex -- deliberately reject control characters in untrusted URLs.
  if (typeof value !== "string" || !/^(https?:\/\/|mailto:)/i.test(value) || /[\s\u0000-\u001f\u007f]/.test(value)) return null;
  try {
    const url = new URL(value);
    return ["http:", "https:", "mailto:"].includes(url.protocol) ? url.href : null;
  } catch { return null; }
}

export function inlineChatTokens(text) {
  const result = [];
  const pattern = /(`[^`\n]+`|\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\n]+\*|\[[^\]\n]+\]\([^\s)]+\))/g;
  let cursor = 0;
  for (const match of String(text).matchAll(pattern)) {
    if (match.index > cursor) result.push({ type: "text", text: text.slice(cursor, match.index) });
    const token = match[0];
    if (token.startsWith("[")) {
      const split = token.lastIndexOf("](");
      const href = safeChatHref(token.slice(split + 2, -1));
      result.push(href ? { type: "link", text: token.slice(1, split), href } : { type: "text", text: token });
    } else if (token.startsWith("`")) result.push({ type: "code", text: token.slice(1, -1) });
    else if (token.startsWith("**") || token.startsWith("__")) result.push({ type: "strong", text: token.slice(2, -2) });
    else result.push({ type: "em", text: token.slice(1, -1) });
    cursor = match.index + token.length;
  }
  if (cursor < text.length) result.push({ type: "text", text: text.slice(cursor) });
  return result;
}

const tableCells = line => line.trim().replace(/^\|/, "").replace(/\|$/, "").split(/(?<!\\)\|/).map(cell => cell.trim().replace(/\\\|/g, "|"));
const tableDivider = line => line?.includes("|") && tableCells(line).every(cell => /^:?-{3,}:?$/.test(cell));
const listLine = line => /^\s*(?:([-+*])|(\d+)[.)])\s+(.+)$/.exec(line);
export function parseChatMarkdown(value) {
  const lines = String(value ?? "").replace(/\r\n?/g, "\n").split("\n");
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    if (/^\s*```/.test(line)) {
      const code = []; i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i++]);
      if (i < lines.length) i++;
      blocks.push({ type: "code", text: code.join("\n") }); continue;
    }
    if (line.includes("|") && tableDivider(lines[i + 1])) {
      const headers = tableCells(line), rows = []; i += 2;
      while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
        const cells = tableCells(lines[i++]);
        rows.push(headers.map((_, index) => index === headers.length - 1 ? cells.slice(index).join(" | ") : cells[index] || ""));
      }
      blocks.push({ type: "table", headers, rows }); continue;
    }
    const heading = /^\s*(#{1,6})\s+(.+)$/.exec(line);
    if (heading) { blocks.push({ type: "heading", level: heading[1].length, text: heading[2] }); i++; continue; }
    const list = listLine(line);
    if (list) {
      const ordered = Boolean(list[2]), items = [], start = Number(list[2] || 1);
      while (i < lines.length) {
        const next = listLine(lines[i]);
        if (!next || Boolean(next[2]) !== ordered) break;
        items.push(next[3]); i++;
      }
      blocks.push({ type: "list", ordered, start, items }); continue;
    }
    const paragraph = [line]; i++;
    while (i < lines.length && lines[i].trim() && !/^\s*(#{1,6}\s|```)/.test(lines[i]) && !listLine(lines[i]) && !(lines[i].includes("|") && tableDivider(lines[i + 1]))) paragraph.push(lines[i++]);
    blocks.push({ type: "paragraph", text: paragraph.join("\n") });
  }
  return blocks;
}
