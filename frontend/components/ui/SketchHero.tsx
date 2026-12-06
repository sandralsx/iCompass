import Image from "next/image";
import { Icon } from "./Icon";

export function DoodleStar({ className = "" }: { className?: string }) {
 return <svg className={className} viewBox="0 0 44 44" fill="none" aria-hidden="true"><path d="m23 3 3 14 14 3-13 5-3 15-5-13-15-4 14-5 5-15Z" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round"/><path d="m23 3-1 16 5 6" stroke="currentColor" strokeWidth="1.2"/></svg>;
}

export function SketchHero({ variant = "profile", onStart, actionLabel, busy = false }: { variant?: "profile" | "intent"; onStart?: () => void; actionLabel?: string; busy?: boolean }) {
 const profile = variant === "profile";
 return <section className="sketch-hero" aria-label={profile ? "建立个人背景" : "整理申请意向"}>
  <div className="sketch-hero-copy"><div className="handwritten-eyebrow">{profile ? "你的申请旅程，从这里开始" : "下一站，想去哪里？"}</div>
  <h1>{profile ? "先认识你，" : "带上你的好奇，"}<br/><span className="marker-highlight">{profile ? "再找到你的方向。" : "寻找下一种可能。"}</span></h1>
  <p>{profile ? "把教育经历、考试成绩和材料准备，整理成一份真实的背景档案。暂时没有成绩，也可以如实记录。" : "把想学的专业、想去的地方和未来计划写下来，再一起发现值得了解的项目。"}</p>
  <div className="hero-action">{onStart ? <button className="button" onClick={onStart} disabled={busy}>{busy?"正在打开…":actionLabel??"开始规划"}<Icon name="arrow" size={17}/></button> : <a className="button" href={profile?"/background":"#selection-content"}>{profile?"开始规划":"整理申请意向"}<Icon name="arrow" size={17}/></a>}</div></div>
  <div className="sketch-hero-art"><Image src="/illustrations/study-desk-user.png" width={1536} height={1024} sizes="(max-width: 700px) 340px, (max-width: 1000px) 42vw, 560px" alt="" preload/><DoodleStar className="hero-star"/></div>
 </section>;
}
