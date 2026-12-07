const test = require('node:test');
const assert = require('node:assert/strict');
const {translate} = require('../../.tmp/i18n-tests/i18n.js');
const english = require('../lib/i18n/en.json');

test('all interface phrases have an English translation', () => {
  assert.ok(Object.keys(english).length >= 1480);
  for (const [source, result] of Object.entries(english)) {
    assert.equal(/[\u3400-\u9fff]/.test(result), false, source);
    assert.equal(translate(source, 'en'), result, source);
    assert.equal(translate(source, 'zh-CN'), source, source);
  }
});
test('dynamic messages retain user supplied names and exact source text', () => {
  assert.equal(translate('已将 中国香港·申请记录 设为目标，并生成准备清单。', 'en'),
    'Set 中国香港·申请记录 as a target and generated a preparation checklist.');
  assert.equal(translate('已填入 4 项背景信息，并保存 2 段经历。请继续核对，其余信息可手动补充。', 'en'),
    'Filled 4 profile fields and saved 2 experiences. Please review them and add any remaining information manually.');
});
test('mixed counters and standalone punctuation render in English', () => {
  assert.equal(translate('3 个项目 · 2 个国家 / 地区', 'en'), '3 programs · 2 countries / regions');
  assert.equal(translate('。', 'en'), '.');
  assert.equal(translate('English', 'en'), 'English');
});
