const {test}=require('node:test');
const assert=require('node:assert/strict');
const entries=require('../lib/demo-programs.json');

test('computer and finance search-page examples have complete bilingual demo fields',()=>{
 const required=['location','academic','language','tests','duration','tuition','deadlines','intakes','materials','interview','career','curriculum'];
 assert.equal(entries.length,62);
 for(const entry of entries){
  assert.ok(entry.university&&entry.title&&entry.country);
  for(const locale of ['en','zh-CN'])for(const key of required){
   assert.ok(entry[locale][key]?.trim(),`${entry.title}: ${locale}.${key}`);
  }
 }
 const names=new Set(entries.map(entry=>`${entry.university} / ${entry.title}`));
 assert.equal(names.size,entries.length);
});

test('illustrative profiles have realistic example values and matching locales',()=>{
 for(const entry of entries){
  assert.match(entry.universityUrl,/^https:\/\/[a-z.]+\/$/);
  assert.ok([1,2,3].includes(entry.recommendations));
  for(const key of ['language','duration','tuition','deadlines','materials']){
   const tokens=text=>text.match(/\d[\d,.]*/g).map(x=>x.replace(/[,.]$/,'')).filter(Boolean).sort();
   if(!entry.en[key].match(/\d/)||!entry['zh-CN'][key].match(/\d/))continue;
   const english=tokens(entry.en[key]);
   const chinese=tokens(entry['zh-CN'][key]);
   if(key!=='deadlines')assert.deepEqual(english,chinese,entry.title+' '+key);
   assert.doesNotMatch(entry.en[key],/[\u3400-\u9fff]/);
   assert.match(entry['zh-CN'][key],/[\u3400-\u9fff]/);
  }
 }
 assert.ok(new Set(entries.map(e=>e.en.tuition)).size>=20);
});

test('20 US Computer profiles have localized identities and retain specialized records',()=>{
 const selected=entries.filter(entry=>entry.usComputerDemo);
 assert.equal(selected.length,20);
 assert.equal(selected.filter(e=>e.title.includes('Cornell Tech')).length,1);
 const alias='Master of Science in Computer Science (MSCS)';
 assert.equal(selected.filter(e=>e.aliases.includes(alias)).length,1);
 for(const entry of selected){
  assert.equal(entry.country,'US');
  assert.match(entry.titleZh,/[\u3400-\u9fff]/);
  assert.match(entry.universityZh,/[\u3400-\u9fff]/);
  for(const value of Object.values(entry.en))assert.doesNotMatch(value,/[\u3400-\u9fff]/);
 }
});

test('20 Finance profiles distinguish confirmed information from planning values',()=>{
 const rows=entries.filter(e=>e.usFinanceDemo);
 assert.equal(rows.length,20);
 for(const e of rows){
  assert.match(e.officialProgramUrl,/^https:\/\//);
  assert.ok(e.titleZh&&e.universityZh);
  assert.doesNotMatch(Object.values(e.en).join(' '),/[\u3400-\u9fff]/);
  for(const l of ['en','zh-CN'])assert.doesNotMatch(Object.values(e[l]).join(' '),/Illustrative demo|Demo deadline|演示截止/);
 }
 assert.match(rows.find(e=>e.university==='Massachusetts Institute of Technology').en.tuition,/96,884/);
 assert.match(rows.find(e=>e.title.includes('Shanghai')).en.intakes,/Summer 2027 entry only/);
});

test('Finance replacements provide concrete bilingual values and separate language and test policies',()=>{
 for(const row of entries.filter(e=>e.usFinanceDemo)){
  assert.match(row.languagePolicyUrl,/^https:/);
  assert.match(row.testPolicyUrl,/^https:/);
  assert.doesNotMatch(Object.values(row.en).join(' '),/Prepare TOEFL|verify score thresholds|Keep time for|confirm current charges|January–March/i);
  for(const key of ['language','interview','materials','deadlines','tuition','intakes']) assert.match(row['zh-CN'][key],/[\u3400-\u9fff]/);
 }
});
