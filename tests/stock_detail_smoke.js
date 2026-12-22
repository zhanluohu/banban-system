// 冒烟: 抽出页面 <script> 后, 用最小 DOM stub 跑 _renderStockDetail / _renderTradePlan
const fs = require('fs');
const path = process.argv[2];
const html = fs.readFileSync(path, 'utf8');
const m = html.match(/<script>([\s\S]*?)<\/script>/);
if (!m) { console.error('no script block'); process.exit(2); }
const code = m[1];

// 最小 DOM / 环境 stub
const el = { innerHTML: '', style: {}, textContent: '', className: '', appendChild() {}, addEventListener() {} };
global.document = {
  getElementById: () => null,
  querySelector: () => null,
  querySelectorAll: () => [],
  createElement: () => ({ ...el }),
  addEventListener: () => {},
  body: { ...el },
};
global.window = { addEventListener: () => {}, location: { hash: '' }, matchMedia: () => ({ matches: false }) };
global.location = { hash: '', href: '', search: '', reload: () => {} };
global.history = { replaceState: () => {}, pushState: () => {} };
global.setTimeout = setTimeout;
global.matchMedia = () => ({ matches: false });
global.localStorage = { getItem: () => null, setItem: () => {} };
global.fetch = () => Promise.reject(new Error('no net'));
global.navigator = { userAgent: 'node' };

let out;
try {
  out = new Function(code + '\nreturn {detail:_renderStockDetail, plan:_renderTradePlan, row:renderRow, s3:renderS3Preview};')();
} catch (e) {
  console.error('EVAL_FAIL: ' + e.message);
  process.exit(3);
}

const full = {
  code: '600000', name: '测试', lb: 2, amp: 6.3,
  buy_reason: '2连板强票 · 小盘≤50亿 · 封板坚决',
  sell_plan: { sell_day: 'D+3', stop_loss_pct: -7, target_gain_pct: { d1: 5, d3: 12, d5: 18 }, sell_rule: 'r', lessons_ref: '#63', target_basis: 'atr14', hist_target_gain_pct: { d1: 2, d3: 7, d5: 9 }, hist_sell_day: 'D+3' },
  price_plan: { ref_price: 10, stop_price: 9.3, target_price: { d1: 10.5, d3: 11.2, d5: 11.8 },
                hold_days: 3, hold_natural_days: 4, ref_basis: 'D0 收盘价', atr_pct: 6.3, basis: 'atr14', verdict: '2板 · ✅ 有共振 · ✅ 封单充足 · 持 D+3 · 目标 12% / 止损 -7%' },
  sector_resonance: { industry: '软件开发', zt_in_same_sector: 3, resonance_level: '✅ 有共振' },
  capital_flow: { seal_amount_wan: 20000, seal_pct_of_mv: 2.4, seal_level: '✅ 封单充足', turnover_rate_pct: 8.5, zbc: 0 },
  entry_plan: { entry_price_est: 10.1, fill_prob: '≈70%' },
  trade_viability: { exit_d1_prob: '42%', exit_d3_prob: '68%', exit_d5_prob: '58%' },
  risk: { risk_grade: 'mid', d1_down7_prob: 9.5, sample_n: 44 },
  suggest_pos_pct: 10,
};
const empty = { code: '000001', name: '空' };

const d1 = out.detail(full), d2 = out.detail(empty);
const p1 = out.plan(full), p2 = out.plan(empty);
const rNullScore = out.row({ code: '600001', name: '空分', score: null }, 0, 's5');
const rUndefScore = out.row({ code: '600001', name: '无分' }, 0, 's11');
const rLegacyTo = out.row({ code: '600001', name: '旧换手', hs: 7.5, vol_ratio: 2.1, lb: 2, score: 80 }, 0, 's11');
const rNewTo = out.row({ code: '600001', name: '新换手', to: 6.5, hs: 7.5, score: 80 }, 0, 's11');
const rLegacyS11 = out.row({ code: '600001', name: '旧s11', lb: 2.4, hs: 6.1, mv: 70.7, score: 70 }, 0, 's11');
const s3Null = out.s3({ status: 'confirmed', confirmed_count: 1, rows: [{ code: '600001', name: 'A', score: null, to: 1.2 }],
  diff: { added: [{ code: '600002', name: 'B', score: null }], removed: [], changed: [{ code: '600003', name: 'C', score_1445: null, score: null }] } });
const checks = [
  ['明细含题材', d1.includes('软件开发') && d1.includes('有共振')],
  ['明细含资金', d1.includes('封单 20000') && d1.includes('换手 8.5')],
  ['明细含概率', d1.includes('D+3 68%')],
  ['明细含结论', d1.includes('一句话结论')],
  ['明细含着位', d1.includes('建议仓位 10%')],
  ['空票不出明细', d2 === ''],
  ['计划含价位元', p1.includes('9.3') && p1.includes('11.2')],
  ['计划含持有自然日', p1.includes('≈4 自然日')],
  ['无数据不出块', p2 === ''],
  ['明细可折叠', d1.includes('<details')],
  ['显示ATR14', p1.includes('ATR14 6.3%')],
  ['标注按个股波动', p1.includes('按个股 ATR14 推导')],
  ['保留连板档位对照', p1.includes('连板档位对照')],
  ['score=null 显示破折号', rNullScore.includes('<div class="v">—</div>') && !rNullScore.includes('>null<')],
  ['score undefined 不渲染块', !rUndefScore.includes('class="score"')],
  ['换手 legacy hs fallback', rLegacyTo.includes('换手7.5%')],
  ['换手新字段 to 优先', rNewTo.includes('换手6.5%') && !rNewTo.includes('换手7.5%')],
  ['s11 lb 仍为连板标签', rLegacyTo.includes('2板')],
  ['旧s11快照 lb(量比)不渲染连板', !rLegacyS11.includes('2.4板') && !rLegacyS11.includes('>2板<') && rLegacyS11.includes('换手6.1%') && rLegacyS11.includes('mv=70.7亿')],
  ['s3 预判 score=null 显示破折号', s3Null.includes('评分—') && s3Null.includes('评分 —') && !s3Null.includes('>null<')],
];
let bad = 0;
for (const [name, ok] of checks) { if (!ok) { bad++; console.log('FAIL ' + name); } else console.log('ok ' + name); }
process.exit(bad ? 1 : 0);
