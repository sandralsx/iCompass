"use client";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, errorMessage, jsonBody } from "@/lib/api";
import { type Assessment, type Intention, type ResearchJob, type School, requirementLabels, terms } from "@/lib/advising";
import type { Application, Program } from "@/lib/types";
import { useAdvising } from "./AdvisingProvider";
import { Icon } from "./ui/Icon";
import { SketchHero } from "./ui/SketchHero";
import { profileCompleteness } from "@/features/standard-profile/profile";

type Stage = "intent" | "discover" | "review" | "targets";
const stages: [Stage, string][] = [["intent", "申请意向"], ["discover", "发现候选项目"], ["review", "要求与匹配"], ["targets", "确认目标与计划"]];
const countries = ["美国", "英国", "加拿大", "澳大利亚", "新加坡", "中国香港", "德国", "荷兰", "瑞典", "瑞士"];
const active = (j?: ResearchJob) => j?.status === "running" || j?.status === "queued";
const intentKey = (v: Intention) => JSON.stringify([v.major, [...v.countries].sort(), v.budget, v.entry_year, v.entry_term, v.orientation, v.preferences, v.rank_max]);

export function SelectionStage({ initial = "intent" }: { initial?: Stage }) {
  const ctx = useAdvising();
  const [stage, setStage] = useState<Stage>(initial);
  useEffect(() => { window.scrollTo({ top: 0, behavior: "instant" }); }, [stage]);
  const [jobs, setJobs] = useState<ResearchJob[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const refresh = ctx.refresh;
  useEffect(() => { let current = true; api<ResearchJob[]>("/advising/jobs").then(j => { if (current) setJobs(j); }).catch(e => { if (current) setError(errorMessage(e)); }); return () => { current = false; }; }, []);
  useEffect(() => {
    if (!jobs.some(active)) return;
    let current = true;
    const timer = setTimeout(() => {
      api<ResearchJob[]>("/advising/jobs").then(next => {
        if (!current) return;
        if (next.some(j => j.status === "completed" && jobs.find(old => old.id === j.id)?.status !== "completed")) {
          setRevision(v => v + 1); void refresh().catch(e => setError(errorMessage(e)));
        }
        setJobs(next);
      }).catch(e => { if (current) { setError(errorMessage(e)); setJobs(old => [...old]); } });
    }, 2500);
    return () => { current = false; clearTimeout(timer); };
  }, [jobs, refresh]);
  if (!ctx.data) return null;
  const data = ctx.data;
  const currentJobs = jobs.filter(j => intentKey(j.intention) === intentKey(data.intention));
  async function startJob(kind: "discover" | "research", school?: School, program?: Program, force = false) {
    if (!ctx.identity?.authenticated) { await ctx.openAuth("登录后即可开始项目研究，注册免费。"); return; }
    const id = program?.id ?? school?.university ?? "research";
    setBusy(id); setError("");
    try {
      const job = await api<ResearchJob>("/advising/jobs", jsonBody("POST", { kind, school: school?.university ?? "", country: school?.country_region ?? "", program_id: program?.id ?? null, force_refresh: force }));
      setJobs(old => [job, ...old.filter(j => j.id !== job.id)]);
      if (job.status === "completed") { await refresh(); setRevision(v => v + 1); }
    } catch (e) { setError(errorMessage(e)); } finally { setBusy(null); }
  }
  async function toggle(program: Program) {
    const ids = data.shortlist_ids;
    if (!ids.includes(program.id) && ids.length >= 20) { setError("候选清单最多保留 20 个项目，请先移除一个。"); return; }
    try { await ctx.update({ shortlist_ids: ids.includes(program.id) ? ids.filter(id => id !== program.id) : [...ids, program.id] }); }
    catch (e) { setError(errorMessage(e)); }
  }
  const selected = ctx.programs.filter(p => data.shortlist_ids.includes(p.id));
  const StageHeading = stage === "intent" ? "h2" : "h1";
  return <main className="selection-shell page-shell">{stage === "intent" && <SketchHero variant="intent"/>}<div id="selection-content" className={stage === "intent" ? "selection-page-heading intent-page-heading" : "selection-page-heading"}><div className="page-kicker"><span>第二步</span> PROGRAMME PLANNING</div><div className="selection-title-line"><div><StageHeading>{stage === "targets" ? "你的申请准备清单" : stage === "review" ? "对照要求，了解差距" : stage === "discover" ? "发现值得进一步了解的项目" : "先确定你的申请方向"}</StageHeading><p className="page-description">{stage === "intent" ? "专业、地点、预算和未来计划，一起决定你的探索方向。" : stage === "discover" ? "从学校开始，按需查找相关硕士项目，建立自己的候选清单。" : stage === "review" ? "把官网要求与个人背景放在一起，分清已满足、需要准备和仍待确认的条件。" : "确认目标、整理准备事项，并持续记录你的进度。"}</p></div><Link href="/workspace" className="button secondary"><Icon name="list" size={17}/>申请清单{ctx.applications.length > 0 && " · " + ctx.applications.length}</Link></div></div>
    <ol className="flow-steps" aria-label="选校流程">{stages.map(([id, label], index) => <li key={id}><button onClick={() => setStage(id)} aria-current={stage === id ? "step" : undefined} className={stage === id ? "selected" : ""}><span>{index + 1}</span>{label}{id === "review" && selected.length > 0 && <small>{selected.length}</small>}</button></li>)}</ol>
    {error && <div className="notice error" role="alert">{error}<button onClick={() => setError("")}>关闭</button></div>}
    {!data.ai_available && <div className="notice">尚未连接研究服务。可以先填写意向、浏览院校并手动添加项目。</div>}
    {profileCompleteness(data.standard_profile).length > 0 && <div className="quiet-note">个人背景尚未完整填写。你可以先探索，缺少的信息会显示为“待确认”。<Link href="/background">继续填写 →</Link></div>}
    {stage === "intent" && <IntentForm value={data.intention} onSave={async value => { await ctx.flush(); await ctx.update({ intention: value }); setStage("discover"); }} />}
    {stage === "discover" && <Discover intention={data.intention} programs={ctx.programs} jobs={currentJobs} selectedIds={data.shortlist_ids} busy={busy} onResearch={s => startJob("discover", s)} onToggle={toggle} onNext={() => setStage("review")} onBack={() => setStage("intent")} />}
    {stage === "review" && <>{selected.length === 0 ? <Empty title="先挑几个感兴趣的项目" text="加入候选清单后，在这里研究官网要求并对照个人背景。" action="发现项目" onClick={() => setStage("discover")} /> : <div className="review-list">{selected.map(program => <ReviewCard key={program.id} program={program} revision={revision} job={currentJobs.find(j => j.kind === "research" && j.program_id === program.id)} busy={busy === program.id} onResearch={force => startJob("research", undefined, program, force)} onRemove={() => toggle(program)} onConfirm={async () => { if (!ctx.identity?.authenticated) { await ctx.openAuth("登录后可保存目标并生成准备计划，注册免费。"); return; } await api(`/advising/confirm/${program.id}`, { method: "POST" }); await ctx.refresh(); ctx.report(`已将 ${program.title} 设为目标，并生成准备清单。`); setStage("targets"); }} />)}</div>}<div className="stage-actions"><button className="button secondary" onClick={() => setStage("discover")}>← 返回候选项目</button>{ctx.applications.length > 0 && <button className="button" onClick={() => setStage("targets")}>查看目标与计划 →</button>}</div></>}
    {stage === "targets" && <>{ctx.applications.length === 0 ? <Empty title="目标由你来决定" text="先比较候选项目的要求和差距，再确认准备申请的项目。" action="查看候选项目" onClick={() => setStage(selected.length ? "review" : "discover")} /> : <div className="target-list">{ctx.applications.map(application => <TargetCard key={application.id} application={application} onUpdated={ctx.refresh} />)}</div>}<div className="stage-actions"><button className="button secondary" onClick={() => setStage("review")}>← 继续比较项目</button><Link className="button secondary" href="/background">更新个人背景</Link></div></>}
  </main>;
}

function IntentForm({ value, onSave }: { value: Intention; onSave: (value: Intention) => Promise<void> }) {
 const [draft,setDraft]=useState(value);const [saving,setSaving]=useState(false);const [error,setError]=useState("");
 function patch(v:Partial<Intention>){setDraft(d=>({...d,...v}));}
 return <div className="intent-layout"><form className="intent-form" onSubmit={async e=>{e.preventDefault();setSaving(true);setError("");try{await onSave(draft);}catch(err){setError(errorMessage(err));}finally{setSaving(false);}}}>
 <section className="panel intent-section"><header><span className="section-icon"><Icon name="compass"/></span><div><h2>想学什么，想走向哪里</h2><p>专业方向与毕业后的倾向，会帮助我们缩小项目范围。</p></div></header><label>申请专业方向<input value={draft.major} onChange={e=>patch({major:e.target.value})} required maxLength={200} placeholder="例如：计算机科学、人机交互、商业分析"/></label><fieldset><legend>毕业后更倾向于</legend><div className="choice-grid">{([["employment","就业发展"],["research","研究 / 读博"],["undecided","还没决定"]] as const).map(([id,text])=><button type="button" key={id} aria-pressed={draft.orientation===id} className={draft.orientation===id?"choice selected":"choice"} onClick={()=>patch({orientation:id})}>{text}</button>)}</div></fieldset></section>
 <section className="panel intent-section"><header><span className="section-icon"><Icon name="calendar"/></span><div><h2>地点与入学时间</h2><p>可以选择多个地区，也可以先保留开放的选择。</p></div></header><fieldset><legend>考虑的国家或地区 <small>可多选；不选则探索全部地区</small></legend><div className="choice-grid country-choices">{countries.map(c=><button type="button" key={c} aria-pressed={draft.countries.includes(c)} className={draft.countries.includes(c)?"choice selected":"choice"} onClick={()=>patch({countries:draft.countries.includes(c)?draft.countries.filter(x=>x!==c):[...draft.countries,c]})}>{c}</button>)}</div></fieldset><div className="form-grid"><label>入学年份<input type="number" min={2026} max={2100} value={draft.entry_year} required onChange={e=>patch({entry_year:Number(e.target.value)})}/></label><label>入学学期<select value={draft.entry_term} onChange={e=>patch({entry_term:e.target.value as Intention["entry_term"]})}>{Object.entries(terms).map(([id,text])=><option key={id} value={id}>{text}</option>)}</select></label></div></section>
 <section className="panel intent-section"><header><span className="section-icon"><Icon name="list"/></span><div><h2>预算与其他偏好</h2><p>把对你重要的条件提前记录下来。</p></div></header><div className="form-grid"><label>总预算上限 <span className="unit-label">万元人民币</span><input type="number" min={1} max={1000} value={draft.budget??""} onChange={e=>patch({budget:e.target.value?Number(e.target.value):null})} placeholder="选填，例如 60"/><small>包含整个项目的学费与生活费。</small></label><label>院校探索范围<select value={draft.rank_max} onChange={e=>patch({rank_max:Number(e.target.value)})}>{[50,100,200,500,1500].map(n=><option key={n} value={n}>QS 2027 综合前 {n}</option>)}</select><small>用于探索院校，不代表录取机会。</small></label></div><label>其他偏好<textarea rows={4} value={draft.preferences} maxLength={2000} onChange={e=>patch({preferences:e.target.value})} placeholder="例如：希望有实习机会、偏好一年制、希望跨专业申请…"/></label></section>
 {error&&<div className="notice error" role="alert">{error}</div>}<div className="intent-submit"><span><Icon name="clock" size={16}/>之后可以随时调整</span><button className="button" disabled={saving||!draft.major.trim()}>{saving?"保存中…":"保存意向，发现项目"}<Icon name="arrow" size={17}/></button></div></form>
 <aside className="intent-context"><div className="panel intention-preview"><span className="preview-label">你的探索方向</span><h2>{draft.major.trim()||"从一个专业方向开始"}</h2><dl><div><dt>国家 / 地区</dt><dd>{draft.countries.join("、")||"暂不限制"}</dd></div><div><dt>入学时间</dt><dd>{draft.entry_year} 年{terms[draft.entry_term]}</dd></div><div><dt>发展方向</dt><dd>{draft.orientation==="research"?"研究 / 读博":draft.orientation==="employment"?"就业发展":"还没决定"}</dd></div><div><dt>总预算</dt><dd>{draft.budget?draft.budget+" 万元以内":"稍后再定"}</dd></div></dl></div><div className="outline-note"><Icon name="compass" size={19}/><div><strong>下一步会发生什么？</strong><p>先看到符合地区与排名范围的院校，再挑选学校查找具体项目。</p></div></div></aside></div>;
}

function Discover({ intention, programs, jobs, selectedIds, busy, onResearch, onToggle, onNext, onBack }: { intention: Intention; programs: Program[]; jobs: ResearchJob[]; selectedIds: string[]; busy: string | null; onResearch: (s: School) => Promise<void>; onToggle: (p: Program) => Promise<void>; onNext: () => void; onBack: () => void }) {
  const ctx = useAdvising();
  const [schools, setSchools] = useState<School[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [visibleCount, setVisibleCount] = useState(12);
  useEffect(() => setVisibleCount(12), [query, intention]);
  const [reload, setReload] = useState(0);
  useEffect(() => { const controller = new AbortController(); setLoading(true); setError(""); api<{ schools: School[] }>("/advising/schools", { ...jsonBody("POST", intention), signal: controller.signal }).then(r => setSchools(r.schools)).catch(e => { if (!controller.signal.aborted) setError(errorMessage(e)); }).finally(() => { if (!controller.signal.aborted) setLoading(false); }); return () => controller.abort(); }, [intention, reload]);
  const filtered = schools.filter(s => `${s.university} ${s.country_region}`.toLowerCase().includes(query.toLowerCase()));
  const matchingJobs = jobs.filter(j => j.kind === "discover");
  return <><div className="intent-summary"><span>{intention.countries.join(" · ") || "全部地区"}</span><span>{intention.entry_year} {terms[intention.entry_term]}</span><span>{intention.orientation === "research" ? "研究 / 读博" : intention.orientation === "employment" ? "就业发展" : "发展方向待定"}</span><button onClick={onBack}>修改意向</button></div>
    <div className="discovery-tools"><label className="search-field"><span>查找学校</span><input type="search" value={query} onChange={e => setQuery(e.target.value)} placeholder="输入学校英文名称或地区"/></label><span className="muted">QS 2027 · {schools.length} 所院校 · <a href="https://www.topuniversities.com/world-university-rankings" target="_blank" rel="noreferrer">排名来源 ↗</a></span></div>
    {error && <div className="notice error" role="alert">{error}<button onClick={() => setReload(n => n + 1)}>重新加载</button></div>}
    {loading ? <div className="loading-state" role="status">正在读取本地院校名单…</div> : filtered.length === 0 ? <Empty title="这个范围里暂时没有学校" text="可以调整排名范围、国家地区，或清除学校搜索词。" action="修改意向" onClick={onBack}/> : <div className="school-list">{filtered.slice(0, visibleCount).map(school => {
      const job = matchingJobs.find(j => j.school === school.university);
      const candidates = job?.status === "completed" ? job.result.programs ?? [] : [];
      const pending = active(job) || busy === school.university;
      return <article className="school-card" key={`${school.country_region}:${school.university}`}><div className="school-heading"><span className="rank-number"><small>QS</small>{school.rank_display}</span><div><h2>{school.university}</h2><p>{school.country_region}</p></div><button className="button secondary" disabled={pending || !intention.major.trim() || !ctx.data?.ai_available} onClick={() => onResearch(school)}>{pending ? "正在研究项目…" : job?.status === "completed" ? "查看已检索项目" : job?.status === "failed" ? "重新检索" : "查找相关项目"}</button></div>
        {pending && <div className="job-progress" role="status"><span className="spinner"/>正在查找学校官网上的相关项目，通常需要几十秒。你可以继续浏览其他学校，离开页面后任务也会保留。</div>}
        {job?.status === "failed" && <p className="error-text" role="alert">{job.error}</p>}
        {job?.status === "completed" && candidates.length === 0 && <p className="quiet-note">本次没有找到可靠的相关项目，可调整方向或手动添加。</p>}
        {candidates.length > 0 && <div className="candidate-list">{candidates.map(({ program, relevance_reason }) => <div className="candidate-row" key={program.id}><div><span className="eyebrow">{program.degree} · {program.entry_year} {terms[program.entry_term]}</span><h3>{program.title}</h3><p>{relevance_reason}</p><a href={program.official_url} target="_blank" rel="noreferrer">项目官网 ↗</a></div><button className={`button ${selectedIds.includes(program.id) ? "selected-button" : "secondary"}`} onClick={() => onToggle(program)} aria-pressed={selectedIds.includes(program.id)}>{selectedIds.includes(program.id) ? "已加入候选 ✓" : "加入候选 +"}</button></div>)}</div>}
      </article>;
    })}</div>}
    {!loading && filtered.length > 0 && <div className="school-pagination"><span>已显示 {Math.min(visibleCount, filtered.length)} / {filtered.length} 所院校</span>{visibleCount < filtered.length && <button className="button secondary" onClick={() => setVisibleCount(n => n + 12)}>再显示 12 所<Icon name="plus" size={16}/></button>}</div>}
    <details className="manual-section panel"><summary>已有心仪项目？手动添加，或从已保存项目中选择</summary><ManualProgram onAdded={async p => { await ctx.refresh(); await onToggle(p); }}/>{programs.length > 0 && <div className="saved-programs"><h3>已保存的项目资料</h3>{programs.filter(p => p.entry_year === intention.entry_year && p.entry_term === intention.entry_term).map(p => <div className="saved-row" key={p.id}><div><strong>{p.title}</strong><small>{p.university} · {p.entry_year} {terms[p.entry_term]}</small></div><button className="button secondary" onClick={() => onToggle(p)} aria-pressed={selectedIds.includes(p.id)}>{selectedIds.includes(p.id) ? "移出候选" : "加入候选"}</button></div>)}</div>}</details>
    <div className="selection-bar"><div><strong>{selectedIds.length} 个候选项目</strong><span>加入清单后，逐个核对要求与差距</span></div><button className="button" disabled={selectedIds.length === 0} onClick={onNext}>研究要求与匹配 →</button></div>
  </>;
}

function ManualProgram({ onAdded }: { onAdded: (p: Program) => Promise<void> }) {
  const ctx = useAdvising(); const intent = ctx.data!.intention;
  const [form, setForm] = useState({ university: "", title: "", official_url: "", degree: "Master", location: "", field: intent.major, entry_year: intent.entry_year, entry_term: intent.entry_term });
  const [error, setError] = useState(""); const [busy, setBusy] = useState(false);
  return <form className="manual-form" onSubmit={async e => { e.preventDefault(); setBusy(true); setError(""); try { const p = await api<Program>("/programs", jsonBody("POST", form)); await onAdded(p); setForm(f => ({ ...f, title: "", official_url: "" })); } catch (err) { setError(errorMessage(err)); } finally { setBusy(false); } }}><div className="form-grid"><label>学校名称<input required value={form.university} onChange={e => setForm(f => ({ ...f, university: e.target.value }))}/></label><label>具体硕士项目名称<input required value={form.title} onChange={e => setForm(f => ({ ...f, title: e.target.value }))}/></label></div><label>项目官网链接<input type="url" required placeholder="https://…" value={form.official_url} onChange={e => setForm(f => ({ ...f, official_url: e.target.value }))}/></label><p className="muted">添加到 {form.entry_year} {terms[form.entry_term]}。要求将在下一步单独核对。</p>{error && <p className="error-text" role="alert">{error}</p>}<button className="button secondary" disabled={busy}>{busy ? "添加中…" : "添加并加入候选"}</button></form>;
}

function ReviewCard({ program, revision, job, busy, onResearch, onRemove, onConfirm }: { program: Program; revision: number; job?: ResearchJob; busy: boolean; onResearch: (force: boolean) => Promise<void>; onRemove: () => Promise<void>; onConfirm: () => Promise<void> }) {
  const ctx = useAdvising();
  const [result, setResult] = useState<Assessment | null>(null);
  const [error, setError] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [reload, setReload] = useState(0);
  const profile = ctx.data?.standard_profile;
  useEffect(() => { let current = true; api<Assessment>(`/advising/assessment/${program.id}`).then(r => { if (current) { setResult(r); setError(""); } }).catch(e => { if (current) setError(errorMessage(e)); }); return () => { current = false; }; }, [program.id, revision, job?.status, profile, reload]);
  const pending = active(job) || busy;
  const reqs = result?.requirements ?? [];
  const deadlineConfirmed = result?.deadline_confirmed;
  return <article className="review-card panel"><header className="review-heading"><div><span className="eyebrow">{program.university} · {program.entry_year} {terms[program.entry_term]}</span><h2>{program.title}</h2><a href={program.official_url} target="_blank" rel="noreferrer">查看项目官网 ↗</a></div><button className="text-button" onClick={onRemove}>移出候选</button></header>
    {error && <div className="notice error" role="alert">{error}<button onClick={() => setReload(v => v + 1)}>重试</button></div>}
    {!result ? <p role="status">正在读取项目要求…</p> : !result.researched ? <div className="research-invitation"><h3>先查清楚学校要求什么</h3><p>研究入学条件、材料、语言门槛和截止日期，并与你保存的背景逐项对照。</p><button className="button" disabled={pending || !ctx.data?.ai_available} onClick={() => onResearch(false)}>{pending ? "正在研究官网…" : "研究官网要求并评估匹配"}</button></div> : <>
      <div className="assessment-summary"><div><strong>{reqs.filter(r => r.status === "met").length}</strong><span>已满足明确条件</span></div><div><strong>{reqs.filter(r => r.status === "not_met").length}</strong><span>明确差距</span></div><div><strong>{reqs.filter(r => r.status === "unknown").length}</strong><span>待确认</span></div><div><strong>{deadlineConfirmed ? result.deadline : "待核实"}</strong><span>目标申请季截止日期</span></div></div>
      <p className="research-summary">{result.summary}</p><div className="budget-note"><strong>预算：{result.budget_fit === "within" ? "已有依据显示在预算内" : result.budget_fit === "over" ? "已有依据显示超出预算" : "总费用待确认"}</strong>{result.tuition_note && <p>{result.tuition_note}</p>}{result.budget_evidence && <p>{result.budget_evidence}</p>}{result.budget_source && <a href={result.budget_source} target="_blank" rel="noreferrer">费用来源 ↗</a>}</div>
      {reqs.length === 0 && <p className="quiet-note">本次没有提取到可靠要求，不能据此判断满足全部条件。请查看官网或重新研究。</p>}
      <div className="requirements">{reqs.map(req => <details className="requirement" key={req.id}><summary><div><span className={`status-pill ${req.status}`}>{requirementLabels[req.status]}</span><strong>{req.title}</strong></div><span>{req.required ? "必需" : "参考"} ＋</span></summary><div className="requirement-body"><p>{req.text}</p><p className="match-reason">{req.reason}</p>{req.source_url ? <a href={req.source_url} target="_blank" rel="noreferrer">核对官网来源 ↗</a> : <span className="muted">尚无官网依据</span>}{req.evidence && <blockquote>{req.evidence}</blockquote>}<small>来源申请季：{req.source_year ? `${req.source_year} ${terms[req.source_term ?? ""] ?? "学期待确认"}` : "尚未确认"}</small>{req.status === "unknown" && <p><Link href="/background">补充或更新个人背景 →</Link></p>}</div></details>)}</div>
      <p className="muted coverage-note">{result.coverage_note || "这是当前检索到的要求快照，仍可能有尚未覆盖的项目条件。"}</p><button className="text-button" disabled={pending} onClick={() => onResearch(true)}>{pending ? "更新研究中…" : "重新研究官网要求"}</button>
    </>}
    {pending && <div className="job-progress" role="status"><span className="spinner"/>正在核对目标申请季的官网资料。任务已保存，可继续比较其他项目。</div>}
    {job?.status === "failed" && <p className="error-text" role="alert">{job.error}</p>}
    <div className="confirm-row"><p>{result?.researched ? "这些差距是准备依据，不是录取概率。" : "尚未研究的项目会先生成核对事项。"}</p><button className="button" disabled={confirming || pending} onClick={async () => { setConfirming(true); setError(""); try { await onConfirm(); } catch (err) { setError(errorMessage(err)); } finally { setConfirming(false); } }}>{confirming ? "正在生成…" : "确认目标，生成准备清单 →"}</button></div>
  </article>;
}

function TargetCard({ application, onUpdated }: { application: Application; onUpdated: () => Promise<void> }) {
  const [busy, setBusy] = useState(false); const [error, setError] = useState(""); const [title, setTitle] = useState("");
  const act = useCallback(async (path: string, init: RequestInit) => { setBusy(true); setError(""); try { await api(path, init); await onUpdated(); return true; } catch (e) { setError(errorMessage(e)); return false; } finally { setBusy(false); } }, [onUpdated]);
  const p = application.program; const done = application.tasks.filter(t => t.completed).length;
  return <article className="target-card panel"><div className="target-heading"><div><span className="eyebrow">{p.university} · {p.entry_year} {terms[p.entry_term]}</span><h2>{p.title}</h2></div><label><span className="sr-only">{p.title} 的申请状态</span><select value={application.status} disabled={busy} onChange={e => act(`/applications/${application.id}`, jsonBody("PATCH", { status: e.target.value }))}>{Object.entries({ researching: "研究中", preparing: "准备申请", submitted: "已提交", decision_received: "已收到结果" }).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label></div>
    {error && <p className="error-text" role="alert">{error}</p>}<div className="task-head"><span>准备进度 {done} / {application.tasks.length}</span><button className="text-button" disabled={busy} onClick={() => act(`/advising/confirm/${p.id}`, { method: "POST" })}>{busy ? "更新中…" : "按最新背景刷新清单"}</button></div><progress value={done} max={Math.max(application.tasks.length, 1)} aria-label={`${p.title} 准备进度`}/>
    <ul className="task-list">{application.tasks.map(task => <li key={task.id} className={task.completed ? "completed" : ""}><label><input type="checkbox" checked={task.completed} disabled={busy} onChange={e => act(`/tasks/${task.id}`, jsonBody("PATCH", { completed: e.target.checked }))}/><span>{task.title}</span></label><span className="task-kind">{task.kind === "confirm" ? "待确认" : task.kind === "risk" ? "资格风险" : task.kind === "prepare" ? "准备事项" : "自建任务"}</span></li>)}</ul>
    <form className="add-task" onSubmit={async e => { e.preventDefault(); if (await act(`/applications/${application.id}/tasks`, jsonBody("POST", { title }))) setTitle(""); }}><input aria-label={`为 ${p.title} 添加任务`} placeholder="添加自己的准备事项" maxLength={240} required value={title} onChange={e => setTitle(e.target.value)}/><button className="button secondary" disabled={busy || !title.trim()}>添加</button></form><p className="muted small">任务日期来自已确认的申请截止日期与建议准备周期；不明确的日期留待核实。已完成及自建任务会保留。</p>
  </article>;
}

function Empty({ title, text, action, onClick }: { title: string; text: string; action: string; onClick: () => void }) { return <div className="empty-state panel"><span className="empty-icon"><Icon name="compass" size={32}/></span><h2>{title}</h2><p>{text}</p><button className="button" onClick={onClick}>{action}</button></div>; }
