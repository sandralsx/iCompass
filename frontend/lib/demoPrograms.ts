import entries from './demo-programs.json';
import {getLocale} from './i18n';

export const demoColumns = ['location','academic','language','tests','duration','tuition','deadlines','intakes','materials','interview','career','curriculum'] as const;
const demoLabels = {"location": ["City", "城市"], "academic": ["Academic requirements", "学历与专业要求"], "language": ["English proficiency", "语言成绩"], "tests": ["GRE / GMAT", "GRE / GMAT"], "duration": ["Duration and format", "学制与授课方式"], "tuition": ["Tuition and fees", "学费与申请费"], "deadlines": ["Application deadline", "申请截止日期"], "intakes": ["Intake", "入学时间"], "materials": ["Application materials", "申请材料"], "interview": ["Interview", "面试要求"], "career": ["Career paths", "就业方向"], "curriculum": ["Curriculum", "课程与培养方向"]} as const;
export function demoLabel(key: keyof typeof demoLabels){ return demoLabels[key][getLocale()==='en' ? 0 : 1]; }
const normalize=(value:unknown)=>String(value??'').normalize('NFKC').trim().replace(/\s+/g,' ').toLowerCase();
const byName=new Map(entries.map(entry=>[normalize(entry.university)+'|'+normalize(entry.title),entry] as const));
const byAlias=new Map(entries.flatMap(entry=>(entry.aliases??[]).map(alias=>[normalize(entry.university)+'|'+normalize(alias),entry] as const)));
export function demoProgram(university:unknown,title:unknown){
 const key=normalize(university)+'|'+normalize(title);
 return byName.get(key)??byAlias.get(key);
}
export function demoProgramNames(university:string,title:string){
 const demo=demoProgram(university,title);
 if((!demo?.usComputerDemo&&!demo?.usFinanceDemo)||getLocale()==='en')return {university,title};
 return {university:demo.universityZh??university,title:demo.titleZh??title};
}
export function demoValue(university:unknown,title:unknown,key:string){
 const entry=demoProgram(university,title);
 if(!entry)return '';
 const values=entry[getLocale()];
 return values[key as keyof typeof values]??'';
}
