import {display,type Data} from './types';
import {demoProgram,demoValue} from '../../lib/demoPrograms';
import {getLocale} from '../../lib/i18n';

export const comparisonColumns=[
 {key:'location',label:'国家 / 地区',width:125},
 {key:'academic',label:'学历 / GPA / 专业要求',width:270},
 {key:'language',label:'语言要求',width:245},
 {key:'tests',label:'GRE / GMAT',width:190},
 {key:'duration',label:'学制与授课方式',width:170},
 {key:'tuition',label:'学费与其他费用',width:235},
 {key:'deadlines',label:'申请时间 / 截止日期',width:270},
 {key:'intakes',label:'入学时间',width:155},
 {key:'materials',label:'申请材料',width:260},
 {key:'interview',label:'面试要求',width:190},
 {key:'official_url',label:'项目官网',width:100},
 {key:'career',label:'就业方向',width:235},
 {key:'curriculum',label:'课程与培养方向',width:320},
] as const;

export function readable(value:unknown):string{
 return String(value??'').replace(/<br\s*\/?\s*>/gi,'\n').replace(/<\/(?:p|div|li|h[1-6])\s*>/gi,'\n').replace(/<[^>]*>/g,'').replace(/&nbsp;/gi,' ').replace(/&amp;/gi,'&').replace(/&quot;/gi,'"').trim();
}
function joined(values:(string|undefined)[]){return [...new Set(values.filter((v):v is string=>!!v?.trim()))].join('\n');}
export function groupText(group:Data|Data[]|undefined):string{
 if(!group)return '';
 if(Array.isArray(group))return joined(group.map(groupText));
 if(group.fields?.length)return joined(group.fields.map((f:Data)=>f.value==null?'':`${f.label}：${readable(display(f.value))}`));
 if(group.exams?.length)return joined(group.exams.map((exam:Data)=>{
  const scores=exam.scores??[];
  if(scores.length)return joined(scores.map((s:Data)=>`${exam.test??exam.key}${s.year?' '+s.year:''}${s.applies_to?'（'+s.applies_to+'）':''} · ${s.label??s.key??'总分'}：${s.value}`));
  return joined((exam.segments??[]).map((s:Data)=>`${exam.test??exam.key}${s.year?' '+s.year:''}${s.segment_desc?'（'+s.segment_desc+'）':''}：${s.total??'待确认'}${Object.keys(s.sub??{}).length?'；'+Object.entries(s.sub).map(([k,v])=>k+' '+v).join('，'):''}`));
 }));
 if(group.intakes?.length)return joined(group.intakes.map((intake:Data)=>{
  const label=intake.label??[intake.year,intake.enroll_time??intake.enroll_time_origin].filter(Boolean).join(' ');
  return joined((intake.rounds??[]).map((r:Data)=>[label,r.batch_label,r.label??r.time_type,r.date??r.time,r.timezone,r.applies_to].filter(Boolean).join(' · ')))||label;
 }));
 if(group.courses?.length)return joined(group.courses.map((c:Data)=>[c.name_zh??c.cname,c.name??c.ename,c.category??c.course_type_format].filter(Boolean).join(' · ')));
 const text=readable(group.text||group.full_text||'');
 return text.includes('{{')?'':text;
}

export function comparisonValue(program:Data,key:string,detail?:Data,countries:Data[]=[]){
 const illustrative=demoValue(program.university,program.title,key);
 if(illustrative){
  const demo=demoProgram(program.university,program.title);
  const region=key==='location'&&(demo?.usComputerDemo||demo?.usFinanceDemo)?(getLocale()==='en'?(demo.regionEn??'United States'):(demo.regionZh??'美国'))+' · ':'';
  return {text:region+illustrative,source:undefined};
 }
 const reference=program.reference_data??{},groups=detail?.groups??{};
 const facts:Data={};
 for(const field of groups.introduction?.fields??[])facts[String(field.label).trim()]=field.value;
 let fromReference=false;
 const field=(name:string,label?:string)=>{
  const value=program.manual_checks?.[name]?.value??program.fields?.[name]?.value??program[name];
  if(value!=null&&value!=='')return readable(display(value));
  const fallback=reference.fields?.[name]??(label?facts[label]:undefined);
  if(fallback==null||fallback==='')return '';
  fromReference=true;return readable(display(fallback));
 };
 const group=(name:string)=>{const text=groupText(groups[name]);if(text)fromReference=true;return text;};
 const rawFact=(label:string)=>{if(facts[label]==null)return '';fromReference=true;return readable(display(facts[label]));};
 const labelled=(name:string,label:string)=>{const value=field(name);return value?label+'：'+value:'';};
 let text='';
 switch(key){
  case 'location':text=joined([countries.find(c=>c.id===program.country)?.label??program.country,program.city,program.campus]);break;
  case 'academic':text=joined([field('academic')||group('academic_requirements'),group('gpa_requirements'),labelled('prerequisites','先修课程'),labelled('location_eligibility','身份 / 校区条件')]);break;
  case 'language':{
   const requirements=groups.language_requirements;
   const exams=requirements?.exams?.filter((e:Data)=>!/gre|gmat/i.test(e.key??e.test??''));
   text=field('language')||(exams?groupText({exams}):group('language_requirements'));
   if(!field('language')&&text)fromReference=true;
   break;
  }
  case 'tests':{
   text=field('standardized_tests')||rawFact('GRE/GMAT')||rawFact('GRE / GMAT');
   const exams=groups.language_requirements?.exams?.filter((e:Data)=>/gre|gmat/i.test(e.key??e.test??''));
   if(!text&&exams?.length){text=groupText({exams});fromReference=true;}
   if(!text){text=groupText(groups.academic_requirements).split('\n').filter(line=>/GRE|GMAT/i.test(line)).join('\n');if(text)fromReference=true;}
   break;
  }
  case 'duration':text=joined([field('duration','项目时长'),field('study_mode','授课方式'),field('attendance')]);break;
  case 'tuition':text=joined([field('tuition','项目学费'),labelled('application_fee','申请费'),labelled('other_costs','其他费用')]);break;
  case 'deadlines':text=field('deadlines')||group('application_cycles');break;
  case 'intakes':text=field('intakes','入学时间');break;
  case 'materials':text=joined([field('documents')||group('application_materials'),labelled('transcripts','成绩单'),labelled('credential_evaluation','成绩认证'),labelled('recommendations','推荐信')]);break;
  case 'interview':text=field('interview','面试形式');break;
  case 'official_url':text=program.official_url??facts['项目官网']??'';if(text===reference.source_url&&program.catalog_info?.verification==='third_party')text='';break;
  case 'career':text=joined([rawFact('就业方向'),rawFact('岗位分布')]);break;
  case 'curriculum':text=joined([field('overview')||rawFact('专业方向'),labelled('credits','学分'),field('core_courses')||group('curriculum'),field('electives'),labelled('capstone','毕业项目'),labelled('thesis','研究论文'),labelled('internship','实习实践'),field('learning_outcomes')||group('objectives')]);break;
 }
 return {text,source:fromReference?reference.source_url:undefined};
}
