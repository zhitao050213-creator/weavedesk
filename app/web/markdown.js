import { escapeHtml } from './api.js';

function renderInlineMd(raw) {
  const codeSlots = [];
  let s = escapeHtml(raw);
  // Protect inline code spans first
  s = s.replace(/`([^`\n]+)`/g, (_, code) => {
    const idx = codeSlots.length;
    codeSlots.push(`<code class="md-inline-code">${code}</code>`);
    return `\u0000CODE${idx}\u0000`;
  });
  // Markdown links: distinguish local file:/// links from web links
  s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, url) => {
    if (/^file:\/\//i.test(url)) {
      const cleanRel = label.replace(/^\.?\//, '');
      return `<span class="md-file-ref" data-md-file="${cleanRel}" title="本地文件：${cleanRel}">${label}</span>`;
    }
    if (/^https?:\/\//i.test(url)) {
      return `<a class="md-link" href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    }
    return `<span class="md-file-ref" data-md-file="${url}" title="${url}">${label}</span>`;
  });
  // Bold & italic
  s = s.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
  // Restore inline code spans
  s = s.replace(/\u0000CODE(\d+)\u0000/g, (_, i) => codeSlots[Number(i)] || '');
  return s;
}

export function renderMarkdown(text) {
  const src = String(text || '').replace(/\r\n/g, '\n');
  if (!src.trim()) return '';
  const lines = src.split('\n');
  const out = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block (preserves ASCII art / diagrams with horizontal scroll, zero wrapping)
    const fenceMatch = line.match(/^(`{3,})([^\n]*)$/);
    if (fenceMatch) {
      const fenceLen = fenceMatch[1].length;
      const lang = (fenceMatch[2] || '').trim().split(/\s+/)[0] || '';
      const closeRe = new RegExp(`^\`{${fenceLen},}\\s*$`);
      const buf = [];
      i += 1;
      while (i < lines.length && !closeRe.test(lines[i])) {
        buf.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      const langTag = lang ? `<div class="md-pre-lang">${escapeHtml(lang)}</div>` : '';
      out.push(`<div class="md-pre-wrap">${langTag}<pre class="md-pre"><code>${escapeHtml(buf.join('\n'))}</code></pre></div>`);
      continue;
    }

    // Blank line
    if (!line.trim()) {
      i += 1;
      continue;
    }

    // Horizontal rule
    if (/^\s*([-*_])\1{2,}\s*$/.test(line)) {
      out.push('<hr class="md-hr" />');
      i += 1;
      continue;
    }

    // Headings (# .. ####)
    const hMatch = line.match(/^(#{1,4})\s+(.+)$/);
    if (hMatch) {
      const lvl = Math.min(4, hMatch[1].length);
      out.push(`<h${lvl} class="md-h md-h${lvl}">${renderInlineMd(hMatch[2].trim())}</h${lvl}>`);
      i += 1;
      continue;
    }

    // Blockquote
    if (/^>\s?/.test(line)) {
      const qLines = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) {
        qLines.push(lines[i].replace(/^>\s?/, ''));
        i += 1;
      }
      out.push(`<blockquote class="md-quote">${qLines.map(renderInlineMd).join('<br />')}</blockquote>`);
      continue;
    }

    // Markdown table
    if (
      line.includes('|') &&
      i + 1 < lines.length &&
      /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])
    ) {
      const parseRow = (r) =>
        r
          .trim()
          .replace(/^\|/, '')
          .replace(/\|$/, '')
          .split('|')
          .map((c) => c.trim());
      const headers = parseRow(line);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        rows.push(parseRow(lines[i]));
        i += 1;
      }
      const thHtml = headers.map((h) => `<th>${renderInlineMd(h)}</th>`).join('');
      const trHtml = rows
        .map((r) => `<tr>${headers.map((_, ci) => `<td>${renderInlineMd(r[ci] || '')}</td>`).join('')}</tr>`)
        .join('');
      out.push(`<div class="md-table-wrap"><table class="md-table"><thead><tr>${thHtml}</tr></thead><tbody>${trHtml}</tbody></table></div>`);
      continue;
    }

    // Unordered list
    if (/^\s*[-*•]\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*•]\s+/, ''));
        i += 1;
      }
      out.push(`<ul class="md-list">${items.map((it) => `<li>${renderInlineMd(it)}</li>`).join('')}</ul>`);
      continue;
    }

    // Ordered list (preserve start number when interrupted by nested bullets)
    if (/^\s*\d+\.\s+/.test(line)) {
      const startNum = Number((line.match(/^\s*(\d+)\.\s+/) || [])[1] || 1);
      const items = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, ''));
        i += 1;
      }
      const startAttr = startNum > 1 ? ` start="${startNum}"` : '';
      out.push(`<ol class="md-list"${startAttr}>${items.map((it) => `<li>${renderInlineMd(it)}</li>`).join('')}</ol>`);
      continue;
    }

    // Paragraph (coalesce consecutive plain lines; always consume at least one line to prevent loops)
    const pLines = [];
    while (i < lines.length) {
      const cur = lines[i];
      if (
        pLines.length > 0 &&
        (!cur.trim() ||
          /^`{3,}/.test(cur) ||
          /^(#{1,4})\s+.+$/.test(cur) ||
          /^>\s?/.test(cur) ||
          /^\s*([-*_])\1{2,}\s*$/.test(cur) ||
          /^\s*[-*•]\s+/.test(cur) ||
          /^\s*\d+\.\s+/.test(cur))
      ) {
        break;
      }
      pLines.push(cur);
      i += 1;
    }
    out.push(`<p class="md-p">${pLines.map(renderInlineMd).join('<br />')}</p>`);
  }

  return out.join('');
}
