const {test} = require('node:test');
const assert = require('node:assert/strict');
const {isBlankNewExperience, normalizeResumeField, resumeFieldConflict} = require('../../.tmp/background-editor-tests/resumeImport.js');
const cases = require('../../backend/tests/fixtures/resume_field_equivalence.json');

for (const [index, sample] of cases.entries()) {
  test(`resume field comparison ${index + 1}: ${sample.path}`, () => {
    assert.equal(resumeFieldConflict(sample.path, sample.current, sample.incoming), sample.conflict);
  });
}
test('import normalizes numeric and course display values', () => {
  assert.equal(normalizeResumeField('education.gpa.scale', '4.0'), 4);
  assert.equal(normalizeResumeField('language.TOEFL', '106'), 106);
  assert.deepEqual(normalizeResumeField('education.courses', 'Java，C++\n数据结构'), ['Java', 'C++', '数据结构']);
});
test('a blank new experience does not block other edits', () => {
  const data = {title:' ', organization:'', description:'\n', type:'project', confirmed:true, uses:['advisor','writing']};
  assert.equal(isBlankNewExperience({data}), true);
  assert.equal(isBlankNewExperience({id:'saved', data}), false);
  assert.equal(isBlankNewExperience({data:{...data, description:'Built a prototype'}}), false);
  assert.equal(isBlankNewExperience({data:{...data, title:'Research'}}), false);
  assert.equal(isBlankNewExperience({data:{...data, source:{file_id:'resume'}}}), false);
});
