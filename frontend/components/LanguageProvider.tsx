"use client";
import { createContext, useContext, useEffect, useLayoutEffect, useState, type ReactNode } from "react";
import { savedLocale, persistLocale, translate, translateTree, type Locale } from "@/lib/i18n";
import "./language.css";

const LanguageContext = createContext<{ locale: Locale; change: (locale: Locale) => void }>({ locale: "zh-CN", change: () => {} });
export function useLanguage() { return useContext(LanguageContext); }
export function LanguageProvider({ children }: { children: ReactNode }) {
  const [locale, setLocale] = useState<Locale | null>(null);
  useEffect(() => { setLocale(savedLocale()); }, []);
  function choose(value: Locale) { persistLocale(value); setLocale(value); }
  useLayoutEffect(() => {
    if (!locale) return;
    document.documentElement.lang = locale;
    const updateMetadata = () => {
      const title = locale === "en" ? "iCompass · Graduate Application Planning" : "iCompass · 研究生申请规划";
      if (document.title !== title) document.title = title;
      const description = document.querySelector('meta[name="description"]');
      const text = locale === "en" ? "Build your profile, discover suitable programs, and check requirements and preparation gaps." : "建立个人背景，发现适合的项目，核对要求与准备差距。";
      if (description && description.getAttribute("content") !== text) description.setAttribute("content", text);
    };
    updateMetadata();
    if (locale !== "en") return;
    translateTree(document.body, locale);
    const observer = new MutationObserver(records => {
      for (const record of records) {
        if (record.type === "childList") record.addedNodes.forEach(node => translateTree(node, locale));
        else translateTree(record.target, locale);
      }
    });
    observer.observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["placeholder", "aria-label", "title", "alt"] });
    const metadataObserver = new MutationObserver(updateMetadata);
    metadataObserver.observe(document.head, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["content"] });
    return () => { observer.disconnect(); metadataObserver.disconnect(); };
  }, [locale]);
  if (!locale) return <main className="language-welcome" aria-labelledby="language-title" translate="no">
    <section className="language-card">
      <img src="/brand/icompass-logo-v2.png" alt="" width={76} height={76}/>
      <span className="language-brand">iCompass</span>
      <h1 id="language-title"><span lang="en">Choose your language</span><span lang="zh-CN">选择你的语言</span></h1>
      <div className="language-choices">
        <button type="button" lang="en" className="button" onClick={() => choose("en")}>English</button>
        <button type="button" lang="zh-CN" className="button secondary" onClick={() => choose("zh-CN")}>简体中文</button>
      </div>
      <p><span lang="en">You can change this at any time.</span><span lang="zh-CN">之后可以随时切换。</span></p>
    </section>
  </main>;
  return <LanguageContext.Provider value={{ locale, change: value => { if (value !== locale) { persistLocale(value); window.location.reload(); } } }}>{children}</LanguageContext.Provider>;
}
export function LanguageSwitcher() {
  const { locale, change } = useLanguage();
  return <label className="language-switcher" translate="no"><span className="sr-only">{translate("语言", locale)}</span>
    <select aria-label={locale === "en" ? "Language" : "语言"} value={locale} onChange={event => change(event.target.value as Locale)}>
      <option value="en" lang="en">English</option><option value="zh-CN" lang="zh-CN">简体中文</option>
    </select>
  </label>;
}
