const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {runInNewContext} = require('node:vm');
const ts = require('typescript');

function load(file, dependencies = {}) {
  const source = readFileSync(join(__dirname, '..', file), 'utf8');
  const {outputText} = ts.transpileModule(source, {compilerOptions: {
    module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX,
  }});
  const exports = {};
  runInNewContext(outputText, {exports, require: name => dependencies[name] ?? require(name)});
  return exports;
}
const profileModule = load('features/standard-profile/profile.ts');
const empty = () => structuredClone(profileModule.EMPTY_STANDARD_PROFILE);
function complete() {
  const p = empty();
  p.education = {...p.education, university: 'Test University', major: 'Computer Science', gpa: {value: 3.5, scale: 4}};
  p.language.IELTS_status = p.language.TOEFL_status = 'none';
  p.standardized_test.GRE_status = p.standardized_test.GMAT_status = 'unknown';
  for (const key of Object.keys(p.materials)) p.materials[key] = key === 'confirmed_recommenders' ? 0 : 'not_prepared';
  return p;
}
function render(data, authenticated) {
  const calls = [];
  const ctx = {data, identity: {authenticated}, loading: false,
    flush: async () => {calls.push('flush');}, update: async () => {calls.push('update');}};
  const {HomeStage} = load('components/HomeStage.tsx', {
    react: {useRef: () => ({current: null}), useState: initial => [initial, () => {}]},
    'next/navigation': {useRouter: () => ({push: path => calls.push(path)})},
    './AdvisingProvider': {useAdvising: () => ctx},
    '@/features/standard-profile/profile': profileModule,
    './AgentName': {AgentName: () => null}, './ui/Icon': {Icon: () => null},
    'next/image': () => null, 'next/link': () => null,
  });
  function buttons(node) {
    if (!node || typeof node !== 'object') return [];
    if (Array.isArray(node)) return node.flatMap(buttons);
    return [...(node.props?.className === 'landing-primary' ? [node] : []), ...buttons(node.props?.children)];
  }
  return {buttons: buttons(HomeStage()), calls, ctx};
}
for (const authenticated of [false, true]) {
  for (const [name, profile, profile_status, profile_started, ready] of [
    ['empty', empty(), 'not_started', false, false],
    ['partly filled', {...empty(), education: {...empty().education, university: 'Test University'}}, 'not_started', true, false],
    ['skipped', empty(), 'skipped', true, false],
    ['stale completion flag', empty(), 'completed', true, false],
    ['saved complete profile without legacy completion flag', complete(), 'not_started', true, true],
    ['completed', complete(), 'completed', true, true],
  ]) test(`${authenticated ? 'account' : 'guest'}: ${name} controls both landing buttons and destinations`, async () => {
    for (const index of [0, 1]) {
      const view = render({standard_profile: profile, profile_status, profile_started}, authenticated);
      assert.equal(view.buttons.length, 2);
      const button = view.buttons[index];
      assert.equal(button.props.children[0], ready ? '继续规划' : '开始规划');
      await button.props.onClick();
      await new Promise(resolve => setImmediate(resolve));
      assert.deepEqual(view.calls, ready ? ['flush', '/overview'] : ['flush', 'update', '/background']);
    }
  });
}
test('missing workspace disables both landing buttons', () => {
  assert.ok(render(null, true).buttons.every(button => button.props.disabled));
});
test('failed draft save prevents navigation', async () => {
  const view = render({standard_profile: empty()}, true);
  view.ctx.flush = async () => {throw new Error('Save failed');};
  view.buttons[0].props.onClick();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(view.calls, []);
});
