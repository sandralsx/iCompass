"use client";
import Image from "next/image";
import {AgentName} from "./AgentName";
import Link from "next/link";
import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useAdvising } from "./AdvisingProvider";
import { Icon, type IconName } from "./ui/Icon";

const journey: { title: string; description: string; icon: IconName; color: string }[] = [
  { title: "个人信息", description: "整理背景与真实经历", icon: "profile", color: "mint" },
  { title: "探索方向", description: "发现适合你的项目", icon: "search", color: "lavender" },
  { title: "申请规划", description: "梳理材料与申请进度", icon: "calendar", color: "butter" },
  { title: "文书工作室", description: "整理素材，准备文书", icon: "file", color: "rose" },
];
const agentIntroductions = [
  { title: "Research Agent", color: "mint", points: ["结合申请方向查找项目，核对官网要求。", "保留来源，说明差异与待确认的信息。"] },
  { title: "Selection Agent", color: "lavender", points: ["结合个人背景和偏好，比较项目差异。", "协助筛选项目，整理选校清单。"] },
  { title: "Writing Agent", color: "rose", points: ["在对话中生成或修改完整文书正文。", "结合题目与真实素材，保留版本，采纳后写入编辑区。"] },
  { title: "Application Agent", color: "butter", points: ["协助安排申请准备，记录进度与推荐人。", "在网申页面匹配已有资料，确认后填入。"] },
];

function PlayIcon() {
  return <svg width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m10 8 6 4-6 4Z" fill="currentColor" strokeLinejoin="round"/></svg>;
}
export function HomeStage() {
  const ctx = useAdvising();
  const router = useRouter();
  const preview = useRef<HTMLDialogElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const started = ctx.identity?.authenticated || ctx.data?.profile_started || Boolean(ctx.data?.standard_profile.education.university || ctx.data?.standard_profile.education.major);
  async function start() {
    if (!ctx.data || busy) return;
    setBusy(true); setError("");
    try {
      await ctx.flush();
      if (!ctx.identity?.authenticated) await ctx.update({ profile_started: true });
      preview.current?.close();
      router.push(ctx.identity?.authenticated ? "/overview" : "/background");
    } catch (e) { setError(e instanceof Error ? e.message : "暂时无法开始，请重试。"); }
    finally { setBusy(false); }
  }
  return <main className="landing-page">
    <p className="landing-eyebrow">你的留学申请规划助手</p>
    <section className="landing-hero" aria-labelledby="landing-title">
      <div className="landing-copy">
        <h1 id="landing-title">去想去的地方，<br/><span className="landing-highlight">成为想成为的人</span>。</h1>
        <p className="landing-description">探索更多可能，<wbr/>让每一步准备都有迹可循。</p>
        <div className="landing-actions">
          <button className="landing-primary" onClick={() => void start()} disabled={busy || ctx.loading || !ctx.data}>{busy ? "正在打开…" : started ? "继续规划" : "开始规划"}<Icon name="arrow" size={20}/></button>
          <button className="landing-preview" onClick={() => preview.current?.showModal()}><PlayIcon/>了解流程</button>
        </div>
        <p className="landing-guest-note">无需注册即可开始，登录后可跨设备接着规划。</p>
        {error && <p className="error-text" role="alert">{error}</p>}
      </div>
      <div className="landing-art" aria-hidden="true">
        <Image src="/illustrations/application-collage-campus-v2.png" width={1536} height={1024} sizes="(max-width: 760px) 100vw, (max-width: 1100px) 60vw, 66vw" alt="" preload/>
      </div>
    </section>
    <ol className="landing-journey" aria-label="申请规划的四个步骤">
      {journey.map((step, index) => <li key={step.title}>
        <Link className="journey-step" href={["/background","/programs","/workspace","/writing"][index]}><span className={"journey-icon journey-" + step.color}><Icon name={step.icon} size={29}/></span>
        <div><h2>{index + 1}. {step.title}</h2><p>{step.description}</p></div></Link>
        {index < journey.length - 1 && <span className="journey-arrow" aria-hidden="true">→</span>}
      </li>)}
    </ol>
    <dialog ref={preview} className="journey-dialog" aria-labelledby="journey-dialog-title" onClick={event => { if (event.target === event.currentTarget) preview.current?.close(); }}>
      <button className="journey-dialog-close" aria-label="关闭流程介绍" autoFocus onClick={() => preview.current?.close()}>×</button>
      <h2 id="journey-dialog-title">AI Agent 全程助力</h2>
      <ol>{agentIntroductions.map((agent, index) => <li key={agent.title}><span className={"journey-icon journey-" + agent.color}>{index + 1}</span><div><h3><AgentName name={agent.title}/></h3>{agent.points.map(point => <p key={point}>{point}</p>)}</div></li>)}</ol>
      <button className="landing-primary" disabled={busy || ctx.loading || !ctx.data} onClick={() => void start()}>{busy ? "正在打开…" : started ? "继续规划" : "开始规划"}<Icon name="arrow"/></button>
      {error && <p className="error-text" role="alert">{error}</p>}
    </dialog>
  </main>;
}
