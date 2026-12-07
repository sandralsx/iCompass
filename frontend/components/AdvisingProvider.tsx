"use client";
import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { api, errorMessage, getIdentity, setIdentity, jsonBody, type Identity } from "@/lib/api";
import type { AdvisingState } from "@/lib/advising";
import type { Application, Program } from "@/lib/types";
import type { StandardUserProfile } from "@/features/standard-profile/profile";
import { languageHeaders } from "@/lib/i18n";
import { AuthDialog } from "./AuthDialog";
type Patch=Partial<Omit<AdvisingState,"ai_available">>;
type SavedWorkspace={id:string;label:string;active:boolean};
type Context={data:AdvisingState|null;identity:Identity|null;programs:Program[];applications:Application[];workspaces:SavedWorkspace[];loading:boolean;saving:boolean;error:string;message:string;update:(p:Patch)=>Promise<void>;draft:(p:StandardUserProfile)=>void;syncProfile:(p:StandardUserProfile)=>void;flush:()=>Promise<void>;refresh:()=>Promise<void>;reload:()=>void;retry:()=>Promise<void>;report:(s:string)=>void;openAuth:(reason?:string,mode?:"login"|"register")=>Promise<void>;logout:()=>Promise<void>;switchWorkspace:(id:string)=>Promise<void>};
const AdvisingContext=createContext<Context|null>(null);
export function AdvisingProvider({children}:{children:React.ReactNode}){
 const [data,setData]=useState<AdvisingState|null>(null),[identity,setIdentityState]=useState<Identity|null>(null);
 const [programs,setPrograms]=useState<Program[]>([]),[applications,setApplications]=useState<Application[]>([]),[workspaces,setWorkspaces]=useState<SavedWorkspace[]>([]);
 const [loading,setLoading]=useState(true),[saving,setSaving]=useState(false),[error,setError]=useState(""),[message,setMessage]=useState("");
 const [auth,setAuth]=useState<{reason:string;mode:"login"|"register"}|null>(null);
 const identityRef=useRef<Identity|null>(null);identityRef.current=identity;
 const queue=useRef<Promise<void>>(Promise.resolve()),timer=useRef<ReturnType<typeof setTimeout>|null>(null),pending=useRef<StandardUserProfile|null>(null),failed=useRef<Patch|null>(null);
 const refresh=useCallback(async()=>{const [p,a]=await Promise.all([api<Program[]>("/programs"),api<Application[]>("/applications")]);setPrograms(p);setApplications(a);},[]);
 const load=useCallback(async()=>{
  const who=await getIdentity(); setIdentityState(who);
  const [s,,w]=await Promise.all([api<AdvisingState>("/advising/state"),refresh(),who.authenticated?api<SavedWorkspace[]>("/auth/workspaces"):Promise.resolve([])]);
  setData(s);setWorkspaces(w);
 },[refresh]);
 const reload=useCallback(()=>{setLoading(true);setError("");void load().catch(e=>setError(errorMessage(e))).finally(()=>setLoading(false));},[load]);
 useEffect(reload,[reload]);
 function update(patch:Patch){
  setData(s=>s?{...s,...patch}:s);setSaving(true);
  const next=queue.current.catch(()=>undefined).then(async()=>{
   const outbound={...failed.current,...patch};
   const saved=await api<AdvisingState>("/advising/state",jsonBody("PATCH",outbound));
   if(patch.intention)setData(s=>s?{...s,shortlist_ids:saved.shortlist_ids}:s);
   failed.current=null;setError("");
  });
  queue.current=next;
  void next.catch(e=>{failed.current={...failed.current,...patch};setError('保存失败：'+errorMessage(e));}).finally(()=>{if(queue.current===next&&!pending.current)setSaving(false);});
  return next;
 }
 function draft(profile:StandardUserProfile){
  setData(s=>s?{...s,standard_profile:profile}:s);pending.current=profile;setSaving(true);
  if(timer.current)clearTimeout(timer.current);
  timer.current=setTimeout(()=>{const value=pending.current;pending.current=null;if(value)void update({standard_profile:value}).catch(()=>undefined);},650);
 }
 async function flush(){if(timer.current)clearTimeout(timer.current);const value=pending.current;pending.current=null;if(value)await update({standard_profile:value});await queue.current;}
 async function retry(){if(failed.current)await update(failed.current);else await flush();}
 useEffect(()=>{
  function saveOnHide(){if(document.visibilityState==='hidden'&&pending.current)void flush().catch(()=>undefined);}
  function saveOnExit(){const who=identityRef.current,value=pending.current;if(who&&value)void fetch('/api/v1/advising/state',{method:'PATCH',headers:{'Content-Type':'application/json','X-CSRF-Token':who.csrf_token,...languageHeaders()},body:JSON.stringify({standard_profile:value}),keepalive:true}).catch(()=>undefined);}
  document.addEventListener('visibilitychange',saveOnHide);window.addEventListener('pagehide',saveOnExit);
  return()=>{document.removeEventListener('visibilitychange',saveOnHide);window.removeEventListener('pagehide',saveOnExit);};
 // The handler reads refs, and does not capture the profile from the initial render.
 // eslint-disable-next-line react-hooks/exhaustive-deps
 },[]);
 async function openAuth(reason="保存到账号，下次接着规划",mode:"login"|"register"="register"){try{await flush();setAuth({reason,mode});}catch(e){setError(errorMessage(e));}}
 async function authenticated(value:Identity){setIdentity(value);setIdentityState(value);setAuth(null);setLoading(true);pending.current=null;failed.current=null;queue.current=Promise.resolve();try{await load();setMessage("");}catch(e){setError(errorMessage(e));}finally{setLoading(false);}}
 async function logout(){try{await flush();const who=await api<Identity>("/auth/logout",jsonBody("POST",{}));setIdentity(who);setIdentityState(who);setMessage("");setLoading(true);await load();}catch(e){setError(errorMessage(e));}finally{setLoading(false);}}
 async function switchWorkspace(id:string){try{await flush();await api("/auth/workspaces/"+id+"/use",jsonBody("POST",{}));setLoading(true);await getIdentity(true);await load();setMessage("已切换资料，其他草稿仍然保留。");}catch(e){setError(errorMessage(e));}finally{setLoading(false);}}
 return <AdvisingContext.Provider value={{data,identity,programs,applications,workspaces,loading,saving,error,message,update,draft,syncProfile:(profile)=>setData(s=>s?{...s,standard_profile:profile}:s),flush,refresh,reload,retry,report:setMessage,openAuth,logout,switchWorkspace}}>{children}{auth&&<AuthDialog reason={auth.reason} initialMode={auth.mode} onClose={()=>setAuth(null)} onSuccess={authenticated}/>}</AdvisingContext.Provider>;
}
export function useAdvising(){const ctx=useContext(AdvisingContext);if(!ctx)throw new Error("AdvisingProvider missing");return ctx;}
