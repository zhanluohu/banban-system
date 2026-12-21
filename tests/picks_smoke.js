// 冒烟: 用真实 run_all_result.json 的 daily_picks 跑 renderPicks, 验证面板真的出内容
const fs = require('fs');
const htmlPath = process.argv[2];
const jsonPath = process.argv[3];
const html = fs.readFileSync(htmlPath, 'utf8');
const m = html.match(/<script>([\s\S]*?)<\/script>/);
if (!m) { console.error('no script block'); process.exit(2); }

const store = {};
const mkEl = () => ({ innerHTML: '', style: {}, textContent: '', className: '' });
global.document = {
  getElementById: (id) => (store[id] = store[id] || mkEl()),
  querySelector: () => null,
  querySelectorAll: () => [],
  createElement: () => mkEl(),
  addEventListener: () => {},
  body: mkEl(),
};
global.window = { addEventListener: () => {}, location: { hash: '' }, matchMedia: () => ({ matches: false }) };
global.location = { hash: '', href: '', search: '', reload: () => {} };
global.history = { replaceState: () => {}, pushState: () => {} };
global.navigator = { userAgent: 'node' };
global.fetch = () => Promise.reject(new Error('no net'));

let api;
try {
  api = new Function(m[1] + '\nreturn {render:renderPicks};')();
} catch (e) {
  console.error('EVAL_FAIL: ' + e.message);
  process.exit(3);
}

const data = JSON.parse(fs.readFileSync(jsonPath, 'utf8'));
const dp = data.daily_picks;
if (!dp || !(dp.rows || []).length) { console.error('run_all_result.json 缺 daily_picks.rows'); process.exit(4); }

store['picks'] = mkEl();
api.render(dp);
const out = store['picks'].innerHTML;
const shown = store['picks'].style.display;
const first = dp.rows[0];

const checks = [
  ['面板可见', shown === 'block' && out.length > 300],
  ['有标题', out.includes('每日买入清单')],
  ['有早盘窗口', out.includes('09:30-10:20')],
  ['有尾盘窗口', out.includes('14:35-14:53')],
  ['有六维-题材', out.includes('题材')],
  ['有六维-资金', out.includes('资金')],
  ['有六维-公司质地', out.includes('公司质地')],
  ['有六维-估值安全线', out.includes('估值与安全线')],
  ['有买入价区间', out.includes(String(first.entry.a.low))],
  ['有目标/止损', out.includes('目标') && out.includes('止损')],
  ['有免责', out.includes('不是承诺') || out.includes('无条件走')],
  ['只数=5上限', (dp.rows || []).length <= 5],
];
let fail = 0;
for (const [name, ok] of checks) {
  if (!ok) { console.error('FAIL ' + name); fail++; } else { console.log('ok ' + name); }
}
process.exit(fail ? 1 : 0);
