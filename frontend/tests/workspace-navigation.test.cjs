const {test}=require('node:test');
const assert=require('node:assert/strict');
const {recentWorkspaceWork,writingDocumentId,hasExplorationHistory,materialReadiness}=require('../../.tmp/workspace-ui-tests/workspaceNavigation.js');
const row=(id,kind,data={},at='2026-10-22T10:00:00Z')=>({id,kind,data,created_at:at,updated_at:at,revision:1});
const state=(records={},runs=[])=>({records,runs});

test('fresh workspaces have no invented recent work or search results',()=>{
  assert.equal(recentWorkspaceWork(state()),null);
  assert.equal(hasExplorationHistory(state()),false);
  assert.equal(recentWorkspaceWork(state({journey:[row('journey','journey',{last_activity_path:'/programs'})]})),null);
});
test('a writing visit resumes the exact document rather than the newest one',()=>{
  const documents=[row('sop','document',{title:'SOP 初稿'}),row('cv','document',{title:'CV'},'2026-10-22T12:00:00Z')];
  const result=recentWorkspaceWork(state({document:documents,journey:[row('journey','journey',{last_activity_path:'/writing',last_activity_at:'2026-10-22T13:00:00Z',last_document_id:'sop'})]}));
  assert.equal(result.title,'继续准备 SOP 初稿');
  assert.equal(result.href,'/writing?document=sop');
});
test('exploration activity has a valid continuation link',()=>{
  const result=recentWorkspaceWork(state({journey:[row('journey','journey',{last_activity_path:'/programs',last_activity_at:'2026-10-22T13:00:00Z'})]}));
  assert.equal(result.href,'/programs');
});
test('older workspaces resume actual saved work',()=>{
  const s=state({document:[row('sop','document',{title:'Saved SOP'})]});
  assert.equal(recentWorkspaceWork(s).href,'/writing?document=sop');
});
test('document links accept only IDs in the current workspace',()=>{
  const docs=[row('owned','document',{title:'Owned'})];
  assert.equal(writingDocumentId(docs,'other-user-doc','other-user-doc'),'owned');
  assert.equal(writingDocumentId([], 'other-user-doc'), '');
});
test('public directory contents alone do not activate exploration',()=>{
  assert.equal(hasExplorationHistory(state({program:[row('catalog-public','program',{title:'Public MSc'})]})),false);
});
test('exploration history stays in the current workspace',()=>{
  const a=state({journey:[row('journey','journey',{explore_mode:'catalog'})]});
  assert.equal(hasExplorationHistory(a),true);
  assert.equal(hasExplorationHistory(state()),false);
});
test('a previous explicit discovery is recognized',()=>{
  assert.equal(hasExplorationHistory(state({},[{kind:'discover'}])),true);
});
test('saved Agent search results activate only their own workspace',()=>{
  assert.equal(hasExplorationHistory(state({recommendation:[row('result','recommendation',{items:[{title:'A result'}]})]})),true);
  assert.equal(hasExplorationHistory(state()),false);
});
test('material counts exclude items explicitly marked not applicable',()=>{
  assert.deepEqual(materialReadiness({cv_status:'prepared',transcript_status:'prepared',portfolio_status:'not_applicable'}),{prepared:2,total:4});
});
test('unknown material status is not presented as prepared',()=>{
  assert.deepEqual(materialReadiness({}),{prepared:0,total:5});
});
