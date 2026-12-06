"use client";
import Link from 'next/link';
import {usePathname} from 'next/navigation';
import {useEffect,useState} from 'react';
import {api,jsonBody} from '@/lib/api';
import {paths,labels,type Data,type Row} from './types';
import type {Workspace} from './useWorkspace';
import './workflow.css';
import './compact-workspace.css';
import {Icon,type IconName} from '../ui/Icon';
export function WorkspaceFrame({w,title,children}:{w:Workspace;title:string;children:React.ReactNode}){
 const path=usePathname();
 const [collapsed,setCollapsed]=useState(false);
 useEffect(()=>{setCollapsed(localStorage.getItem('icompass:sidebar-collapsed')==='true');},[]);
 function toggleSidebar(){setCollapsed(value=>{const next=!value;localStorage.setItem('icompass:sidebar-collapsed',String(next));return next;});}
 useEffect(()=>{void api('/workflow/visit',jsonBody('POST',{path})).catch(()=>{});},[path,w.identity.identity?.workspace_id]);
 return <main className={"wf-page wf-compact"+(collapsed?" wf-sidebar-collapsed":"")}><aside className="wf-nav"><div className="wf-nav-header"><Link href="/overview" className="wf-nav-title">我的申请工作区</Link><button type="button" className="wf-nav-toggle" aria-label={collapsed?"展开侧栏":"收起侧栏"} aria-expanded={!collapsed} aria-controls="wf-desktop-navigation" onClick={toggleSidebar}>{collapsed?"›":"‹"}</button></div><nav id="wf-desktop-navigation" className="wf-desktop-modules" aria-label="工作区导航">{paths.map(([url,name])=><Link href={url} key={url} title={name} aria-label={name} aria-current={(path===url||(path==='/compare'&&url==='/shortlist')||(path==='/progress'&&url==='/workspace'))?'page':undefined}><Icon name={(({'/overview':'list','/background':'profile','/programs':'compass','/shortlist':'school','/workspace':'calendar','/writing':'file','/portal':'list','/interview':'clock','/progress':'check'} as Record<string,IconName>)[url])} size={17}/><span>{name}</span></Link>)}</nav><details className="wf-mobile-modules" key={path}><summary>功能导航 · {title}</summary><nav aria-label="手机工作区导航">{paths.map(([url,name])=><Link key={url} href={url} aria-current={(path===url||(path==='/compare'&&url==='/shortlist')||(path==='/progress'&&url==='/workspace'))?'page':undefined}>{name}</Link>)}</nav></details></aside><div className="wf-main"><header className="wf-heading"><div><span className="wf-eyebrow">我的申请 / {title}</span><h1>{title}</h1></div></header>
 {w.error&&<div className="wf-alert wf-error" role="alert">{w.error}<button onClick={()=>w.setError('')} aria-label="关闭错误">×</button></div>}

 {!w.state?<div className="wf-empty"><p>正在恢复你的工作区…</p><button className="button secondary" onClick={()=>void w.act(w.refresh,'已恢复')}>重新读取</button></div>:children}

 </div></main>;
}
export function Empty({children}:{children:React.ReactNode}){return <div className="wf-empty">{children}</div>;}
export function Panel({title,children,action}:{title:string;children:React.ReactNode;action?:React.ReactNode}){return <section className="wf-panel"><header><h2>{title}</h2>{action}</header>{children}</section>;}
export function Fields({children}:{children:React.ReactNode}){return <div className="wf-fields">{children}</div>;}
export function Chips({options,value,onChange}:{options:{id:string;label:string}[];value:string[];onChange:(v:string[])=>void}){return <div className="wf-chips">{options.map(o=><button type="button" key={o.id} aria-pressed={value.includes(o.id)} onClick={()=>onChange(value.includes(o.id)?value.filter(x=>x!==o.id):[...value,o.id])}>{o.label}</button>)}</div>;}
export function RowEditor({row,fields,w}:{row:Row;fields:{key:string;label:string;multiline?:boolean}[];w:Workspace}){const [draft,setDraft]=useState<Data>(row.data);useEffect(()=>setDraft(row.data),[row.id,row.revision]);return <form onSubmit={e=>{e.preventDefault();void w.patch(row,draft);}}><Fields>{fields.map(f=><label key={f.key}>{f.label}{f.multiline?<textarea rows={3} value={draft[f.key]??''} onChange={e=>setDraft({...draft,[f.key]:e.target.value})}/>:<input value={draft[f.key]??''} onChange={e=>setDraft({...draft,[f.key]:e.target.value})}/>}</label>)}</Fields><button className="button secondary" disabled={w.busy}>保存修改</button></form>;}
