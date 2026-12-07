"use client";
import {getLocale,translate} from "@/lib/i18n";
import {demoProgram,demoProgramNames,demoValue} from "@/lib/demoPrograms";
import {useEffect,useRef,useState} from 'react';
import Link from 'next/link';
import {api} from '@/lib/api';
import type {Workspace} from './useWorkspace';
import {recordOf,findRow,labels,type Data,type Row} from './types';
import {Empty,Fields} from './WorkspaceFrame';
import {WorkspaceDialog,tracking,applicationName,draftLabels,resultLabels,decisionLabels,downloadText,csvCell} from './WorkspaceTools';
import {applicationProgressPatch} from './applicationProgress';
import './application-progress.css';

const submissionLabels={preparing:'未提交',submitted:'已提交',backup:'备选',withdrawn:'已撤回'};

function TrackingEditor({w,row,onClose}:{w:Workspace;row:Row;onClose:()=>void}){
 const [t,setT]=useState<Data>(tracking(row)),[status,setStatus]=useState(row.data.status),[notes,setNotes]=useState(row.data.notes??'');
 return <WorkspaceDialog title="更新申请进度" onClose={onClose}><p className="wf-small">{applicationName(w.state,row)}</p><form onSubmit={e=>{e.preventDefault();void w.patch(row,{tracking:t,status,notes}).then(r=>{if(r)onClose();});}}><Fields><label>资料准备<select value={t.draft_status} onChange={e=>setT({...t,draft_status:e.target.value})}>{Object.entries(draftLabels).map(([k,n])=><option key={k} value={k}>{n}</option>)}</select></label><label>提交状态<select value={status} onChange={e=>setStatus(e.target.value)}>{[['preparing','尚未提交'],['submitted','已提交（按记录）'],['backup','备选'],['withdrawn','已撤回']].map(([k,n])=><option key={k} value={k}>{n}</option>)}</select></label><label>学校结果<select value={t.result} onChange={e=>setT({...t,result:e.target.value})}>{Object.entries(resultLabels).map(([k,n])=><option key={k} value={k}>{n}</option>)}</select></label><label>我的决定<select value={t.decision} onChange={e=>setT({...t,decision:e.target.value})}>{Object.entries(decisionLabels).map(([k,n])=><option key={k} value={k}>{n}</option>)}</select></label><label>推荐信需提交数<input type="number" min={0} max={20} value={t.recommendations_required??''} placeholder="未知" onChange={e=>setT({...t,recommendations_required:e.target.value===''?null:Number(e.target.value)})}/></label><label>已确认收件数<input type="number" min={0} max={t.recommendations_required??20} value={t.recommendations_received} onChange={e=>setT({...t,recommendations_received:Number(e.target.value)})}/></label></Fields><label>截止日期原文<input value={t.deadline} onChange={e=>setT({...t,deadline:e.target.value})} placeholder="保留日期、轮次和时区"/></label><label>备注<textarea rows={3} value={notes} onChange={e=>setNotes(e.target.value)} maxLength={5000}/></label>{w.error&&<p className="wf-warning" role="alert">{w.error}</p>}<div className="wf-explore-dialog-footer"><button className="button" disabled={w.busy}>保存进度</button></div></form></WorkspaceDialog>;
}
export function ProgressView({w,embedded=false}:{w:Workspace;embedded?:boolean}){
 const apps=recordOf(w.state,'application').filter(a=>!a.data.archived),[filter,setFilter]=useState('all'),[group,setGroup]=useState('none'),[selected,setSelected]=useState<Row|null>(null);
 const visible=apps.filter(a=>filter==='all'||tracking(a).result===filter).sort((a,b)=>{if(group==='none')return a.data.priority-b.data.priority;const pa=findRow(w.state,a.data.program_id),pb=findRow(w.state,b.data.program_id);return String(pa?.data[group]??'').localeCompare(String(pb?.data[group]??''));});
 const groupLabel=(app:Row)=>{const p=findRow(w.state,app.data.program_id);if(group==='country')return w.state!.catalog.countries.find((c:Data)=>c.id===p?.data.country)?.label??p?.data.country??'未提供';return p?.data.university??'';};
 async function saveField(app:Row,key:string,value:unknown){
  if(w.busy)return false;
  const current=findRow(w.state,app.id)??app;
  try{const saved=await w.patch(current,applicationProgressPatch(current,key,value));if(saved)w.setNotice('进度已保存');return !!saved;}
  catch(error){w.setError(error instanceof Error?error.message:'进度未保存，请重试。');return false;}
 }
 function exportCsv(){const headings=['学校','具体项目','申请季','截止日期','资料准备','提交状态','推荐信收件','学校结果','个人决定','个人备注','状态依据'];const rows=visible.map(a=>{const p=findRow(w.state,a.data.program_id)!,t=tracking(a);return [p.data.university,p.data.title,findRow(w.state,a.data.intake_id)?.data.label??'',t.deadline||displayDeadline(p),draftLabels[t.draft_status],submissionLabels[a.data.status as keyof typeof submissionLabels]??a.data.status,t.recommendations_received+'/'+(t.recommendations_required??'?'),resultLabels[t.result],decisionLabels[t.decision],a.data.notes??'',t.status_source];});downloadText(translate('申请进度.csv'),'\uFEFF'+[headings.map(x=>translate(x)),...rows.map(row=>row.map((value,i)=>[4,5,7,8,10].includes(i)?translate(String(value)):value))].map(r=>r.map(csvCell).join(',')).join('\r\n'),'text/csv;charset=utf-8');}
 return <>
 <div className="wf-toolbar"><span className="wf-small">{apps.length} 个申请项目 · 修改后自动保存</span><div className="wf-actions"><button className="button secondary" disabled={!apps.length} onClick={exportCsv}>导出 CSV</button></div></div>
 <div className="wf-toolbar"><div className="wf-toggle">{[['all','全部'],...Object.entries(resultLabels)].map(([k,n])=><button key={k} aria-pressed={filter===k} onClick={()=>setFilter(k)}>{n}</button>)}</div><label className="wf-filter-label">分组<select value={group} onChange={e=>setGroup(e.target.value)}><option value="none">不分组</option><option value="country">国家 / 地区</option><option value="university">学校</option></select></label></div>
 {apps.length?<div className="wf-progress-scroll" role="region" aria-label="申请进度表" tabIndex={0}><table className="wf-progress-table"><thead><tr>{['学校 / 具体项目','截止日期','资料准备','提交状态','推荐信收件','学校结果','我的决定','个人备注'].map((n,i)=><th key={i} scope="col">{n}</th>)}</tr></thead><tbody>{visible.map((a,i)=>{const p=findRow(w.state,a.data.program_id)!,t=tracking(a),heading=group!=='none'&&(i===0||groupLabel(visible[i-1])!==groupLabel(a));return <ProgressRows key={a.id} heading={heading?groupLabel(a):''} w={w} app={a} program={p} t={t} onEdit={()=>setSelected(a)} onSave={(key,value)=>saveField(a,key,value)}/>;})}{!visible.length&&<tr><td colSpan={8}>当前筛选没有申请记录。</td></tr>}</tbody></table></div>:<Empty><h2>申请清单还是空的</h2><p>确认目标项目后，每个申请的准备和结果会在这里独立跟踪。</p><Link href="/shortlist">确认目标项目 ↗</Link></Empty>}
 {selected&&<TrackingEditor w={w} row={selected} onClose={()=>setSelected(null)}/>}
 </>;
}
function ProgressRows({w,heading,app,program,t,onEdit,onSave}:{w:Workspace;heading:string;app:Row;program:Row;t:Data;onEdit:()=>void;onSave:(key:string,value:unknown)=>Promise<boolean>}){
 const name=program.data.title;
 const demo=demoProgram(program.data.university,name);
 const shown=demoProgramNames(program.data.university,name);
 const select=(key:string,value:string,options:Record<string,string>,label:string)=><select aria-label={name+'：'+label} value={value} disabled={w.busy} onChange={e=>void onSave(key,e.target.value)}>{Object.entries(options).map(([k,n])=><option key={k} value={k}>{n}</option>)}</select>;
 return <>{heading&&<tr className="wf-progress-group"><th colSpan={8} scope="rowgroup">{heading}</th></tr>}<tr>
  <th scope="row"><strong translate="no">{shown.university}</strong><span translate="no">{shown.title}</span><button className="wf-text" disabled={w.busy} onClick={onEdit}>更多记录 ↗</button></th>
  <td><span className="wf-progress-deadline" title={t.deadline||displayDeadline(program)}>{t.deadline||displayDeadline(program)}</span></td>
  <td>{select('draft_status',t.draft_status,{...draftLabels,ready:'已备齐'},'资料准备')}</td>
  <td>{select('status',app.data.status,submissionLabels,'提交状态')}</td>
  <td><div className="wf-progress-receipts"><label><span>已收</span><ProgressInput value={t.recommendations_received} type="number" label={name+'：已收推荐信'} disabled={w.busy} onSave={value=>onSave('recommendations_received',value===''?0:Number(value))}/></label><span>/</span><label><span>所需</span><ProgressInput value={t.recommendations_required??''} type="number" label={name+'：所需推荐信'} hint={demo?String(demo.recommendations):undefined} disabled={w.busy} onSave={value=>onSave('recommendations_required',value===''?null:Number(value))}/></label></div></td>
  <td>{select('result',t.result,resultLabels,'学校结果')}</td>
  <td>{select('decision',t.decision,decisionLabels,'我的决定')}</td>
  <td><ProgressInput value={app.data.notes??''} type="notes" label={name+'：个人备注'} disabled={w.busy} onSave={value=>onSave('notes',value)}/></td>
 </tr></>;
}

