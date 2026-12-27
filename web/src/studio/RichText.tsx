import React from "react";
import { readableLink } from './links';

/**
 * Safe lightweight Markdown for assistant/user text. Builds React nodes only (never HTML strings): paragraphs, headings, tables,
 * bullet / numbered / task lists (nested too), quotes, code blocks, rules, **bold**, *italic*, ~~struck~~, `code` and http(s) links.
 * Read line by line, so a list or a table that directly follows a sentence is still a list or a table. Direction is resolved per block
 * so mixed Persian/English messages are not forced into one direction.
 */
const INLINE = /(\*\*[^\n]+?\*\*|~~[^~\n]+~~|`[^`\n]+`|!?\[[^\]\n]*\]\(https?:\/\/[^\s)]+\)|https?:\/\/[^\s<>()|]+[^\s<>().,;:!?،؛"'|*]|(?<![\w*])\*[^\s*](?:[^*\n]*[^\s*])?\*(?![\w*]))/g;
const BULLET = /^(\s*)[-*•+]\s+(.*)$/;
const NUMBER = /^(\s*)([\d۰-۹]+)[.)]\s+(.*)$/;
const HEADING = /^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$/;
const RULE = /^\s{0,3}([-*_])(?:\s*\1){2,}\s*$/;
const QUOTE = /^\s{0,3}>\s?/;
const FENCE = /^\s{0,3}(```+|~~~+)\s*([\w+-]*)\s*$/;
const DIVIDER = /^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$/;

type Titles = Record<string, string>;

function inline(text: string, keyBase: string, titles: Titles): React.ReactNode[] {
  return text.split(INLINE).filter(Boolean).map((part, index) => {
    const key = `${keyBase}-${index}`;
    if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) return <strong key={key}>{inline(part.slice(2, -2), key, titles)}</strong>;
    if (part.length > 4 && part.startsWith("~~") && part.endsWith("~~")) return <del key={key}>{part.slice(2, -2)}</del>;
    if (part.length > 2 && part.startsWith("`") && part.endsWith("`")) return <code key={key} className="ident">{part.slice(1, -1)}</code>;
    const link = part.match(/^!?\[([^\]]*)\]\((https?:\/\/[^\s)]+)\)$/i);
    if (link) return <a key={key} href={link[2]} title={link[2]} target="_blank" rel="noopener noreferrer" className="rt-link" dir="auto">{link[1] || readableLink(link[2], titles)}</a>;
    if (/^https?:\/\//i.test(part)) return <a key={key} href={part} title={part} target="_blank" rel="noopener noreferrer" className="rt-link" dir="auto">{readableLink(part, titles)}</a>;
    if (part.length > 2 && part.startsWith("*") && part.endsWith("*") && !part.startsWith("**")) return <em key={key}>{part.slice(1, -1)}</em>;
    return <React.Fragment key={key}>{part}</React.Fragment>;
  });
}

/** The cells of one table row; `\|` and a bar inside `code` do not split. */
export function tableCells(line: string): string[] {
  const cells: string[] = [];
  let cell = "", code = false;
  const row = line.trim().replace(/^\|/, "");
  for (let i = 0; i < row.length; i++) {
    const char = row[i];
    if (char === "\\" && row[i + 1] === "|") { cell += "|"; i++; continue; }
    if (char === "`") code = !code && row.indexOf("`", i + 1) >= 0;
    if (char === "|" && !code) { cells.push(cell.trim()); cell = ""; continue; }
    cell += char;
  }
  if (cell.trim()) cells.push(cell.trim());
  return cells;
}

const isTable = (lines: string[], at: number) => lines[at].includes("|") && at + 1 < lines.length && lines[at + 1].includes("-") && DIVIDER.test(lines[at + 1])
  && tableCells(lines[at]).length === tableCells(lines[at + 1]).length && (lines[at + 1].includes("|"));
const startsBlock = (lines: string[], at: number) => HEADING.test(lines[at]) || RULE.test(lines[at]) || QUOTE.test(lines[at]) || FENCE.test(lines[at]) || BULLET.test(lines[at]) || NUMBER.test(lines[at]) || isTable(lines, at);

type Item = { indent: number; ordered: boolean; start: number; text: string[] };

function list(items: Item[], key: string, titles: Titles): React.ReactNode[] {
  const out: React.ReactNode[] = [];
  let at = 0;
  while (at < items.length) {
    const first = items[at], rows: React.ReactNode[] = [];
    let i = at;
    while (i < items.length && (i === at || items[i].ordered === first.ordered)) {
      const item = items[i];
      let end = i + 1;
      while (end < items.length && items[end].indent > item.indent + 1) end++;           // deeper items belong to this one
      const task = item.text[0].match(/^\[([ xX])\]\s+(.*)$/);
      const text = task ? [`${task[1] === " " ? "☐" : "☑"} ${task[2]}`, ...item.text.slice(1)] : item.text;
      rows.push(<li key={i}>{lines(text, `${key}-${i}`, titles)}{end > i + 1 ? list(items.slice(i + 1, end), `${key}-${i}n`, titles) : null}</li>);
      i = end;
    }
    out.push(first.ordered ? <ol key={`${key}-${at}`} dir="auto" className="bidi" start={first.start === 1 ? undefined : first.start}>{rows}</ol> : <ul key={`${key}-${at}`} dir="auto" className="bidi">{rows}</ul>);
    at = i;
  }
  return out;
}

