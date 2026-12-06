"use client";
import {useEffect,useId,useRef,type ReactNode} from 'react';
import {findRow,type Row,type WorkspaceState,type Data} from './types';
export function WorkspaceDialog({title,children,onClose,busy=false}:{title:string;children:ReactNode;onClose:()=>void;busy?:boolean}){
 const ref=useRef<HTMLDialogElement>(null),id=useId();
 useEffect(()=>{const el=ref.current,previous=document.activeElement as HTMLElement|null;el?.showModal();el?.querySelector<HTMLElement>('input:not(:disabled),textarea,select:not(:disabled)')?.focus();return()=>{el?.close();previous?.focus();};},[]);
 return <dialog className="wf-explore-dialog" ref={ref} aria-labelledby={id} onClose={()=>{if(!ref.current?.open)onClose();}} onCancel={e=>{if(busy)e.preventDefault();}}><header><h2 id={id}>{title}</h2><button className="wf-explore-close" type="button" aria-label="关闭窗口" disabled={busy} onClick={()=>ref.current?.close()}>×</button></header>{children}</dialog>;
}
export const draftLabels:Record<string,string>={not_started:'未开始',preparing:'整理中',needs_input:'待补充',ready:'已备齐 · 待门户填写'};
export const resultLabels:Record<string,string>={pending:'待公布',offer:'Offer',waitlist:'Waitlist',rejected:'Rejected'};
export const decisionLabels:Record<string,string>={undecided:'未决定',lean_accept:'倾向接受',lean_decline:'倾向拒绝',accepted:'已自行接受',declined:'已自行拒绝'};
export function tracking(row:Row):Data{return {draft_status:'not_started',portal_url:'',deadline:'',recommendations_required:null,recommendations_received:0,result:'pending',decision:'undecided',status_source:'用户记录',checked_fields:[],selected_document_ids:[],...row.data.tracking};}
export function applicationName(s:WorkspaceState|null,row:Row){const p=findRow(s,row.data.program_id);return [p?.data.university,p?.data.title].filter(Boolean).join(' · ')||'申请项目';}
export function downloadText(name:string,content:string,type='text/plain;charset=utf-8'){const url=URL.createObjectURL(new Blob([content],{type})),a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
export function csvCell(value:unknown){let s=String(value??'');if(/^[=+\-@\t\r]/.test(s))s="'"+s;return '"'+s.replaceAll('"','""')+'"';}
