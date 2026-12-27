import { currentLang } from "./lang";

/**
 * Persian for the whole interface. The screens are written in English; in Persian mode every piece of interface text (text nodes and the
 * placeholder / aria-label / title / alt attributes) is looked up in a dictionary and replaced in place, and digits become Persian digits.
 * In English mode the reverse is done for the texts that only exist in Persian (see en.ts).
 * Text the person or the AI wrote (chat messages, titles, file names) is never in the dictionary, so it is never touched.
 */
type Rule = [RegExp, (...match: string[]) => string];
const ATTRIBUTES = ["placeholder", "aria-label", "title", "alt"] as const;
const SKIP = "script,style,textarea,pre,code,[data-no-translate],[contenteditable='true'],svg text";
const DIGITS = "۰۱۲۳۴۵۶۷۸۹";

let dictionary: Record<string, string> = Object.create(null);
let rules: Rule[] = [];
const faDigits = (text: string) => text.replace(/\d/g, digit => DIGITS[Number(digit)]);
const hasWordLatin = (text: string) => /[A-Za-z]{3,}/.test(text);

/* ---- English mode: the texts that are written in Persian (studio screens, server log lines) are shown in English ---- */
const PERSIAN = /[\u0621-\u064A\u066E-\u06D3]/;
const PERSIAN_DIGIT = /[۰-۹٠-٩٪٫٬]/;
type Pattern = { test: RegExp; order: number[]; out: string; weight: number };
let english: Record<string, string> | null = null;
let patterns: Pattern[] = [];
const unify = (text: string) => text.replace(/ي/g, "ی").replace(/ك/g, "ک").replace(/ۀ/g, "هٔ").replace(/\s+/g, " ").trim();
const latinDigits = (text: string) => text.replace(/[۰-۹]/g, digit => String(digit.charCodeAt(0) - 0x06F0)).replace(/[٠-٩]/g, digit => String(digit.charCodeAt(0) - 0x0660))
  .replace(/٪/g, "%").replace(/٫/g, ".").replace(/[٬،]/g, ",");

export function loadEnglish(entries: Record<string, string> | null) {
  english = null; patterns = [];
  if (!entries) return;
  english = Object.create(null) as Record<string, string>;
  const made: Pattern[] = [];
  for (const [persian, out] of Object.entries(entries)) {
    const key = unify(persian);
    if (!/\{\d\}/.test(key)) { english[key] = out.trim(); continue; }
    const parts = key.split(/\{(\d)\}/), order: number[] = [];
    const source = parts.map((part, i) => { if (i % 2) { order.push(Number(part)); return "(.*?)"; } return part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }).join("");
    const literal = parts.filter((_, i) => i % 2 === 0).join("");
    if (!PERSIAN.test(literal)) continue;
    made.push({ test: new RegExp(`^${source}$`, "s"), order, out, weight: literal.replace(/\s/g, "").length });
  }
  patterns = made.sort((a, b) => b.weight - a.weight);           // the most specific sentence first, "{0} min" last
}

/** A short pattern ("{0} of {1}") would match inside somebody's sentence, so it only counts when all of its parts are known too. */
function fromPatterns(key: string, depth: number, strong: boolean): string | null {
  for (const pattern of patterns) {
    if ((pattern.weight >= 9) !== strong) continue;
    const found = key.match(pattern.test);
    if (!found) continue;
    const values: string[] = [];
    let known = true;
    pattern.order.forEach((slot, i) => { const part = found[i + 1] || "", out = part.trim() ? lookUp(part, depth + 1) : part; if (out === null) known = false; values[slot] = out ?? part; });
    if (!strong && !known) continue;
    return latinDigits(pattern.out).replace(/\{(\d)\}/g, (_, slot) => values[Number(slot)] ?? "").replace(/\(([^()]*)\)\)/g, "($1)");
  }
  return null;
}

