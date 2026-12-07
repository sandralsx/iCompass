"use client";
import {useCallback,useEffect,useRef,useState,type KeyboardEvent} from 'react';
import Link from 'next/link';
import {api,jsonBody} from '@/lib/api';
import type {Workspace} from './useWorkspace';
import {recordOf,findRow,type Data,type Row} from './types';
import {Panel,Empty} from './WorkspaceFrame';
import {AgentPanel} from './AgentPanel';
import {AgentName} from '../AgentName';
import {tracking,applicationName} from './WorkspaceTools';
import {upload} from './upload';
import './portal-layout.css';

type BrowserFrame={id:string;application_id:string;url:string;title:string;image:string;width:number;height:number;file_chooser:boolean;dialog:{type:string;message:string}|null};
type Proposal={field_id:string;label:string;value:string;display_value:string;existing:string;source:string};
type Advice={reply:string;questions:string[];proposals:Proposal[];plan_id?:string};

export function PortalView({w}:{w:Workspace}){
 const apps=recordOf(w.state,'application').filter(a=>!a.data.archived),[id,setId]=useState(apps[0]?.id??'');
 const app=apps.find(a=>a.id===id)??apps[0];
 return <><div className="wf-toolbar"><label className="wf-project-selector">当前申请<select value={app?.id??''} onChange={e=>setId(e.target.value)}><option value="" disabled>请选择申请项目</option>{apps.map(a=><option key={a.id} value={a.id}>{applicationName(w.state,a)}</option>)}</select></label><Link className="wf-text" href="/progress">申请总表 ↗</Link></div>{app?<PortalSession key={app.id+':'+w.identity.identity?.workspace_id} w={w} app={app}/>:<Empty><h2>先选择要申请的项目</h2><p>确认项目后，在这里打开学校网申页面，边填写边与 Agent 核对。</p><Link className="button secondary" href="/shortlist">打开选校大表 ↗</Link></Empty>}</>;
}

