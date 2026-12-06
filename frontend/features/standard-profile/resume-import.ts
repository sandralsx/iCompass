import type {StandardUserProfile} from './profile';
import type {Data,Row} from '@/components/workflow/types';

const names:Record<string,string>={'education.university':'本科院校','education.major':'本科专业','education.gpa.value':'GPA','education.gpa.scale':'GPA 满分','education.average_score.value':'平均分','education.average_score.scale':'平均分满分','education.courses':'相关课程','language.IELTS':'IELTS 总分','language.TOEFL':'TOEFL 总分','standardized_test.GRE':'GRE 总分','standardized_test.GMAT':'GMAT 总分'};
export type ResumeChange={path:string;label:string;before:unknown;value:unknown;conflict:boolean};
function get(data:Data,path:string):any{return path.split('.').reduce((value,key)=>value?.[key],data);}
function set(data:Data,path:string,value:unknown){const keys=path.split('.');let target=data;for(const key of keys.slice(0,-1)){if(target[key]==null)target[key]={};target=target[key];}target[keys.at(-1)!]=value;}
function meaningful(value:unknown){return value!==null&&value!==undefined&&value!==''&&(!Array.isArray(value)||value.length>0);}

export function prepareResumeProfile(base:StandardUserProfile,fields:Data[]){
 const profile=structuredClone(base),byPath=new Map<string,ResumeChange>();
 for(const field of fields){
  const path=String(field.path);if(!Object.hasOwn(names,path)||!meaningful(field.value))continue;
  let value=structuredClone(field.value);
  if(path==='education.courses'){
   if(typeof value==='string'){try{value=JSON.parse(value);}catch{value=value.split('\n');}}
   if(!Array.isArray(value)||value.some((item:unknown)=>typeof item!=='string'))continue;
   value=value.map((item:string)=>item.trim()).filter(Boolean);
  }else if(/\.(value|scale|IELTS|TOEFL|GRE|GMAT)$/.test(path)){
   if(!['string','number'].includes(typeof value)||(typeof value==='string'&&!value.trim()))continue;
   value=Number(value);if(!Number.isFinite(value))continue;
  }else{if(typeof value!=='string')continue;value=value.trim();}
  if(!meaningful(value))continue;
  const before=get(base,path);set(profile,path,value);
  if(/^(language|standardized_test)\.(IELTS|TOEFL|GRE|GMAT)$/.test(path))set(profile,path+'_status','has_value');
  byPath.set(path,{path,label:names[path],before,value,conflict:meaningful(before)&&JSON.stringify(before)!==JSON.stringify(value)});
 }
 return {profile,changes:[...byPath.values()]};
}

export function prepareResumeExperiences(existing:Row[],incoming:Data[]){
 const key=(data:Data)=>[data.title,data.organization].map(value=>String(value??'').trim().toLowerCase()).join('\u0000');
 const updates=new Map<string,{id?:string;revision?:number;kind:string;data:Data}>();
 for(const source of incoming){
  if(!String(source.title??'').trim())continue;
  const prior=existing.find(row=>key(row.data)===key(source)),draft=updates.get(key(source));
  const clean=Object.fromEntries(Object.entries(source).filter(([,value])=>meaningful(value)));
  const data:Data={...(draft?.data??prior?.data??{}),...structuredClone(clean),confirmed:true};
  if(prior)data.uses=prior.data.uses??[];
  updates.set(key(source),{...(prior?{id:prior.id,revision:prior.revision}:{}),kind:'experience',data});
 }
 return [...updates.values()];
}