const lines = (text: string[], key: string, titles: Titles) => text.map((line, i) => <React.Fragment key={i}>{i > 0 ? <br/> : null}{inline(line, `${key}-${i}`, titles)}</React.Fragment>);
const digits = (text: string) => Number(text.replace(/[۰-۹]/g, digit => String(digit.charCodeAt(0) - 0x06F0)));

function blocks(all: string[], keyBase: string, titles: Titles, depth = 0): React.ReactNode[] {
  const out: React.ReactNode[] = [];
  let at = 0;
  while (at < all.length) {
    const line = all[at], key = `${keyBase}${at}`;
    if (!line.trim()) { at++; continue; }
    const fence = line.match(FENCE);
    if (fence) {
      const body: string[] = [];
      at++;
      while (at < all.length && !(all[at].trim().startsWith(fence[1]) && !all[at].trim().slice(fence[1].length).trim())) body.push(all[at++]);
      at++;                                                                              // an unfinished block (still being written) simply runs to the end
      out.push(<pre key={key} className="rt-code" dir="ltr"><code>{body.join("\n")}</code></pre>);
      continue;
    }
    if (isTable(all, at)) {
      const head = tableCells(line);
      const align = tableCells(all[at + 1]).map(cell => (/^:-+:$/.test(cell) ? "center" : /^-+:$/.test(cell) ? "end" : undefined) as "center" | "end" | undefined);
      const rows: string[][] = [];
      at += 2;
      while (at < all.length && all[at].trim() && all[at].includes("|")) rows.push(tableCells(all[at++]));
      out.push(<div key={key} className="rt-table" tabIndex={0} dir="auto"><table>
        <thead><tr>{head.map((cell, i) => <th key={i} dir="auto" style={{ textAlign: align[i] }}>{inline(cell, `${key}-h${i}`, titles)}</th>)}</tr></thead>
        <tbody>{rows.map((row, r) => <tr key={r}>{head.map((_, i) => <td key={i} dir="auto" style={{ textAlign: align[i] }}>{lines((row[i] || "").split(/<br\s*\/?>/i), `${key}-${r}-${i}`, titles)}</td>)}</tr>)}</tbody>
      </table></div>);
      continue;
    }
    const heading = line.match(HEADING);
    if (heading) { const Tag = (["h3", "h4", "h5"] as const)[Math.min(heading[1].length, 3) - 1]; out.push(<Tag key={key} dir="auto" className="bidi rt-h">{inline(heading[2], key, titles)}</Tag>); at++; continue; }
    if (RULE.test(line)) { out.push(<hr key={key}/>); at++; continue; }
    if (QUOTE.test(line) && depth < 4) {
      const body: string[] = [];
      while (at < all.length && QUOTE.test(all[at])) body.push(all[at++].replace(QUOTE, ""));
      out.push(<blockquote key={key} dir="auto">{blocks(body, `${key}q`, titles, depth + 1)}</blockquote>);
      continue;
    }
    if (BULLET.test(line) || NUMBER.test(line)) {
      const items: Item[] = [];
      while (at < all.length) {
        const bullet = RULE.test(all[at]) ? null : all[at].match(BULLET), number = all[at].match(NUMBER);
        if (bullet) items.push({ indent: bullet[1].length, ordered: false, start: 1, text: [bullet[2]] });
        else if (number) items.push({ indent: number[1].length, ordered: true, start: digits(number[2]), text: [number[3]] });
        else if (!all[at].trim()) {                                                       // a blank line between two items does not end the list
          let next = at; while (next < all.length && !all[next].trim()) next++;
          if (next >= all.length || !(BULLET.test(all[next]) || NUMBER.test(all[next])) || RULE.test(all[next])) break;
          at = next; continue;
        }
        else if (/^\s{2,}\S/.test(all[at]) && !startsBlock(all, at)) items[items.length - 1].text.push(all[at].trim());
        else break;
        at++;
      }
      out.push(...list(items, key, titles));
      continue;
    }
    const body = [line];
    at++;
    while (at < all.length && all[at].trim() && !startsBlock(all, at)) body.push(all[at++]);
    out.push(<p key={key} dir="auto" className="bidi">{lines(body, key, titles)}</p>);
  }
  return out;
}

export function RichText({ text, linkTitles = {} }: { text: string; linkTitles?: Titles }) {
  return <div className="rt">{blocks(text.replace(/\r\n/g, "\n").split("\n").map(line => line.trimEnd()), "b", linkTitles)}</div>;
}