function ProgressInput({value,type,label,disabled,onSave,hint}:{value:string|number;type:'number'|'notes';label:string;disabled:boolean;hint?:string;onSave:(value:string)=>Promise<boolean>}){
 const [draft,setDraft]=useState(String(value)),[error,setError]=useState(false),focused=useRef(false),saving=useRef(false);
 useEffect(()=>{if(!focused.current){setDraft(String(value));setError(false);}},[value]);
 const props={value:draft,'aria-label':label,'aria-invalid':error||undefined,disabled,onFocus:()=>{focused.current=true;},onChange:(e:React.ChangeEvent<HTMLInputElement|HTMLTextAreaElement>)=>{setDraft(e.target.value);setError(false);},onBlur:async()=>{focused.current=false;if(saving.current||draft===String(value))return;saving.current=true;try{setError(!await onSave(draft));}finally{saving.current=false;}}};
 if(type==='notes')return <textarea {...props} rows={2} maxLength={5000} placeholder="填写备注"/>;
 return <input {...props} type="number" min={0} max={20} step={1} placeholder={hint??"未知"} title={hint&&value===''?(getLocale()==='en'?'Suggested letter count; not saved':'建议准备数量，未写入记录'):undefined} onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();e.currentTarget.blur();}if(e.key==='Escape'){e.preventDefault();setDraft(String(value));setError(false);}}}/>;
}

function displayDeadline(program:Row){const value=program.data.fields?.deadlines?.value;return demoValue(program.data.university,program.data.title,'deadlines')||(typeof value==='string'&&value.trim()?value:'未提供');}
