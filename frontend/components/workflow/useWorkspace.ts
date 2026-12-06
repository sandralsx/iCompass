"use client";
import {useCallback,useEffect,useRef,useState} from 'react';
import {api,errorMessage,getIdentity,jsonBody} from '@/lib/api';
import {useAdvising} from '../AdvisingProvider';
import type {Data,Row,Run,WorkspaceState} from './types';
import {workspaceSync} from './workspaceSync';
export function useWorkspace(){
 const identity=useAdvising();
 const workspaceId=identity.identity?.workspace_id??'';
 const currentScope=useRef(workspaceId);currentScope.current=workspaceId;
 const refreshRevision=useRef(0),signal=useRef<ReturnType<typeof workspaceSync>|null>(null);
 const [snapshot,setSnapshot]=useState<{scope:string;value:WorkspaceState}|null>(null),[error,setError]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState(0);
 const state=snapshot?.scope===workspaceId?snapshot.value:null;
 const [undo,setUndo]=useState<{row:Row;revision:number}|null>(null);
 const refresh=useCallback(async()=>{const request=++refreshRevision.current;const next=await api<WorkspaceState>('/workflow/state');if(currentScope.current===workspaceId&&request===refreshRevision.current)setSnapshot({scope:workspaceId,value:next});return next;},[workspaceId]);
 useEffect(()=>{setSnapshot(null);setError('');setNotice('');setUndo(null);void refresh().catch(e=>{if(currentScope.current===workspaceId)setError(errorMessage(e));});},[refresh,workspaceId,identity.identity?.authenticated]);
 useEffect(()=>{
  if(!workspaceId)return;
  let active=true;
  async function reload(){
   try{
    const who=await getIdentity(true);
    if(!active)return;
    if(who.workspace_id!==workspaceId||who.authenticated!==identity.identity?.authenticated){identity.reload();return;}
    await refresh();
   }catch(error){if(active)setError(errorMessage(error));}
  }
  let connected:ReturnType<typeof workspaceSync>|null=null;
  if(typeof BroadcastChannel!=='undefined')try{connected=workspaceSync(workspaceId,()=>void reload(),name=>new BroadcastChannel(name));signal.current=connected;}catch{}
  const visible=()=>{if(document.visibilityState==='visible')void reload();};
  window.addEventListener('focus',visible);document.addEventListener('visibilitychange',visible);
  return()=>{active=false;connected?.close();if(signal.current===connected)signal.current=null;window.removeEventListener('focus',visible);document.removeEventListener('visibilitychange',visible);};
 },[workspaceId,refresh,identity.reload,identity.identity?.authenticated]);
 useEffect(()=>{if(!state?.runs.some(r=>['queued','running','waiting','blocked'].includes(r.status)))return;const timer=setTimeout(()=>void refresh().catch(e=>setError(errorMessage(e))),1800);return()=>clearTimeout(timer);},[state,refresh]);
 useEffect(()=>{if(!notice)return;const timer=setTimeout(()=>setNotice(''),4500);return()=>clearTimeout(timer);},[notice]);
 async function act<T>(action:()=>Promise<T>,message=''){setBusy(v=>v+1);setError('');setUndo(null);try{const result=await action();if(currentScope.current!==workspaceId)return undefined;try{signal.current?.notify();}catch{}await refresh();if(currentScope.current!==workspaceId)return undefined;setNotice(message);return result;}catch(e){if(currentScope.current===workspaceId)setError(errorMessage(e));return undefined;}finally{setBusy(v=>v-1);}}
 async function create(kind:string,data:Data){return act(()=>api<Row>('/workflow/records',jsonBody('POST',{kind,data})),kind==='candidate'?'已加入选校表':'');}
 async function patch(row:Row,data:Data,undoable=false){const saved=await act(()=>api<Row>('/workflow/records/'+row.id,jsonBody('PATCH',{revision:row.revision,data})));if(saved&&undoable)setUndo({row,revision:saved.revision});return saved;}
 async function run(kind:string,data:Data){if(['write','contact'].includes(kind)&&!identity.identity?.authenticated){await identity.openAuth('登录后继续使用 AI，当前资料会保留。');return;}return act(()=>api<Run>('/workflow/runs',jsonBody('POST',{kind,data,request_id:crypto.randomUUID()})),'');}
 async function undoLast(){if(!undo)return;const result=await act(()=>api<Row>('/workflow/records/'+undo.row.id,jsonBody('PATCH',{revision:undo.revision,data:undo.row.data})),'已撤销本次修改');if(result)setUndo(null);}
 return {state,error,notice,busy:busy>0,refresh,act,create,patch,run,identity,setError,setNotice,undo,undoLast};
}
export type Workspace=ReturnType<typeof useWorkspace>;
