// 冒烟: 用真实 run_all_result.json 的 tomorrow_plan 跑 renderTomorrow, 验证面板真的出内容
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
  api = new Function(m[1] + '\nreturn {render:renderTomorrow};')();
} catch (e) {
  console.error('EVAL_FAIL: ' + e.message);
  process.exit(3);
}

const data = JSON.parse(fs.readFileSync(jsonPath, 'utf8'));
const tp = data.tomorrow_plan;
if (!tp) { console.error('run_all_result.json 缺 tomorrow_plan'); process.exit(4); }

store['tomorrow'] = mkEl();
api.render(tp);
const out = store['tomorrow'].innerHTML;
const shown = store['tomorrow'].style.display;

const first = (tp.auction_pool || [])[0] || {};
const checks = [
  ['面板可见', shown === '' && out.length > 200],
  ['有标题', out.includes('明日作战计划')],
  ['有stance与仓位', out.includes(String(tp.pos_cap_pct)) && out.includes(tp.stance || '')],
  ['竞价池标题', out.includes('竞价追板池')],
  ['冲二板池标题', out.includes('冲二板池')],
  ['低波动池标题', out.includes('低波动池')],
  ['触发区间有数字', !first.code || out.includes(String(first.trigger_low))],
  ['含免责', out.includes('无法保证') || out.includes('不是荐股')],
  ['检查清单', out.includes('检查清单')],
  ['空数据隐藏', (() => {
      store['tomorrow'] = mkEl();
      api.render({});
      return store['tomorrow'].style.display === 'none' && store['tomorrow'].innerHTML === '';
    })()],
];
let bad = 0;
for (const [name, ok] of checks) { if (!ok) { bad++; console.log('FAIL ' + name); } else console.log('ok ' + name); }
process.exit(bad ? 1 : 0);
