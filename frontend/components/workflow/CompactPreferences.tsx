"use client";
import {useEffect,useState} from 'react';
import type {Workspace} from './useWorkspace';
import {recordOf,parseLines,type Data} from './types';
import {Panel} from './WorkspaceFrame';
import {CountryPicker} from './CountryPicker';
export function CompactPreferences({w,onAdvanced,onFind,formId,findInHeader=false,searching=false}:{w:Workspace;onAdvanced:()=>void;onFind:()=>void|Promise<void>;formId:string;findInHeader?:boolean;searching?:boolean}){
 const row=recordOf(w.state,'preferences')[0],[p,setP]=useState<Data>(row.data),[directions,setDirections]=useState(row.data.directions.join('，')),[expanded,setExpanded]=useState(false);
 useEffect(()=>{setP(row.data);setDirections(row.data.directions.join('，'));},[row.revision]);
 const win=p.windows[0]??{year:null,term:'undecided',month:null};
 async function saveAndFind(){const r=await w.patch(row,{...p,directions:parseLines(directions),undecided:!parseLines(directions).length});if(r)await onFind();}
 return <aside className={'wf-preference-rail '+(expanded?'is-open':'')}><button className="wf-mobile-preference-toggle" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}><span>申请偏好 · {p.countries.length? p.countries.length+' 个地区':'地区不限'}</span><span>{expanded?'收起 −':'展开 ＋'}</span></button><Panel title="你的偏好" action={<button className="wf-text" onClick={onAdvanced}>更多设置</button>}><form id={formId} className="wf-compact-preferences" onSubmit={e=>{e.preventDefault();void saveAndFind();}}>
 <label>入学时间<div className="wf-intake-inline"><input aria-label="入学年份" type="number" min={2026} max={2100} placeholder="未确定" value={win.year??''} onChange={e=>setP({...p,windows:[{...win,year:e.target.value?Number(e.target.value):null},...p.windows.slice(1)]})}/><select aria-label="入学学期" value={win.term} onChange={e=>setP({...p,windows:[{...win,term:e.target.value},...p.windows.slice(1)]})}><option value="undecided">未确定</option><option value="fall">秋季</option><option value="spring">春季</option><option value="summer">夏季</option><option value="winter">冬季</option><option value="other">其他</option></select></div></label>
 <fieldset><legend>国家 / 地区 · 可多选</legend><CountryPicker countries={w.state!.catalog.countries} value={p.countries} onChange={countries=>setP({...p,countries})}/></fieldset>
 <label>专业方向<input value={directions} onChange={e=>setDirections(e.target.value)} placeholder="未确定可留空，多个用逗号分隔"/></label>
 <label>项目时长<select value={p.duration_max_months===12?'12':p.duration_max_months===24?'24':p.duration_min_months===24?'long':'any'} onChange={e=>setP({...p,duration_min_months:e.target.value==='long'?24:null,duration_max_months:e.target.value==='12'?12:e.target.value==='24'?24:null})}><option value="any">不限 / 自定义</option><option value="12">1 年以内</option><option value="24">2 年以内</option><option value="long">2 年及以上</option></select></label>
 <label>预算<div className="wf-intake-inline"><input aria-label="预算金额" type="number" min={1} step="any" placeholder="暂未确定" value={p.budget.amount??''} onChange={e=>setP({...p,budget:{...p.budget,amount:e.target.value?Number(e.target.value):null}})}/><select aria-label="预算币种" value={p.budget.currency} onChange={e=>setP({...p,budget:{...p.budget,currency:e.target.value}})}>{['CNY','USD','GBP','CAD','HKD','SGD','AUD','EUR'].map(c=><option key={c}>{c}</option>)}</select></div></label>
 <div className="wf-rail-save"><button type="submit" className="button" disabled={w.busy||searching}>{searching?'正在查找…':'查找项目'}</button></div>
 </form></Panel><p className="wf-small">未填写的条件保留为未知。硬条件、费用口径和其他偏好可在“更多设置”调整。</p></aside>;
}
