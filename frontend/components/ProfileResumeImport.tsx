"use client";
import {useEffect,useRef,useState} from 'react';
import {api,errorMessage,jsonBody} from '@/lib/api';
import type {StandardUserProfile} from '@/features/standard-profile/profile';
import {prepareResumeProfile,prepareResumeExperiences} from '@/features/standard-profile/resume-import';
import {useWorkspace} from './workflow/useWorkspace';
import {display,recordOf,type Row,type WorkspaceState} from './workflow/types';
import {WorkspaceDialog} from './workflow/WorkspaceTools';
import {upload} from './workflow/upload';
import {Icon} from './ui/Icon';
import './profile-resume-import.css';

export function ProfileResumeImport({onBusyChange}:{onBusyChange:(busy:boolean)=>void}){
 const w=useWorkspace(),ctx=w.identity;
 const [phase,setPhase]=useState<'idle'|'uploading'|'parsing'|'review'|'saving'>('idle');
 const [runId,setRunId]=useState<string|null>(null),[proposal,setProposal]=useState<Row|null>(null),[base,setBase]=useState<StandardUserProfile|null>(null),[error,setError]=useState(''),[notice,setNotice]=useState(''),[usedId,setUsedId]=useState('');
 const input=useRef<HTMLInputElement>(null);
 const busy=phase!=='idle';
 useEffect(()=>{onBusyChange(busy);},[busy,onBusyChange]);
 const prepared=base&&proposal?prepareResumeProfile(base,proposal.data.fields??[]):null;
 const recent=recordOf(w.state,'extraction').filter(row=>!row.data.merged&&row.id!==usedId).at(-1);

 async function preview(row:Row){
  await ctx.flush();
  const latest=await w.refresh();
  const current=recordOf(latest,'extraction').find(item=>item.id===row.id);
  if(!current||current.data.merged)throw new Error('这份简历已经导入，请重新上传或直接修改信息。');
  ctx.syncProfile(latest.background as StandardUserProfile);
  setBase(structuredClone(latest.background as StandardUserProfile));setProposal(current);setPhase('review');
 }
 useEffect(()=>{
  if(!runId)return;const run=w.state?.runs.find(item=>item.id===runId);if(!run||['queued','running'].includes(run.status))return;
  setRunId(null);
  const extraction=recordOf(w.state,'extraction').find(row=>row.id===run.result.extraction_id);
  if(extraction)void preview(extraction).catch(e=>{setError(errorMessage(e));setPhase('idle');});
  else{setError(run.error||'简历未能解析，请换一份文字版文档或继续手动填写。');setPhase('idle');}
 // A completed parse is opened once; workspace polling supplies its extraction.
 // eslint-disable-next-line react-hooks/exhaustive-deps
 },[runId,w.state?.runs]);

 async function importFile(file:File){
  setError('');setNotice('');setPhase('uploading');
  try{
   await ctx.flush();
   const saved=await upload(w,file);if(!saved){setPhase('idle');return;}
   const run=await w.run('parse',{file_id:saved.id});if(!run){setPhase('idle');return;}
   setRunId(run.id);setPhase('parsing');
  }catch(e){setError(errorMessage(e));setPhase('idle');}
 }
 async function confirm(){
  if(!base||!proposal||!prepared)return;
  setError('');setPhase('saving');
  try{
   await ctx.flush();
   const latest=await api<WorkspaceState>('/workflow/state');
   const experiences=prepareResumeExperiences(recordOf(latest,'experience'),proposal.data.experiences??[]);
   const saved=await api<WorkspaceState>('/workflow/background/save',jsonBody('POST',{base_profile:base,profile:prepared.profile,records:experiences,extraction_ids:[proposal.id]}));
   ctx.syncProfile(saved.background as StandardUserProfile);
   setUsedId(proposal.id);setNotice(`已填入 ${prepared.changes.length} 项背景信息，并保存 ${experiences.length} 段经历。请继续核对，其余信息可手动补充。`);
   setProposal(null);setPhase('idle');void w.refresh().catch(()=>{});
  }catch(e){setError(errorMessage(e));setPhase('review');}
 }
 function cancel(){setProposal(null);setPhase('idle');setError('');}
 const hasContent=!!prepared?.changes.length||!!proposal?.data.experiences?.length;
 return <div className="profile-resume-import">
  <div className="profile-resume-entry"><div><strong>已有简历？</strong><p className="field-help">上传文档，自动填写背景信息。</p></div><input ref={input} type="file" hidden accept=".pdf,.docx,.txt" aria-label="上传简历自动填写背景" disabled={busy||!w.state} onChange={e=>{const file=e.target.files?.[0];e.target.value='';if(file)void importFile(file);}}/><button type="button" className="button secondary" disabled={busy||!w.state} onClick={()=>input.current?.click()}><Icon name="file" size={16}/>{phase==='uploading'?'上传中…':phase==='parsing'?'正在解析…':phase==='saving'?'正在填写…':'上传简历自动填写'}</button></div>
  <p className="field-help profile-resume-formats">PDF / DOCX / TXT · 最大 8MB{recent&&!busy&&<button type="button" className="text-button" onClick={()=>{setError('');setPhase('uploading');void preview(recent).catch(e=>{setError(errorMessage(e));setPhase('idle');});}}>使用最近一次解析</button>}</p>
  {(phase==='parsing'||phase==='uploading')&&<p className="field-help" role="status">{phase==='parsing'?'正在提取学校、专业、成绩与经历，完成后请确认填入。':'正在读取简历…'}</p>}
  {notice&&<p className="field-help" role="status">{notice}</p>}{!proposal&&(error||w.error)&&<p className="error-text" role="alert">{error||w.error}</p>}
  {proposal&&prepared&&<WorkspaceDialog title={prepared.changes.some(change=>change.conflict)?'确认更新背景信息':'确认填入简历信息'} busy={phase==='saving'} onClose={cancel}>
   {hasContent?<><p>以下信息将填入背景档案，未识别到的内容保留原值。</p><dl className="profile-resume-preview">{prepared.changes.map(change=><div key={change.path}><dt>{change.label}</dt><dd>{change.conflict?<>{display(change.before)} → <strong>{display(change.value)}</strong></>:display(change.value)}</dd></div>)}</dl>{proposal.data.experiences?.length>0&&<details><summary>{proposal.data.experiences.length} 段经历将保存到个人信息</summary><ul>{proposal.data.experiences.map((item:Row['data'],index:number)=><li key={index}>{item.title}</li>)}</ul></details>}</>:<p>没有识别到可自动填写的信息。请换一份文字版简历，或继续手动填写。</p>}
   {(error||w.error)&&<p className="error-text" role="alert">{error||w.error}</p>}<div className="profile-resume-actions"><button type="button" className="button secondary" disabled={phase==='saving'} onClick={cancel}>取消</button><button type="button" className="button" disabled={!hasContent||phase==='saving'} onClick={()=>void confirm()}>{phase==='saving'?'正在填写…':'确认填入'}</button></div>
  </WorkspaceDialog>}
 </div>;
}
