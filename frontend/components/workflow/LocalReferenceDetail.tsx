"use client";
import {useEffect,useState} from 'react';
import {api,errorMessage} from '@/lib/api';
import {display,type Data} from './types';
import {groupText,readable} from './programComparison';

const headings:Record<string,string>={university:'所属院校',introduction:'项目简介',objectives:'培养目标',academic_requirements:'申请要求',gpa_requirements:'GPA 要求',language_requirements:'语言要求',application_cycles:'申请时间',curriculum:'课程设置',application_materials:'申请材料',advisor_analysis:'顾问解析'};
function Content({group,name}:{group:Data|Data[];name:string}){
 if(Array.isArray(group))return <>{group.map((item,i)=><Content key={i} group={item} name={name}/>)}</>;
 if(group.fields?.length)return <dl className="wf-reference-fields">{group.fields.map((field:Data,i:number)=><div key={i}><dt>{field.label}：</dt><dd>{readable(display(field.value))}</dd></div>)}</dl>;
 if(group.courses)return <><p className="wf-small">{group.courses.length} 门课程</p>{group.courses.map((course:Data,i:number)=><p key={i}>{[course.name_zh,course.name,course.category].filter(Boolean).join(' · ')}</p>)}</>;
 const text=groupText(group);
 if(!text||String(text).includes('{{'))return <p className="wf-small">{name==='gpa_requirements'?'该栏目依赖本科院校条件，当前没有可直接采用的统一 GPA 要求。':'该栏目尚无可展示的完整内容。'}</p>;
 return <div className="wf-prose">{readable(text)}</div>;
}

export function LocalReferenceDetail({id}:{id:string}){
 const [result,setResult]=useState<{detail:Data;university_detail:Data|null}|null>(null),[error,setError]=useState(''),[retry,setRetry]=useState(0);
 useEffect(()=>{let active=true;setResult(null);setError('');void api<{detail:Data;university_detail:Data|null}>('/workflow/catalog/references/'+encodeURIComponent(id)).then(value=>{if(active)setResult(value);}).catch(e=>{if(active)setError(errorMessage(e));});return()=>{active=false;};},[id,retry]);
 if(error)return <p role="alert">{error} <button className="wf-text" onClick={()=>setRetry(v=>v+1)}>重新读取</button></p>;
 if(!result)return <p role="status" aria-busy="true">正在读取本地项目资料…</p>;
 const detail=result.detail;
 const schoolIntro=(result.university_detail?.groups?.university??[]).find((group:Data)=>group.name?.trim()==='学校简介');
 return <section aria-label="项目资料">
 <div className="wf-fact-rows">{Object.entries(headings).filter(([key])=>detail.groups?.[key]).map(([key,label])=><section key={key}><h3>{label}</h3><div className="wf-fact-value">{key==='curriculum'?<details><summary>查看课程与分类</summary><Content group={detail.groups[key]} name={key}/></details>:<Content group={detail.groups[key]} name={key}/>}</div></section>)}
 <section><h3>学校简介</h3><div className="wf-fact-value">{schoolIntro?<Content group={schoolIntro} name="university"/>:<p className="wf-small">暂无学校简介。</p>}</div></section></div>
 </section>;
}
