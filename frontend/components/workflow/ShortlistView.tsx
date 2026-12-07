"use client";
import {useEffect,useRef,useState} from 'react';
import Link from 'next/link';
import {api,jsonBody} from '@/lib/api';
import type {Workspace} from './useWorkspace';
import {recordOf,findRow,type Row,type Data} from './types';
import {ChatPanel} from './ChatPanel';
import {ProgramDetail} from './ProgramCard';
import {comparisonColumns,comparisonValue} from './programComparison';
import {demoProgram,demoProgramNames} from '@/lib/demoPrograms';
import {getLocale} from '@/lib/i18n';

function Fact({w,program,name,detail,loading,failed}:{w:Workspace;program:Row;name:string;detail?:Data;loading:boolean;failed:boolean}){
 const value=comparisonValue(program.data,name,detail,w.state!.catalog.countries);value.text=value.text.replace(/待确认/g,'').trim();
 if(name==='official_url'){
  const demo=demoProgram(program.data.university,program.data.title);
  const href=demo?.officialProgramUrl||value.text||demo?.universityUrl;
  return href?<a href={href} target="_blank" rel="noopener noreferrer">{demo?.officialProgramUrl||value.text?'官网 ↗':getLocale()==='en'?'University website ↗':'学校官网 ↗'}</a>:null;
 }
 return <><div className="wf-selection-value" translate={value.text&&demoProgram(program.data.university,program.data.title)?'no':undefined}>{value.text==='待确认'?'':value.text||(loading?'正在读取…':failed?'资料未能读取':'')}</div>{value.source&&<a className="wf-selection-source" href={value.source} target="_blank" rel="noopener noreferrer">参考来源 ↗</a>}</>;
}
export function ShortlistView({w}:{w:Workspace}){
 const [researchTarget,setResearchTarget]=useState<Row|null>(null);
 const [selected,setSelected]=useState<Row|null>(null),[zoom,setZoom]=useState(100),[query,setQuery]=useState(''),[dragged,setDragged]=useState<string|null>(null),[full,setFull]=useState(false);
 const [references,setReferences]=useState<{scope:string;values:Record<string,Data>;failed:string[]}>({scope:'',values:{},failed:[]}),[retry,setRetry]=useState(0);
 const scope=w.identity.identity?.workspace_id??'';
 const columnWidth=(width:number)=>width*zoom/100+'px';
 const sheet=useRef<HTMLDivElement>(null);
 const candidates=recordOf(w.state,'candidate').filter(c=>c.data.status!=='excluded').sort((a,b)=>(a.data.rank||100000)-(b.data.rank||100000)||a.created_at.localeCompare(b.created_at));
 const visible=candidates.filter(c=>{const p=findRow(w.state,c.data.program_id);return p&&(!query.trim()||[p.data.title,p.data.university].join(' ').toLowerCase().includes(query.trim().toLowerCase()));});
 const detailIds=[...new Set(candidates.map(c=>findRow(w.state,c.data.program_id)?.data.reference_data?.detail_id).filter((id):id is string=>typeof id==='string'))].sort().join('|');
 useEffect(()=>{
  let active=true;
  setReferences({scope,values:{},failed:[]});
  const ids=detailIds?detailIds.split('|'):[];
  // Bound parallel reads; reference details stay outside the workspace snapshot.
  async function load(){
   let next=0;
   async function worker(){while(active&&next<ids.length){const id=ids[next++];try{const result=await api<{detail:Data}>('/workflow/catalog/references/'+encodeURIComponent(id));if(active)setReferences(current=>({...current,values:{...current.values,[id]:result.detail}}));}catch{if(active)setReferences(current=>({...current,failed:[...current.failed,id]}));}}}
   await Promise.all(Array.from({length:Math.min(4,ids.length)},worker));
  }
  void load();return()=>{active=false;};
 },[scope,detailIds,retry]);
 async function move(id:string,target:string){const ids=candidates.map(c=>c.id),from=ids.indexOf(id),to=ids.indexOf(target);if(from<0||to<0||from===to)return;ids.splice(from,1);ids.splice(to,0,id);await w.act(()=>api('/workflow/selection/order',jsonBody('POST',{candidate_ids:ids})), '');}
 return <>
 <div className="wf-discovery-layout wf-explore-with-advisor"><div className="wf-discovery-main">
 <div className="wf-selection-toolbar"><div><span>{candidates.length} 个项目</span><span>勾选“申请”即加入申请规划</span></div><div className="wf-actions"><Link className="button secondary" href="/programs">＋ 添加项目</Link></div></div>

 <div ref={sheet} className={'wf-selection-sheet '+(full?'is-expanded':'')} onKeyDown={e=>{if(e.key==='Escape')setFull(false);}}>
 <div className="wf-selection-controls"><label><span className="wf-visually-hidden">搜索选校表</span><input type="search" value={query} onChange={e=>setQuery(e.target.value)} placeholder="搜索学校或项目"/></label><label className="wf-selection-zoom">显示比例<select value={zoom} onChange={e=>setZoom(Number(e.target.value))}>{[75,85,100,115,125].map(v=><option value={v} key={v}>{v}%</option>)}</select></label><button className="wf-text" onClick={()=>setFull(!full)}>{full?'收起大表':'展开大表'}</button></div>
 <div className="wf-selection-scroll" tabIndex={0} role="region" aria-label="选校比较表，可左右和上下滚动">
 <table className="wf-selection-table" style={{'--sheet-font':14*zoom/100+'px','--sheet-width':190*zoom/100+'px'} as React.CSSProperties}><caption className="wf-visually-hidden">选校项目比较。可拖动项目行或使用上下按钮调整顺序。</caption><thead><tr><th className="wf-selection-project">学校 / 项目</th><th>申请</th>{comparisonColumns.map(c=><th key={c.key} style={{width:columnWidth(c.width),minWidth:columnWidth(c.width),maxWidth:columnWidth(c.width)}}>{c.label}</th>)}<th>我的备注</th></tr></thead><tbody>{visible.map((candidate,index)=>{
 const program=findRow(w.state,candidate.data.program_id)!;
 const applying=recordOf(w.state,'application').some(a=>a.data.program_id===program.id&&!a.data.archived&&a.data.intake_id==candidate.data.intake_id);
 const detailId=program.data.reference_data?.detail_id,detail=references.scope===scope?references.values[detailId]:undefined,failed=references.scope===scope&&references.failed.includes(detailId),loading=!!detailId&&!detail&&!failed;
 const shown=demoProgramNames(program.data.university,program.data.title);
 return <tr key={candidate.id} onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();if(dragged)void move(dragged,candidate.id);setDragged(null);}}><th scope="row" className="wf-selection-project"><span translate="no">{shown.university}</span><button translate="no" className="wf-selection-title" onClick={()=>{setResearchTarget(program);setSelected(program);}}>{shown.title}</button><div className="wf-selection-row-tools"><button type="button" className="wf-selection-remove" disabled={w.busy} aria-label={"移出选校表："+program.data.title} title="移出选校表" onClick={()=>void w.act(()=>api("/workflow/selection/"+candidate.id+"/remove",jsonBody("POST",{})),"")}>×</button><div className="wf-selection-reorder"><button draggable={!query.trim()} onDragStart={e=>{e.dataTransfer.setData('text/plain',candidate.id);setDragged(candidate.id);}} onDragEnd={()=>setDragged(null)} className="wf-drag-handle" aria-label={'拖动排序：'+program.data.title} title="拖动调整顺序">⠿</button><button className="wf-text" disabled={w.busy||index===0||!!query.trim()} aria-label={'上移：'+program.data.title} onClick={()=>void move(candidate.id,visible[index-1].id)}>↑</button><button className="wf-text" disabled={w.busy||index===visible.length-1||!!query.trim()} aria-label={'下移：'+program.data.title} onClick={()=>void move(candidate.id,visible[index+1].id)}>↓</button></div></div></th><td><input type="checkbox" aria-label={'申请：'+program.data.title} checked={applying} disabled={w.busy} onChange={e=>void w.act(()=>api('/workflow/selection/'+candidate.id+'/apply',jsonBody('POST',{selected:e.target.checked})), '')}/></td>{comparisonColumns.map(c=><td key={c.key} style={{width:columnWidth(c.width),minWidth:columnWidth(c.width),maxWidth:columnWidth(c.width)}}><Fact w={w} program={program} name={c.key} detail={detail} loading={loading} failed={failed}/></td>)}<td><textarea aria-label={'备注：'+program.data.title} defaultValue={candidate.data.notes} rows={2} onBlur={e=>{if(e.target.value!==candidate.data.notes)void w.patch(candidate,{notes:e.target.value});}}/></td></tr>;
 })}</tbody></table>
 {!visible.length&&<div className="wf-selection-empty"><h2>{candidates.length?'没有匹配的项目':'还没有选校项目'}</h2><p>在探索页或顾问推荐中点击“加入选校表”，项目就会出现在这里。</p><Link href="/programs" className="button secondary">去探索项目</Link></div>}
 </div>{references.scope===scope&&references.failed.length>0&&<p className="wf-selection-hint" role="alert">部分项目资料未能读取。<button className="wf-text" onClick={()=>setRetry(v=>v+1)}>重新读取</button></p>}<p className="wf-selection-hint">横向滚动查看全部字段；拖动或用 ↑ ↓ 排列项目。</p></div>
 </div><aside className="wf-explore-rail" aria-label="智能选校助手 Selection Agent"><div className="wf-planning-chat"><ChatPanel w={w} scope={researchTarget?{type:"program",id:researchTarget.id}:{type:"shortlist"}} heading="Selection Agent"/></div></aside></div>
 {selected&&<ProgramDetail w={w} program={selected} onClose={()=>setSelected(null)}/>}
 </>;
}
export function CompareView({w}:{w:Workspace}){return <ShortlistView w={w}/>;}
