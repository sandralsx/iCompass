"use client";
import Link from 'next/link';
import type {Workspace} from './useWorkspace';
import {recordOf,findRow} from './types';
import {Panel} from './WorkspaceFrame';
import {ProgressView} from './ApplicationViews';
import {recentWorkspaceWork,materialReadiness} from './workspaceNavigation';
import './overview-layout.css';

export function OverviewView({w}:{w:Workspace}){
 const s=w.state!;
 const candidates=recordOf(s,'candidate').filter(r=>r.data.status!=='excluded');
 const apps=recordOf(s,'application').filter(r=>!r.data.archived);
 const docs=[...recordOf(s,'document')].sort((a,b)=>b.updated_at.localeCompare(a.updated_at));
 const needsResearch=candidates.filter(c=>!findRow(s,c.data.program_id)?.data.researched_at).length;
 const pendingReview=docs.filter(d=>d.data.stale).length;
 const drafts=docs.filter(d=>String(d.data.content??'').trim()).length;
 const submitted=apps.filter(a=>a.data.status==='submitted').length;
 const countries=new Set(candidates.map(c=>findRow(s,c.data.program_id)?.data.country).filter(Boolean));
 const advisors=new Set(recordOf(s,'conversation').filter(c=>c.data.role==='advisor').map(c=>c.id));
 const reply=recordOf(s,'message').filter(m=>m.data.role==='assistant'&&advisors.has(m.data.conversation_id)&&m.data.content).sort((a,b)=>b.created_at.localeCompare(a.created_at))[0];
 const recent=recentWorkspaceWork(s);
 const next=recent??(!s.background.education.university||!s.background.education.major
  ?{title:'完善个人信息',detail:'个人信息',href:'/background'}
  :{title:'探索适合的项目',detail:'探索方向',href:'/programs'});
 const materials=materialReadiness(s.background.materials);
 const metrics=[
  {title:'已选项目',value:candidates.length,detail:apps.length+' 个正式申请'+(countries.size?' · '+countries.size+' 个国家 / 地区':''),href:'/shortlist'},
  {title:'通用材料准备',value:materials.total?materials.prepared+'/'+materials.total:'—',detail:'按个人信息中的材料状态统计',href:'/background#bg-materials'},
  {title:'文书准备',value:docs.length,detail:drafts+' 份已有正文'+(pendingReview?' · '+pendingReview+' 份需核对':''),href:'/writing'},
  {title:'已记录提交',value:submitted,detail:apps.length?'共 '+apps.length+' 个申请，按已保存状态统计':'确认目标项目后开始跟踪',href:'#overview-progress'},
 ];
 return <div className="ov-dashboard">
  <div className="ov-top">
   <section className="wf-welcome ov-next" aria-labelledby="overview-next-title">
    <div><span className="wf-eyebrow">{recent?'最近工作':'从这里开始'}</span><Link href={next.href}><h2 id="overview-next-title">{next.title}</h2></Link></div>
    <div className="ov-next-items"><span className="wf-small">{next.detail}</span></div>
    <div className="wf-actions"><Link className="button" href={next.href}>{recent?'继续':'开始'} →</Link></div>
   </section>
   <Panel title="Agent 助手" action={<Link className="wf-text" href="/programs">继续咨询 ↗</Link>}>
    <p className="wf-small">{reply?'最近一次顾问回复':'当前申请概况'}</p>
    <p className="ov-advisor-copy">{reply?String(reply.data.content).slice(0,180)+(reply.data.content.length>180?'…':''):candidates.length?'已选 '+candidates.length+' 个项目，其中 '+apps.length+' 个进入正式申请。可以结合个人背景和项目要求，继续梳理方向与准备顺序。':'先整理个人背景，或告诉顾问你对专业、地区和未来方向的想法。'}</p>
    <p className="wf-small ov-advisor-facts">{needsResearch?needsResearch+' 个项目待研究':candidates.length?'可继续核对已有项目要求':'从背景或申请方向开始'}{pendingReview>0&&' · '+pendingReview+' 份文书需核对'}</p>
    <div className="wf-actions"><Link className="button secondary" href="/programs">和顾问聊聊方向 ↗</Link></div>
   </Panel>
  </div>
  <div className="wf-stats ov-metrics" aria-label="申请概览">{metrics.map(m=><Link key={m.title} href={m.href}><span>{m.title}</span><strong>{m.value}</strong><small className="wf-small">{m.detail}</small></Link>)}</div>
  <section id="overview-progress" className="ov-progress" aria-label="整体申请进度"><Panel title="整体申请进度" action={<Link className="wf-text" href="/workspace">查看完整规划 ↗</Link>}><p className="wf-small">资料准备、提交记录、推荐信收件、学校结果和个人决定分别跟踪。</p><ProgressView w={w} embedded/></Panel></section>
 </div>;
}
