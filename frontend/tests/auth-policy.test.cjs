const {test}=require('node:test');
const assert=require('node:assert/strict');
const {passwordLongEnough}=require('../../.tmp/auth-policy-tests/auth-policy.js');
for(const [name,password,valid] of [
  ['five characters','12345',false],
  ['six characters','abc123',true],
  ['legacy password','TestPassword123',true],
  ['three Unicode code points','😀😀😀',false],
  ['six Unicode code points','😀😀😀😀😀😀',true],
]) test(name,()=>assert.equal(passwordLongEnough(password),valid));
