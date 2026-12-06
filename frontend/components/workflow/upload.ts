import {api,jsonBody} from '@/lib/api';
import type {Workspace} from './useWorkspace';
import type {Row} from './types';

async function fileData(file:File){
 if(file.size>8000000)throw new Error('文件不能超过 8MB。');
 const bytes=new Uint8Array(await file.arrayBuffer());let raw='';
 for(let i=0;i<bytes.length;i+=32768)raw+=String.fromCharCode(...bytes.subarray(i,i+32768));
 return btoa(raw);
}
export async function upload(w:Workspace,file:File,purpose='resume'){
 return w.act(async()=>api<Row>('/workflow/files',jsonBody('POST',{filename:file.name,content_base64:await fileData(file),purpose})),'文件已保存');
}
