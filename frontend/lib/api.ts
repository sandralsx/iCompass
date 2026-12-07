import { languageHeaders, translate } from './i18n';
export type Identity = { authenticated: boolean; email: string | null; workspace_id: string; csrf_token: string };
let identityPromise: Promise<Identity> | null = null;
let identityValue: Identity | null = null;
export function setIdentity(value: Identity) { identityValue = value; identityPromise = Promise.resolve(value); }
async function readResponse<T>(response: Response): Promise<T> {
 if (!response.ok) { let message = "请求未完成，请重试。"; try { const d = await response.json(); if(typeof d.detail === "string")message=d.detail; else if(Array.isArray(d.detail))message=d.detail.map((x:{msg:string})=>x.msg).join(" "); } catch {} throw new Error(translate(message)); }
 return response.json() as Promise<T>;
}
export function getIdentity(force = false): Promise<Identity> {
 if(force){identityPromise=null;identityValue=null;}
 if(!identityPromise)identityPromise=(async()=>{
  let value = await readResponse<Identity>(await fetch("/api/v1/auth/session",{cache:"no-store",headers:languageHeaders()}));
  if(typeof window !== "undefined" && window.location.hash.startsWith("#restore=")){
   const code=decodeURIComponent(window.location.hash.slice(9));
   window.history.replaceState(null,"",window.location.pathname);
   value=await readResponse<Identity>(await fetch("/api/v1/auth/restore-local",{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":value.csrf_token,...languageHeaders()},body:JSON.stringify({code})}));
  }
  identityValue=value;return value;
 })().catch(e=>{identityPromise=null;throw e;});
 return identityPromise;
}
export async function api<T>(path:string,init?:RequestInit):Promise<T>{
 const identity=identityValue??await getIdentity();
 const unsafe=init?.method&&!['GET','HEAD','OPTIONS'].includes(init.method.toUpperCase());
 const response=await fetch('/api/v1'+path,{...init,keepalive:path==="/advising/state"&&!!unsafe?true:init?.keepalive,headers:{'Content-Type':'application/json',...languageHeaders(),...(unsafe?{'X-CSRF-Token':identity.csrf_token}:{}),...init?.headers},cache:'no-store'});
 return readResponse<T>(response);
}
export const jsonBody=(method:string,payload:unknown):RequestInit=>({method,body:JSON.stringify(payload)});
export const errorMessage=(error:unknown)=>translate(error instanceof Error?error.message:'出现问题，请重试。');
