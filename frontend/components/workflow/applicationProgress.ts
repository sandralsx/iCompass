import type {Data,Row} from './types';

const trackingKeys=['draft_status','recommendations_received','recommendations_required','result','decision'] as const;
export function applicationProgressPatch(row:Row,key:string,value:unknown):Data{
 if(key==='notes')return {notes:String(value)};
 if(key==='status')return {status:value,tracking:{...row.data.tracking,status_source:'用户记录'}};
 if(!trackingKeys.some(k=>k===key))throw new Error('这个字段不是个人进度记录。');
 const tracking={...row.data.tracking,[key]:value,status_source:'用户记录'};
 const required=tracking.recommendations_required??null,received=tracking.recommendations_received??0;
 for(const count of [required,received])if(count!==null&&(!Number.isInteger(count)||count<0||count>20))throw new Error('推荐信数量应为 0–20 的整数。');
 if(required!==null&&received>required)throw new Error('已收推荐信数量不能超过所需数量。');
 return {tracking};
}
