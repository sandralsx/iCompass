import {getLocale} from "@/lib/i18n";
import type {Data,Row} from './types';
import {resumeExperienceChange} from './resumeImport';

export function ResumeImportPreview({row,existing,selected,onToggle,fieldNames}:{row:Row;existing:{data:Data}[];selected:number[];onToggle:(index:number)=>void;fieldNames:Record<string,string>}){
 const entries=(row.data.experiences??[]).map((data:Data,index:number)=>({data,index,change:resumeExperienceChange(existing,data)}));
 const groups=[['new','新增经历'],['updated','已有经历补充或更新'],['unchanged','已存在的经历']] as const;
 return <>
  <p role="status">识别到 {row.data.fields.length} 项基础信息、{entries.length} 段经历。当前选择导入 {selected.length} 段经历。</p>
  <p className="bg-muted">请逐项核对是否有遗漏或重复。经历标题不同可能指同一段经历，请取消不需要导入的条目。</p>
  {groups.map(([kind,title])=>{const items=entries.filter((entry:{change:string})=>entry.change===kind);return items.length>0&&<section key={kind} aria-label={title}>
   <h3>{title} · {items.length} 段</h3>
   <ul className="bg-conflicts">{items.map(({data,index}:{data:Data;index:number})=><li key={index}>
    <label><input type="checkbox" checked={selected.includes(index)} onChange={()=>onToggle(index)}/>{data.title}</label>
    <span>{[data.organization,data.role,[data.start,data.end].filter(Boolean).join(' — ')].filter(Boolean).join(' · ')}</span>
    <p>{data.description||data.contribution||'经历细节待补充'}</p>
   </li>)}</ul>
  </section>;})}
  {row.data.fields.length>0&&<details><summary>查看识别出的基础信息 · {row.data.fields.length} 项</summary><ul className="bg-conflicts">{row.data.fields.map((field:Data,index:number)=><li key={index}><strong>{fieldNames[field.path]??field.path}</strong><span>{Array.isArray(field.value)?field.value.join('、'):String(field.value??'未提供')}</span>{field.source?.quote&&<small>原文：{field.source.quote}</small>}</li>)}</ul></details>}
  {entries.length===0&&<p className="wf-warning" role="status">本次未识别出可导入的独立经历，不代表简历没有经历。请展开原文，核对是否漏读项目、实习或工作内容。</p>}
  <details><summary>查看文件提取原文，核对是否漏读</summary><p className="bg-muted">这是本地从文件提取的文字。若这里缺少某段内容，后续模型也无法读取它。</p>{(row.data.pages??[]).map((page:Data,index:number)=><section key={index}><h4>{page.page?(getLocale()==='en'?'Page '+page.page:'第 '+page.page+' 页'):page.location||'文档文字'}</h4><div className="wf-prose">{page.text||'本页没有提取到文字'}</div></section>)}</details>
 </>;
}
