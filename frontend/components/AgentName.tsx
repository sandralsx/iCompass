"use client";
import {useLanguage} from './LanguageProvider';
export const agentNames:Record<string,string>={
 'Research Agent':'项目探索助手',
 'Selection Agent':'智能选校助手',
 'Writing Agent':'文书写作助手',
 'Application Agent':'申请管理助手',
};

export function AgentName({name}:{name:string}){
 const {locale}=useLanguage();
 const chinese=agentNames[name];
 if(locale==='en')return <span className="agent-name" translate="no"><span>{name}</span></span>;
 return chinese?<span className="agent-name"><span>{chinese}</span><small>{name}</small></span>:<>{name}</>;
}
