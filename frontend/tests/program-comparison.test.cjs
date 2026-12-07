const {test}=require('node:test');
const assert=require('node:assert/strict');
const {comparisonColumns,comparisonValue,groupText}=require('../../.tmp/program-ui-tests/components/workflow/programComparison.js');
const {sendOnEnter}=require('../../.tmp/program-ui-tests/components/workflow/chatKeyboard.js');
const program={country:'HK',reference_data:{source_url:'https://example.com/reference',fields:{duration:'1年'}}};
const detail={groups:{introduction:{fields:[{label:'项目学费',value:'460000港币/年'},{label:'面试形式',value:'真人群面'}]},academic_requirements:[{text:'需要相关学士学位<br>可能需要补修课程'}],gpa_requirements:{text:'GPA {{score}}'},language_requirements:{exams:[{test:'托福（新版）',scores:[{label:'总分',value:'4.5',year:2027,applies_to:'2026年1月后考试'}]}]},application_cycles:{intakes:[{label:'2027 秋季',rounds:[{label:'Round 1',date:'2026-12-15',timezone:'HKT'}]}]},curriculum:{courses:[{name_zh:'金融',name:'Finance',category:'核心'}]}}};
test('hard requirements precede combined curriculum information',()=>{
 const keys=comparisonColumns.map(c=>c.key);
 assert.ok(keys.indexOf('academic')<keys.indexOf('curriculum'));
 assert.ok(keys.indexOf('language')<keys.indexOf('curriculum'));
 assert.ok(keys.indexOf('deadlines')<keys.indexOf('curriculum'));
 assert.equal(keys.includes('credits'),false);
});
test('new reference fields supply fees, interviews and curriculum',()=>{
 assert.equal(comparisonValue(program,'tuition',detail).text,'460000港币/年');
 assert.equal(comparisonValue(program,'interview',detail).text,'真人群面');
 assert.match(comparisonValue(program,'curriculum',detail).text,/金融 · Finance · 核心/);
 assert.equal(comparisonValue(program,'tuition',detail).source,'https://example.com/reference');
});
test('legacy rows retain existing known facts without requiring detail',()=>{
 assert.equal(comparisonValue(program,'duration').text,'1年');
 assert.equal(comparisonValue(program,'location',undefined,[{id:'HK',label:'中国香港'}]).text,'中国香港');
 assert.equal(comparisonValue({},'language').text,'');
});
test('manual checked facts take precedence over reference facts',()=>{
 const data={...program,manual_checks:{tuition:{value:'人工核对费用'}}};
 assert.equal(comparisonValue(data,'tuition',detail).text,'人工核对费用');
 assert.equal(comparisonValue(data,'tuition',detail).source,undefined);
});
test('conditional GPA template is not presented as a requirement',()=>{
 const value=comparisonValue(program,'academic',detail).text;
 assert.equal(value,'需要相关学士学位\n可能需要补修课程');
 assert.equal(value.includes('{{'),false);
});
test('exam versions, cycle and applicability are preserved',()=>{
 assert.match(comparisonValue(program,'language',detail).text,/托福（新版） 2027（2026年1月后考试） · 总分：4.5/);
 assert.match(comparisonValue(program,'deadlines',detail).text,/2027 秋季 · Round 1 · 2026-12-15 · HKT/);
});
test('structured data does not render raw HTML',()=>{
 assert.equal(groupText({text:'学位<br>背景要求'}),'学位\n背景要求');
});
test('GRE and GMAT are separated from language exams',()=>{
 const d={groups:{language_requirements:{exams:[{key:'gre',test:'GRE',scores:[{label:'总分',value:320}]},{key:'ielts',test:'IELTS',scores:[{label:'总分',value:7}]}]}}};
 assert.equal(comparisonValue(program,'tests',d).text,'GRE · 总分：320');
 assert.equal(comparisonValue(program,'language',d).text,'IELTS · 总分：7');
});
test('unstructured GRE policy preserves the original optional wording',()=>{
 const d={groups:{academic_requirements:[{text:'需要学士学位<br>不强制要求GMAT/GRE，但良好成绩将有助于申请'}]}};
 assert.equal(comparisonValue(program,'tests',d).text,'不强制要求GMAT/GRE，但良好成绩将有助于申请');
});
test('a third-party source is not labelled as the official website',()=>{
 const data={...program,official_url:program.reference_data.source_url,catalog_info:{verification:'third_party'}};
 assert.equal(comparisonValue(data,'official_url').text,'');
});
function key(overrides={}){let prevented=false,sent=0;const event={key:'Enter',shiftKey:false,ctrlKey:false,altKey:false,metaKey:false,repeat:false,nativeEvent:{isComposing:false},preventDefault(){prevented=true},...overrides};return {event,run(blocked=false){sendOnEnter(event,blocked,()=>sent++);return {prevented,sent}}};}
test('Enter sends once and suppresses a newline',()=>assert.deepEqual(key().run(),{prevented:true,sent:1}));
test('Shift Enter preserves a newline',()=>assert.deepEqual(key({shiftKey:true}).run(),{prevented:false,sent:0}));
test('Chinese IME confirmation does not send',()=>{
 assert.deepEqual(key({nativeEvent:{isComposing:true}}).run(),{prevented:false,sent:0});
 assert.deepEqual(key({nativeEvent:{keyCode:229}}).run(),{prevented:false,sent:0});
});
test('busy, empty or repeated Enter does not send',()=>{
 assert.deepEqual(key().run(true),{prevented:true,sent:0});
 assert.deepEqual(key({repeat:true}).run(),{prevented:true,sent:0});
});
