const {test}=require('node:test');
const assert=require('node:assert/strict');
const {applicationProgressPatch}=require('../../.tmp/progress-ui-tests/applicationProgress.js');
const {workspaceSync}=require('../../.tmp/progress-ui-tests/workspaceSync.js');
const row={data:{status:'preparing',notes:'旧备注',tracking:{draft_status:'preparing',result:'pending',decision:'undecided',recommendations_required:3,recommendations_received:1,completed_requirements:['cv'],selected_document_ids:['sop'],portal_url:'https://example.com/apply'}}};

test('changing preparation preserves documents, materials and other progress dimensions',()=>{
 const patch=applicationProgressPatch(row,'draft_status','ready');
 assert.equal(patch.tracking.draft_status,'ready');
 assert.equal(patch.tracking.result,'pending');
 assert.deepEqual(patch.tracking.selected_document_ids,['sop']);
 assert.deepEqual(patch.tracking.completed_requirements,['cv']);
 assert.equal(patch.tracking.portal_url,'https://example.com/apply');
 assert.equal(row.data.tracking.draft_status,'preparing');
});
test('submission and school result are independent and recorded by the user',()=>{
 const patch=applicationProgressPatch(row,'status','submitted');
 assert.equal(patch.status,'submitted');
 assert.equal(patch.tracking.result,'pending');
 assert.equal(patch.tracking.status_source,'用户记录');
 const offer=applicationProgressPatch(row,'result','offer');
 assert.equal(offer.status,undefined);
 assert.equal(offer.tracking.result,'offer');
});
test('personal decisions and notes are editable without touching official facts',()=>{
 assert.equal(applicationProgressPatch(row,'decision','lean_accept').tracking.decision,'lean_accept');
 assert.deepEqual(applicationProgressPatch(row,'notes','需要核对奖学金'),{notes:'需要核对奖学金'});
 assert.throws(()=>applicationProgressPatch(row,'tuition','new fee'),/不是个人进度记录/);
 assert.throws(()=>applicationProgressPatch(row,'deadlines','new date'),/不是个人进度记录/);
});
test('receipt counts retain unknown required count and reject impossible values',()=>{
 assert.equal(applicationProgressPatch(row,'recommendations_required',null).tracking.recommendations_required,null);
 assert.equal(applicationProgressPatch(row,'recommendations_received',2).tracking.recommendations_received,2);
 assert.throws(()=>applicationProgressPatch(row,'recommendations_received',4),/不能超过/);
 for(const value of [-1,2.5,21,NaN])assert.throws(()=>applicationProgressPatch(row,'recommendations_received',value),/整数/);
});
function bus(){
 const channels=[];
 return name=>{const channel={name,onmessage:null,messages:[],postMessage(data){this.messages.push(data);for(const other of channels)if(other!==this&&other.name===this.name)other.onmessage?.({data});},close(){channels.splice(channels.indexOf(this),1);}};channels.push(channel);return channel;};
}
test('saved work signals refresh the other view in the same workspace',()=>{
 const create=bus();let workspaceRefresh=0,overviewRefresh=0;
 const workspace=workspaceSync('a',()=>workspaceRefresh++,create);
 const overview=workspaceSync('a',()=>overviewRefresh++,create);
 workspace.notify();assert.equal(overviewRefresh,1);assert.equal(workspaceRefresh,0);
 overview.notify();assert.equal(workspaceRefresh,1);
 workspace.close();overview.close();
});
test('other workspaces are isolated and closed views stop listening',()=>{
 const create=bus();let same=0,other=0;
 const first=workspaceSync('a',()=>{},create);
 const second=workspaceSync('a',()=>same++,create);
 const third=workspaceSync('b',()=>other++,create);
 first.notify();assert.equal(same,1);assert.equal(other,0);
 second.close();first.notify();assert.equal(same,1);
 first.close();third.close();
});
