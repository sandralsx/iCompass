import type { Metadata } from "next";
import { Shell } from "@/components/Shell";
import { AdvisingProvider } from "@/components/AdvisingProvider";
import { LanguageProvider } from "@/components/LanguageProvider";
import "./globals.css";
import "./sketch-theme.css";
import "./workspace.css";
import "./landing.css";
import "./color-palette.css";
import "./readable-theme.css";

export const metadata: Metadata = { title: "iCompass · 研究生申请规划", description: "建立个人背景，发现适合的项目，核对要求与准备差距。", icons: { icon: { url: "/brand/icompass-logo-v2.png", type: "image/png", sizes: "1093x1093" }, apple: "/brand/icompass-logo-v2.png" } };

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="zh-CN"><body><LanguageProvider><a href="#main-content" className="skip-link">跳转到内容</a><AdvisingProvider><Shell>{children}</Shell></AdvisingProvider></LanguageProvider></body></html>;
}
