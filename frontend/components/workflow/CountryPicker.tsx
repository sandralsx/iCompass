"use client";
import { getLocale, intlLocale } from "@/lib/i18n";
import {useEffect,useRef,useState} from 'react';
import {parseLines,type Data} from './types';
const extrasLabels:Record<string,string>={FR:'法国',JP:'日本',KR:'韩国',NZ:'新西兰',CH:'瑞士',IE:'爱尔兰',SE:'瑞典',DK:'丹麦',IT:'意大利',ES:'西班牙',PT:'葡萄牙',BR:'巴西',CN:'中国内地',TW:'中国台湾'};

function regionLabel(value:string){try{return (getLocale()==='zh-CN'?extrasLabels[value]:undefined)??(value.length===2?new Intl.DisplayNames([intlLocale()],{type:'region'}).of(value):value)??value;}catch{return value;}}
export function CountryPicker({countries,value,onChange}:{countries:Data[];value:string[];onChange:(v:string[])=>void}){
 const common=countries.filter(c=>!['OTHER','UNDECIDED','MO'].includes(c.id));
 const commonIds=new Set([...common.map(c=>c.id),'MO']);
 const other=value.filter(v=>!commonIds.has(v));
 const [showOther,setShowOther]=useState(other.length>0),[text,setText]=useState(other.map(regionLabel).join(getLocale()==='en'?', ':'，'));
 const focused=useRef(false);
 useEffect(()=>{if(!focused.current)setText(other.map(regionLabel).join(getLocale()==='en'?', ':'，'));if(other.length)setShowOther(true);},[value.join('|')]);
 function toggle(id:string){const ids=id==='HK'?['HK','MO']:[id];onChange(ids.some(v=>value.includes(v))?value.filter(v=>!ids.includes(v)):[...new Set([...value,...ids])]);}
 return <><div className="wf-chips">{common.map(c=><button type="button" key={c.id} aria-pressed={c.id==='HK'?value.includes('HK')||value.includes('MO'):value.includes(c.id)} onClick={()=>toggle(c.id)}>{c.id==='HK'?'中国香港/澳门':c.label}</button>)}<button type="button" aria-pressed={showOther} onClick={()=>{setShowOther(!showOther);if(showOther){setText('');onChange(value.filter(v=>commonIds.has(v)));}}}>其他</button></div>{showOther&&<label className="wf-other-countries">其他国家 / 地区<input value={text} placeholder="例如：法国、日本，可用逗号分隔" onFocus={()=>{focused.current=true;}} onBlur={()=>{focused.current=false;}} onChange={e=>{setText(e.target.value);onChange([...value.filter(v=>commonIds.has(v)),...parseLines(e.target.value)]);}}/></label>}</>;
}
