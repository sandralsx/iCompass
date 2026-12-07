"use client";
import {useEffect,useId,useRef,useState,type ReactNode} from 'react';
import './agent-panel.css';
import {AgentName,agentNames} from '../AgentName';
import {useLanguage} from '../LanguageProvider';

export function AgentPanel({title,action,children}:{title:string;action?:ReactNode;children:ReactNode}){
 const {locale}=useLanguage();
 const [expanded,setExpanded]=useState(false);
 const dialog=useRef<HTMLDialogElement>(null),toggle=useRef<HTMLButtonElement>(null),previouslyExpanded=useRef(false);
 const id=useId();
 const label=locale==='en'?title:agentNames[title]??title;
 useEffect(()=>{
  const node=dialog.current;
  if(!node)return;
  // Keep one mounted conversation and input in both sizes, including pending replies.
  const log=node.querySelector<HTMLElement>('[role="log"]'),scroll=log?.scrollTop??0;
  if(!expanded&&!previouslyExpanded.current)return;
  node.close();
  if(expanded){node.showModal();node.querySelector<HTMLTextAreaElement>('textarea')?.focus();}
  else{node.show();if(previouslyExpanded.current)toggle.current?.focus();}
  if(log)log.scrollTop=scroll;
  previouslyExpanded.current=expanded;
  if(!expanded)return;
  const overflow=document.body.style.overflow;
  document.body.style.overflow='hidden';
  return()=>{document.body.style.overflow=overflow;};
 },[expanded]);
 return <div className={'wf-agent-shell'+(expanded?' is-expanded':'')}>
  <dialog open ref={dialog} className={'wf-agent-dialog'+(expanded?' is-expanded':'')} role={expanded?'dialog':'region'} aria-labelledby={id} aria-modal={expanded?true:undefined} onCancel={event=>{if(event.target===event.currentTarget){event.preventDefault();setExpanded(false);}}}>
   <section className="wf-panel"><header><h2 id={id}><AgentName name={title}/></h2><div className="wf-chat-actions">{action}<button ref={toggle} type="button" className="wf-text wf-agent-expand" aria-label={locale==='en'?`${expanded?'Collapse':'Expand'} ${label} conversation`:expanded?'收起'+label+'对话窗口':'放大'+label+'对话窗口'} aria-expanded={expanded} onClick={()=>setExpanded(value=>!value)}><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><path d={expanded?'M4 9h5V4m6 0v5h5M4 15h5v5m6 0v-5h5':'M9 4H4v5m11-5h5v5M4 15v5h5m6 0h5v-5'}/></svg>{expanded?'收起':'放大'}</button></div></header><div className="wf-agent-content">{children}</div></section>
  </dialog>
 </div>;
}
