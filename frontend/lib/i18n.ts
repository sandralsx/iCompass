import english from "./i18n/en.json";

export type Locale = "en" | "zh-CN";
export const localeKey = "icompass:locale";
let activeLocale: Locale | null = null;
export function savedLocale(): Locale | null {
  if (typeof window === "undefined") return null;
  try {
    const value = localStorage.getItem(localeKey);
    if (value === "en" || value === "zh-CN") return value;
  } catch {}
  const value = document.cookie.match(/(?:^|; )icompass_locale=([^;]*)/)?.[1];
  return value === "en" || value === "zh-CN" ? value : null;
}
export function getLocale(): Locale { return activeLocale ?? savedLocale() ?? "zh-CN"; }
export function persistLocale(locale: Locale) {
  activeLocale = locale;
  try { localStorage.setItem(localeKey, locale); } catch {}
  document.cookie = `icompass_locale=${locale}; Path=/; Max-Age=31536000; SameSite=Lax${location.protocol === "https:" ? "; Secure" : ""}`;
}
export const languageHeaders = () => ({ "X-iCompass-Language": getLocale() });
export const intlLocale = () => getLocale() === "en" ? "en-US" : "zh-CN";
const dictionary: Record<string, string> = english;
const escape = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const templates = Object.entries(dictionary).filter(([key]) => /\{\d+\}/.test(key)).map(([key, value]) => ({
  pattern: new RegExp("^" + key.split(/\{\d+\}/).map(escape).join("([\\s\\S]+?)") + "$"), value,
}));
const pieces = Object.keys(dictionary).filter(key => !/\{\d+\}/.test(key)).sort((a, b) => b.length - a.length);
const fragments = new RegExp(pieces.map(escape).join("|"), "g");
export function translate(value: string, locale: Locale = getLocale()): string {
  if (locale !== "en" || !/[\u3400-\u9fff。，、：；！？（）]/.test(value)) return value;
  const normalized = value.trim().replace(/\s+/g, " ");
  let out = dictionary[normalized];
  if (out === undefined) {
    for (const template of templates) {
      const match = normalized.match(template.pattern);
      if (match) { out = template.value.replace(/\{(\d+)\}/g, (_, i) => match[Number(i) + 1]); break; }
    }
  }
  if (out !== undefined) return value.slice(0, value.indexOf(value.trim())) + out + value.slice(value.trimEnd().length);
  const punctuation: Record<string, string> = {"。": ".", "，": ", ", "、": ", ", "：": ": ", "；": "; ", "！": "!", "？": "?", "（": " (", "）": ")"};
  return value.replace(fragments, match => dictionary[match]).replace(/[。，、：；！？（）]/g, match => punctuation[match]).replace(/[ \t]{2,}/g, " ");
}

const attributes = ["placeholder", "aria-label", "title", "alt"];
const skip = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEXTAREA", "INPUT", "CODE", "PRE"]);
const excluded = (element: Element) => !!element.closest('[translate="no"], [contenteditable="true"], .wf-prose');
export function translateTree(root: Node, locale: Locale) {
  function visit(node: Node) {
    if (node.nodeType === Node.TEXT_NODE) {
      const parent = node.parentElement;
      if (!parent || excluded(parent) || skip.has(parent.tagName)) return;
      const original = node.nodeValue ?? "", output = translate(original, locale);
      if (original !== output) node.nodeValue = output;
      return;
    }
    if (!(node instanceof Element) || excluded(node)) return;
    // Pin the business value before changing a label; an option without value
    // would otherwise change its value when its visible text is translated.
    if (node instanceof HTMLOptionElement && !node.hasAttribute("value")) node.value = node.textContent ?? "";
    for (const attribute of attributes) {
      const original = node.getAttribute(attribute);
      if (original) { const output = translate(original, locale); if (output !== original) node.setAttribute(attribute, output); }
    }
    if (!skip.has(node.tagName)) node.childNodes.forEach(visit);
  }
  visit(root);
}
