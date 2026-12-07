"use client";
import {useEffect,useId,useRef,useState} from 'react';
import {api,jsonBody,errorMessage} from '@/lib/api';
import type {Workspace} from './useWorkspace';
import {recordOf,type Row,type Data} from './types';
import {PreferencesForm} from './PreferencesForm';
import {CompactPreferences} from './CompactPreferences';
import {WorkspaceDialog as ExploreDialog} from './WorkspaceTools';
import {ChatPanel} from './ChatPanel';
import {ProgramDetail} from './ProgramCard';
import {demoProgram,demoProgramNames} from '@/lib/demoPrograms';
import {hasExplorationHistory} from './workspaceNavigation';
type CatalogResult={total:number;ranking_edition:number|null;reference_more?:boolean;programs:(Row&{ranking?:{rank:number;display:string;edition:number}|null})[];coverage:{programs:number;universities:number;coverage:string;reference_programs?:number;reference_universities?:number;reference_import?:Data}};
export function ExploreView({w}:{w:Workspace}){
 const formId=useId();
 const savedQuery=String(recordOf(w.state,'journey')[0]?.data.explore_query??'');
 const [query,setQuery]=useState(savedQuery),[appliedQuery,setAppliedQuery]=useState(savedQuery),[activated,setActivated]=useState(false),[selected,setSelected]=useState<Row|null>(null);
 const [dialog,setDialog]=useState<'preferences'|null>(null);
 const [visibleCount,setVisibleCount]=useState(10),[sort,setSort]=useState('qs');
 const [catalog,setCatalog]=useState<CatalogResult|null>(null),[catalogError,setCatalogError]=useState(''),[loading,setLoading]=useState(false),[loadingMore,setLoadingMore]=useState(false);
 const [starting,setStarting]=useState(false),[reload,setReload]=useState(0);
 const request=useRef(0);
 const pref=recordOf(w.state,'preferences')[0],candidates=recordOf(w.state,'candidate').filter(r=>r.data.status!=='excluded');
 const active=activated||hasExplorationHistory(w.state!);
 const catalogUrl='/workflow/catalog/programs?q='+encodeURIComponent(appliedQuery)+'&sort='+sort+'&reference_limit=40';
 useEffect(()=>{
  const revision=++request.current;
  setCatalog(null);setVisibleCount(10);setLoadingMore(false);setCatalogError('');
  if(!active){setLoading(false);return;}
  setLoading(true);
  void api<CatalogResult>(catalogUrl).then(result=>{if(request.current===revision)setCatalog(result);}).catch(error=>{if(request.current===revision)setCatalogError(errorMessage(error));}).finally(()=>{if(request.current===revision)setLoading(false);});
  return()=>{request.current++;};
 },[active,pref.revision,reload,catalogUrl]);
 const programs=catalog?.programs??[];
 async function browseCatalog(){
  setStarting(true);
  try{
   const recorded=await w.act(()=>api('/workflow/visit',jsonBody('POST',{path:'/programs',explore_mode:'catalog',explore_query:query.trim()})));
   if(!recorded)return;
   setAppliedQuery(query.trim());setActivated(true);setReload(v=>v+1);
  }finally{setStarting(false);}
 }
 async function showMore(){
  if(!catalog||loadingMore)return;
  if(visibleCount<programs.length){setVisibleCount(v=>v+10);return;}
  const revision=request.current;setLoadingMore(true);setCatalogError('');
  try{
   const next=await api<CatalogResult>(catalogUrl+'&offset='+programs.length);
   if(request.current===revision){setCatalog({...next,programs:[...programs,...next.programs]});setVisibleCount(v=>v+10);}
  }catch(error){if(request.current===revision)setCatalogError(errorMessage(error));}
  finally{if(request.current===revision)setLoadingMore(false);}
 }
 async function ensureProgram(program:Row){
  if(!program.id.startsWith('catalog-'))return program;
  return w.act(()=>api<Row>('/workflow/catalog/programs/'+program.id+'/open',jsonBody('POST',{})),'');
 }
 async function openProgram(program:Row){
  // Viewing demo details is read-only; only shortlist actions attach a record.
  const demo=demoProgram(program.data.university,program.data.title);
  if(demo?.usComputerDemo||demo?.usFinanceDemo){setSelected(program);return;}
  const opened=await ensureProgram(program);if(opened)setSelected(opened);
 }
 async function addCandidate(program:Row){
  const owned=recordOf(w.state,'program').find(p=>p.id===program.id||p.data.official_url.replace(/\/$/,'')===program.data.official_url.replace(/\/$/,'')||(p.data.reference_data?.source_url&&p.data.reference_data.source_url===program.data.reference_data?.source_url));
  const candidate=candidates.find(c=>c.data.program_id===(owned?.id??program.id));
  if(candidate){await w.act(()=>api('/workflow/selection/'+candidate.id+'/remove',jsonBody('POST',{})),'');return;}
  const opened=owned??await ensureProgram(program);if(opened)await w.create('candidate',{program_id:opened.id,status:'candidate',reason:'',tags:[],notes:'',rank:0});
 }
 return <>
  <div className="wf-explore-filters"><CompactPreferences w={w} formId={formId} searching={starting||loading} onAdvanced={()=>setDialog('preferences')} onFind={browseCatalog}/></div>
  <div className="wf-discovery-layout wf-explore-with-advisor"><div className="wf-discovery-main">
  <section className="wf-explore-browser" aria-labelledby="wf-projects-title">
   <header className="wf-browser-heading"><div><h2 id="wf-projects-title">探索项目</h2>{active&&!loading&&catalog&&<span>{catalog.total} 个符合当前条件</span>}</div><label className="wf-browser-sort">排序<select aria-label="项目排序" value={sort} onChange={e=>setSort(e.target.value)}><option value="qs">QS 排名</option><option value="usnews">US News 排名</option></select></label></header>
   <form className="wf-browser-search" onSubmit={e=>{e.preventDefault();void browseCatalog();}}><label><span className="wf-visually-hidden">搜索学校或项目</span><input type="search" maxLength={300} value={query} onChange={e=>setQuery(e.target.value)} placeholder="学校或项目关键词"/></label><button className="button secondary" disabled={w.busy||starting||loading}>搜索</button></form>
   {!active&&<div className="wf-browser-empty"><h3>开始探索你的项目</h3><p>选择偏好后查找项目，或输入学校、项目关键词进行搜索。</p></div>}
   {catalogError&&<p className="wf-browser-status is-error" role="alert">{catalogError}<button type="button" className="wf-text" onClick={()=>setReload(v=>v+1)}>重新加载项目库</button></p>}
   {loading&&!catalog&&<p className="wf-browser-status" role="status">正在读取项目库…</p>}
   <div className="wf-browser-list" aria-label="项目列表">{programs.slice(0,visibleCount).map(program=>{
    const own=recordOf(w.state,'program').find(p=>p.id===program.id||p.data.official_url.replace(/\/$/,'')===program.data.official_url.replace(/\/$/,'')||(p.data.reference_data?.source_url&&p.data.reference_data.source_url===program.data.reference_data?.source_url));
    const candidate=candidates.find(r=>r.data.program_id===(own?.id??program.id));
    const country=w.state!.catalog.countries.find((c:Data)=>c.id===program.data.country)?.label??(program.data.country||'未提供地区');
    const info=program.data.catalog_info;
    const shown=demoProgramNames(program.data.university,program.data.title);
    return <article className="wf-browser-row" key={program.id}>
     <div className="wf-browser-row-copy"><p translate="no" className="wf-browser-school">{shown.university}</p><h3><button translate="no" onClick={()=>void openProgram(program)}>{shown.title}</button></h3><p className="wf-browser-meta">{country}{program.ranking&&<span> · {sort==='qs'?'QS':'US News'} {program.ranking.display}</span>}</p>{info?.verification!=='third_party'&&<p className="wf-program-provenance"><a href={program.data.official_url} target="_blank" rel="noopener noreferrer">项目官网 ↗</a></p>}
     </div><div className="wf-browser-row-actions"><button className="wf-text" onClick={()=>void openProgram(program)}>查看详情 ↗</button><button className="button secondary" disabled={w.busy} aria-pressed={!!candidate} title={candidate?"点击移出选校表":"加入选校表"} onClick={()=>void addCandidate(program)} aria-label={(candidate?'已加入选校表：':'加入选校表：')+program.data.title}>{candidate?'已加入选校表 · 取消':'加入选校表'}</button></div>
    </article>;
   })}{active&&!loading&&!programs.length&&!catalogError&&<div className="wf-browser-empty"><h3>项目库中暂未找到匹配项目</h3><p>调整筛选条件或关键词后重新查找，也可以向右侧项目探索助手咨询。</p></div>}</div>
   {active&&catalog&&<footer className="wf-browser-footer"><span>显示 {Math.min(visibleCount,programs.length)} / {catalog.total} 个结果</span>{(programs.length>visibleCount||catalog.reference_more)&&<button className="wf-text" disabled={loadingMore} onClick={()=>void showMore()}>{loadingMore?'正在加载…':'显示更多 ↓'}</button>}</footer>}
  </section>
  </div><aside className="wf-explore-rail" aria-label="项目探索助手 Research Agent"><div id="application-advisor" className="wf-planning-chat"><ChatPanel w={w} heading="Research Agent"/></div></aside></div>
  {dialog==='preferences'&&<ExploreDialog title="我的申请意向" onClose={()=>setDialog(null)}><PreferencesForm w={w} onSaved={()=>{w.setNotice('申请意向已更新');setDialog(null);}}/></ExploreDialog>}
  {selected&&<ProgramDetail w={w} program={selected} onClose={()=>setSelected(null)}/>}
 </>;
}