function PortalSession({w,app}:{w:Workspace;app:Row}){
 const saved=tracking(app),program=findRow(w.state,app.data.program_id);
 const [url,setUrl]=useState(saved.portal_url),[frame,setFrame]=useState<BrowserFrame|null>(null);
 const [busy,setBusy]=useState(''),[error,setError]=useState(''),[notice,setNotice]=useState('');
 const [advice,setAdvice]=useState<Advice|null>(null),[chosen,setChosen]=useState<string[]>([]);
 const [message,setMessage]=useState(''),[submittedMessage,setSubmittedMessage]=useState(''),[typed,setTyped]=useState(''),[hidden,setHidden]=useState(true);
 const [documents,setDocuments]=useState<string[]>(saved.selected_document_ids),[fileId,setFileId]=useState('');
 const sid=useRef<string|null>(null),alive=useRef(true),queue=useRef<Promise<unknown>>(Promise.resolve());
 const docs=recordOf(w.state,'document').filter(d=>(!d.data.application_id||d.data.application_id===app.id)&&(!d.data.program_id||d.data.program_id===app.data.program_id));
 const files=recordOf(w.state,'file');
 useEffect(()=>{alive.current=true;return()=>{alive.current=false;const id=sid.current;if(id)void api('/portal/sessions/'+id,{method:'DELETE'}).catch(()=>{});};},[]);
 const refresh=useCallback(async()=>{const id=sid.current;if(!id)return;const next=await api<BrowserFrame>('/portal/sessions/'+id);if(alive.current&&sid.current===id)setFrame(next);},[]);
 useEffect(()=>{
  if(!frame?.id)return;
  let cancelled=false,timer:ReturnType<typeof setTimeout>;
  async function poll(){try{if(document.visibilityState==='visible')await refresh();}catch(e){if(!cancelled)setError(e instanceof Error?e.message:'画面暂时无法更新。');}finally{if(!cancelled)timer=setTimeout(poll,1600);}}
  timer=setTimeout(poll,1600);return()=>{cancelled=true;clearTimeout(timer);};
 },[frame?.id,refresh]);
 async function task(label:string,run:()=>Promise<void>){setBusy(label);setError('');setNotice('');try{await run();}catch(e){setError(e instanceof Error?e.message:'操作未完成，请重试。');}finally{if(alive.current)setBusy('');}}
 function action(data:Data){
  const id=sid.current;if(!id)return;
  setAdvice(null);
  if(data.kind==='dialog'){void api('/portal/sessions/'+id+'/actions',jsonBody('POST',data)).then(()=>refresh()).catch(e=>setError(e.message));return;}
  queue.current=queue.current.then(()=>api('/portal/sessions/'+id+'/actions',jsonBody('POST',data))).then(()=>refresh()).catch(e=>{if(alive.current)setError(e.message);});
 }
 async function open(){await task('正在打开学校页面…',async()=>{
  await w.identity.flush();
  const result=await w.patch(app,{tracking:{...tracking(app),portal_url:url,selected_document_ids:documents}});
  if(!result)throw new Error('门户链接未保存，请先检查页面提示。');
  const next=await api<BrowserFrame>('/portal/sessions',jsonBody('POST',{application_id:app.id,url}));
  if(!alive.current){void api('/portal/sessions/'+next.id,{method:'DELETE'});return;}
  sid.current=next.id;setFrame(next);setAdvice(null);
 });}
 async function close(){await task('正在关闭…',async()=>{const id=sid.current;if(id)await api('/portal/sessions/'+id,{method:'DELETE'});sid.current=null;setFrame(null);setAdvice(null);});}
 async function analyze(){await task('正在分析当前页…',async()=>{
  await queue.current;
  const result=await w.patch(app,{tracking:{...tracking(app),selected_document_ids:documents}});
  if(!result)throw new Error('资料选择未保存，请重试。');
  const next=await api<Advice>('/portal/sessions/'+sid.current+'/analyze',jsonBody('POST',{message:message||undefined}));
  setSubmittedMessage(message);setAdvice(next);setChosen(next.proposals.filter(p=>!p.existing).map(p=>p.field_id));setMessage('');
 });}
 async function apply(){await task('正在填写…',async()=>{
  await queue.current;
  const result=await api<{filled:string[];failed:string[];remaining:number}>('/portal/sessions/'+sid.current+'/apply',jsonBody('POST',{plan_id:advice?.plan_id,field_ids:chosen}));
  setNotice(`已填写 ${result.filled.length} 项。${result.failed.length?'有字段发生变化，剩余内容请重新分析。':'请在学校页面核对。'}`);setAdvice(null);await refresh();
 });}
 function key(event:KeyboardEvent<HTMLDivElement>){
  if(event.nativeEvent.isComposing)return;
  if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='v')return;
  const supported=['Enter','Tab','Backspace','Delete','ArrowUp','ArrowDown','ArrowLeft','ArrowRight','Escape','Home','End','PageUp','PageDown'];
  if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='a'){event.preventDefault();action({kind:'key',key:'Control+a'});}
  else if(supported.includes(event.key)){event.preventDefault();action({kind:'key',key:event.key==='Tab'&&event.shiftKey?'Shift+Tab':event.key});}
  else if(event.key.length===1&&!event.ctrlKey&&!event.metaKey){event.preventDefault();action({kind:'text',text:event.key});}
 }
 return <><div className="portal-workspace">
 <section className="portal-school"><Panel title="学校网申页面" action={<span className="wf-tag">{frame?'会话已连接':'未连接'}</span>}>
 <form className="portal-address" onSubmit={e=>{e.preventDefault();void open();}}><label>学校官方申请地址<input type="url" value={url} onChange={e=>setUrl(e.target.value)} placeholder="粘贴学校的申请门户链接" required disabled={!!busy}/></label><button className="button" disabled={!!busy||!url.trim()}>{busy&&!frame?busy:frame?'打开地址':'打开学校页面'}</button></form>
 {frame?<>
 <div className="portal-browser-tools"><div className="wf-actions"><button className="button secondary" disabled={!!busy} onClick={()=>action({kind:'back'})}>后退</button><button className="button secondary" disabled={!!busy} onClick={()=>action({kind:'reload'})}>刷新</button></div><button className="wf-text" disabled={!!busy} onClick={()=>void close()}>关闭会话</button></div>
 <p className="wf-small portal-current-url">{frame.title||'学校页面'}<br/>{frame.url}</p>
 <div className="portal-screen" role="application" tabIndex={0} aria-label="学校网申浏览器，点击画面定位后可键盘输入，也可使用下方输入框" onKeyDown={key} onPaste={e=>{e.preventDefault();action({kind:'text',text:e.clipboardData.getData('text').slice(0,10000)});}}>
 {/* Live, private browser pixels; school HTML never executes inside iCompass. */}
 {/* eslint-disable-next-line @next/next/no-img-element */}
 <img src={'data:image/jpeg;base64,'+frame.image} alt="当前学校网申页面" draggable={false} onClick={e=>{e.currentTarget.parentElement?.focus();const rect=e.currentTarget.getBoundingClientRect();action({kind:'click',x:(e.clientX-rect.left)/rect.width*frame.width,y:(e.clientY-rect.top)/rect.height*frame.height});}}/>
 </div>
 <div className="portal-browser-tools"><button className="button secondary" onClick={()=>action({kind:'scroll',delta:-560})}>向上滚动</button><button className="button secondary" onClick={()=>action({kind:'scroll',delta:560})}>向下滚动</button><button className="button secondary" onClick={()=>action({kind:'key',key:'Tab'})}>下一个字段</button></div>
 <form className="portal-manual-input" onSubmit={e=>{e.preventDefault();if(typed){action({kind:'text',text:typed});setTyped('');}}}><label>输入到学校页面当前选中的字段<input type={hidden?'password':'text'} value={typed} onChange={e=>setTyped(e.target.value)} autoComplete="off" placeholder="支持中文或粘贴内容" maxLength={10000}/></label><button className="button secondary" disabled={!typed}>输入</button><label className="portal-check"><input type="checkbox" checked={hidden} onChange={e=>setHidden(e.target.checked)}/>隐藏输入内容</label></form>
 {frame.dialog&&<div role="alert" className="wf-alert"><p>{frame.dialog.message}</p><div className="wf-actions"><button className="button secondary" onClick={()=>action({kind:'dialog',accept:false})}>取消</button>{frame.dialog.type!=='prompt'&&<button className="button" onClick={()=>action({kind:'dialog',accept:true})}>确认学校提示</button>}</div></div>}
 {frame.file_chooser&&<form onSubmit={e=>{e.preventDefault();void task('正在上传资料…',async()=>{await api('/portal/sessions/'+sid.current+'/upload',jsonBody('POST',{file_id:fileId}));setNotice('文件已交给学校页面，请核对上传结果。');await refresh();});}}><label>选择已保存的文件<select value={fileId} onChange={e=>setFileId(e.target.value)}><option value="">请选择</option>{files.map(f=><option translate="no" key={f.id} value={f.id}>{f.data.name}</option>)}</select></label><label>或添加本地资料（PDF / DOCX / TXT，最大 8MB）<input type="file" accept=".pdf,.docx,.txt" disabled={!!busy} onChange={e=>{const file=e.target.files?.[0];e.target.value='';if(file)void task('正在保存文件…',async()=>{const savedFile=await upload(w,file,'evidence');if(savedFile)setFileId(savedFile.id);});}}/></label><button className="button" disabled={!fileId||!!busy}>上传到学校页面</button></form>}
 </>:<div className="wf-empty portal-start"><h3>{program?.data.university||'学校官网'} · 网申工作区</h3><p>填写官方申请地址，打开后可直接在这里操作学校页面。</p><p>Agent 会在右侧读取当前表单，匹配个人信息和所选文书。</p></div>}
 <p className="wf-small">学校登录与填写在独立会话中进行；离开本页会关闭会话。提交、签署和付款请亲自核对后操作。</p>
 </Panel></section>
 <aside className="portal-agent"><AgentPanel title="Application Agent"><p>{frame?'打开具体表单后，告诉我需要协助的部分。':'先打开学校申请页面，我会根据当前页协助填写。'}</p>
 <form onSubmit={e=>{e.preventDefault();void analyze();}}><label>需要我协助什么？<textarea rows={3} value={message} onChange={e=>setMessage(e.target.value)} placeholder="例如：匹配这一页的教育背景，检查还有哪些缺项" maxLength={2000}/></label><button className="button" disabled={!frame||!!busy}>{busy||'分析当前页'}</button><p className="wf-small">分析会将当前表单字段与所选资料发送给已配置的 AI。填写建议由你确认后写入。</p></form>
 {error&&<p className="wf-warning" role="alert">{error}</p>}{notice&&<p className="wf-small" role="status">{notice}</p>}
 {advice&&<div className="portal-advice">{submittedMessage&&<div className="wf-message user"><span>你</span><div className="wf-prose">{submittedMessage}</div></div>}<div className="wf-message assistant"><span><AgentName name="Application Agent"/></span><p>{advice.reply}</p></div>{advice.questions.length>0&&<ul>{advice.questions.map((q,i)=><li key={i}>{q}</li>)}</ul>}{advice.proposals.map(p=><label className="portal-proposal" key={p.field_id}><span className="portal-check"><input type="checkbox" checked={chosen.includes(p.field_id)} onChange={e=>setChosen(e.target.checked?[...chosen,p.field_id]:chosen.filter(id=>id!==p.field_id))}/><strong>{p.label||'未命名字段'}</strong></span>{p.existing&&<span className="wf-warning">将替换：{p.existing}</span>}<span className="portal-proposal-value">{p.display_value}</span><small>来自：{p.source}</small></label>)}{advice.proposals.length>0&&<button className="button" disabled={!!busy||!chosen.length} onClick={()=>void apply()}>确认填写 {chosen.length} 项</button>}</div>}
 </AgentPanel><Panel title="本次使用的资料"><p className="wf-small">个人信息来自已保存的背景档案。文书只使用下方选中的当前版本。</p><details><summary>选择项目文书 · {documents.length} 份</summary>{docs.length?docs.map(d=><label key={d.id} className="portal-check"><input type="checkbox" checked={documents.includes(d.id)} onChange={e=>setDocuments(e.target.checked?[...documents,d.id]:documents.filter(id=>id!==d.id))}/><span>{d.data.title}{d.data.stale?' · 需核对':''}</span></label>):<p className="wf-small">还没有适用的文书。</p>}{docs.some(d=>d.data.stale&&documents.includes(d.id))&&<p className="wf-small">所选文书的背景或项目资料有更新，仍可使用当前保存版本，请先核对内容。</p>}<Link className="wf-text" href="/writing">打开文书工作室 ↗</Link></details></Panel></aside>
 </div></>;
}