/** English for one Persian interface text; null when it is not one of the known texts (then it is somebody's own words and stays). */
function lookUp(core: string, depth = 0): string | null {
  if (!PERSIAN.test(core)) return latinDigits(core);
  const key = unify(core);
  const exact = english![key];
  if (exact !== undefined) return latinDigits(exact);
  if (depth > 5) return null;
  const step = key.match(/^(.*\S)\s*\(مرحلهٔ ([\d۰-۹]+) از ([\d۰-۹]+)\)$/s);          // the pipeline's "(step 3 of 5)" after any sentence
  if (step) { const inner = lookUp(step[1], depth + 1); return inner === null ? null : `${inner} (step ${latinDigits(step[2])} of ${latinDigits(step[3])})`; }
  const strong = fromPatterns(key, depth, true);
  if (strong !== null) return strong;
  const counted = key.match(/^(.*\S)\s*(\([\d۰-۹:.,٫٬٪% ]+\))$/s);           // "… (2:15)", "(40%)": a timer or a percent after the sentence
  if (counted) { const inner = lookUp(counted[1], depth + 1); return inner === null ? null : `${inner} ${latinDigits(counted[2])}`; }
  const facts = key.split(/\s*·\s*/);                             // "a · b · c": each fact on its own
  if (facts.length > 1) {
    const known = facts.map(fact => (fact ? lookUp(fact, depth + 1) : ""));
    if (known.some((fact, i) => fact !== null && PERSIAN.test(facts[i]))) return known.map((fact, i) => fact ?? facts[i]).join(" · ").trim();
  }
  const ending = key.match(/^(.*?)\s*([…:.؛]|\.\.\.)$/s);
  if (ending && ending[1]) { const inner = lookUp(ending[1], depth + 1); if (inner !== null) return inner.replace(/[.…:]$/, "") + (ending[2] === "؛" ? ";" : ending[2]); }
  const weak = fromPatterns(key, depth, false);
  if (weak !== null) return weak;
  const bare = english![`${key}.`] ?? english![`${key}…`];
  return bare === undefined ? null : latinDigits(bare).replace(/[.…]$/, "");
}

export function toEnglish(text: string): string {
  const core = text.trim();
  if (!english || !core || !(PERSIAN.test(core) || PERSIAN_DIGIT.test(core))) return text;
  const out = lookUp(core);
  return out === null || out === core ? text : text.replace(core, () => out);
}

export function translateText(text: string): string {
  if (english) return toEnglish(text);
  const core = text.trim();
  if (!core) return text;
  let out = Object.prototype.hasOwnProperty.call(dictionary, core) ? dictionary[core] : undefined;       // a text such as "constructor" must not find Object.prototype's member
  if (out === undefined) {
    for (const [pattern, replace] of rules) {
      const found = core.match(pattern);
      if (found) { out = replace(...found.slice(1)); break; }
    }
  }
  if (out === undefined) out = hasWordLatin(core) ? core : faDigits(core);           // names, ids and file names keep their digits
  else out = faDigits(out);
  return out === core ? text : text.replace(core, out);
}

function skipped(node: Node): boolean {
  const element = node.nodeType === 1 ? (node as Element) : node.parentElement;
  return !element || Boolean(element.closest(SKIP));
}

/** English mode: the words of the person and of the AI are left alone. A message or a log box is touched only when all of it is one known text of ours. */
function ownWords(node: Node): boolean {
  const element = node.parentElement;
  if (!element || element.closest("script,style,textarea,code,[data-no-translate],[contenteditable='true'],svg text,.bubble,.chat-title")) return true;
  const box = element.closest(".rt,pre");
  return Boolean(box && (box.textContent || "").trim() !== (node.nodeValue || "").trim());
}

function translateNode(node: Node) {
  try { translateNodeUnsafe(node); } catch (error) { if (typeof console !== "undefined") console.warn("translation skipped a node", error); }
}

function translateNodeUnsafe(node: Node) {
  if (node.nodeType === 3) {
    if (english ? ownWords(node) : skipped(node)) return;
    const value = node.nodeValue || "";
    const next = translateText(value);
    if (next !== value) node.nodeValue = next;
    return;
  }
  if (node.nodeType !== 1) return;
  const element = node as Element;
  if (element.closest("script,style,[data-no-translate]")) return;
  for (const name of ATTRIBUTES) {                         // a textarea's placeholder is interface text even though its content is not
    const value = element.getAttribute(name);
    if (value) { const next = translateText(value); if (next !== value) element.setAttribute(name, next); }
  }
  if (!english && element.closest(SKIP)) return;
  element.childNodes.forEach(translateNode);
}

export async function startTranslator() {
  try {
    if (currentLang() === "fa") { const module = await import("./fa"); dictionary = Object.assign(Object.create(null), module.FA); rules = module.RULES; }
    else loadEnglish((await import("./en")).EN);
  } catch (error) { console.warn("the dictionary could not be loaded", error); return; }
  const root = document.body;
  const pending = new Set<Node>();
  let scheduled = false;
  const observer = new MutationObserver(records => {
    for (const record of records) {
      if (record.type === "childList") record.addedNodes.forEach(node => pending.add(node));
      else pending.add(record.target);
    }
    if (scheduled) return;
    scheduled = true;
    window.setTimeout(() => {              // not requestAnimationFrame: it does not run in a hidden tab, and the text must already be Persian when the tab is shown
      scheduled = false;
      observer.disconnect();
      try {
        pending.forEach(node => { if (node.isConnected) translateNode(node); });
      } finally {                          // whatever happens, the observer is attached again and the queue is emptied
        pending.clear();
        observer.observe(root, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: [...ATTRIBUTES] });
      }
    }, 16);
  });
  translateNode(root);
  observer.observe(root, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: [...ATTRIBUTES] });
  document.title = translateText(document.title);
}
