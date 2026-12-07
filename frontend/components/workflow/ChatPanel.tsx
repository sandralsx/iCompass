"use client";
import { intlLocale } from "@/lib/i18n";
import {useEffect,useRef,useState} from 'react';
import {api,jsonBody} from '@/lib/api';
import type {Workspace} from './useWorkspace';
import {recordOf,findRow,type Data,type Row} from './types';
import {Empty} from './WorkspaceFrame';
import {AgentPanel} from './AgentPanel';
import {AgentName} from '../AgentName';
import {WorkspaceDialog} from './WorkspaceTools';
import {sendOnEnter} from './chatKeyboard';

export function ChatPanel({w,role='advisor',scope:initialScope={type:'workspace'},heading,children,beforeSend,documentDirty=false}:{w:Workspace;role?:'advisor'|'teacher';scope?:Data;heading?:string;children?:React.ReactNode;beforeSend?:()=>Promise<boolean>;documentDirty?:boolean}){
 const log=useRef<HTMLDivElement>(null),input=useRef<HTMLTextAreaElement>(null),changing=useRef(false);
 // undefined resumes the latest thread; null explicitly means a fresh conversation.
 // Never fall back to an old thread after the user clicks New conversation.
 const [chosen,setChosen]=useState<string|null|undefined>(undefined);
 const [text,setText]=useState(''),[history,setHistory]=useState(false),[switching,setSwitching]=useState(false);
 const contextKey=[w.identity.identity?.workspace_id,role,initialScope.type,initialScope.id??''].join(':');
 const inCurrentScope=(r:Row)=>r.data.scope.type===initialScope.type&&(r.data.scope.id??'')===(initialScope.id??'');
 const threads=recordOf(w.state,'conversation').filter(r=>r.data.role===role&&((role==='advisor'&&initialScope.type==='workspace')||inCurrentScope(r))).sort((a,b)=>b.updated_at.localeCompare(a.updated_at)||b.created_at.localeCompare(a.created_at));
 const conv=chosen===null?undefined:chosen===undefined?threads.find(inCurrentScope):threads.find(r=>r.id===chosen);
 const messages=recordOf(w.state,'message').filter(r=>!!conv&&r.data.conversation_id===conv.id);
 const pending=!!conv&&w.state?.runs.some(r=>['advisor','write'].includes(r.kind)&&r.input.conversation_id===conv.id&&['queued','running'].includes(r.status));
 const projectQuestions=initialScope.type==='shortlist'||initialScope.type==='program';
 const title=heading??(role==='advisor'?'Research Agent':'Writing Agent');
 const latestRun=conv?w.state?.runs.find(r=>['advisor','write'].includes(r.kind)&&r.input.conversation_id===conv.id):undefined;
 const failedRun=latestRun&&['failed','partial','needs_input'].includes(latestRun.status)?latestRun:undefined;
 useEffect(()=>{
  let remembered:string|null|undefined;
  try{const raw=sessionStorage.getItem('icompass:chat:'+contextKey);if(raw!==null){const value=JSON.parse(raw);if(value===null||typeof value==='string')remembered=value;}}catch{}
  setChosen(remembered);setHistory(false);setText('');
 },[contextKey]);
 function choose(id:string|null){setChosen(id);try{sessionStorage.setItem('icompass:chat:'+contextKey,JSON.stringify(id));}catch{}}
 useEffect(()=>{setText(conv?.data.draft??'');},[conv?.id]);
 useEffect(()=>{const node=log.current,last=node?.lastElementChild as HTMLElement|undefined;if(node&&last)node.scrollTop=Math.max(0,last.offsetTop-node.offsetTop);},[messages.at(-1)?.id]);

 async function saveDraft(){
  if(conv){
   if(text===(conv.data.draft??''))return true;
   return !!await w.act(()=>api<Row>('/workflow/records/'+conv.id,jsonBody('PATCH',{revision:conv.revision,data:{draft:text}})),'');
  }
  if(!text.trim())return true;
  return !!await w.act(()=>api<Row>('/workflow/records',jsonBody('POST',{kind:'conversation',data:{role,scope:initialScope,title:text.trim().slice(0,24),draft:text}})),'');
 }
 async function selectConversation(next:Row|null){
  if(changing.current)return;
  if(next&&next.id===conv?.id){setHistory(false);input.current?.focus();return;}
  changing.current=true;setSwitching(true);
  try{
   if(!await saveDraft())return;
   choose(next?.id??null);setText(next?.data.draft??'');setHistory(false);
   input.current?.focus();
  }finally{changing.current=false;setSwitching(false);}
 }
 async function send(){
  if(!text.trim()||w.busy||changing.current||pending)return;
  changing.current=true;
  try{
   if(beforeSend&&!await beforeSend())return;
   const question=text.trim();let thread=conv;
   if(!thread)thread=await w.act(()=>api<Row>('/workflow/records',jsonBody('POST',{kind:'conversation',data:{role,scope:initialScope,title:question.slice(0,24),draft:text}})),'');
   if(!thread)return;
   choose(thread.id);
   const result=await w.run(role==='teacher'?'write':'advisor',{conversation_id:thread.id,text:question,...(role==='teacher'?{action:'chat',document_id:initialScope.type==='document'?initialScope.id:undefined}:{})});if(result)setText(current=>current.trim()===question?'':current);
  }finally{changing.current=false;}
 }

 return <AgentPanel title={title} action={<><button type="button" className="wf-text" disabled={w.busy||switching} onClick={()=>void selectConversation(null)}>＋ 新对话</button>{threads.length>0&&<button type="button" className="wf-text" disabled={w.busy||switching} onClick={()=>setHistory(true)}>历史对话</button>}</>}>
 <p translate={conv?.data.title?"no":undefined} className="wf-chat-topic">{conv?.data.title||'新对话'}</p>
 {history&&<WorkspaceDialog title="历史对话" busy={switching} onClose={()=>setHistory(false)}><div className="wf-chat-history">{threads.map(thread=><button type="button" key={thread.id} aria-current={conv?.id===thread.id?'true':undefined} disabled={switching} onClick={()=>void selectConversation(thread)}><strong translate={thread.data.title?'no':undefined}>{thread.data.title||'未命名对话'}</strong><span>{new Date(thread.updated_at).toLocaleString(intlLocale(),{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'})}{thread.data.draft?' · 有草稿':''}</span></button>)}</div>{w.error&&<p role="alert" className="wf-warning">{w.error}</p>}</WorkspaceDialog>}
 <div ref={log} className="wf-messages" role="log" aria-label={title+'会话'} aria-live="polite">{!messages.length&&<Empty><h3>{role==='advisor'?'今天想聊什么？':'一起梳理你的经历'}</h3><p>{role==='advisor'?(initialScope.type==='planning'?'告诉我申请进度，或要修改的内容。':projectQuestions?'查看项目要求时随时提问，也可以查询官网和公开平台经验。':'直接说说你的想法或问题，顾问会结合已填写的背景继续聊。'):'说说一个具体经历，或直接提出文书问题。'}</p></Empty>}{messages.map(m=><article key={m.id} className={'wf-message '+m.data.role}><span>{m.data.role==='user'?'你':<AgentName name={title}/>}</span><div translate="no" className="wf-prose">{m.data.content}</div><ChatDraft w={w} message={m} dirty={documentDirty}/>{m.data.questions?.length>0&&<ol>{m.data.questions.map((q:string,i:number)=><li translate="no" key={i}>{q}</li>)}</ol>}
 {m.data.directions?.map((d:Data,i:number)=><div className="wf-direction" key={i}><h3>{d.direction??d.title}</h3><p>{d.background_link??d.reason}</p><p>学习内容：{d.study_content}</p><p>职业方向：{Array.isArray(d.careers)?d.careers.join('、'):d.careers}</p><p>可能要补的基础：{d.missing_foundations}</p><button className="wf-text" disabled={w.busy} onClick={()=>{const p=recordOf(w.state,'preferences')[0];void w.patch(p,{...p.data,undecided:false,directions:[...new Set([...p.data.directions,String(d.direction??d.title)])]},true);}}>加入申请意向，查看相关项目 →</button></div>)}
 {(m.data.programs??[]).map((item:Data)=>{const program=findRow(w.state,item.program_id);if(!program)return null;const candidate=recordOf(w.state,'candidate').find(c=>c.data.program_id===program.id&&c.data.status!=='excluded');const added=!!candidate;return <div className="wf-chat-program" key={program.id}><span translate="no">{program.data.university}</span><strong translate="no">{program.data.title}</strong>{item.reason&&<p>{item.reason}</p>}<div className="wf-actions"><a href={program.data.official_url} target="_blank" rel="noopener noreferrer">项目官网 ↗</a><button className="button secondary" disabled={w.busy} aria-pressed={added} title={added?"点击移出选校表":"加入选校表"} onClick={()=>void (candidate?w.act(()=>api("/workflow/selection/"+candidate.id+"/remove",jsonBody("POST",{})),""):w.create('candidate',{program_id:program.id,status:'candidate',reason:item.reason??'顾问推荐后主动选择',rank:0,tags:[],notes:''}))}>{added?'已加入选校表':'加入选校表'}</button></div></div>;})}
{m.data.proposal&&<div className="wf-note"><strong>待确认的意向修改</strong><p>方向：{m.data.proposal.directions?.join('、')||'未确定'} · 地区：{m.data.proposal.countries?.join('、')||'不限'}</p><button className="button secondary" disabled={w.busy} onClick={()=>void w.act(()=>api('/workflow/messages/'+m.id+'/preferences',jsonBody('POST',{revision:m.data.preference_revision})),'已接受意向建议；可以在意向表单继续修改。')}>核对后采用这份意向</button></div>}
 {m.data.material_proposals?.map((p:Data,i:number)=><div className="wf-note" key={i}><strong>{p.title??'素材建议'}</strong><p>{p.situation}</p><p>个人行动：{p.action}</p><p>结果 / 反思：{p.result} {p.reflection}</p><button className="button secondary" disabled={w.busy} onClick={()=>void w.act(()=>api('/workflow/messages/'+m.id+'/materials',jsonBody('POST',{index:i,data:{}})),'已确认保存到素材库')}>核对属实，保存为素材</button></div>)}
 {m.data.web_sources?.length>0&&<details><summary>联网参考来源</summary>{m.data.web_sources.map((s:Data)=><p key={s.url}><span className="wf-small">{s.kind==='official'?'官网':'平台经验'} · </span><a href={s.url} target="_blank" rel="noopener noreferrer">{s.title||s.url} ↗</a></p>)}</details>}
 {m.data.sources?.length>0&&<details><summary>参考来源</summary>{m.data.sources.map((s:Row)=><p key={s.id}><a href={s.data.url} target="_blank" rel="noopener noreferrer">{s.data.title||s.data.url} ↗</a></p>)}</details>}{m.data.source_errors?.length>0&&<p className="wf-small">部分来源未能读取，相关事实仍需核实。</p>}</article>)}</div>
 {!pending&&failedRun?.error&&<p className="wf-warning" role="alert">{failedRun.error}<button className="wf-text" disabled={w.busy} onClick={()=>void w.act(()=>api('/workflow/runs/'+failedRun.id+'/retry',jsonBody('POST',{})),'')}>重试</button></p>}
 <form className="wf-chat-compose" onSubmit={e=>{e.preventDefault();void send();}}><label>{role==='teacher'?'继续讲一段经历，或提出写作问题':initialScope.type==='planning'?'告诉顾问你想做什么':'说说你想探索的问题'}<textarea ref={input} value={text} rows={3} onKeyDown={e=>sendOnEnter(e,w.busy||!!pending||switching||!text.trim(),()=>{void send();})} onChange={e=>setText(e.target.value)} maxLength={15000} required placeholder={role==='teacher'?'例如：我的课程项目里遇到过一次技术难题……':initialScope.type==='planning'?'例如：把这个项目标为已提交；添加王老师为推荐人。':projectQuestions?'例如：这个项目的 GRE 要求是什么？官网和知乎、小红书上怎么说？':'例如：我喜欢统计和用户研究，但还不确定应该申请什么方向。'}/></label><small className="wf-chat-key-hint">回车发送，Shift+回车换行</small><button className="button" disabled={w.busy||pending||!text.trim()}>{pending?'正在处理上一条消息…':'发送'}</button></form>{children}</AgentPanel>;
}

function ChatDraft({w,message,dirty}:{w:Workspace;message:Row;dirty:boolean}){
 const version=findRow(w.state,message.data.version_id);
 const document=version&&findRow(w.state,version.data.document_id);
 if(!version||version.kind!=='document_version'||!document||document.kind!=='document')return null;
 if(version.data.accepted)return <p className="wf-small" role="status">已写入正文</p>;
 const stale=document.revision!==version.data.base_revision;
 return <div className="wf-actions"><button className="button secondary" disabled={w.busy||dirty||stale} title={dirty?'正文有未保存的修改':stale?'正文已更新，可在版本记录中比较':undefined} onClick={()=>void w.act(()=>api('/workflow/versions/'+version.id+'/accept',jsonBody('POST',{revision:document.revision})),'已采用这版正文')}>采用这版正文</button>{stale&&<small>正文已有更新，请在版本记录中比较。</small>}</div>;
}
