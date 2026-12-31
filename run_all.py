#!/usr/bin/env python3
"""
🔴 极简打板决策系统 v3.3
11 策略(6静态+1实时+3收盘形态+1龙虎榜+1影子埋伏) + 实时涨停池 + 情绪闸门 + 硬门槛优先
数据源: 东方财富 push2ex (ZT/QSPool + JSONP前端) + 腾讯 gtimg (实时批量, GBK)
依赖: 仅 urllib, 无 pandas/akshare (s9 弱转强在独立文件 weak_turn.py)

⚠️ 启动必须先看规则(print_rules_banner), 不满足就 exit.
   规则源 = RULES dict (本文件), PROMPT.md 从此引用.
"""
import sys, os, json, time, re, glob, datetime, ssl, logging, math, http.client, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError as FutureTimeout
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

import risk_scan        # 排雷: 公告标题 + 财务/交易硬指标 (lessons #89)
import risk_metrics     # 下行风险口径快照: 解析 backtest_out/hb_*.md (只读展示, 不改选股)

# 统一日志配置 (教训 #51: http_get 静默吞异常导致数据全空还 exit 0)
logging.basicConfig(level=logging.WARNING, format='%(levelname)s  %(message)s')
log = logging.getLogger('banban')

# 运行期非致命异常记录: 分类 (scope/category) + 摘要, 写入输出 JSON runtime_issues, 不静默退化
RUNTIME_ISSUES = []
RUNTIME_ISSUES_MAX = 200

def record_issue(scope, category, detail=''):
    detail = str(detail)[:200]
    if len(RUNTIME_ISSUES) < RUNTIME_ISSUES_MAX:
        RUNTIME_ISSUES.append({'scope': scope, 'category': category, 'detail': detail})
    log.warning(f'  ⚠️ runtime_issue [{scope}/{category}]: {detail}')

# ============================================================
# 🧾 策略单一来源: strategy_manifest.json
#    由它派生: RULES['策略'] / 持有期 / 变量绑定 / 冰点遍历 / 控制台打印 /
#    summary labels / counts / 输出 JSON key / push 列表
# ============================================================
MANIFEST_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'strategy_manifest.json')
try:
    with open(MANIFEST_FILE, encoding='utf-8') as _mf:
        MANIFEST = json.load(_mf)
except (OSError, ValueError) as _e:
    raise SystemExit(f'❌ 读取 strategy_manifest.json 失败: {_e}')

STRATS = sorted(MANIFEST['strategies'], key=lambda s: s['order'])
BY_SHORT = {s['short']: s for s in STRATS}
CANON_SHORTS = [s['short'] for s in STRATS]
STRATEGY_HOLD = {s['short']: s['hold'] for s in STRATS}
SUMMARY_LABELS = [s['summary_label'] for s in STRATS]
CONSOLE_ORDER = MANIFEST.get('console_order') or CANON_SHORTS
STRATEGY_JSON_KEYS = [s['key'] for s in STRATS]
PUSH_KEYS = [s['key'] for s in STRATS if s.get('push')]

# 🧪 观察模式 (2026-12-17 产品定位调整): manifest 11 策略 push 全 false → PUSH_KEYS 为空,
#    仓位一律 0. 依据 = 250 日合法 T+1 回测 (20251208~20261218, D+1 开盘买、D+2 收盘卖、
#    逐笔扣 0.3%, 可成交性闸门 fill_check=PASS): 合成组合 (同日同票去重) 去重后 n=8099、
#    -0.72%/笔、胜率 40.8%, 7/7 策略净均值为负 (s5 也转负 -0.78%、中位 -2.21%).
#    数字来源 backtest_out/hb_20251208_20261218.md §合成组合 (tools/backtest_synth.py 复算);
#    数据抓取/情绪指标/归档/回测/妖股榜/可买清单计算全都不动, 只是不推送、不给仓位.
OBSERVE_STATUS = 'observe_only'
OBSERVE_REASON = ('250 日合法 T+1 回测 (20251208~20261218, D+1 开盘买、D+2 收盘卖、'
                  '逐笔扣 0.3%、fill_check=PASS): 合成组合 (同日同票去重 n=8099) '
                  '-0.72%/笔、胜率 40.8%, 7/7 策略净均值为负 (s5 -0.78%、中位 -2.21%); '
                  '进入观察模式 → 不推送、不给仓位; '
                  '数字来源 backtest_out/hb_20251208_20261218.md (tools/backtest_synth.py 复算)')

# 每策略输出上限 (只截断输出条数, 不改任何筛选门槛); 与冰点清空/权重截断取更严者
MAX_PER_STRATEGY = 5

# ============================================================
# 🛡️ 规则 (单一权威源, PROMPT.md 从此引用, 改这里=改所有地方)
# 📌 仓位口径 (2027-01-01 用户操盘体系): 情绪定仓位 (上升100% / 均衡50% / 退潮0%),
#    个股定输赢: 单票 20%, 一次最多 2 只 (单批 ≤40%), 涨幅 >7.5% 未封不追.
#    两道熔断: 账户回撤 ≥12% 停开新仓 (只处理持仓); 连亏 3 笔降半仓 / 5 笔暂停.
# ============================================================
RULES = {
  '铁律': [
    (1,'炸板立即清','封板打开第二次, 无条件卖出'),
    (2,'-7% 无条件止损','到价就砍, 别等反弹'),
    (3,'情绪定仓位 · 单票20% 一次≤2只','账户总仓上限看情绪: 上升期100% / 均衡期50% / 退潮期0%; 个股定输赢, 不重仓单只'),
    (4,'只做主板','创业板300/301(20%)/科创板688(20%)/北交所8/4(30%) 硬过滤'),
    (5,'竞价高开+2~5%挂涨停','承接最好区间'),
    (6,'竞价高开>7%放弃','太一致=诱多'),
    (7,'竞价低开放弃','承接弱暴露了'),
    (8,'炸≥3次=烂板不做','筹码不稳定'),
    (9,'封板≥14:40=尾盘不做','跟风偷袭'),
    (10,'空仓也是操作','冰点期不推票就是最好的推票'),
    (11,'账户回撤≥12%=停开新仓','自峰值回撤 12% (区间12~15%取下沿) → 停止开新仓只处理持仓, 净值修复后重开; 连亏3笔降半仓/5笔暂停 (state/account.json, state/trades.json)'),
  ],
  '参数': {
    'MAX_MV': 100,          # 市值上限 (亿): 策略统一流通市值 (东财 ltsz / 腾讯 f[44]); 妖股榜单列总市值
    'BLOW_UP_PAUSE': 72,    # 全市场口径炸板率 ≥72% → 冰点, 追板暂停
    'BLOW_UP_REDUCE': 67,   # ≥67% → 分歧, 追板减半
    'BLOW_UP_MID': 61,      # ≥61% → 震荡
    'MAIN_UP_BOARD': 7,     # 炸板率<61% 时, 最高连板 ≥7 → 主升, 否则回暖
    '单日新开上限': 18,      # 单日新开仓 = min(总仓, 18)
  },
  # 💰 情绪定仓位 (2027-01-01 用户操盘体系第 1 条): 账户总仓上限只看情绪, 不看个股
  #    上升期 → 100% / 均衡期 → 50% / 退潮期 → 0%; 单票固定 20%, 一次最多 2 只 (=单批 40%)
  '情绪仓位': {
    '冰点/退潮': 0,         # 退潮期: 空仓过夜是纪律
    '分歧期': 25,           # 退化到均衡偏防守
    '震荡期': 50,           # 均衡期
    '回暖期': 50,           # 均衡期 (上升初期, 还没确认主线)
    '主升期': 100,          # 上升期
  },
  '情绪仓位影子': {
    '回暖期': 80,           # 观察期结束后人工放开 (回暖后期可加)
    '主升期': 100,
  },
  # 🎯 单票与批次上限 (2027-01-01 用户操盘体系): 单票 20%, 一次最多 2 只, 单批 ≤40%
  '单票仓位': {
    '单票%': 20,
    '单批最多只数': 2,
    '追高上限%': 7.5,       # 涨幅 >7.5% 还没封板 → 不追 (给打板客接盘的钱不赚)
  },
  # 🛡️ T+1 风险闸门 v2 (docs/SPEC-T1-risk-gate-v1.md §10)
  #    2026-12-17 起: 策略级熔断 n=0 不可达 → 停用, T+1 拦截只由个股级闸门承担
  'T1风险': {
    '个股距MA20%': 15,      # 个股级: 距 MA20 > 15%
    '个股换手%': 15,        # 个股级: 换手 > 15%
    # 个股级闸门的 60 日回放依据 (2026-12-17 复算; 命令见 command 字段)
    '个股高危样本': {
      'range': '20260915-20261216',
      'n_unique': 196,      # 去重口径 (同一交易日同一代码跨策略只计一次)
      'n_rows': 236,        # 候选行口径 (同一票出现在两张卡 = 两次独立推送)
      'd1_loss': 48.5,      # D+1 亏损率 % (去重口径)
      'd3_loss': 62.2,      # D+3 亏损率 %
      'd5_loss': 65.2,      # D+5 亏损率 %
      'd5_median': -7.23,   # D+5 收益中位 % (去重口径; s3 按 D+1 开盘可执行价)
      'd1_limitdown': 8.5,  # D+1 跌停率 % (候选行口径)
      'basis': 's1/s3/s5/s8/s9/s10=D+1 开盘, s6=D0 收盘; 出场=D+1/D+3/D+5 收盘',
      'source': 'backtest_out/hb_20260915_20261216.md + 新浪日K + 同花顺涨停池换手 + 东财龙虎榜',
      'command': 'python3 tools/t1_danger_stats.py --start 20260915 --end 20261216',
    },
    '最小样本': 30,         # n<30 一律 unknown, 不拦也不当 0
    '跌7线': -7.0,          # 与铁律 -7% 止损同线
    '跌停线': -9.8,         # 主板 10% 跌停, 留 0.2 点四舍五入缓冲
    # 策略级熔断: 归档 (策略, phase) 桶 n=0 → 阈值不可达, 2026-12-17 起停用
    '策略熔断': 'disabled',
    # 不启用: 18/5、8/2 实测精确率 11.9% / 误杀 88%; 25/10 因 n=0 不可达, 一并留档
    '未启用': [('保守', 18, 5), ('中性', 8, 2), ('极宽松', 25, 10)],
  },
  # 🎯 首板追高硬门槛 (依据 docs/题材持续性验证-20261217.md 首板口径, D+5 均值严格单调):
  #    <0% +0.72% (n=858) / 0~15% -2.33% / 15~30% -4.18% / 30~50% -5.72%;
  #    砍掉 >15% 保留 77% 样本, D+5 均值 -1.81% → -1.01%.
  #    「20日涨幅」= 20 个交易日涨幅 (现价 ÷ 20 个交易日前收盘 - 1), 与妖股榜 r20 同口径.
  #    只对首板子集生效: s1 (连板数=1) / s2 (接力板数=1, 连板接力放行) / s7 (冲板预警口径);
  #    s3 尾盘、s5 二板接力不加这条门槛 (只加 60 日涨幅风险标记).
  #    s2 的候选池是 D-1 涨停池, 今天再冲板本质是连板接力, 而依据只有首板口径的单调性,
  #    连板未验证 (s5 反向证明不适用) → 只对 s2 的首板子集生效.
  '首板追高': {
    '20日涨幅上限': 15,
    '适用策略': ['s1', 's2', 's7'],
    '不适用': ['s3', 's5'],
    '依据': 'docs/题材持续性验证-20261217.md',
  },
  # 💹 高涨幅风险标记: 60 个交易日涨幅 >80% 或 20 个交易日涨幅 ≥80%
  #    → 打标记 + 建议仓位折半 (不删票, 不改筛选门槛; 两条同时命中只折半一次)
  #    ⚠️ 20 日那条只是风险标记: 依据为个案 (2026-12-17 铁流股份 3 板 / 20 日 +84.8%) + 待 250 日回测验证,
  #    **不是统计结论**; 它只做标记与折半, 不进任何选股门槛, 以后也不要默认升级为门槛
  '高涨幅风险': {
    '60日涨幅%': 80,
    '20日涨幅%': 80,
    '仓位折半': 2,
  },
  # 🌡️ 涨停家数热度 (纯展示, 不进任何筛选/仓位): 今日涨停家数 ÷ 近 60 个交易日涨停家数中位数
  #    ≥1.2 倍 = 偏热, ≤0.8 倍 = 偏冷, 其余 = 中性; 历史不足 60 日 → 显示「历史不足」不猜
  '涨停家数热度': {
    '窗口': 60,
    '偏热倍数': 1.2,
    '偏冷倍数': 0.8,
  },
  # 🚦 大盘情绪总开关 (最高优先级, 2027-01-01): 先判"今天能不能出手", 再谈选哪只
  #    三条独立条件: A 炸板率高 / B 连板萎缩 / C 亏钱效应 (昨日涨停今日溢价)
  #    命中 ≥2 或原闸门冰点 → 全部策略暂停空仓; 命中 1 或炸板率≥震荡线 → 只留最高分 1 只;
  #    全部未命中 → 放开最多 3 只。判定实现 = strategies/market_gate.build()
  '总开关': {
    '炸板率高位%': 67,       # A: 真实炸板率 ≥ 此值算"炸板率高"
    '炸板率震荡%': 61,       # ≥ 此值 至少降级为"只留最高分"
    '连板萎缩阈值': 2,        # B: 最高板比上一交易日掉 ≥ 2 板
    '连板萎缩上限': 2,        # B: 或 最高板 ≤ 2
    '亏钱效应阈值%': -3.0,    # C: 昨日涨停今日涨幅均值 ≤ -3%
    '冰点命中数': 2,          # 命中几条判冰点
    '震荡候选上限': 1,        # 降级时最多出几只
    '放开候选上限': 2,        # 放开时最多出几只 (用户: 一次最多 2 只)
  },
  # 🎯 题材共振校验 (2027-01-01 用户过滤链第 1 条):
  #    "同题材当天有 ≥2 只涨停？没有，删" —— 硬门槛 2 只; ≥4 只标主线强共振 (加分不拦)
  '主线验证': {
    '板块涨停家数下限': 2,
    '强共振家数': 4,
    '动作': 'kick',           # kick=直接剔除 (不是标记)
  },
  # 🧱 打板硬过滤 (2027-01-01 用户过滤链): 换手 5%~25% / 位置不能太高 / 流动性区间
  #    "换手不到 5% 不够强，超 25% 是出货，删"
  #    "距 52 周低点涨幅 >60% → 位置太高，删" (52 周低点用近 250 个交易日最低价代理)
  '打板硬过滤': {
    '次新交易日': 60,          # 上市 < 60 个交易日 (≈90 自然日) = 次新, 剔除
    '次新自然日': 90,
    '流通市值下限亿': 15,
    '流通市值上限亿': 200,
    '换手率下限%': 5,
    '换手率上限%': 25,
    '成交额下限亿': 1.5,
    '成交额上限亿': 25,
    '炸板次数上限': 2,        # 炸≥3 次=烂板 (铁律 8)
    '距低点涨幅上限%': 60,     # 距 52 周 (250 交易日) 低点涨幅 >60% → 位置太高
    '位置窗口交易日': 250,
  },
  # 🎬 分级出场 (2027-01-01, 取消"D+2 一刀切收盘卖")
  '出场规则': {
    '硬止损%': -5,            # 单笔固定硬止损
    '分歧止损%': -4,          # 冰点/分歧期收紧
    '时间止损交易日': 5,      # 到上限无条件离场, 不管盈亏
    '低开放弃%': -2,          # 次日竞价低开 ≤ -2% → 直接放弃持有
    '高开减半%': 7,           # 次日竞价高开 > 7% → 太一致, 先减半
    '冲高乏力减仓%': 50,      # 冲高乏力 / 封板不稳 / 板块掉队 → 先卖 50%
    # 盘中持仓管理 (用户体系): 涨停封死不动 / 炸板卖一半 / 回封不了清仓 / 龙头断板且板块无梯队全走
    '炸板减仓%': 50,
    '尾盘清仓条件': '明天连板概率低的 (断板/尾盘走弱/板块掉队) 尾盘清掉',
  },
  # 🕘 盘前预检 (9:15~9:25, 用户体系「盘前只看三件事」):
  #    ① 隔夜外围 ② 昨日涨停今日溢价 ③ 解禁/问询名单里的票是否入选
  #    公告硬雷命中 → 候选直接不入选; 外围只做提示 (利空时不追高开), 不进任何门槛
  '盘前预检': {
    '公告硬雷标签': ['解禁', '监管问询', '立案调查'],
    '公告回看天数': 7,
    '外围利空线%': -1.5,      # 纳指与标普同时 ≤ -1.5% → 利空提示
    '外围利多点%': 1.0,
    '状态': 'enabled',
  },
  # 🔥 连亏熔断 (2027-01-01): 连续亏损自动降仓, 亏到笔数上限暂停开新仓
  #    数据来自 state/trades.json (最近成交, 旧→新, 每条 {date,code,pnl_pct});
  #    文件缺失 → unknown, 不生效也不按 0 猜 (与账户回撤同一哲学)
  '连亏熔断': {
    '降仓笔数': 3,            # 连亏 3 笔 → 仓位 ×0.5
    '暂停笔数': 5,            # 连亏 5 笔 → 暂停开新仓
    '降仓系数': 0.5,
    '交易文件': 'state/trades.json',
  },
  # 💥 账户回撤硬规则 (2027-01-01 用户裁决: 12%~15% 区间, 取下沿 12% 先刹车):
  #    峰值回撤 ≥12% → 停止开新仓 (只处理持仓) 观察 5 个交易日, 净值修复后重开信号
  #    数据来自 state/account.json (人工录入), 文件缺失 → unknown 不生效, 不按 0 猜
  '账户回撤': {
    '峰值回撤%': 12,
    '区间上沿%': 15,
    '锁定期交易日': 5,
    '状态': 'enabled',
    '权益文件': 'state/account.json',
  },
  # 🚫 选股阶段可成交性预判 (台账 #30 选股侧 / 任务单 20261220 T5):
  #    D 日收盘价距涨停价 < 0.5% → 次日大概率一字/秒板买不进, 只在报告里标记「次日高风险买不进」,
  #    不删票 (删票会改变策略口径, 需单独评审), 也不改任何门槛/排序/权重/仓位/推送;
  #    回测侧 no_fill 闸门已在 backtest_history.py (allow_limit_entry=False), 不在这里重复剔除
  '可成交性预判': {
    '收盘距涨停价%': 0.5,
    '标记文案': '次日高风险买不进',
    '动作': 'flag_only',
  },
  # 方案 C (2026-12-21): 不实现 allowlist, 仅冰点 strategies_on=False 清空全部 11 策略;
  # 其余 phase 策略全出, 下方 action 仅为展示文案; 以后启用 phase 差异化需先回测验证
  '情绪闸门': [
    ('❄️ 冰点/退潮','≥72% 或 最高板≤1','全部空仓 (清空 11 策略)','0%'),
    ('⚡ 分歧期','67~72%','仅展示 · 策略全出 (待验证)','≤25%'),
    ('📊 震荡期','61~67%','仅展示 · 策略全出 (待验证)','≤50%'),
    ('🌱 回暖期','<61% 且 最高板<7','仅展示 · 策略全出 (待验证)','≤50%'),
    ('🔥 主升期','<61% 且 最高板≥7','仅展示 · 策略全出 (待验证)','≤100%'),
  ],
  '策略': [(s['tag'], s['key'], s['name'], s['desc']) for s in STRATS],
}

MAX_MV = RULES['参数']['MAX_MV']
BLOW_UP_PAUSE = RULES['参数']['BLOW_UP_PAUSE']
BLOW_UP_REDUCE = RULES['参数']['BLOW_UP_REDUCE']
BLOW_UP_MID = RULES['参数']['BLOW_UP_MID']
MAIN_UP_BOARD = RULES['参数']['MAIN_UP_BOARD']
# 方案 C: phase 是仓位唯一真值, 总仓查「情绪仓位」表; 单日新开另设上限
POS_BY_PHASE = RULES['情绪仓位']
POS_SHADOW = RULES.get('情绪仓位影子') or {}
MAX_NEW_POS_PCT = RULES['参数']['单日新开上限']
# T+1 风险闸门阈值 (单一来源 = RULES['T1风险'], 测试与 run() 都读这里)
T1_RULES = RULES['T1风险']
T1_MIN_SAMPLE = T1_RULES['最小样本']
T1_STOCK_STATS = T1_RULES['个股高危样本']
T1_STRATEGY_CIRCUIT = T1_RULES['策略熔断']
# 25%/10% 已停用 (仅保留为页面 high 标签线, 不触发任何停推)
T1_LABEL_DOWN7 = T1_RULES['未启用'][2][1]
T1_LABEL_LIMITDOWN = T1_RULES['未启用'][2][2]
T1_DROP7_LINE = T1_RULES['跌7线']
T1_LIMITDOWN_LINE = T1_RULES['跌停线']
# 🚦 总开关 / 主线 / 硬过滤 / 出场 / 连亏熔断: 单一来源 = RULES 对应段 (测试也读这里)
GATE_RULES = RULES['总开关']
MAINLINE_RULES = RULES['主线验证']
MAINLINE_MIN_ZT = int(MAINLINE_RULES['板块涨停家数下限'])
HARD_FILTER = RULES['打板硬过滤']
EXIT_RULES = RULES['出场规则']
LOSS_STREAK_RULES = RULES['连亏熔断']
# 🚫 盘前公告硬雷: 命中即不入选 ('减持'/'业绩预警' 只标记, 不拦 —— 太常见, 拦住会清空名单)
PREMARKET_VETO_TAGS = tuple(RULES['盘前预检']['公告硬雷标签'])
_NEWS_VETO_CACHE = {}
# 各策略真实入场基准 (SPEC §1.3): d0_close=D0 收盘买; d1_open=D+1 开盘买; none=无可比基准.
# 归档回填的 d1_gain 基准一律是 D0 收盘 → 只有 d0_close 的策略能用它做熔断, 其余标 unknown.
# s3: D0 收盘=封板涨停价, 按它成交等于假设买得到涨停 (60 日 737 笔可成交 0 笔) → 真实入场按 D+1 开盘.
T1_ENTRY_BASIS = {
    's1': 'd1_open', 's2': 'none', 's3': 'd1_open', 's4': 'none',
    's5': 'd1_open', 's6': 'd0_close', 's7': 'none', 's8': 'd1_open',
    's9': 'd1_open', 's10': 'd1_open', 's11': 'none',
}
T1_ENTRY_BASIS_DESC = {
    'd0_close': 'D0 收盘买',
    'd1_open': 'D+1 开盘买',
    'none': '无可比基准',
}
# 归档 d1_gain 的评价口径 (P0-4, 单一来源): 与 backtest_history 的合法 T+1 净收益不是同一套.
T1_ARCHIVE_CALIBER = {
    'entry_basis': 'd0_close',
    'entry_basis_desc': T1_ENTRY_BASIS_DESC['d0_close'],
    'return_basis': 'gross',
    'return_basis_desc': '毛收益 (未扣手续费/印花税)',
    'exit_desc': 'D+1 收盘卖',
    'src': 'history/*.json 的 d1_gain (backtest.py --backfill 写入)',
    'note': ('归档 d1_gain = D0 收盘买 → D+1 收盘卖、毛收益; 只有 d0_close 策略与真实入场一致, '
             '其余策略只展示不作胜率'),
}
# 降级兜底下限: 炸板率取不到时不得低于 72% (与上次值取 max)
RATE_FLOOR_DEGRADED = 72.0
# 三层记忆权重的最小可信样本数 (backtest.export_weights 与权重熔断共用同一常量)
# 样本 < 30 时权重向中性 0.5 收缩 (置信度 = n/30), 且不做「胜率 0% 清零」熔断;
# 原因: 5 个样本算出 win_rate=1.0 / 0.0 是噪声, 不能据此决定截断或清零 (lessons #79)
WEIGHT_MIN_SAMPLES = 30
# 🎯 首板追高门槛 / 💹 高涨幅风险 (单一来源 = RULES, backtest.rule_diff 也从这里读)
RET20_LIMIT = RULES['首板追高']['20日涨幅上限']
RET20_STRATEGIES = tuple(RULES['首板追高']['适用策略'])
RET60_RISK = RULES['高涨幅风险']['60日涨幅%']
RET20_RISK = RULES['高涨幅风险']['20日涨幅%']
RET60_POS_DIVISOR = RULES['高涨幅风险']['仓位折半']
# 🚫 选股阶段可成交性预判 (单一来源 = RULES['可成交性预判'])
NO_FILL_DIST_PCT = RULES['可成交性预判']['收盘距涨停价%']
NO_FILL_LABEL = RULES['可成交性预判']['标记文案']
NO_FILL_ACTION = RULES['可成交性预判']['动作']
RET_KLINE_BARS = 70            # 日K 根数: 需 ≥61 根收盘 (60 个交易日前基准 + 今日一根)
RET_KLINE_MIN_BARS = 61        # 低于此值视为缓存过短 → 不走缓存重取一次
# 口径版本: v2-fullmarket = 全市场口径 + 72/67/61 阈值; 旧归档 v1 不参与分桶比较
PHASE_VERSION = 'v2-fullmarket'
RATE_CALIBER = 'full_market'
# 建议文案沿用规则表 action, 按 phase 查表 (不再按炸板率/最高板现算)
PHASE_ACTION = {p.split(' ', 1)[-1]: action for p, _cond, action, _pos in RULES['情绪闸门']}

def print_rules_banner():
    """启动第一秒必打. 任何改动前先看懂规则. 不满足就 exit."""
    print()
    print('╔══════════════════════════════════════════════════════════╗')
    print('║ 🛡️ 打板系统 v3.3 — 开工前必读规则 (不满足就 exit)          ║')
    print('╚══════════════════════════════════════════════════════════╝')
    print()
    print(f'📜 铁律 {len(RULES["铁律"])} 条 (违反其中任意一条 = 禁止实盘):')
    for n, rule, reason in RULES['铁律']:
        print(f'  {n:>2}. {rule:<20} → {reason}')
    print()
    print('⚙️ 参数: MAX_MV=%d亿  冰点线≥%d%%  分歧线≥%d%%  震荡线≥%d%%  主升连板≥%d  单日新开上限=%d%%' %
          (MAX_MV, BLOW_UP_PAUSE, BLOW_UP_REDUCE, BLOW_UP_MID, MAIN_UP_BOARD, MAX_NEW_POS_PCT))
    print('🌡️ 炸板率口径: 全市场 (A+B)/(C+B), 不做主板/ST 过滤; 最高板只看主板, 缺失走 degraded')
    print()
    print('🌡️ 情绪闸门 (系统自动判定, 不依赖主观):')
    for phase, cond, action, pos in RULES['情绪闸门']:
        print(f'  {phase:<10} {cond:<18} → {action:<12} 仓位 {pos}')
    print()
    print('💰 情绪仓位 (phase 唯一真值, 总持仓目标):')
    for phase, pct in POS_BY_PHASE.items():
        shadow = POS_SHADOW.get(phase)
        tail = f'  ⚠️ shadow: 原目标 {shadow}%, 观察 20 个交易日' if shadow else ''
        print(f'  {phase:<8} 总仓 {pct}%{tail}  (单日新开 min(总仓, {MAX_NEW_POS_PCT}%))')
    print()
    print(f'🎯 {len(RULES["策略"])} 策略全景:')
    for tag, key, name, desc in RULES['策略']:
        live = '(实时)' if '实时' in desc else '(快照)'
        print(f'  {tag:<2} {name:<14} {live:<6} → {desc}')
    print('  📊 板块归因: hybk 按行业聚合 + 龙头识别, 冰点期仅观察')
    print('  🛡️ T+1 闸门: 个股距MA20>%d%% 且(龙虎榜净卖 或 换手>%d%%) → 不推送; '
          '策略级熔断已停用 (n=0 不可达), 拦截只走个股级; n<%d 一律 unknown'
          % (T1_RULES['个股距MA20%'], T1_RULES['个股换手%'], T1_MIN_SAMPLE))
    print('  🎯 首板追高: 20 个交易日涨幅 >%d%% → 剔除 (只对首板子集: s1 lb==1 / s2 接力板数==1 / s7; '
          's3、s5 不适用); 60 日涨幅 >%d%% 或 20 日涨幅 ≥%d%% → 风险标记 + 建议仓位折半(只折一次)'
          % (RET20_LIMIT, RET60_RISK, RET20_RISK))
    print('  🚫 可成交性预判: D 收盘距涨停价 <%s%% → 标记「%s」(只标记不删票)'
          % (NO_FILL_DIST_PCT, NO_FILL_LABEL))
    print()
    print('📖 权威手册: /workspace/banban-system/agents/PROMPT.md')
    print('🧠 历史教训: /workspace/banban-system/memory/lessons.md  (已到 #77, 条数见文件头)')
    print()

def assert_rules_ready():
    """规则源文件必须在, 否则禁止启动."""
    assert len(RULES['铁律']) >= 10, '铁律 <10 条, 规则不完整'
    assert len(RULES['策略']) >= 11, '策略 <11 条, 功能不全 (s11 提前埋伏影子版必须存在)'
    assert RULES['参数']['MAX_MV'] >= 50, 'MAX_MV 太小'
    assert RULES['参数']['BLOW_UP_PAUSE'] == 72, '冰点线必须是 72 (全市场口径, 量化复核)'
    assert RULES['参数']['BLOW_UP_REDUCE'] == 67, '分歧线必须是 67'
    assert RULES['参数']['BLOW_UP_MID'] == 61, '震荡线必须是 61'
    assert RULES['参数']['MAIN_UP_BOARD'] == 7, '主升连板线必须是 7'
    assert len(RULES['情绪仓位']) == 5, '情绪仓位表不完整 (需 5 档 phase)'
    # 2027-01-01 用户操盘体系第 1 条: 情绪定仓位 —— 上升期 100% / 均衡期 50% / 退潮期 0%
    assert RULES['情绪仓位']['主升期'] == 100, '上升期(主升) 账户上限必须是 100%'
    assert RULES['情绪仓位']['回暖期'] == 50, '均衡期(回暖) 账户上限必须是 50%'
    assert RULES['情绪仓位']['冰点/退潮'] == 0, '退潮期必须空仓 (0%)'
    assert RULES['单票仓位']['单票%'] == 20 and RULES['单票仓位']['单批最多只数'] == 2, \
        '单票 20% / 一次最多 2 只 (用户操盘体系)'
    assert RULES['单票仓位']['追高上限%'] == 7.5, '涨幅 >7.5% 未封不追'
    assert POS_SHADOW.get('回暖期') == 80 and POS_SHADOW.get('主升期') == 100, 'shadow 目标 80/100 必须保留'
    assert RATE_FLOOR_DEGRADED == 72.0, '降级兜底下限必须是 72'
    assert T1_RULES['个股距MA20%'] == 15 and T1_RULES['个股换手%'] == 15, \
        'T+1 个股闸门阈值必须是 15%/15%'
    assert T1_RULES['策略熔断'] == 'disabled', \
        '策略级熔断 n=0 不可达, 已由个股级闸门替代, 不得重新启用'
    assert T1_RULES['最小样本'] == 30, 'T+1 最小样本必须是 30 (n<30 → unknown)'
    assert [x[1] for x in T1_RULES['未启用']] == [18, 8, 25], \
        '未启用的 18%/5%、8%/2%、25%/10% 必须留档, 不许悄悄复用'
    _st = T1_RULES['个股高危样本']
    assert _st['n_unique'] >= T1_RULES['最小样本'] and _st['n_rows'] >= _st['n_unique'], \
        '个股级样本量必须 >= 最小样本且行口径 >= 去重口径'
    assert round(_st['d5_median'], 2) == -7.23 and round(_st['d1_limitdown'], 1) == 8.5, \
        '个股级依据必须是复算值 -7.23% / 8.5% (tools/t1_danger_stats.py)'
    assert RET20_LIMIT == 15, '首板追高门槛必须是 20 个交易日涨幅 ≤15%'
    assert RET20_STRATEGIES == ('s1', 's2', 's7'), \
        '首板追高只对首板子集生效 (s1 lb==1 / s2 接力板数==1 / s7); s3、s5 不加该门槛'
    assert RET60_RISK == 80, '60 日涨幅风险线必须是 80%'
    assert RET60_POS_DIVISOR == 2, '60 日涨幅 >80% 的建议仓位必须折半 (÷2)'
    assert NO_FILL_DIST_PCT == 0.5, '可成交性预判阈值必须是距涨停价 < 0.5%'
    assert NO_FILL_LABEL == '次日高风险买不进', '可成交性预判标记文案必须是「次日高风险买不进」'
    assert NO_FILL_ACTION == 'flag_only', '可成交性预判只标记不删票 (删票需单独评审)'

# ============================================================
# 🛠️ 工具
# ============================================================
def http_get_bytes(url, headers=None, timeout=15, max_retries=2):
    """
    原始字节版 GET (带重试 + 错误日志). 腾讯/新浪是 GBK 页面, 需自行 decode.
    server.py 复用此函数, 避免再维护一套 retry 逻辑.
    教训 #51: 旧版 except: return None 静默吞异常
    → push2ex/push2 返回空 → 下游策略全部 exit 0 但无输出 → 用户以为"没有机会"
    """
    h = {'User-Agent':'Mozilla/5.0','Referer':'https://quote.eastmoney.com/'}
    if headers: h.update(headers)
    for attempt in range(max_retries + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
                raw = r.read()
                if attempt > 0:
                    log.warning(f'  ✅ {url[:50]} 重试第 {attempt} 次成功')
                return raw
        except (OSError, ValueError, TypeError, AttributeError, RuntimeError,
                http.client.HTTPException) as e:
            if attempt < max_retries:
                log.warning(f'  ⚠️ http_get 失败 (第{attempt+1}次, 重试中): {url[:50]}... {type(e).__name__}: {e}')
                time.sleep(0.5 * (attempt + 1))
            else:
                log.warning(f'  ❌ http_get 彻底失败 (已重试{max_retries+1}次): {url[:60]}... {type(e).__name__}: {e}')
                record_issue('http_get', 'request', f'{url[:80]}:{type(e).__name__}: {e}')
                return None

def http_get(url, headers=None, timeout=15, max_retries=2):
    """文本版 GET: 复用 http_get_bytes, 统一按 utf-8 解码 (东财 JSON 接口)"""
    raw = http_get_bytes(url, headers=headers, timeout=timeout, max_retries=max_retries)
    return raw.decode('utf-8','ignore') if raw is not None else None

def seal_to_min(s):
    if not s: return 9999
    try:
        parts = str(s).split(':')
        if len(parts) >= 2 and len(parts[0]) <= 2:
            # "HH:MM" 或 "HH:MM:SS" (教训 #47: 东财 fbt 现在是 09:30:09 格式)
            h, m = int(parts[0]), int(parts[1])
        elif len(parts[0]) >= 4:
            # 老格式: "093009" 或 "93009" 整数转字符串
            p = str(parts[0]).zfill(6)
            h, m = int(p[:2]), int(p[2:4])
        else: return 9999
        return h*60 + m if 0<=h<=23 and 0<=m<=59 else 9999
    except (TypeError, ValueError, IndexError):
        return 9999

def is_mainboard(code):
    """只做沪深主板: 沪 600/601/603/605 + 深 000/001/002/003.
    其余一律拒绝: 创业板 300/301, 科创板 688/689, 北交所 8xx/4xx/920,
    沪B 900 / 深B 200, 以及可转债 11x/12x、基金 5xx 等非股票代码.
    白名单比黑名单稳: 新增代码段默认不放行, 需要时显式加前缀."""
    c = str(code or '')
    return c.startswith(('600', '601', '603', '605', '000', '001', '002', '003'))

def is_st_or_delist(name):
    n = str(name or '').upper()
    return 'ST' in n or '*ST' in n or '退' in n or '整理' in n

def limit_up_price(code, name, prev, raw_limit=None):
    """涨停价: 优先用行情源真实值 (腾讯 f47), 拿不到再按规则计算.
    2026-07-06 新规后 ST 与同板块同幅 (主板 10%), 只有名称含「退/整理」才是 5%;
    旧实现「名字含 ST → 5%」把 ST 涨停价压低, 最高价没到板也被判封板 (12-16 002217).
    板块幅度: 创业板/科创板 20%, 北交所 30%, 其余主板 10%."""
    try:
        real = float(raw_limit)
        if real > 0:
            return round(real, 2)
    except (TypeError, ValueError):
        pass
    n = str(name or '')
    if '退' in n or '整理' in n:
        rate = 0.05
    elif str(code or '').startswith(('688', '300', '301')):
        rate = 0.20
    elif str(code or '').startswith(('8', '4')):
        rate = 0.30
    else:
        rate = 0.10
    return round(prev * (1 + rate), 2)

def tc(code):
    """代码 → 腾讯代码"""
    if code.startswith(('0','3','2')): return 'sz' + code
    return 'sh' + code

# ============================================================
# 📡 实时涨停池 (东财 push2ex)
# ============================================================
def fetch_push2ex_pool(kind, date=None, sort=None, pagesize=500, max_pages=6):
    """
    东财 push2ex 池统一入口: pagesize=500 并按 data.tc 翻页拉全 (Pageindex 递增).
    历史坑: 单页 200 条, 11-27 tc=417 / 11-30 tc=226 被截断; 同码重复行按 code 去重.
    kind: ZT/ZB/QS. sort 不传 → ZT/ZB=fbt:asc, QS=zdp:desc.
    返回 (pool 列表, qdate); 请求失败返回 (None, None), 由调用方决定降级.
    """
    date_str = date or time.strftime('%Y%m%d')
    sort = sort or ('zdp%3Adesc' if kind == 'QS' else 'fbt%3Aasc')
    seen, pool, tc, qdate, raw_rows = set(), [], 0, '', 0
    for page in range(max_pages):
        url = (f'https://push2ex.eastmoney.com/getTopic{kind}Pool?ut=7eea3edcaed734bea9cbfc24409ed989'
               f'&dpt=wz.ztzt&Pageindex={page}&pagesize={pagesize}&sort={sort}'
               f'&date={date_str}&_={int(time.time()*1000)}')
        raw = http_get(url)
        if not raw:
            record_issue('fetch_push2ex_pool', 'http_empty', kind)
            return None, None
        try:
            data = json.loads(raw).get('data') or {}
        except (ValueError, TypeError, AttributeError) as e:
            record_issue('fetch_push2ex_pool', 'json_decode', f'{kind}:{type(e).__name__}: {e}')
            return None, None
        q = str(data.get('qdate') or '')
        if qdate and q and q != qdate: return None, None   # 翻页期间 qdate 变了 = 数据不一致
        qdate = qdate or q
        try:
            tc = max(tc, int(data.get('tc') or 0))
        except (TypeError, ValueError):
            pass
        rows = data.get('pool') or []
        raw_rows += len(rows)
        new = 0
        for r in rows:
            c = str(r.get('c') or '')
            if c and c in seen: continue
            if c: seen.add(c)
            pool.append(r)
            new += 1
        if tc:
            if raw_rows >= tc or not rows or new == 0: break
        elif len(rows) < pagesize or new == 0:
            break
    return pool, qdate

def scan_today_limit_up(date=None, with_meta=False, allow_historical=False):
    """当日涨停池 (主板≤100亿, 非 ST). allow_historical=True 时用于 D-1 回查.

    ⚠️ qdate 语义 (lessons #81): push2ex 的 data.qdate 恒为「接口当前交易日」,
    对 date=<历史日> 的请求它仍返回今天 —— 12-18 请求回 50 只(真实是 12-18 的池),
    qdate 却写 20261221. 所以「qdate != 请求日」只能用来判当日是否滞后,
    拿它校验历史日期会把 D-1 池永远判成 stale → s2/s4/s6 结构性恒空.
    历史回查的可用性判据改为: 非周末 + 池非空 (假日的池天然是空, 不另加日历).
    """
    date_str = date or time.strftime('%Y%m%d')
    today_str = time.strftime('%Y%m%d')
    pool, qdate = fetch_push2ex_pool('ZT', date_str)
    qdate = str(qdate or '')
    weekend = datetime.datetime.strptime(date_str, '%Y%m%d').weekday() >= 5
    past = date_str < today_str
    meta = {'requested': date_str, 'qdate': qdate, 'fetch_ok': pool is not None,
            'raw_count': len(pool or [])}
    if weekend: meta.update(status='no_data', reason='non_trading_day: 请求日不是交易日')
    elif pool is None: meta.update(status='no_data', reason='fetch_failed: 池接口请求失败')
    elif past and allow_historical:
        if not pool:
            meta.update(status='no_data', reason='empty_pool: 历史日涨停池 0 只')
        else:
            meta.update(status='ok', reason='historical_pool: qdate 不参与历史校验')
    elif not qdate: meta.update(status='no_data', reason='qdate_missing: 池未返回交易日')
    elif qdate != date_str: meta.update(status='no_data', reason=f'stale_pool: qdate={qdate} != 请求日 {date_str}')
    elif not pool: meta.update(status='no_data', reason='empty_pool: 涨停池 0 只')
    else: meta.update(status='ok', reason='')
    if not pool or meta['status'] != 'ok': return (([], meta) if with_meta else [])
    result = []
    for p in pool:
        code = str(p.get('c',''))
        if not is_mainboard(code): continue
        mv = p.get('ltsz', 0)
        if mv <= 0 or mv > MAX_MV * 1e8: continue
        result.append({
            '代码': code,
            '名称': p.get('n',''),
            '涨幅': p.get('zdp', 0),
            '最新价': p.get('p', 0) / 1000 if p.get('p',0) > 1000 else p.get('p', 0),
            '流通市值': mv,
            '成交额': p.get('amount', 0),
            '换手率': p.get('hs', 0),
            # 东财 fbt 是 HHmmss 整数, 比如 93009 → 09:30:09 (教训 #47)
            '首次封板时间': (lambda x: f'{x[:2]}:{x[2:4]}:{x[4:6]}' if x else '')(
                            str(p.get('fbt', '') or '').zfill(6)),
            '炸板次数': p.get('zbc', 0),
            '连板数': p.get('lbc', 1),
            '今日封单': p.get('fund', 0),
            '行业': p.get('hybk', ''),
        })
    return (result, meta) if with_meta else result

# ============================================================
# 📡 策略⑦ 盘中冲板预警 (东财强势股池, 抓 7~9.5% 未封板)
# ============================================================
def scan_charge_watch():
    """涨停前 30 分钟预警: 涨幅 7~9.5% 且未封板的主板票"""
    date_str = time.strftime('%Y%m%d')
    ts = int(time.time()*1000)
    url = (f'https://push2ex.eastmoney.com/getTopicQSPool?ut=7eea3edcaed734bea9cbfc24409ed989'
           f'&dpt=wz.ztzt&Pageindex=0&pagesize=200&sort=zdp%3Adesc&date={date_str}&_={ts}')
    raw = http_get(url)
    if not raw:
        record_issue('s7', 'qspool_empty', 'http_get returned empty')
        return []
    try:
        pool = json.loads(raw)['data']['pool']
    except (ValueError, TypeError, KeyError) as e:
        record_issue('s7', 'qspool_parse', f'{type(e).__name__}: {e}')
        return []
    out = []
    pre = []
    for p in pool:
        code = str(p.get('c', ''))
        name = p.get('n', '')
        if not is_mainboard(code) or is_st_or_delist(name): continue
        zdp = p.get('zdp', 0) or 0
        if not (7 <= zdp < 9.5): continue
        price = (p.get('p', 0) or 0) / 1000
        ztp = (p.get('ztp', 0) or 0) / 1000
        if price <= 0 or ztp <= 0: continue
        if price >= ztp - 1e-6: continue            # 已封板, 归涨停池
        mv = p.get('ltsz', 0) or 0
        if mv <= 0 or mv > MAX_MV * 1e8: continue
        hs = p.get('hs', 0) or 0
        amt = p.get('amount', 0) or 0
        if hs < 4 or amt < 1e8: continue            # 换手/成交太低=没量, 封不住
        pre.append({'code': code, 'name': name, 'zdp': zdp, 'hs': hs, 'amt': amt,
                    'mv': mv, 'gap': (ztp / price - 1) * 100})
    # 量比只认腾讯 f[49]: QSPool 的 lb 既不是量比也不是连板数 (lessons #65),
    # 拿它套 1.5/2.0 阈值等于把量能分打偏 → 池门槛过后再批量取真量比
    rt = {}
    codes = [x['code'] for x in pre]
    for i in range(0, len(codes), HOT_QUOTE_BATCH):
        rt.update(fetch_realtime(codes[i:i + HOT_QUOTE_BATCH]))
    for it in pre:
        gap = it['gap']
        q = rt.get(it['code']) or {}
        vr = q.get('vol_ratio')     # 缺量比 → 不加分, 也不按 0 猜
        if vr is None:
            log.warning(f'  ⚠️ s7: {it["code"]} 腾讯量比缺失, 量能项不加分')
        score, reasons = 10, []
        if gap <= 1.5:   score += 30; reasons.append(f'距板{gap:.1f}%')
        elif gap <= 3:   score += 15; reasons.append(f'距板{gap:.1f}%')
        if vr is not None:
            if vr >= 2:      score += 20; reasons.append(f'量比{vr:.1f}')
            elif vr >= 1.5:  score += 10
        if 5 <= it['hs'] <= 15: score += 15; reasons.append(f'换手{it["hs"]:.1f}%')
        if 25 <= it['mv'] / 1e8 <= 80: score += 15
        if score < 55: continue
        out.append({
            'code': it['code'], 'name': it['name'],
            'pct': round(it['zdp'], 2), 'to': round(it['hs'], 1),
            'gap': round(gap, 2),
            'vol_ratio': round(vr, 1) if vr is not None else None,   # 量比 (腾讯 f[49])
            'mv': round(it['mv'] / 1e8), 'mv_basis': 'float', 'amt': round(it['amt'] / 1e8, 2),
            # 盘口原始值 (只补字段, 不改判定): 本策略门槛要求池内价<涨停价 (未封板)
            'amp': q.get('amp'), 'gap_up': q.get('gap_up'),
            'sealed': q.get('sealed'), 'touched_high': q.get('touched_high'),
            'score': min(score, 100), 'reasons': reasons[:2],
        })
    out.sort(key=lambda x: (-x['score'], x['gap']))
    return out[:5]

# ============================================================
# 🎯 策略⑧ 前一日埋伏 (T-1 收盘后看形态, T 日开盘打)
#   数据源: 东财 ZTPool+QSPool 历史日期 (候选池) + 腾讯 klines (涨%/量比)
#   三种形态: A 弱转强/龙回头 | B 温和堆量2连阳 | C T-1炸板回封
# ============================================================
def scan_prev_day_setup(d0=None):
    """
    T-1 埋伏 — 收盘后挖形态, 次日竞价关注
    重写版: 不依赖 ifzq K 线 (被 WAF 封), 只用 D-1 ZTPool + fetch_realtime
    4 形态:
      A: D-1 涨停 + 今日深跌 -5~-10% 缩量 → 龙回头
      B: D-1 涨 +2~+6% + 今日涨 +1~+6% 放量 → 堆量连阳
      C: D-1 炸≥2次回封 + 换手≥5% → 强分歧
      D: D-1 跌 -1~-6% 温和回调 + 缩量 → 次日常见弱转强 (新增!)
    """
    today = d0 or time.strftime('%Y%m%d')   # d0 供历史回测指定日期, 默认今天
    
    def find_prev_trade_day(d, back=1):
        """往前找 N 个交易日 (QS/ZTPool 非空即交易日)"""
        t = time.mktime(time.strptime(d,'%Y%m%d'))
        found = 0
        for i in range(1, 20):
            x = time.strftime('%Y%m%d', time.localtime(t - i*86400))
            pool, _ = fetch_push2ex_pool('ZT', x)
            if pool:
                found += 1
                if found == back: return x
        return None
    
    d0 = today                      # 今天 (run_all.py 通常 15:00 后跑, 是收盘状态)
    d1 = find_prev_trade_day(today, 1)  # D-1 (上一个交易日)
    d2 = find_prev_trade_day(today, 2)  # D-2 (上上)
    if not d1: return []
    
    # D-1 涨停池 (形态 A/C 来源) / D-1 QSPool (形态 B) / D-2 QSPool (形态 D)
    d1_zt, _ = fetch_push2ex_pool('ZT', d1)
    d1_qs, _ = fetch_push2ex_pool('QS', d1, sort='zdp%3Aasc')
    d2_qs = []
    if d2:
        d2_qs, _ = fetch_push2ex_pool('QS', d2, sort='zdp%3Aasc')
    d1_zt, d1_qs = d1_zt or [], d1_qs or []
    
    if not d1_zt and not d1_qs: return []
    
    # 建候选池
    cand_map = {}
    # 形态 A/C 来源: D-1 涨停池
    for p in d1_zt:
        code = str(p.get('c','')); name = p.get('n','')
        if not is_mainboard(code) or is_st_or_delist(name): continue
        # 东财字段: ltsz=流通市值(元), amount=成交额(元), hs=换手率, zbc=炸板次数
        ltsz = p.get('ltsz',0) or 0
        amount = p.get('amount',0) or 0
        hsl = p.get('hs',0) or 0
        zbc = p.get('zbc',0) or 0
        cand_map.setdefault(code, {'name':name, 'tags':set(), 'd1_pct': p.get('zdp',0),
                                   'd1_ltsz':ltsz, 'd1_amount':amount, 'd1_hsl':hsl, 'd1_zbc':zbc,
                                   # 原始值 (只补字段): D-1 炸板次数 / 首次封板, 供逐只复核
                                   'd1_zb': zbc, 'd1_seal_min': seal_to_min(p.get('fbt'))})
        cand_map[code]['tags'].add('A')
        cand_map[code]['tags'].add('C')
    
    # 形态 B 来源: D-1 QSPool 红盘 (非涨停)
    for p in d1_qs:
        code = str(p.get('c','')); name = p.get('n','')
        if not is_mainboard(code) or is_st_or_delist(name): continue
        if p.get('zdp',0) >= 9.5: continue  # 涨停的已经在 d1_zt 里了
        ltsz = p.get('ltsz',0) or 0
        amount = p.get('amount',0) or 0
        cand_map.setdefault(code, {'name':name, 'tags':set(), 'd1_pct': p.get('zdp',0),
                                   'd1_ltsz':ltsz, 'd1_amount':amount, 'd1_hsl':p.get('hs',0) or 0,
                                   'd1_zbc':0})
        cand_map[code]['tags'].add('B')
    
    # 今日实时数据 (fetch_realtime) — 无成交量能字段, 手动算成交额比 amount_ratio
    codes = list(cand_map.keys())
    rt = fetch_realtime(codes)
    rt_d2 = {}
    if d2_qs:
        for p in d2_qs:
            rt_d2[str(p.get('c',''))] = p
    
    out = []
    for code, info in cand_map.items():
        name = info['name']; ltsz = info['d1_ltsz']
        mv = ltsz / 1e8   # 亿
        if mv <= 0 or mv > MAX_MV: continue
        
        q = rt.get(code, {})
        if not q: continue
        pct_d0 = q['pct']
        # 手动算成交额比 amount_ratio = 今日成交额 vs D-1 成交额 (fetch_realtime 无成交量能字段)
        d0_amount = q.get('vol_yi', 0) * 1e8   # 亿→元
        d1_amount = info['d1_amount']
        amount_ratio = round(d0_amount / max(d1_amount, 1), 2) if d1_amount else 1.0
        gap_up = q.get('gap_up', 0)
        
        # 跳过今天已经涨停的 (埋伏就是还没启动的)
        if pct_d0 >= 9.0: continue
        
        score, reasons, flag = 10, [], ''
        
        # === A: D-1 涨停 + 今日深跌 -5~-10% 缩量 → 龙回头 ===
        if 'A' in info['tags'] and info['d1_pct'] >= 9.5 and (-10 <= pct_d0 <= -5):
            score += 50; reasons.append(f'龙回头跌{pct_d0:.0f}%/前日板')
            flag = 'A'
            if -8 <= pct_d0 <= -6: score += 10
            if amount_ratio < 0.85: score += 10       # 缩量 = 抛压已出清
            if 25 <= mv <= 80: score += 10
        
        # === B: 堆量 2 连阳 ===
        # D-1 QSPool 涨 +2~+6% + 今日涨 +1~+6% + 放量
        if 'B' in info['tags'] and info['d1_pct'] >= 2 and (1 <= pct_d0 <= 6):
            score += 40; reasons.append(f'堆量阳{info["d1_pct"]:.0f}→{pct_d0:.0f}%')
            flag = flag or 'B'
            if amount_ratio >= 1.2: score += 10
            if 25 <= mv <= 80: score += 10
        
        # === C: D-1 炸≥2次回封 + 换手≥5% ===
        if 'C' in info['tags'] and info['d1_zbc'] >= 2 and info['d1_hsl'] >= 5:
            score += 45; reasons.append(f'D-1炸{info["d1_zbc"]}次回封/换手{info["d1_hsl"]:.0f}%')
            flag = flag or 'C'
            if 25 <= mv <= 80: score += 10
        
        # === D: D-2 曾在池里 + D-1 跌 -1~-6% 温和回调 + 缩量 ===
        # 用户说的 "昨天跌-1~-6% 今天涨停" 的埋伏形态
        if code in rt_d2 and (-6 <= info['d1_pct'] <= -1):
            # D-1 温和回调, 今天绿盘或微红盘, 缩量 → 埋伏
            if pct_d0 <= 1 and amount_ratio < 1.0:
                score += 45; reasons.append(f'温和回调D-1跌{info["d1_pct"]:.1f}%缩量')
                flag = flag or 'D'
                if pct_d0 < 0 and amount_ratio < 0.8: score += 15  # 绿盘+极度缩量 = 最好
                if 25 <= mv <= 80: score += 10
        
        if not flag or score < 45: continue
        # s8 形态 → 次日涨停概率 (lessons #63 + 250 日回测)
        _prob_tup = _S8_LIMIT_UP_PROB.get(flag, (None, None))
        out.append({'code':code, 'name':name, 'pct':round(pct_d0,2), 'mv':round(mv,1),
                    'mv_basis':'float',
                    'flag':flag, 'score':min(score,100), 'reasons':reasons[:3],
                    'amount_ratio':amount_ratio,
                    'next_day_limit_up_prob': _prob_tup[0],  # s8 专属: 次日涨停概率 %
                    'next_day_limit_up_prob_n': _prob_tup[1],
                    # 盘口原始值 (只补字段, 不改判定): D0 振幅/开盘涨幅/封住/触板
                    'amp':q.get('amp'), 'gap_up':q.get('gap_up'),
                    'sealed':q.get('sealed'), 'touched_high':q.get('touched_high'),
                    # D-1 炸板/封板只来自 D-1 ZTPool; 只有 QSPool 的 B 形态行 → None (源头无)
                    'd1_zb':info.get('d1_zb'), 'd1_seal_min':info.get('d1_seal_min')})
    out.sort(key=lambda x: (-x['score'], x['pct']))
    return out[:8]

# ============================================================
# 📡 腾讯批量行情
# ============================================================
def fetch_realtime(codes):
    """
    腾讯批量行情 (GBK 编码, 教训 #40). 教训 #51: 旧版 except: return {} 静默吞异常
    → 全部 key 没价格 → s1 gap_up 过滤到 0 只还 exit 0. 新版加重试 + 连接超时保护.
    
    ⚠️ 字段口径: 换手率=`f[38]`, 量比=`f[49]`, 流通市值=`f[44]`, 总市值=`f[45]`, 涨停价=`f[47]`
       (#49「无换手/量比」只对当时解析的字段集成立, 见 #65).
    """
    if not codes: return {}
    tcodes = [tc(c) for c in codes]
    url = f"https://qt.gtimg.cn/q={','.join(tcodes)}"
    ctx = ssl.create_default_context(); ctx.check_hostname=False; ctx.verify_mode=ssl.CERT_NONE
    raw = None
    # 重试 (腾讯偶尔超时)
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={'Referer':'https://finance.qq.com','User-Agent':'Mozilla/5.0'})
            raw_bytes = urllib.request.urlopen(req, context=ctx, timeout=8).read()
            raw = raw_bytes.decode('gbk', errors='ignore')
            break
        except (OSError, ValueError, TypeError, AttributeError, RuntimeError,
                http.client.HTTPException) as e:
            if attempt < 2:
                time.sleep(0.3)
            else:
                log.warning(f'  ❌ fetch_realtime 腾讯接口彻底失败 (已重试3次): {type(e).__name__}: {e}')
                record_issue('fetch_realtime', 'network', f'{type(e).__name__}: {e}')
                return {}
    if raw is None: return {}
    res = {}
    for t in tcodes:
        m = re.search(rf'v_{re.escape(t)}="([^"]+)"', raw)
        if not m:
            record_issue('fetch_realtime', 'missing_quote', t)
            continue
        f = m.group(1).split('~')
        if len(f) < 46:
            record_issue('fetch_realtime', 'short_fields', f'{t}:len={len(f)}')
            continue
        try:
            code = t[2:]
            price = float(f[3]); prev = float(f[4]); open_p = float(f[5])
            vol = int(f[6]); outer = int(f[7]); inner = int(f[8])
            high = float(f[33]); low = float(f[34])
            turnover_wan = float(f[37]) if len(f)>37 and f[37] else 0
            # 换手率 = 腾讯 f[38] (2026-12-17 实测: 茅台 f38=0.22 / 平安银行 0.35, 单位 %)
            # T+1 个股闸门需要换手, 不能只靠东财池的 hs (lessons #65)
            try:
                turnover = round(float(f[38]), 2) if len(f) > 38 and f[38] else None
            except (TypeError, ValueError):
                turnover = None
            # 腾讯 qt 市值字段 (lessons #60): f[44]=流通市值, f[45]=总市值, 单位都是亿元
            # 2026-12-16 实测: 兆威机电 f44=228.91/f45=294.54, 与东财 QSPool ltsz/tshare 一一对应
            # 策略侧统一流通市值 float_mv=f[44]; total_mv=f[45] 仅总市值展示/妖股榜口径
            float_mv = float(f[44]) if len(f)>44 and f[44] else 0
            total_mv = float(f[45]) if len(f)>45 and f[45] else 0
            # 真实量比 = 腾讯 f[49] (2026-12-17 实测: 茅台 0.65 / 平安银行 1.36);
            # 东财 QSPool 的 lb 不是量比, 不能替代 (lessons #62)
            try:
                vol_ratio = round(float(f[49]), 2) if len(f) > 49 and f[49] else None
            except (TypeError, ValueError):
                vol_ratio = None
            pct = (price/prev - 1)*100 if prev>0 else 0
            # 真实涨停价: 优先腾讯 f47 (盘口自带, 与交易所口径一致), 拿不到才按规则算
            limit_up = limit_up_price(code, f[1], prev,
                                      f[47] if len(f) > 47 else None)
            res[code] = {
                'name': f[1], 'code': code, 'price': price, 'prev': prev,
                'open': open_p, 'high': high, 'low': low, 'pct': round(pct,2),
                'buy_power': round(outer/max(inner,1),2),
                'gap_up': round((open_p/prev-1)*100,2) if prev>0 else 0,
                'amp': round((high-low)/prev*100,2) if prev>0 else 0,
                'vol_yi': round(turnover_wan/1e4,2),
                'turnover': turnover,
                'float_mv': round(float_mv,2),
                'total_mv': round(total_mv,2),
                'vol_ratio': vol_ratio,
                'limit_up': limit_up,
                'sealed': price >= limit_up*0.995,
                'touched_high': high >= limit_up*0.995,
            }
        except (ValueError, TypeError, KeyError, IndexError) as e:
            record_issue('fetch_realtime', 'row_parse', f'{t}:{type(e).__name__}: {e}')
            continue
    return res

# ============================================================
# 🧾 盘口原始值补字段 (2026-12-19): 只补字段, 不改判定/门槛/排序/仓位
#   目的: 让「炸板≤2」「封板<14:40」这类铁律能逐只复核 → 候选里必须带原始值.
#   口径 (全部来自 fetch_realtime 腾讯, D0 当日):
#     amp           日内振幅% = (最高-最低)/昨收*100
#     gap_up        开盘涨幅% = (开盘/昨收-1)*100
#     sealed        收盘/当前价 ≥ 涨停价*0.995 → 是否封住
#     touched_high  当日最高 ≥ 涨停价*0.995 → 是否触板
#   取不到 (行情源缺该票或字段缺失) → 写 None, 不按 0 猜、不用近似值顶替.
#   注意: 短线池 (ZTPool/QSPool) 没有 amp/gap_up; 只有腾讯行情有 (lessons #47/#62).
# ============================================================
RT_BOARD_FIELDS = ('amp', 'gap_up', 'sealed', 'touched_high')

def attach_rt_fields(rows, rt_map):
    """给候选行就地补 D0 盘口原始值; rt_map 里没有该票 → 四个字段全 None."""
    for r in rows or []:
        q = (rt_map or {}).get(r.get('code')) or {}
        for k in RT_BOARD_FIELDS:
            r[k] = q.get(k)
    return rows

# ============================================================
# s10 龙虎榜异动 Rumor Scanner (lessons #52)
# 东财龙虎榜 datacenter 接口. 放宽条件: 龙虎榜上榜=强信号, 不强制 ∩ ZT/QSPool.
# 盘中回退 D-1 (今日龙虎榜收盘后 ~15:30 才出). lessons #52: score≥40 → 只要上榜就进
# ============================================================
def fetch_lhb_detail(date_str=None, force_date=False):
    """东财龙虎榜当日明细 (s10 与 T+1 个股闸门共用, 不重复抓同一接口).

    盘中回退 D-1 (今日龙虎榜收盘后 ~15:30 才出). 返回 (query_date, detail):
      detail = {'codes': set(), 'net': {code: 元}, 'buy': {...}, 'sell': {...}, 'explain': {...}}
    接口空/解析失败 → 各字段为空, 不造数据 (调用方自己降级).
    """
    if date_str is None:
        date_str = datetime.now().strftime('%Y%m%d')
    query_date = date_str
    import datetime as _dt
    now_hour = _dt.datetime.now().hour
    if now_hour < 16 and not force_date:
        query_date = (_dt.datetime.strptime(date_str, '%Y%m%d') - _dt.timedelta(days=1)).strftime('%Y%m%d')

    detail = {'codes': set(), 'net': {}, 'buy': {}, 'sell': {}, 'explain': {}}
    url = ('https://datacenter-web.eastmoney.com/api/data/v1/get'
           '?sortColumns=TRADE_DATE&sortTypes=-1&pageSize=80&pageNumber=1'
           '&reportName=RPT_DAILYBILLBOARD_DETAILSNEW&columns=ALL'
           '&filter=(TRADE_DATE%3D%27{}%27)'.format(
               query_date[:4]+'-'+query_date[4:6]+'-'+query_date[6:8]))
    headers = {'Referer': 'https://data.eastmoney.com/'}
    raw = http_get(url, headers=headers)
    if not raw:
        return query_date, detail
    try:
        j = json.loads(raw) if isinstance(raw, str) else raw
        result = j.get('result') or {}
        items = (result or {}).get('data') or []
        for it in items:
            code = str(it.get('SECURITY_CODE', '') or '')
            if not code: continue
            detail['codes'].add(code)   # 纯 code, 不带 0./1. 前缀!
            # 东财 RPT_DAILYBILLBOARD_DETAILSNEW 真实字段:
            # BILLBOARD_BUY_AMT/BILLBOARD_SELL_AMT/BILLBOARD_NET_AMT (榜单买卖额),
            # SUM_BUY_AMT/SUM_SELL_AMT (上榜合计), 旧代码读的 BUY_AMT/SELL_AMT 不存在 → 净买恒为 0
            b = (it.get('BILLBOARD_BUY_AMT') or it.get('SUM_BUY_AMT')
                 or it.get('BUY_AMT') or 0)
            s = (it.get('BILLBOARD_SELL_AMT') or it.get('SUM_SELL_AMT')
                 or it.get('SELL_AMT') or 0)
            net = it.get('BILLBOARD_NET_AMT')
            if net is None:
                net = it.get('NET_BS_AMT')
            if net is None:
                net = float(b) - float(s)
            detail['net'][code] = float(net)
            detail['buy'][code] = float(b)
            detail['sell'][code] = float(s)
            detail['explain'][code] = str(it.get('EXPLAIN', '') or '')[:30]
    except (ValueError, TypeError, KeyError, AttributeError) as e:
        print(f'  ⚠️ 龙虎榜解析失败: {type(e).__name__}: {e}')
        record_issue('lhb', 'parse', f'{type(e).__name__}: {e}')
    return query_date, detail

def fetch_lhb_net_map(date_str=None, force_date=False):
    """T+1 个股闸门只要净买额: 返回 (query_date, {code: 净买额(亿元)}); 接口空 → ({}, 空 dict)."""
    qdate, detail = fetch_lhb_detail(date_str, force_date=force_date)
    return qdate, {c: round(v / 1e8, 2) for c, v in detail['net'].items()}

def scan_dragon_tiger(date_str=None, top_n=5, force_date=False):
    if date_str is None:
        date_str = datetime.now().strftime('%Y%m%d')
    results = []
    query_date, lhb = fetch_lhb_detail(date_str, force_date=force_date)
    lhb_codes = lhb['codes']
    lhb_net_buy = lhb['net']
    lhb_buy = lhb['buy']
    lhb_sell = lhb['sell']
    lhb_explain = lhb['explain']

    if not lhb_codes:
        print(f'  🐉 s10 龙虎榜: {query_date} 上榜 0 只 (接口空或盘中未出)')
        return []

    # 拉实时只拉龙虎榜上榜的纯 code
    rt_map = fetch_realtime(list(lhb_codes)[:120]) if lhb_codes else {}

    for code, rt in rt_map.items():
        # fetch_realtime 返回 dict key 就是原始传入的纯 code, 直接 match
        if code not in lhb_codes: continue
        if not is_mainboard(code): continue
        mv = rt.get('float_mv', 0)
        if mv > MAX_MV: continue

        score = 50
        reasons = ['龙虎榜上榜']
        nb = lhb_net_buy.get(code, 0)
        buy = lhb_buy.get(code, 0)
        sell = lhb_sell.get(code, 0)
        if nb > 0:
            score += 20; reasons.append(f'净买+{nb/1e8:.1f}亿')
        elif nb < 0:
            reasons.append(f'净卖{nb/1e8:.1f}亿')
        if buy > 0 and sell > 0:
            br = round(buy / (buy + sell) * 100)
            if br >= 60:
                score += 10; reasons.append(f'买占比{br}%')
            elif br <= 40:
                reasons.append(f'卖占比{100-br}%⚠️')
        # fetch_realtime 只产出 vol_yi (亿), 没有 turnover_wan; 旧条件读死字段恒 False
        if rt.get('touched_high') and rt.get('vol_yi', 0) > 0.3:   # 0.3 亿 = 3000 万
            score += 15; reasons.append('今日触板放量')
        if rt.get('sealed'):
            score += 10; reasons.append('今日封板')

        results.append({
            'code': code,
            'name': rt.get('name',''),
            'score': score,
            'pct': rt.get('pct', 0),
            'mv': mv, 'mv_basis': 'float',
            'reasons': reasons,  # 必须存 list, 前端 renderRow 用 .map() (lessons #56, 字符串会崩整页)
            'lhb': True,
            'lhb_date': query_date,
            'lhb_explain': lhb_explain.get(code, ''),
            'lhb_net_buy': round(nb/1e8, 2),
            # 盘口原始值 (只补字段, 不改判定): D0 振幅/开盘涨幅/封住/触板
            'amp': rt.get('amp'), 'gap_up': rt.get('gap_up'),
            'sealed': rt.get('sealed'), 'touched_high': rt.get('touched_high'),
        })

    # 确定性排序: score → 龙虎榜净买额降序 → 代码升序.
    # 旧实现只按 -score, 90 分并列时依赖 dict/set 迭代序, 每次运行 top2 名单都可能不同.
    results.sort(key=lambda x: (-x['score'], -(x.get('lhb_net_buy') or 0), x['code']))
    # 放宽: 不卡 score≥40, 只要上榜就出 (但 top_n 截断)
    results = results[:top_n]
    print(f'  🐉 s10 龙虎榜: {query_date} 上榜 {len(lhb_codes)} 只 → 主板流通市值≤100亿 {len(results)} 只')
    return results

# ============================================================
# 🕳️ 策略⑪ 提前埋伏 (影子版, lessons #59 / #61)
#   D 日收盘筛池: 东财 QSPool(强势股池) → 主板 / 流通市值≤100亿 / 当日未封板 /
#   涨幅 +1%~+9.5% / 换手率≥5% / 成交额≥1亿 / 板块热榜共振 (同行业今日有涨停)
#   影子语义: 只出名单+分数; 不占仓位、不推送、不进权重导出;
#             与 s8/s9 同票时让位给 s8/s9; 情绪冰点期不做 top2 截断 (无仓位风险)
#   D+1 五档挂单 (spec docs/SPEC-s11-五档埋伏-v4.md):
#     负档 L1/L2/L3 = 0.970P/0.950P/0.930P (低吸), 正档 M1/M2 = 1.035P/1.070P (追强确认);
#     每档 1.2%, 五档满配 6% (= 铁律3 单票上限; 影子版不占仓位)
#     止损: 负档 max(成本×0.93, 0.905P) / 正档 max(成本×0.95, 0.990P)
#     止盈: 负档 T+1 冲 成本×1.08 未封则卖 / 正档 T+1 冲 成本×1.05 未封则卖, T+1 收盘<成本当日清
#     撤单: 触板全撤 / 14:45 未成交全撤 / 放量1.5倍下杀 / 板块-2% / 跌停封死;
#           负档跌破 0.905P 撤, 正档跌破 P 撤 (强势被证伪)
#     正档硬约束: 限价单, 开盘已跳过档位则不成交, 不追市价. 影子版只展示计划, 不下单.
#   资金流软加分: 现有池/腾讯字段无此数据, 东财 push2his fflow 在本环境 RemoteDisconnected
#     (lessons #52-B) → 按规格跳过, 不造数据
# ============================================================
S11_LADDER_VERSION = 'v4-5tier'   # 写入 plan, 便于三档/五档对照与回滚识别
S11_LEVELS = (('L1', 0.970), ('L2', 0.950), ('L3', 0.930),   # 负档: 低吸
              ('M1', 1.035), ('M2', 1.070))                  # 正档: 追强 (高风险)
S11_TRANCHE_PCT = 1.2         # 每档 1.2%, 五档满配 6% (影子版不占仓位)
S11_MAX_TOTAL_PCT = 6.0       # 五档满配 = 铁律3 单票上限
S11_GAP_ABANDON = -5.0        # 开盘 gap < -5% → 当日放弃 (承接崩)
S11_GAP_POS_START = 3.0       # -5%~+3% 五档全挂; +3%~+7% 只挂正档 M1/M2
S11_GAP_MAX = 7.0             # ≥+7% 不挂 (铁律6 竞价高开>7%放弃)
S11_STOP_NEG_COST = 0.93      # 负档止损 = max(成本×0.93, 0.905P)
S11_STOP_NEG_FLOOR = 0.905
S11_STOP_POS_COST = 0.95      # 正档止损 = max(成本×0.95, 0.990P): 追高仓不许回吐到 P 下方 1%
S11_STOP_POS_FLOOR = 0.99
S11_TP_NEG = 8.0              # 负档止盈: T+1 冲 成本×1.08 未封则卖
S11_TP_POS = 5.0              # 正档止盈: T+1 冲 成本×1.05 未封则卖 (追高仓目标必须更低)
SCORE_W_S11 = {'base': 10, 'sector_hot': 15, 'sector_mid': 10, 'sector_one': 5,
               'low_pct': 10, 'hs_mid': 10, 'amt_big': 10,
               'lb_high': 10, 'lb_mid': 5, 'touched_penalty': -10}

def s11_price(x):
    """价格一律 ROUND_HALF_UP 到 0.01 (spec §2). Python round() 是银行家舍入, 10.165→10.16 会算错."""
    return float(Decimal(str(x)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))

def s11_buy_levels(gap_pct):
    """D+1 开盘 gap → 挂单档位 (spec §4.2, 边界左闭右开). 返回 [] = 当日不挂单."""
    if gap_pct < S11_GAP_ABANDON: return []
    if gap_pct < S11_GAP_POS_START: return [name for name, _ in S11_LEVELS]
    if gap_pct < S11_GAP_MAX: return ['M1', 'M2']
    return []

def s11_stop_price(cost, p, tier='L2'):
    """止损: 正档(M*) max(成本×0.95, 0.990P) / 负档(L*) max(成本×0.93, 0.905P)."""
    if str(tier).startswith('M'):
        return s11_price(max(cost * S11_STOP_POS_COST, p * S11_STOP_POS_FLOOR))
    return s11_price(max(cost * S11_STOP_NEG_COST, p * S11_STOP_NEG_FLOOR))

def s11_build_plan(p, limit_up=None, prev=None, limit_down=None, p0_date=None):
    """D 日收盘生成 D+1 五档挂单计划 (spec §9.1): 只出档位表, gap 由 D+1 9:25 后现算.

    档位价 ≥ 涨停价×0.995 或 ≤ 跌停价×1.005 的档位当日不挂, 原因记入 skipped.
    limit_up/limit_down 必须是 **D+1 的** 涨跌停价 (由 P0 推: 主板 10% = P0×1.10 / P0×0.90),
    不能传 D 日腾讯 f[47]/prev, 否则边界基准日错位 (M1/M2 会被误跳).
    prev 仅作旧接口兜底: 未显式给 limit_down 时按 prev×0.90 计算.
    p0_date 写入 plan, 标明 P0 取的是哪一天的收盘价.
    """
    p = s11_price(p)
    if limit_down is None:
        limit_down = s11_price(prev * 0.90) if prev else None
    levels, size_pct, stops, tp_pct, skipped = {}, {}, {}, {}, []
    for tier, ratio in S11_LEVELS:
        price = s11_price(p * ratio)
        if limit_up and price >= limit_up * 0.995:
            skipped.append({'tier': tier, 'reason': 'near_limit_up'})
            continue
        if limit_down and price <= limit_down * 1.005:
            skipped.append({'tier': tier, 'reason': 'near_limit_down'})
            continue
        levels[tier] = price
        size_pct[tier] = S11_TRANCHE_PCT
        stops[tier] = s11_stop_price(price, p, tier)
        tp_pct[tier] = S11_TP_POS if tier.startswith('M') else S11_TP_NEG
    return {'p': p, 'p0_date': p0_date, 'ladder_version': S11_LADDER_VERSION,
            'levels': levels, 'size_pct': size_pct, 'stops': stops,
            'tp_pct': tp_pct, 'skipped': skipped}


def scan_pre_ambush(date_str=None, top_n=6, dedupe_codes=None, zt_list=None):
    """s11 入口: 异常隔离 — 池/实时接口失败或字段缺失只影响 s11, 输出 [] + 日志."""
    try:
        return _scan_pre_ambush(date_str, top_n, dedupe_codes, zt_list)
    except Exception as e:
        log.warning(f'  ❌ s11 提前埋伏失败, 输出空列表 (其他策略不受影响): '
                    f'{type(e).__name__}: {e}')
        record_issue('s11', 'exception', f'{type(e).__name__}: {e}')
        return []

def _scan_pre_ambush(date_str=None, top_n=6, dedupe_codes=None, zt_list=None):
    """提前埋伏 (影子版): D 日收盘筛池, 只出名单+分数+D+1 挂单价, 不参与仓位与推送.

    硬门槛 (量化规格): 主板 / 首板启动前 / 流通市值≤100亿 / 当日未封板 / 涨 +1%~+9.5% /
      换手≥5% / 成交额≥1亿 / 板块热榜共振 (同行业今日有涨停)
    首板前: QSPool `zttj` = {days: 统计窗口, ct: 窗口内涨停次数} (2026-12-16 实测,
      与 ZTPool `lbc` 交叉校验: 首开股份 3天3板 → zttj={days:3,ct:3}, lbc=3);
      `ct>=1` = 近几日涨停过 / 已连板 → 剔除; `zttj` 缺失按「未知」剔除并计数, 不猜.
    软加分: 板块涨停只数 / 低吸涨幅区间 / 换手适中 / 成交额 / 量比; 触板回落扣分
    让位: dedupe_codes (s8/s9 已选中的票) 直接跳过
    D+1 计划: 五档 L1/L2/L3(低吸)+M1/M2(追强) 各 1.2%, 满配 6%; 正档独立止损/止盈/撤单
      (详见 s11_build_plan 与 spec docs/SPEC-s11-五档埋伏-v4.md)
    """
    date_str = date_str or time.strftime('%Y%m%d')
    dedupe = set(dedupe_codes or ())
    qs, qs_qdate = fetch_push2ex_pool('QS', date_str)
    if not qs:
        print('  🕳️ s11 提前埋伏(影子): QSPool 空, 跳过')
        return []
    # 池内 qdate 才是数据的真实交易日: 盘前/跨日请求今天, 东财会返回上一交易日池.
    # 此时 P0 必须取池内收盘价 (D 收盘), 不能用腾讯实时 (可能是 D+1 盘中价).
    pool_date = str(qs_qdate or date_str)
    pool_is_current = (pool_date == date_str)
    if not pool_is_current:
        log.warning(f'  ⚠️ s11: QSPool qdate={pool_date} != 请求日 {date_str}, '
                    f'P0 按 {pool_date} 收盘价 (跨日/盘前, 不用次日实时价)')
    if zt_list is None:
        zt_list = scan_today_limit_up(date_str)

    # 板块热榜共振来源: 今日涨停池按 hybk 归因 (与 s9 同口径)
    sector_zt = {}
    for z in zt_list:
        hb = z.get('行业') or ''
        if hb: sector_zt[hb] = sector_zt.get(hb, 0) + 1

    pre, gave_way, recent_zt, bad_zttj = [], 0, 0, 0
    for p in qs:
        code = str(p.get('c') or '')
        name = p.get('n') or ''
        if not is_mainboard(code) or is_st_or_delist(name): continue
        pct = p.get('zdp', 0) or 0
        if not (1 <= pct <= 9.5): continue
        hs = p.get('hs', 0) or 0
        if hs < 5: continue
        amount = p.get('amount', 0) or 0
        if amount < 1e8: continue
        price = (p.get('p', 0) or 0) / 1000        # 东财池价格单位=厘
        ztp = (p.get('ztp', 0) or 0) / 1000
        if price <= 0 or ztp <= 0 or price >= ztp - 1e-6: continue   # 当日已封板
        hb = p.get('hybk') or ''
        if not hb or hb not in sector_zt: continue  # 板块热榜共振
        # 首板启动前: 近期涨停过 (含连板) 的票不埋伏; zttj 缺失不敢判定 → 同样剔除
        zttj = p.get('zttj')
        if not isinstance(zttj, dict) or zttj.get('ct') is None:
            bad_zttj += 1
            continue
        if (zttj.get('ct') or 0) >= 1:
            recent_zt += 1
            continue
        if code in dedupe:                          # 让位给 s8/s9
            gave_way += 1
            continue
        pre.append({'code': code, 'name': name, 'pct': pct, 'hs': hs,
                    'amount': amount, 'price': price, 'hybk': hb})
    if bad_zttj:
        log.warning(f'  ⚠️ s11: {bad_zttj} 只 QSPool 行缺 zttj 涨停统计, 按「未知」剔除')
    if not pre:
        print(f'  🕳️ s11 提前埋伏(影子): 硬门槛后 0 只'
              f' (剔除近期涨停/连板 {recent_zt} 只'
              f'{f", 缺 zttj {bad_zttj} 只" if bad_zttj else ""}'
              f'{f", 让位 s8/s9 {gave_way} 只" if gave_way else ""})')
        return []

    rt = fetch_realtime([x['code'] for x in pre])
    out = []
    for it in pre:
        q = rt.get(it['code']) or {}
        if not q: continue
        mv = q.get('float_mv', 0) or 0             # 流通市值 (亿元, 腾讯 f[44], 策略统一口径)
        if mv <= 0 or mv > MAX_MV: continue         # 流通市值 ≤100亿
        # 池数据日 == 请求日(今日) 时才用腾讯实时做二次确认; 跨日/盘前池是 D-1,
        # 实时价与涨幅已是 D+1 盘中口径, 混用会把 D+1 走势当成 D 信号.
        pct_rt = q.get('pct', it['pct']) if pool_is_current else it['pct']
        if not (1 <= pct_rt <= 9.5): continue
        if pool_is_current and q.get('sealed'): continue   # 收盘未封板
        # P0 = 信号日 D 的收盘价: 今日数据用实时价; 跨日/盘前回退池内 p (D 收盘)
        p0 = (q.get('price') or it['price']) if pool_is_current else it['price']
        hs, amount, hb = it['hs'], it['amount'], it['hybk']

        score, reasons = SCORE_W_S11['base'], []
        n = sector_zt.get(hb, 0)
        if n >= 3:   score += SCORE_W_S11['sector_hot'];  reasons.append(f'{hb}{n}只涨停')
        elif n == 2: score += SCORE_W_S11['sector_mid'];  reasons.append(f'{hb}{n}只涨停')
        else:        score += SCORE_W_S11['sector_one']
        if pct_rt <= 5: score += SCORE_W_S11['low_pct']; reasons.append(f'低吸{pct_rt:.1f}%')
        if 5 <= hs <= 12: score += SCORE_W_S11['hs_mid']; reasons.append(f'换手{hs:.1f}%')
        if amount >= 2e8: score += SCORE_W_S11['amt_big']
        # 量比只认腾讯 f[49] (2026-12-17 实测: QSPool 的 lb 与 f49 相关仅 0.17, 不是量比, lessons #65).
        # 跨日池的 f49 是 D+1 盘中口径, 与 D 信号不同源 → 记 None, 不拿池内 lb 顶替.
        vr = q.get('vol_ratio') if pool_is_current else None
        if vr is not None:
            if vr >= 1.5:   score += SCORE_W_S11['lb_high']; reasons.append(f'量比{vr:.1f}')
            elif vr >= 1.0: score += SCORE_W_S11['lb_mid']
        if pool_is_current and q.get('touched_high'):
            score += SCORE_W_S11['touched_penalty']; reasons.append('⚠️触板回落')

        out.append({
            'code': it['code'], 'name': it['name'], 'hybk': hb,
            'pct': round(pct_rt, 2), 'to': round(hs, 1),
            'amt': round(amount / 1e8, 2), 'mv': round(mv, 1), 'mv_basis': 'float',
            'vol_ratio': round(vr, 1) if vr is not None else None,   # 量比 (腾讯 f[49])
            # 盘口原始值 (只补字段, 不改判定): 跨日/盘前池的腾讯行情是 D+1 口径,
            # 与 D 信号不同源 → 一律 None, 不拿次日盘中值冒充 D0 (同 vol_ratio 的处理)
            **{k: (q.get(k) if pool_is_current else None) for k in RT_BOARD_FIELDS},
            'score': max(score, 1), 'reasons': reasons[:3],   # reasons 一律 list (lessons #56)
            # D+1 五档挂单计划: 基准 = D 收盘 P0, 涨跌停由 P0 推 (不能用腾讯 f47/prev 的 D 日口径)
            'plan': s11_build_plan(p0, limit_up=s11_price(p0 * 1.10),
                                   limit_down=s11_price(p0 * 0.90), p0_date=pool_date),
        })

    # 确定性排序: 分数 → 涨幅 → 代码
    out.sort(key=lambda x: (-x['score'], x['pct'], x['code']))
    out = out[:top_n]
    print(f'  🕳️ s11 提前埋伏(影子): 候选 {len(pre)} 只 → 出 {len(out)} 只'
          f' | 剔除近期涨停/连板 {recent_zt} 只'
          f'{f", 缺 zttj {bad_zttj} 只" if bad_zttj else ""}'
          f'{f", 让位 s8/s9 {gave_way} 只" if gave_way else ""}'
          f' | 只观察, 不占仓位/不推送/不进权重')
    if out:
        print(f'     D+1 挂单({S11_LADDER_VERSION}): 基准 {pool_date} 收盘 P0'
              f' | -5~+3% 五档 L1/L2/L3/M1/M2 各{S11_TRANCHE_PCT}%'
              f' (满配{S11_MAX_TOTAL_PCT}%) | +3~+7% 只挂 M1/M2 | ≥+7% 不挂 | <-5% 放弃')
        print(f'     负档止损 max(成本×{S11_STOP_NEG_COST}, {S11_STOP_NEG_FLOOR}P) / '
              f'正档止损 max(成本×{S11_STOP_POS_COST}, {S11_STOP_POS_FLOOR}P)'
              f' | 正档限价不追市价, 跌破 P 撤未成交正档')
        print('     ℹ️ 资金流软加分未启用: 现有池/腾讯字段无 D-1 多日净流入 (不造数据, 见 lessons #58)')
    return out

# ============================================================
# 🔥 妖股榜 (纯展示, spec docs/SPEC-全市场主板-多头刚启动榜.md)
#   2026-12-17 升级: 单榜「全市场主板 · 多头刚启动」(小市值榜与强势榜合并后的唯一榜单)
#   全市场池: 新浪 Market_Center.getHQNodeData node=hs_a (56 页 ≈5581 只, 主板 3193)
#     现有 ZTPool∪QSPool 只有几十只、且 QSPool 漏 19/32 涨停, 撑不起全市场扫描
#   硬过滤: 主板 600/601/603/605/000/001/002/003, 排除 300/301/688/8xx/4xx 与 ST/退
#   涨停剔除三判: p >= ztp / 腾讯 sealed / code ∈ ZTPool, 任一命中即剔除, 名单与计数写 meta
#   基础门槛: 涨幅 0~9.5% / 换手 ≥3% / 成交额 ≥1.5 亿 / 总市值 15~100 亿
#   多头刚启动: MA5>MA10>MA20 + MA5 上穿 MA10 在 3 日内 + 站上 MA20 ≤10 日 + MA20 近 3 日上行
#   防追高: 距 MA20 ≤20% 且近 5 日涨幅 ≤15%
#   首次启动: 近 5 日无涨停 (zt5=0), 硬条件
#   放量: 量比 ≥1.5 (HOT_MIN_VOL_RATIO; 腾讯 f[49] 实时量比; QSPool 的 lb 不是量比, lessons #62)
#   资金流: 东财 emdatah5 getDBHistoryData 日序列合成 1/2/3/5/10 日 + 连续净流入天数
#     (push2his 在本环境 TLS 断, 不可用; 新浪资金流口径不同, 禁止混用/相加, lessons #58)
#   总市值: 新浪 mktcap(万元→亿) 优先, 回退腾讯 f[45]; 禁止用 ltsz / 腾讯 f[44] (流通市值)
#   日 K: 新浪 60 根不复权 (唯一可用历史源, ifzq 已 WAF 501), 复用 .cache/kline (1h TTL)
#   定位: 不进 counts / 仓位 / 推送 / 权重 / 回测归档; 失败只 warning, 不阻塞 run_all
# ============================================================
HOT_TOP_N = 5                  # 榜单上限 (不足 5 只如实少于 5, 不放宽门槛凑数)
HOT_MIN_PCT = 0.0              # 今日涨幅下限 (%)
HOT_MAX_PCT = 9.5              # 今日涨幅上限 (%): 逼近涨停的追高票不进榜
HOT_MIN_TURNOVER = 3.0         # 换手下限 (%)
HOT_MIN_AMOUNT_YI = 1.5        # 成交额下限 (亿元)
HOT_MV_MIN_YI = 15.0           # 总市值下限 (亿元, 剔除迷你壳)
HOT_MV_MAX_YI = 100.0          # 总市值上限 (亿元)
HOT_MIN_VOL_RATIO = 1.5        # 量比下限 (倍, 腾讯 f[49])
HOT_MA_CROSS_DAYS = 3          # MA5 上穿 MA10 必须发生在近 N 日内 (含今日)
HOT_MA20_ABOVE_MAX = 5         # 站上 MA20 的天数上限 (超过=已走一段, 不追)
HOT_MA20_SLOPE_DAYS = 3        # MA20 上行观察期 (今日 vs 3 日前)
HOT_MA20_PREV_SLOPE_MAX = 0.2  # 拐头前 MA20 的 3 日斜率上限 (%) = MA20[t-3]/MA20[t-6]-1
HOT_MAX_DIST_MA20_PCT = 20.0   # 距 MA20 上限 (%)
HOT_MAX_R5_PCT = 15.0          # 近 5 日涨幅上限 (%)
HOT_MAX_R20_PCT = 25.0         # 近 20 日涨幅上限 (%)
HOT_ZT5_LOOKBACK = 5           # 首次启动: 近 N 日涨停次数必须 = 0
HOT_KLINE_BARS = 60            # 新浪日 K 长度 (够 MA20 + 3 日斜率 + 10 日涨停统计)
HOT_MIN_BARS = 26              # 算 MA20[t-6] (B3 前期斜率) + 近 5/20 日涨幅的最少 K 数
HOT_FLOW_WINDOWS = (1, 2, 3, 5, 10)   # 资金流窗口 (交易日)
HOT_RANGE_DAYS = 10            # 区间净额窗口
HOT_STREAK_TAG_MIN = 3         # 连续净流入标签阈值 (日)
HOT_WORKERS = 8                # 资金流/日K 并发
HOT_QUOTE_WORKERS = 6          # 腾讯批量行情并发批数
HOT_QUOTE_BATCH = 80           # 腾讯单批上限 (实测 ≤80 稳妥)
HOT_LIST_PAGES = 80            # 全市场列表翻页上限 (实测 56 页, 留冗余)
HOT_HTTP_TIMEOUT = 8           # 单请求超时 (秒)
HOT_TOTAL_BUDGET_MS = 25000    # 榜单总预算 (毫秒)
HOT_SESSION_FINAL = '15:05'    # 收盘定稿时点
HOT_SCORE_CAP = 100            # 妖股分上限
HOT_ZT10_RATE = 9.8            # 涨停判定: 收盘涨幅 ≥9.8% (主板 10% 的舍入容差)
HOT_FLOW_UT = 'b2884a393a59ad64002292a3e90d46a5'
# emdatah5 fields2 顺序: f51 日期 / f52 主力 / f53 小单 / f54 中单 / f55 大单 / f56 特大单 /
#   f57~f61 占比 / f62 收盘 / f63 涨跌幅 → 索引 0/1/4/5/11
HOT_FLOW_FIELDS2 = 'f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63'
HOT_IDX_DATE, HOT_IDX_MAIN, HOT_IDX_LG, HOT_IDX_XL, HOT_IDX_CLOSE = 0, 1, 4, 5, 11

def _hot_yi(row, idx):
    """单值 元 → 亿元, 保留 2 位; 字段异常返回 None (缺失一律 null, 不写 0)."""
    try:
        return round(float(row[idx]) / 1e8, 2)
    except (TypeError, ValueError, IndexError):
        return None

def _hot_window_sum(rows, idx, n):
    """最近 n 个交易日合计, 元 → 亿元 (spec §6.5): 行数不足返回 None, 不补 0、不缩短窗口."""
    if not rows or len(rows) < n: return None
    try:
        return round(sum(float(r[idx]) for r in rows[-n:]) / 1e8, 2)
    except (TypeError, ValueError, IndexError) as e:
        log.warning(f'  ⚠️ 妖股榜窗口求和失败 idx={idx} n={n}: {type(e).__name__}: {e}')
        return None

def _hot_series(rows, idx):
    """原始元值序列: 连续天数必须用原始值判断正负, 不受展示舍入影响 (spec §6.5-6)."""
    out = []
    for r in rows or []:
        try:
            out.append(float(r[idx]))
        except (TypeError, ValueError, IndexError):
            return []
    return out

def _hot_streak(values):
    """连续净流入天数 (spec §7): 从最新往前数, 严格 >0 才算, =0/负立即断; 无数据 None."""
    if not values: return None
    n = 0
    for v in reversed(values):
        if v > 0: n += 1
        else: break
    return n

def _to_sina_symbol(code):
    """纯代码 → 新浪 symbol: 沪 6/9 开头用 sh, 其余 sz (本榜单只涉及 60x/00x)."""
    s = str(code)
    return ('sh' if s.startswith(('6', '9')) else 'sz') + s

def _kline_fallback(code, days):
    """新浪日K失败 → 腾讯日K兜底 (多源接入层 strategies/datasource.py)。字段与新浪对齐。"""
    try:
        from strategies import datasource as _ds
        bars = _ds.kline_tencent(code, days)
        if bars:
            log.warning(f'  🔌 日K兜底: {code} 新浪失败 → 腾讯')
            return [{'day': b['date'], 'open': b['open'], 'high': b['high'],
                     'low': b['low'], 'close': b['close'], 'volume': b['volume']} for b in bars]
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        pass
    return []


def fetch_sina_kline(code, days=HOT_KLINE_BARS, use_cache=True):
    """新浪日 K (唯一可用历史 K 线源; 东财 push2his / 腾讯 ifzq 在本环境不可用).

    run_all 不能 import backtest (backtest.rule_diff() 反向 import run_all, 会循环依赖),
    故这里复制一份等价实现; 缓存路径/结构与 backtest 相同 (.cache/kline, 1 小时有效).
    """
    cache_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.cache', 'kline')
    cp = os.path.join(cache_dir, f'_kline_{code}.json')
    if use_cache and os.path.exists(cp):
        try:
            with open(cp) as f: cached = json.load(f)
            if (cached.get('ts', 0) + 3600) > datetime.datetime.now().timestamp():
                return cached.get('data') or []
        except (OSError, ValueError) as e:
            log.warning(f'  ⚠️ 日K缓存读取失败 {code}: {type(e).__name__}: {e}')
    url = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
           f'CN_MarketData.getKLineData?symbol={_to_sina_symbol(code)}'
           f'&scale=240&ma=no&datalen={days}')
    raw = http_get_bytes(url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=HOT_HTTP_TIMEOUT)
    if not raw:
        return _kline_fallback(code, days)
    try:
        text = raw.decode('utf-8', 'ignore').strip()
        if text.startswith('var '):
            text = re.sub(r'^var \w+\s*=\s*', '', text)
        data = json.loads(text)
    except (ValueError, UnicodeDecodeError) as e:
        log.warning(f'  ⚠️ 新浪日K解析失败 {code}: {type(e).__name__}: {e}')
        return []
    if not isinstance(data, list): return _kline_fallback(code, days)
    if not data:
        return _kline_fallback(code, days)
    try:
        os.makedirs(cache_dir, exist_ok=True)
        with open(cp, 'w') as f:
            json.dump({'ts': int(datetime.datetime.now().timestamp()), 'data': data}, f)
    except OSError as e:
        log.warning(f'  ⚠️ 日K缓存写入失败 {code}: {type(e).__name__}: {e}')
    return data

def fetch_em_flow_history(code):
    """东财 emdatah5 多日资金流 (唯一可用源, lessons #58 §2).

    返回按日期升序的行: [日期, 主力f52, 小单f53, 中单f54, 大单f55, 特大单f56,
      占比×5, 收盘f62, 涨跌幅f63]; 失败返回 [] (由调用方标 flow=null, 不造数据).
    """
    secid = ('1.' if str(code).startswith(('6', '9')) else '0.') + str(code)
    url = ('https://emdatah5.eastmoney.com/dc/ZJLX/getDBHistoryData'
           f'?secid={secid}&fields1=f1,f2,f3&fields2={HOT_FLOW_FIELDS2}&ut={HOT_FLOW_UT}')
    raw = http_get(url, headers={'Referer': 'https://emdatah5.eastmoney.com/dc/zjlx/history',
                                 'User-Agent': 'Mozilla/5.0'}, timeout=HOT_HTTP_TIMEOUT)
    if not raw: return []
    try:
        data = json.loads(raw)
    except ValueError as e:
        log.warning(f'  ⚠️ emdatah5 解析失败 {code}: {type(e).__name__}: {e}')
        return []
    if data.get('rc') not in (0, '0'):
        log.warning(f'  ⚠️ emdatah5 返回 rc={data.get("rc")} {code} (ut 缺失/接口变更?)')
        return []
    rows = ((data.get('data') or {}).get('klines')) or []
    return [str(r).split(',') for r in rows if r]

_SINA_MARKET_API = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
                    'Market_Center.')

def _sina_market_total(timeout=HOT_HTTP_TIMEOUT):
    """新浪 hs_a 全市场 A 股总数 (getHQNodeStockCount, 实测 "5581"); 拿不到返回 None.

    只用来判断「应收几页」: 空页在两个接口里都长成 [], 没有总数就无法区分
    「真末页」和「中途抽风」→ 会把半份池当全市场.
    """
    raw = http_get_bytes(_SINA_MARKET_API + 'getHQNodeStockCount?node=hs_a',
                         headers={'User-Agent': 'Mozilla/5.0',
                                  'Referer': 'https://finance.sina.com.cn/'},
                         timeout=timeout)
    if not raw: return None
    try:
        return int(raw.decode('gbk', 'ignore').strip().strip('"'))
    except (TypeError, ValueError):
        return None

def fetch_sina_market_list(timeout=HOT_HTTP_TIMEOUT, max_pages=HOT_LIST_PAGES):
    """新浪全市场 A 股快照 —— 全市场主板池的唯一来源 (东财 ZT/QS 池只有几十只, 撑不起扫描).

    接口: `Market_Center.getHQNodeData?node=hs_a&num=100&page=N` (num 服务端封顶 100).
    实测 2026-12-17: 56 页 / 5581 只 / 串行 3.7s; 主板 3193 只, 非 ST 3053 只.
    字段 (GBK 编码; JSON 里是 \\u 转义, 按 gbk 解不报错):
      code=6位代码 / name / trade=现价(元) / changepercent=涨跌幅(%) / amount=成交额(元)
      turnoverratio=换手(%) / mktcap=总市值(万元) / nmc=流通市值(万元) / ticktime=HH:MM:SS(无日期)
    单位在入口归一: 成交额 元→亿元, 市值 万元→亿元. 任一页失败返回 {} (不拿半份数据出榜).
    翻页终止: 先用 getHQNodeStockCount 算应收页数; 应收页内出现空 [] 是异常 (末页与抽风同形),
    重试一次仍空就整份作废 —— 不能把空 data 当末页, 否则静默少几千只票.
    """
    out, t0 = {}, time.time()
    total = _sina_market_total(timeout)
    if total:
        expected_pages = min(max(1, -(-total // 100)), max_pages)
    else:
        expected_pages = None      # 总数拿不到 → 退回「满 100 条才翻下一页」的旧判定 (只降级)
        log.warning('  ⚠️ 全市场列表总数不可用 → 按页长判定末页 (可能少票, 已在结果里标降级)')
    for page in range(1, max_pages + 1):
        if expected_pages is not None and page > expected_pages: break
        url = (_SINA_MARKET_API +
               f'getHQNodeData?page={page}&num=100&sort=symbol&asc=1&node=hs_a')
        for attempt in range(2):
            raw = http_get_bytes(url, headers={'User-Agent': 'Mozilla/5.0',
                                               'Referer': 'https://finance.sina.com.cn/'},
                                 timeout=timeout)
            if raw is None:
                log.warning(f'  ⚠️ 全市场列表第 {page} 页失败 → 整份列表作废 (不拿半份出榜)')
                return {}
            try:
                rows = json.loads(raw.decode('gbk', 'ignore'))
            except (ValueError, UnicodeDecodeError) as e:
                log.warning(f'  ⚠️ 全市场列表解析失败 page={page}: {type(e).__name__}: {e}')
                return {}
            if not isinstance(rows, list):
                log.warning(f'  ⚠️ 全市场列表返回非数组 page={page}: {type(rows).__name__}')
                return {}
            # 应收页内空页 = 中途抽风; 末页/总数未知时空页按正常结束处理
            if rows or expected_pages is None or page >= expected_pages: break
            if attempt == 0:
                time.sleep(0.3)
                continue
            log.warning(f'  ⚠️ 全市场列表第 {page}/{expected_pages} 页为空 → 整份列表作废 (不拿半份出榜)')
            return {}
        if not rows: break
        for r in rows:
            code = str(r.get('code') or '')
            if not code or code in out: continue
            try:
                out[code] = {'code': code, 'name': str(r.get('name') or '').strip(),
                             'price': float(r.get('trade') or 0),
                             'pct': float(r.get('changepercent') or 0),
                             'turnover': float(r.get('turnoverratio') or 0),
                             'amount': round(float(r.get('amount') or 0) / 1e8, 4),
                             'total_mv': round(float(r.get('mktcap') or 0) / 1e4, 2)}
            except (TypeError, ValueError):
                continue
        if expected_pages is None and len(rows) < 100: break
    if total and len(out) < total:
        log.warning(f'  ⚠️ 全市场列表 {len(out)}/{total} 只 (差额为字段异常行, 未补 0)')
    print(f'  📡 全市场列表: {len(out)} 只 (新浪 hs_a 快照, {time.time() - t0:.1f}s)')
    return out

def _hot_flow_block(rows, session='final', today=None):
    """资金流块 (spec §6.3/§7/§9): 只认东财 emdatah5 日序列.

    盘中 (session=preview) 整块按「截至上一交易日」定稿: 当日未定格行不入窗口/连续天数,
    单独放 today_partial 只展示. 返回 (flow dict | None, emdatah5 收盘序列).
    """
    if not rows: return None, []
    today = today or time.strftime('%Y-%m-%d')
    cur, today_partial = list(rows), None
    if session == 'preview' and len(cur) > 1 and cur[-1][HOT_IDX_DATE] == today:
        last = cur[-1]
        today_partial = {'main': _hot_yi(last, HOT_IDX_MAIN), 'lg': _hot_yi(last, HOT_IDX_LG),
                         'xl': _hot_yi(last, HOT_IDX_XL),
                         'asof': f'{today} {time.strftime("%H:%M")}'}
        cur = cur[:-1]
    if not cur: return None, []
    inconsistent = False
    for r in cur:
        try:
            if abs(float(r[HOT_IDX_MAIN]) - (float(r[HOT_IDX_LG]) + float(r[HOT_IDX_XL]))) > 1:
                inconsistent = True
                break
        except (TypeError, ValueError, IndexError):
            inconsistent = True
            break
    flow = {}
    for name, idx in (('main', HOT_IDX_MAIN), ('lg', HOT_IDX_LG), ('xl', HOT_IDX_XL)):
        flow[name] = {f'd{n}': _hot_window_sum(cur, idx, n) for n in HOT_FLOW_WINDOWS}
    lg_d5, xl_d5 = flow['lg'].get('d5'), flow['xl'].get('d5')
    flow.update({
        'range10_main': flow['main'].get(f'd{HOT_RANGE_DAYS}'),
        'streak_main': _hot_streak(_hot_series(cur, HOT_IDX_MAIN)),
        'streak_lg': _hot_streak(_hot_series(cur, HOT_IDX_LG)),
        'streak_xl': _hot_streak(_hot_series(cur, HOT_IDX_XL)),
        'streak_asof': cur[-1][HOT_IDX_DATE],
        'asof': cur[-1][HOT_IDX_DATE],
        'provisional': bool(today_partial),
        'inconsistent': inconsistent,
        'divergence': bool(lg_d5 is not None and xl_d5 is not None
                           and lg_d5 * xl_d5 < 0 and abs(lg_d5 - xl_d5) >= 1.0),
        'today_partial': today_partial,
    })
    closes = []
    for r in cur:
        try:
            closes.append(float(r[HOT_IDX_CLOSE]))
        except (TypeError, ValueError, IndexError):
            closes = []
            break
    return flow, closes

def _hot_closes(bars, price, today):
    """日 K → 收盘序列: 丢掉 >= today 的当日/未完成根, 再用实时价补今日一根.

    新浪 getKLineData 盘中不含今日 K (实测 2026-12-17 12:58 末根仍是 12-16),
    收盘后可能含今日 K; 统一归一成「历史收盘 + 今日实时价」, 避免同一天算两次或被漏掉.
    """
    closes = []
    for b in bars or []:
        try:
            if str(b.get('day') or '') >= today: continue
            closes.append(float(b['close']))
        except (KeyError, TypeError, ValueError):
            return []
    if price and price > 0: closes.append(float(price))
    return closes

def price_return(closes, n):
    """n 个交易日涨幅 (%) = 最新收盘/现价 ÷ n 个交易日前收盘 - 1.

    closes 末尾一根是今日 (实时价或收盘价, 见 _hot_closes), 与妖股榜 r20 同口径.
    K 数不足 n+1 根 / 基准价非法 → None (缺失一律 null, 不按 0 猜).
    """
    if not closes or len(closes) < n + 1:
        return None
    try:
        base, last = float(closes[-(n + 1)]), float(closes[-1])
    except (TypeError, ValueError):
        return None
    if base <= 0:
        return None
    return round((last / base - 1) * 100, 2)

def _hot_ma_block(closes):
    """多头刚启动判定 (M5 口径, spec 合一 v1 §3), 返回 (是否满足, 明细 dict).

    条件: MA5>MA10>MA20; MA5 上穿 MA10 在 HOT_MA_CROSS_DAYS 日内 (含今日);
      站上 MA20 1~HOT_MA20_ABOVE_MAX 日; MA20 近 HOT_MA20_SLOPE_DAYS 日上行;
      且拐头前 MA20 的 3 日斜率 ≤ HOT_MA20_PREV_SLOPE_MAX% (前期走平, 不是已经在涨).
    明细字段单位: ma*=元, cross_days=金叉距今交易日 (0=今日), dist_ma20/r5/r20/%,
      prev_slope=MA20[t-3]/MA20[t-6]-1 (%).
    K 数不足 → status='insufficient' 且一律不通过 (不猜).
    """
    detail = {'status': 'insufficient', 'ma5': None, 'ma10': None, 'ma20': None,
              'cross_days': None, 'days_above_ma20': None, 'ma20_up': None,
              'prev_slope': None, 'dist_ma20': None, 'r5': None, 'r20': None}
    n = len(closes)
    if n < HOT_MIN_BARS: return False, detail

    def ma_at(end, k):
        w = closes[end - k + 1:end + 1]
        return sum(w) / k if len(w) == k else None

    today = n - 1
    ma5, ma10, ma20 = ma_at(today, 5), ma_at(today, 10), ma_at(today, 20)
    ma20_prev = ma_at(today - HOT_MA20_SLOPE_DAYS, 20)
    ma20_prev2 = ma_at(today - HOT_MA20_SLOPE_DAYS * 2, 20)
    if None in (ma5, ma10, ma20, ma20_prev, ma20_prev2): return False, detail
    cross_days = None
    for d in range(HOT_MA_CROSS_DAYS):
        i = today - d
        a5, a10 = ma_at(i, 5), ma_at(i, 10)
        p5, p10 = ma_at(i - 1, 5), ma_at(i - 1, 10)
        if None in (a5, a10, p5, p10): continue
        if a5 > a10 and p5 <= p10:
            cross_days = d
            break
    days_above = 0
    # i=19 是 20 日均线的最早可用下标 (closes[0:20]), 下界必须含 19, 否则少算 1 天
    for i in range(today, 18, -1):
        m = ma_at(i, 20)
        if m is not None and closes[i] > m: days_above += 1
        else: break
    dist = (closes[today] / ma20 - 1) * 100
    r5 = (closes[today] / closes[today - 5] - 1) * 100
    r20 = (closes[today] / closes[today - 20] - 1) * 100
    prev_slope = (ma20_prev / ma20_prev2 - 1) * 100
    detail.update({'status': 'ok', 'ma5': round(ma5, 3), 'ma10': round(ma10, 3),
                   'ma20': round(ma20, 3), 'cross_days': cross_days,
                   'days_above_ma20': days_above, 'ma20_up': bool(ma20 > ma20_prev),
                   'prev_slope': round(prev_slope, 3),
                   'dist_ma20': round(dist, 2), 'r5': round(r5, 2), 'r20': round(r20, 2)})
    ok = (ma5 > ma10 > ma20
          and cross_days is not None
          and 1 <= days_above <= HOT_MA20_ABOVE_MAX
          and ma20 > ma20_prev
          and prev_slope <= HOT_MA20_PREV_SLOPE_MAX)
    return ok, detail

def _hot_zt_count(closes, n):
    """近 n 个交易日涨停次数 (单日涨幅 ≥ HOT_ZT10_RATE): K 数不足返回 None (不按 0 猜)."""
    if len(closes) < n + 1: return None
    cnt = 0
    for i in range(len(closes) - n, len(closes)):
        prev = closes[i - 1]
        if prev > 0 and (closes[i] / prev - 1) * 100 >= HOT_ZT10_RATE:
            cnt += 1
    return cnt


def _hot_score(row):
    """启动分 0~100 (M5, spec 合一 v1 §4): 新鲜度30 + 量能25 + 涨幅20 + 换手15 + 成交额10.

    新鲜度 = 金叉天数(15) + 站上 MA20 天数(15): 越新越高, 这是「刚启动」的核心维度.
    量能 = 腾讯 f[49] 量比分档. zt10 / bottom_start 已摘掉 (前者恒 0, 后者恒 False, 空转占 20 分).
    缺失字段按 0 分, 不扣分 (接口失败不能被误判成「走势差」).
    """
    score = 0.0
    ma = row.get('ma') or {}
    cd = ma.get('cross_days')
    if cd is not None:
        score += 15 if cd == 0 else 10 if cd == 1 else 5     # 金叉越新越值钱
    above = ma.get('days_above_ma20')
    if above is not None and above >= 1:
        score += max(0, 15 - (above - 1) * 3)                # 1 日=15, 每多 1 日 -3
    vr = row.get('vol_ratio')
    if vr is not None:
        if vr >= 3:     score += 25
        elif vr >= 2.5: score += 22
        elif vr >= 2:   score += 18
        elif vr >= 1.5: score += 12
    pct = row.get('pct')
    if pct is not None:
        score += min(max(pct, 0.0), 10.0) / 10 * 20
    to = row.get('turnover')
    if to is not None:
        score += min(max(to - HOT_MIN_TURNOVER, 0.0) / 25, 1.0) * 15
    amt = row.get('amount')
    if amt is not None:
        score += min(max(amt - HOT_MIN_AMOUNT_YI, 0.0) / 18, 1.0) * 10
    return round(min(score, HOT_SCORE_CAP), 1)


def _hot_tags(row):
    """标签 (spec §6): 顺序固定, 最多 4 个; 一律 list (lessons #56)."""
    tags = []
    flow = row.get('flow') or {}
    ma = row.get('ma') or {}
    if ma.get('cross_days') is not None:
        tags.append('MA5今日金叉' if ma['cross_days'] == 0 else f'MA5金叉{ma["cross_days"]}日')
    streak = flow.get('streak_main')
    if streak is not None and streak >= HOT_STREAK_TAG_MIN:
        tags.append(f'连续{streak}日主力净流入')
    d5 = (flow.get('main') or {}).get('d5')
    if d5 is not None and d5 >= 3: tags.append(f'5日主力+{d5:.2f}亿')
    if flow.get('divergence'): tags.append('大单/特大单背离')
    if flow.get('provisional'): tags.append('资金流未定格')
    return tags[:4]


def _hot_sort_key(row):
    """排序键 (spec 合一 v1 §5): 启动分降序 → 5日主力净额降序(null 最后) → 成交额降序 → 代码升序.

    资金流不进启动分, 只做同分时的次级键; 总市值缺失的票排在有市值数据的票之后 (spec §11),
    保证全序、不依赖 dict/set 迭代序.
    """
    flow = row.get('flow') or {}
    d5 = (flow.get('main') or {}).get('d5')
    return (0 if row.get('total_mv') is not None else 1,
            -(row.get('score') or 0.0),
            -(d5 if d5 is not None else float('-inf')),
            -(row.get('amount') or 0.0),
            str(row.get('code') or ''))


HOT_FUNNEL_KEYS = ('universe', 'mainboard', 'non_st', 'not_limit_up', 'pct',
                   'turnover', 'amount', 'mv', 'vol_ratio', 'ma_bull', 'no_chase', 'zt5_zero')


def _hot_empty_board(session='final', reason='universe_unavailable', t0=None):
    """空榜 (接口失败/无合格标的): 结构与正常榜一致, 不读旧 JSON、不用昨日数据."""
    elapsed = int((time.time() - t0) * 1000) if t0 else 0
    return {'asof': time.strftime('%Y-%m-%d %H:%M:%S'), 'session': session,
            'unit': {'price': '元', 'pct': '%', 'total_mv': '亿元',
                     'amount': '亿元', 'flow': '亿元', 'vol_ratio': '倍'},
            'caliber': {'pool': 'sina_hs_a_full_market',
                        'flow': 'eastmoney_emdatah5_getDBHistoryData',
                        'kline': 'sina_daily_unadjusted',
                        'mv_basis': 'total'},
            'bull_start_top5': [],
            'meta': {'universe': 0, 'pool_zt': 0,
                     'funnel': {k: 0 for k in HOT_FUNNEL_KEYS},
                     'shortfall': HOT_TOP_N,
                     'flow_failed_codes': [], 'kline_failed_codes': [],
                     'insufficient_bars_codes': [], 'dropped_codes': [],
                     'zt_excluded_codes': [],
                     'zt_excluded_detail': {'p_gte_ztp': 0, 'sealed': 0, 'in_ztpool': 0},
                     'no_chase_rejected_codes': [], 'zt5_rejected_codes': [],
                     'mv_unknown_codes': [], 'vol_ratio_unknown_codes': [], 'zt10_unknown': 0,
                     'flow_degraded': False, 'partial': False, 'degraded': True,
                     'degraded_reasons': [reason], 'reason': reason,
                     'session': session, 'data_date': None, 'elapsed_ms': elapsed}}


def _hot_fetch_one(code):
    """单票两源独立拉取: 资金流日序列 + 新浪日 K, 任一失败不影响另一源."""
    return code, fetch_em_flow_history(code), fetch_sina_kline(code)


def scan_hot_boards(date_str=None, zt_pool=None, market=None, now=None):
    """妖股榜入口: 异常隔离 — 整榜失败只 warning 并返回空榜, 不阻塞 run_all (spec §7)."""
    try:
        return _scan_hot_boards(date_str, zt_pool, market, now)
    except Exception as e:
        log.warning(f'  ❌ 妖股榜失败, 输出空榜 (其他策略不受影响): '
                    f'{type(e).__name__}: {e}')
        record_issue('hot_boards', 'exception', f'{type(e).__name__}: {e}')
        return _hot_empty_board(reason='scan_failed')


def _scan_hot_boards(date_str=None, zt_pool=None, market=None, now=None):
    """全市场主板 · 多头刚启动单榜 (spec §2~§6): 纯展示, 不进 counts/仓位/推送/权重/归档."""
    t0 = time.time()
    date_str = date_str or time.strftime('%Y%m%d')
    today = (f'{date_str[:4]}-{date_str[4:6]}-{date_str[6:]}'
             if len(date_str) == 8 and date_str.isdigit() else time.strftime('%Y-%m-%d'))
    # 盘中/收盘: 15:05 前是 preview (资金流截至上一交易日), 收盘后 final
    now_str = now or time.strftime('%Y-%m-%d %H:%M')
    session = ('final' if (now_str[:10] > today
                           or (now_str[:10] == today and now_str[11:16] >= HOT_SESSION_FINAL))
               else 'preview')
    if market is None:
        market = fetch_sina_market_list()
    if not market:
        log.warning('  ⚠️ 妖股榜: 全市场列表不可用 → 空榜 (不读旧 JSON/不用昨日数据)')
        return _hot_empty_board(session=session, reason='universe_unavailable', t0=t0)

    degraded_reasons, partial = [], False
    if zt_pool is None:
        zt_pool, _qdate = fetch_push2ex_pool('ZT', date_str)
    if not zt_pool:
        degraded_reasons.append('ztpool_unavailable')
        partial = True      # 三判少一判 → 榜单可能含涨停票, 必须标不完整
        log.warning('  ⚠️ 妖股榜: ZTPool 不可用 → 涨停剔除第三判(∈ZTPool)失效, 榜单可能含涨停票')
    zt_rows = {str(r.get('c') or ''): r for r in (zt_pool or []) if r.get('c')}

    funnel = {k: 0 for k in HOT_FUNNEL_KEYS}
    funnel['universe'] = len(market)
    mb = []
    for code, row in market.items():
        if not is_mainboard(code): continue
        funnel['mainboard'] += 1
        if is_st_or_delist(row.get('name')): continue
        funnel['non_st'] += 1
        mb.append(row)

    # 腾讯批量行情: 量比 f[49] / sealed / 总市值 f[45]; 80 只/批, 6 批并发 (实测 39 批 1.4s)
    rt = {}
    batches = [mb[i:i + HOT_QUOTE_BATCH] for i in range(0, len(mb), HOT_QUOTE_BATCH)]
    exq = ThreadPoolExecutor(max_workers=HOT_QUOTE_WORKERS)
    try:
        for got in exq.map(lambda chunk: fetch_realtime([r['code'] for r in chunk]), batches):
            rt.update(got)
    finally:
        exq.shutdown(wait=False, cancel_futures=True)

    dropped, mv_unknown, vol_unknown, cand = [], [], [], []
    zt_excluded = []
    zt_detail = {'p_gte_ztp': 0, 'sealed': 0, 'in_ztpool': 0}
    for row in mb:
        code = row['code']
        q = rt.get(code) or {}
        price = q.get('price') or row.get('price') or 0
        if not price or price <= 0:
            dropped.append(code); continue
        # 涨停剔除三判 (任一命中即剔除, 计数写 meta):
        #   ① p >= ztp: 池内价格≥池内涨停价, 或现价≥腾讯 f47 涨停价 (非池票的等价形态)
        #   ② 腾讯 sealed (现价 ≥ 涨停价×0.995)
        #   ③ code ∈ ZTPool
        hit = []
        try:
            zr = zt_rows.get(code) or {}
            p_pool, ztp_pool = float(zr.get('p') or 0), float(zr.get('ztp') or 0)
        except (TypeError, ValueError):
            p_pool = ztp_pool = 0.0
        ztp_hit = p_pool > 0 and ztp_pool > 0 and p_pool >= ztp_pool
        try:
            limit_up = float(q.get('limit_up') or 0)
        except (TypeError, ValueError):
            limit_up = 0.0
        if not ztp_hit and limit_up > 0 and price >= limit_up:
            ztp_hit = True
        if ztp_hit: hit.append('p_gte_ztp')
        if q.get('sealed'): hit.append('sealed')
        if code in zt_rows: hit.append('in_ztpool')
        if hit:
            zt_excluded.append(code)
            for k in hit: zt_detail[k] += 1
            continue
        funnel['not_limit_up'] += 1
        pct = q.get('pct') if q.get('pct') is not None else row.get('pct')
        try:
            pct = float(pct)
        except (TypeError, ValueError):
            dropped.append(code); continue
        if not (HOT_MIN_PCT <= pct <= HOT_MAX_PCT): continue
        funnel['pct'] += 1
        turnover = row.get('turnover')
        if turnover is None or turnover < HOT_MIN_TURNOVER: continue
        funnel['turnover'] += 1
        amount_yi = row.get('amount')
        if amount_yi is None or amount_yi < HOT_MIN_AMOUNT_YI: continue
        funnel['amount'] += 1
        # 总市值: 新浪 mktcap(万元→亿) 优先, 回退腾讯 f[45]; 禁止用 nmc/流通市值 (lessons #62)
        mv = row.get('total_mv') or q.get('total_mv') or None
        if not mv:
            mv_unknown.append(code)          # 缺失: 无法判断市值门槛 → 不上榜 (不补 0 不猜)
            continue
        if not (HOT_MV_MIN_YI <= mv <= HOT_MV_MAX_YI): continue
        funnel['mv'] += 1
        vol_ratio = q.get('vol_ratio')       # 真实量比 = 腾讯 f[49]; QSPool lb 不是量比 (#62)
        if vol_ratio is None:
            vol_unknown.append(code); continue
        if vol_ratio < HOT_MIN_VOL_RATIO: continue
        funnel['vol_ratio'] += 1
        cand.append({'code': code, 'name': row.get('name') or '', 'price': price,
                     'pct': pct, 'turnover': turnover, 'amount': amount_yi,
                     'mv': mv, 'vol_ratio': vol_ratio})

    # 资金流 + 日K 并发 (门槛后实测约 100 只); 总预算超时返回已完成部分
    results, timeout_hit = {}, False
    ex = ThreadPoolExecutor(max_workers=HOT_WORKERS)
    try:
        futs = [ex.submit(_hot_fetch_one, c['code']) for c in cand]
        deadline = t0 + HOT_TOTAL_BUDGET_MS / 1000.0
        try:
            for fut in as_completed(futs, timeout=max(0.1, deadline - time.time())):
                code, flow_rows, bars = fut.result()
                results[code] = (flow_rows, bars)
        except FutureTimeout:
            timeout_hit = True
            log.warning(f'  ⚠️ 妖股榜超出 {HOT_TOTAL_BUDGET_MS}ms 预算, 返回已完成部分')
    finally:
        ex.shutdown(wait=False, cancel_futures=True)

    rows, failed_flow, failed_kline = [], [], []
    insufficient, no_chase_rejected, zt5_rejected = [], [], []
    zt10_unknown = 0
    for c in cand:
        got = results.get(c['code'])
        flow_rows, bars = got if got else ([], [])
        if not flow_rows: failed_flow.append(c['code'])
        if not bars: failed_kline.append(c['code'])
        flow, _em_closes = _hot_flow_block(flow_rows, session, today)
        closes = _hot_closes(bars, c['price'], today)
        if len(closes) < HOT_MIN_BARS:
            insufficient.append(c['code']); continue
        ma_ok, ma = _hot_ma_block(closes)
        if not ma_ok: continue
        funnel['ma_bull'] += 1
        # 防追高: 距 MA20 ≤20% 且近 5 日 ≤15% 且近 20 日 ≤25% (三条同时生效, spec 合一 v1 §3.5)
        if (ma['dist_ma20'] > HOT_MAX_DIST_MA20_PCT or ma['r5'] > HOT_MAX_R5_PCT
                or ma['r20'] > HOT_MAX_R20_PCT):
            no_chase_rejected.append(c['code']); continue
        funnel['no_chase'] += 1
        # 首次启动: 近 5 日无涨停 (硬条件); zt5 未知不按 0 猜 → 剔除
        zt5 = _hot_zt_count(closes, HOT_ZT5_LOOKBACK)
        if zt5 is None:
            insufficient.append(c['code']); continue
        if zt5 != 0:
            zt5_rejected.append(c['code']); continue
        funnel['zt5_zero'] += 1
        zt10 = _hot_zt_count(closes, 10)
        if zt10 is None: zt10_unknown += 1
        row = {'rank': 0, 'code': c['code'], 'name': c['name'],
               'price': round(c['price'], 2), 'pct': round(c['pct'], 2),
               'total_mv': round(c['mv'], 2), 'turnover': round(c['turnover'], 1),
               'amount': round(c['amount'], 2), 'vol_ratio': round(c['vol_ratio'], 2),
               'ma': ma, 'shape': {'bull_align': True, 'bottom_start': False,
                                   'src': 'sina' if bars else 'none',
                                   'degraded': not bars},
               'zt5': zt5, 'zt10': zt10, 'flow': flow, 'score': 0.0, 'tags': []}
        row['score'] = _hot_score(row)
        row['tags'] = _hot_tags(row)
        rows.append(row)

    ordered = sorted(rows, key=_hot_sort_key)
    top = []
    for i, r in enumerate(ordered[:HOT_TOP_N]):
        item = dict(r); item['rank'] = i + 1; top.append(item)

    meta = {
        'universe': len(market), 'pool_zt': len(zt_pool or []),
        'funnel': funnel,
        'shortfall': HOT_TOP_N - len(top),
        'zt_excluded_codes': zt_excluded, 'zt_excluded_detail': zt_detail,
        'mv_unknown_codes': mv_unknown, 'vol_ratio_unknown_codes': vol_unknown,
        'dropped_codes': dropped,
        'flow_failed_codes': failed_flow, 'kline_failed_codes': failed_kline,
        'insufficient_bars_codes': insufficient,
        'no_chase_rejected_codes': no_chase_rejected,
        'zt5_rejected_codes': zt5_rejected, 'zt10_unknown': zt10_unknown,
        'flow_degraded': bool(cand and len(failed_flow) * 2 > len(cand)),
        # ZTPool 缺失 / 超时返回已完成部分 → partial (不写成完整榜)
        'partial': bool(partial or timeout_hit),
        'degraded': bool(degraded_reasons or failed_kline),
        'degraded_reasons': degraded_reasons, 'session': session,
        'data_date': today,
        'elapsed_ms': int((time.time() - t0) * 1000),
    }
    tail = f' | 降级: {",".join(degraded_reasons)}' if degraded_reasons else ''
    print(f'  🔥 妖股榜(全市场主板·多头刚启动): 全市场{funnel["universe"]} '
          f'→ 主板{funnel["mainboard"]} 非ST{funnel["non_st"]} '
          f'涨停剔除{len(zt_excluded)}(p≥ztp{zt_detail["p_gte_ztp"]}/'
          f'sealed{zt_detail["sealed"]}/∈ZT{zt_detail["in_ztpool"]}) '
          f'涨{HOT_MIN_PCT:g}~{HOT_MAX_PCT:g}%{funnel["pct"]} 换手{funnel["turnover"]} '
          f'成交{funnel["amount"]} 市值{funnel["mv"]} 量比{funnel["vol_ratio"]} '
          f'→ 多头{funnel["ma_bull"]} 防追高{funnel["no_chase"]} '
          f'首次启动{funnel["zt5_zero"]} → 出{len(top)}只 '
          f'| {meta["elapsed_ms"] / 1000:.1f}s{tail}')
    return {'asof': time.strftime('%Y-%m-%d %H:%M:%S'), 'session': session,
            'unit': {'price': '元', 'pct': '%', 'total_mv': '亿元',
                     'amount': '亿元', 'flow': '亿元', 'vol_ratio': '倍'},
            'caliber': {'pool': 'sina_hs_a_full_market',
                        'flow': 'eastmoney_emdatah5_getDBHistoryData',
                        'kline': 'sina_daily_unadjusted',
                        'mv_basis': 'total'},
            'bull_start_top5': top, 'meta': meta}


# ============================================================
# 三层记忆: 加载 strategy_weights.json (backtest --weight 输出)
# ============================================================
def load_strategy_weights():
    # backtest.py --weight 输出到根目录, 统一位置
    wp = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      'strategy_weights.json')
    if not os.path.exists(wp): return {}
    try:
        with open(wp) as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        record_issue('weights', 'load', f'{type(e).__name__}: {e}')
        return {}


# ============================================================
# 🧠 情绪分析 (炸板率 + 阶段判断) — 口径: (A+B)/(C+D)
# ============================================================
_POOL_PHASE_RANK = {'主升期': 0, '回暖期': 1, '震荡期': 2, '分歧期': 3, '冰点/退潮': 4, '未知': 4}

# 炸板率口径版本号: 新档固定 v1; 旧档缺 caliber 时读取侧推导 legacy_pool_v0 (不回写文件)
CALIBER_V1 = 'zb_pool_abcd_v1'
CALIBER_LEGACY = 'legacy_pool_v0'

def sentiment_caliber(sent):
    """读取侧推导口径版本号: 有 caliber 用自身, 旧档缺省 legacy_pool_v0."""
    return (sent or {}).get('caliber') or CALIBER_LEGACY

def _merge_reason(reason, extra):
    """degraded_reason 追加去重 (用 + 连接)."""
    parts = [p for p in str(reason or '').split('+') if p]
    if extra not in parts:
        parts.append(extra)
    return '+'.join(parts)

def _to_int(v):
    """池字段转 int; 空串/非数字/null 一律返回 None (按缺失处理, 不抛异常)."""
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None

def _pool_row(p):
    """兼容东财原始池 (c/n/zbc/lbc)、scan_today_limit_up 中文键、以及本文件的归一化键.
    zbc/lbc 缺失/空串/非数字时保留 None + *_missing 标记, 不静默补 0/1."""
    zbc_key = next((k for k in ('zbc', '炸板次数') if k in p), None)
    lbc_key = next((k for k in ('lbc', '连板数') if k in p), None)
    zbc_val = _to_int(p.get(zbc_key)) if zbc_key else None
    lbc_val = _to_int(p.get(lbc_key)) if lbc_key else None
    return {
        'code': str(p.get('code') or p.get('c') or p.get('代码') or ''),
        'name': str(p.get('name') or p.get('n') or p.get('名称') or ''),
        'zbc': zbc_val,
        'lbc': lbc_val,
        'zbc_missing': zbc_val is None,
        'lbc_missing': lbc_val is None,
    }


def check_pool_completeness(rows, total, field='open_num', min_cov=0.95):
    """分页完整性 / 字段覆盖率校验 → (ok, reason).
    取回条数必须等于 total (C), 关键字段非空覆盖率不得低于 95%;
    不满足即按 degraded 处理, 不能把缺失字段当 0 (lessons #57)."""
    n = len(rows or [])
    if total and n != total:
        return False, f'page_truncated(n={n}!=C={total})'
    if n == 0:
        return False, 'pool_empty'
    filled = sum(1 for r in rows if r.get(field) is not None)
    cov = filled / n
    if cov < min_cov:
        return False, f'{field}_coverage={cov * 100:.1f}%<{min_cov * 100:.0f}%'
    return True, ''

def _mainboard_rows(pool):
    """原始池/归一化行 → 主板非 ST 行"""
    return [r for r in (_pool_row(p) for p in (pool or []))
            if r['code'] and is_mainboard(r['code']) and not is_st_or_delist(r['name'])]

def _pool_missing(pool):
    """主板非 ST 行是否缺 zbc / lbc 字段. 在归一化行上判断, 避免原始键被 _pool_row 补掉."""
    rows = _mainboard_rows(pool)
    return (any(r['zbc_missing'] for r in rows),
            any(r['lbc_missing'] for r in rows))

def _archive_b(sent):
    """旧档 B: 只信任 caliber==v1 的新档; 0 是合法值, 其余返回 None (旧档不参与 L1)."""
    if (sent or {}).get('caliber') != CALIBER_V1:
        return None
    for key in ('zb_new_count', 'zb_pool_count'):
        if key in sent and sent[key] is not None:
            return int(sent[key])
    return None

def _all_rows(pool):
    """全市场口径 (v2): 只丢无代码行, 不做主板/ST 过滤 (口径切换原因见 lessons #57)"""
    return [r for r in (_pool_row(p) for p in (pool or [])) if r['code']]

def classify_phase(rate, max_board, max_board_ok=True):
    """全市场炸板率 + 主板最高连板 → (phase, strategies_on, 依据文案).
    冰点: rate≥72 或 最高板≤1 (最高板字段缺失时不触发后者); 分歧 67~72; 震荡 61~67;
    回暖 <61 且 最高板<7; 主升 <61 且 最高板≥7."""
    if rate >= BLOW_UP_PAUSE:
        return '冰点/退潮', False, f'真实炸板{rate}% ≥{BLOW_UP_PAUSE}%'
    if max_board_ok and max_board <= 1:
        return '冰点/退潮', False, f'最高板≤1'
    if rate >= BLOW_UP_REDUCE:
        return '分歧期', True, f'真实炸板{rate}% ({BLOW_UP_REDUCE}~{BLOW_UP_PAUSE}%)'
    if rate >= BLOW_UP_MID:
        return '震荡期', True, f'真实炸板{rate}% ({BLOW_UP_MID}~{BLOW_UP_REDUCE}%)'
    if max_board >= MAIN_UP_BOARD:
        return '主升期', True, f'最高板{max_board}≥{MAIN_UP_BOARD} 且真实炸板{rate}%<{BLOW_UP_MID}%'
    return '回暖期', True, f'最高板{max_board}<{MAIN_UP_BOARD} 且真实炸板{rate}%<{BLOW_UP_MID}%'

def _fetch_push2ex_pool(kind, date=None):
    """东财 push2ex ZT/ZB 原始池 (pagesize=500 按 tc 翻页拉全).

    返回 dict 含 `fresh` (= data.qdate 是否等于请求日) 与 `date`(实际 qdate);
    请求失败返回 None (不返回空列表). 是否接受滞后 qdate 由调用方决定 —
    盘前/当日池未更新时 push2ex 会返回上一交易日池 (lessons #57/#58).
    """
    date_str = date or time.strftime('%Y%m%d')
    pool, qdate = fetch_push2ex_pool(kind, date_str)
    if pool is None:
        return None
    rows = _mainboard_rows(pool)
    return {'date': qdate, 'requested': date_str, 'fresh': qdate == date_str,
            'pool': rows, 'raw_pool': list(pool or []),
            'raw_count': len(pool), 'count': len(rows)}

def fetch_zt_pool(date=None):
    """东财涨停池 (原始口径, 主板非 ST). qdate 滞后视为不可用, 返回 None."""
    meta = _fetch_push2ex_pool('ZT', date)
    return meta if (meta and meta['fresh']) else None

def fetch_zb_pool(date=None, strict=True):
    """东财炸板池 (原始口径, 主板非 ST).

    strict=True (默认, server 健康检查/历史严格口径): qdate 滞后返回 None.
    strict=False: 返回原始 meta (含 fresh/date), 供 resolve_sentiment 记录来源但拒绝按当日使用.
    """
    meta = _fetch_push2ex_pool('ZB', date)
    if meta is None:
        return None
    return meta if (meta['fresh'] or not strict) else None

def analyze_sentiment(zt_pool, zb_pool=None, zbd_count=0, degraded=False,
                      degraded_reason=None, zb_new_override=None, rate_floor=0.0,
                      zb_qdate='', zb_qdate_source=''):
    """
    情绪闸门 (架构规格口径):
      炸板率 = (A + B) / (C + D)
        A = 涨停池内 zbc>0 只数, C = 涨停池只数
        B = 炸板池与涨停池按代码去重后的新增只数, D = B
      全部只算主板非 ST.
      zb 缺失时 B 退化: zb_new_override (L1 旧归档只数) 或 zbd_count (L2 盘中跳水)
      zbd_count: 盘中炸板跳水实测数, 与 B (zb_new_count) 语义分开, 仅 L2 时充当 B
      rate_floor: 降级路径的保守下限 (L2=50, 且不得低于上次)
      zb_qdate_source: zb_qdate 的来源/缺失原因 (zb_pool / zb_pool_stale:YYYYMMDD /
                       zb_pool_unavailable_history / zb_pool_unavailable_touched_high);
                       归档侧据此在 qdate 缺失时写 None 而不是静默丢快照
    """
    qdate_source = zb_qdate_source or ('zb_pool' if zb_qdate else '')
    rows = _all_rows(zt_pool)
    if not rows:
        return {'phase': '未知', 'blow_up_rate': 0, 'limit_up_count': 0, 'jinji_rate': 0,
                'max_lianban': 0, 'lianban_count': 0, 'strategies_on': True,
                'advice': '涨停池空, 无数据', 'blow_up_true_rate': 0,
                'zbd_count': int(zbd_count or 0),
                'blow_up_basis': 'none', 'caliber': CALIBER_V1, 'zb_pool_count': 0, 'zb_new_count': 0,
                'blow_up_rate_old': 0, 'degraded': True,
                'degraded_reason': degraded_reason or 'zt_pool_empty', 'zb_qdate': zb_qdate,
                'zb_qdate_source': qdate_source,
                'rate_caliber': RATE_CALIBER, 'phase_version': PHASE_VERSION,
                'limit_up_mainboard_count': 0, 'max_board': 0, 'max_board_ok': False}
    zbc_missing, lbc_missing = _pool_missing(zt_pool)
    if zbc_missing:
        # zbc 缺失不能当 0 (未炸过) 处理: 该日 degraded + 兜底下限 (v2: 72)
        degraded = True
        degraded_reason = _merge_reason(degraded_reason, 'zt_pool_zbc_missing')
        rate_floor = max(float(rate_floor or 0), RATE_FLOOR_DEGRADED)
        log.warning(f'  ⚠️ 涨停池缺 zbc 字段: 炸板数不可信, 按兜底下限 {RATE_FLOOR_DEGRADED:.0f}% 且标 degraded')
    if lbc_missing:
        # lbc 缺失不得静默按 1 连板默认: 显式 degraded + warning
        degraded = True
        degraded_reason = _merge_reason(degraded_reason, 'zt_pool_lbc_missing')
        log.warning("  ⚠️ 涨停池缺 lbc 字段: 连板数缺失, 已标 degraded (不静默默认)")
    total = len(rows)
    # 主板只数 (全市场池里主板行数, 不做市值/ST 过滤) — 仅供页面口径标注:
    # 涨停 total 是全市场口径, 主板子集与「策略池(主板≤100亿)」都要另注, 避免裸写数字被误读
    mb_total = sum(1 for r in rows if is_mainboard(r['code']))
    zbc_count = sum(1 for r in rows if (r['zbc'] or 0) > 0)
    zt_codes = {r['code'] for r in rows}
    if zb_pool is not None:
        zb_rows = _all_rows(zb_pool)
        zb_count = len(zb_rows)
        zb_new = sum(1 for r in zb_rows if r['code'] not in zt_codes)
        source = 'zb_pool'
    elif zb_new_override is not None:
        zb_count, zb_new, source = 0, int(zb_new_override), 'history'
    else:
        zb_count, zb_new, source = 0, int(zbd_count or 0), 'touched_high'
    rate_old = round(zbc_count / total * 100, 2)
    rate_new = round((zbc_count + zb_new) / (total + zb_new) * 100, 2) if (total + zb_new) else 0.0
    if rate_floor:
        rate_new = max(rate_new, float(rate_floor))
    # 最高板只取主板非 ST 口径; 缺失/0 不得触发「≤1 即冰点」, 走 degraded
    mb_rows = _mainboard_rows(zt_pool)
    lbst = [r['lbc'] for r in mb_rows if r['lbc']]
    max_lb = max(lbst) if lbst else 0
    max_board_ok = (not lbc_missing) and max_lb >= 1
    if not max_board_ok:
        degraded = True
        degraded_reason = _merge_reason(degraded_reason, 'max_board_missing')
    lb2plus = sum(1 for x in lbst if x >= 2)
    lb3plus = sum(1 for x in lbst if x >= 3)
    if source == 'zb_pool':
        detail = f'(涨停{total}炸{zbc_count}+炸板池新增{zb_new})'
    elif source == 'history':
        detail = f'(涨停{total}炸{zbc_count}+旧归档炸板{zb_new})'
    else:
        detail = f'(涨停{total}炸{zbc_count}+跳水{zb_new})'
    use_rate = rate_new
    phase, strategies_on, why = classify_phase(use_rate, max_lb, max_board_ok)
    if not strategies_on:
        advice = f'{why}{detail} → 冰点清空全部 11 策略 (0 仓)'
    else:
        advice = f'{why}{detail} → {phase} 仅展示 · 策略全出 (待验证)'
    return {
        'phase': phase, 'advice': advice, 'strategies_on': strategies_on,
        'limit_up_count': total, 'blow_up_count': zbc_count,
        'limit_up_mainboard_count': mb_total,
        'blow_up_rate': rate_old, 'blow_up_true_rate': rate_new, 'blow_up_rate_old': rate_old,
        'zbd_count': int(zbd_count or 0),  # 盘中跳水实测数, 与 B (zb_new_count) 分开
        'zb_pool_count': zb_count, 'zb_new_count': zb_new,
        'blow_up_basis': source, 'caliber': CALIBER_V1, 'zb_qdate': zb_qdate,
        'zb_qdate_source': qdate_source,
        'degraded': bool(degraded), 'degraded_reason': degraded_reason,
        'max_lianban': max_lb, 'lianban_count': lb2plus, 'lianban3_count': lb3plus,
        'max_board': max_lb, 'max_board_ok': max_board_ok,
        'rate_caliber': RATE_CALIBER, 'phase_version': PHASE_VERSION,
    }

def _history_sentiments(history_path=None):
    """history/*.json 的 sentiment 列表 (新→旧, 跳过 _re/_kline)"""
    import glob
    base = history_path or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'history')
    files = sorted(glob.glob(os.path.join(base, '*.json')), reverse=True)
    files = [f for f in files if '_re' not in os.path.basename(f) and '_kline' not in os.path.basename(f)]
    out = []
    for fp in files:
        try:
            with open(fp, encoding='utf-8') as f:
                s = dict(json.load(f).get('sentiment') or {})
            # 旧档读取侧推导口径版本, 只在内存里标注, 不回写文件
            s['caliber'] = sentiment_caliber(s)
            out.append(s)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            record_issue('history_sentiments', 'read',
                         f'{os.path.basename(fp)}:{type(e).__name__}: {e}')
            continue
    return out

def resolve_sentiment(zt_pool, date=None, zbd_count=0, prev_sent=None, history_path=None):
    """主路径炸板池 → L1 旧归档炸板只数 (优先 zb_new_count) → L2 touched_high(≥50).
    旧档 (legacy_pool_v0) 不参与 phase 收敛; zbc 缺失跳过主路径/L1 直接走 L2.
    降级时收敛(不抛异常): phase 不得比上次更宽松, strategies_on 不得 False→True."""
    if prev_sent:
        hist = [prev_sent]
    else:
        hist = _history_sentiments(history_path)
    # 旧档只以 legacy_pool_v0 展示, 不参与 phase 收敛/下限
    prev = next((s for s in hist if sentiment_caliber(s) == CALIBER_V1), {})
    prev_rate = float(prev.get('blow_up_true_rate') or prev.get('blow_up_rate') or 0)
    zbc_missing, _ = _pool_missing(zt_pool)
    # strict=False: 保留 data.qdate 以便记录「滞后」来源; 滞后池不按当日口径使用
    zb = fetch_zb_pool(date, strict=False)
    stale_qdate = ''
    if zb is not None and not zb.get('fresh', True):
        stale_qdate = str(zb.get('date') or '')
        log.warning(f"  ⚠️ 炸板池 qdate={stale_qdate or '空'} != 请求日 "
                    f"{date or time.strftime('%Y%m%d')}, 拒绝按当日口径使用; "
                    f"归档写 zb_qdate=None + 来源标注")
        zb = None
    zb_stale_src = f'zb_pool_stale:{stale_qdate}' if stale_qdate else ''
    if zbc_missing:
        # zbc 缺失 → A 不可信, 跳过主路径与 L1, 直接 L2 touched_high (兜底下限 72)
        sent = analyze_sentiment(zt_pool, zbd_count=zbd_count, degraded=True,
                                 degraded_reason='zt_pool_zbc_missing',
                                 rate_floor=max(RATE_FLOOR_DEGRADED, prev_rate),
                                 zb_qdate_source=zb_stale_src or 'zt_pool_zbc_missing')
    elif zb is not None:
        # 全市场口径: 用原始炸板池 (含创业板/科创板/北交所), 不再用主板过滤后的 pool
        sent = analyze_sentiment(zt_pool, zb_pool=zb.get('raw_pool') or zb['pool'],
                                 zb_qdate=zb['date'], zb_qdate_source='zb_pool')
    else:
        # L1: B 优先新口径 zb_new_count; 旧归档只有 zb_pool_count 时回退
        # 按键存在判断 (0 是合法 B); 两个字段都缺的旧档不回退 zbd_count, 一律 L2
        zb_hist = next((s for s in hist if _archive_b(s) is not None), None)
        if zb_hist is not None:
            cnt = _archive_b(zb_hist)
            sent = analyze_sentiment(zt_pool, zb_new_override=cnt, degraded=True,
                                     degraded_reason='zb_pool_unavailable_history',
                                     rate_floor=max(RATE_FLOOR_DEGRADED, prev_rate),
                                     zb_qdate_source=zb_stale_src or 'zb_pool_unavailable_history')
        else:
            sent = analyze_sentiment(zt_pool, zbd_count=zbd_count, degraded=True,
                                     degraded_reason='zb_pool_unavailable_touched_high',
                                     rate_floor=max(RATE_FLOOR_DEGRADED, prev_rate),
                                     zb_qdate_source=zb_stale_src or 'zb_pool_unavailable_touched_high')
    if sent.get('degraded') and prev:
        # 收敛而不是崩: 强制取更保守的 phase / 保持 strategies_on, 并留痕
        tighter = False
        if _POOL_PHASE_RANK.get(sent['phase'], 4) < _POOL_PHASE_RANK.get(prev.get('phase'), 0):
            log.warning(f"  ⚠️ 降级路径 phase 收敛: {sent['phase']} → {prev.get('phase')} (不放宽)")
            sent['phase'] = prev.get('phase') or sent['phase']
            tighter = True
        if prev.get('strategies_on') is False and sent.get('strategies_on') is True:
            log.warning("  ⚠️ 降级路径 strategies_on 收敛: True → False (保持上次)")
            sent['strategies_on'] = False
            tighter = True
        if tighter:
            sent['degraded_reason'] = f"{sent.get('degraded_reason') or 'degraded'}+converged"
    return sent

# ============================================================
# 📊 板块热榜扫描 (东财概念+行业涨幅榜 + 涨停板块归因)
# ============================================================
def scan_sector_board(zt_list, sent, prev_zt=None, prev_date=None):
    """
    拉东财概念/行业板块涨幅榜，结合今日涨停池做板块归因。
    冰点期板块只做观察不做推荐 (observation_only=True).
    prev_zt/prev_date: 上一交易日同口径 ZT 池 (主板≤100亿非ST), 仅用于 hybk 行业「退潮」展示提示;
    缺失时 declining=None (未知), 不按 0 猜, 也不影响任何选股门槛.
    """
    ut = 'bd1d9ddb04089700cf9c27f6f7426281'
    common = (
        '&pn=1&pz=30&po=1&np=1&fltt=2&invt=2&fid=f3'
        '&fields=f2,f3,f12,f14,f62,f104,f105,f128,f140,f141'
    )
    concept_url = f'https://push2.eastmoney.com/api/qt/clist/get?fs=m:90+t:3{common}&ut={ut}'
    industry_url = f'https://push2.eastmoney.com/api/qt/clist/get?fs=m:90+t:2{common}&ut={ut}'
    headers = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://quote.eastmoney.com/'}

    def fetch_board(url):
        raw = http_get(url, headers=headers)
        if not raw:
            record_issue('sector_board', 'http_empty', url)
            return []
        try:
            data = json.loads(raw)
            diff = ((data.get('data') or {}).get('diff')) or []
        except (ValueError, TypeError, AttributeError) as e:
            record_issue('sector_board', 'json_decode', f'{url}:{type(e).__name__}: {e}')
            return []
        out = []
        for row in diff:
            try:
                pct = float(row.get('f3') or 0)
                flow = float(row.get('f62') or 0)          # 主力净流入 (元)
                up_n = int(row.get('f104') or 0)
                dn_n = int(row.get('f105') or 0)
                leader_code = str(row.get('f128') or '')
                leader_lb = int(row.get('f140') or 0)       # 领涨龙头连板数
                board_zb = int(row.get('f141') or 0)        # 板块内炸板数
                out.append({
                    'code': str(row.get('f12') or ''),
                    'name': str(row.get('f14') or ''),
                    'pct': round(pct, 2),
                    'flow_yi': round(flow / 1e8, 2),
                    'up': up_n, 'down': dn_n,
                    'leader_code': leader_code,
                    'leader_lb': leader_lb,
                    'board_zb': board_zb,
                })
            except (TypeError, ValueError, KeyError, AttributeError) as e:
                record_issue('sector_board', 'row_parse', f'{type(e).__name__}: {e}')
                continue
        return out

    concept = fetch_board(concept_url)
    industry = fetch_board(industry_url)
    
    # push2.eastmoney.com 在沙箱里可能 RemoteDisconnected → 降级用 hybk_stats 前 3 行业
    if not concept and not industry:
        print("  ⚠️ 东财 push2 接口不可达, 板块 Top 降级为 hybk_stats 归因")

    def filter_top(list_in):
        selected = []
        for b in list_in:
            zt_count = b['leader_lb']   # 板块内连板龙头数 (东财字段 f140)
            if zt_count >= 3 or b['pct'] >= 3 or b['flow_yi'] >= 1:
                selected.append(b)
        selected.sort(key=lambda x: (-max(x['leader_lb'], x['pct']/3), -x['flow_yi']))
        return selected[:10]

    concept_top = filter_top(concept)
    industry_top = filter_top(industry)

    # 连板龙头聚合 (合并概念/行业中 leader_lb >= 2 的条目, 去重)
    leader_map = {}
    for b in concept_top + industry_top:
        lc = b['leader_code']
        if not lc or b['leader_lb'] < 2: continue
        if lc in leader_map: continue
        leader_map[lc] = {
            'code': lc, 'board_name': b['name'],
            'lb': b['leader_lb'], 'pct': b['pct'],
        }
    leaders = list(leader_map.values())
    leaders.sort(key=lambda x: -x['lb'])

    # 涨停板块归因 — 今日主板涨停的 hybk 分组 (含炸板次数聚合, 教训 #50)
    hybk_map = {}
    for z in zt_list:
        hb = z.get('行业') or z.get('hybk') or '未分类'
        if not hb or hb == '未分类':
            continue
        entry = {
            'code': z['代码'], 'name': z['名称'],
            'lb': z.get('连板数', 1), 'pct': z.get('涨幅', 0),
            'zbc': z.get('炸板次数', 0),
        }
        hybk_map.setdefault(hb, []).append(entry)
    hybk_stats = []
    for hb, stocks in hybk_map.items():
        sorted_stocks = sorted(stocks, key=lambda x: (-x['lb'], -x['pct']))
        max_lb = max((s['lb'] for s in stocks), default=1)
        zt_count = len(stocks)
        # 板块炸板统计 (教训 #50: 板块只看涨停数不看炸板数 → 板块共振误判)
        zbc_sum = sum(s['zbc'] for s in stocks)
        zb_count = sum(1 for s in stocks if s['zbc'] > 0)
        zb_rate = round(zb_count / zt_count * 100, 1) if zt_count else 0
        # 板块情绪标签
        if zb_count >= 3 or zb_rate >= 50:
            board_mood = '❌分歧大'
        elif zb_count >= 1 or zb_rate >= 25:
            board_mood = '⚠️有分歧'
        else:
            board_mood = '✅一致'
        # leader_stocks: lb>=2 的优先, 若不够则 lb=1 里 pct 最高的补足, 每行业最多 2 只
        leaders = [s for s in sorted_stocks if s['lb'] >= 2]
        if len(leaders) < 2:
            for s in sorted_stocks:
                if s['lb'] == 1 and s not in leaders:
                    leaders.append(s)
                    if len(leaders) >= 2:
                        break
        leader_stocks = leaders[:2]
        # watch: 满足任一 → True: (a) max_lb≥3 (b) zt_count≥3 (c) max_lb≥2 且 zt_count≥2 且 炸板率<50%
        watch = (max_lb >= 3 or zt_count >= 3 or (max_lb >= 2 and zt_count >= 2 and zb_rate < 50))
        hybk_stats.append({
            'name': hb,
            'zt_count': zt_count,
            'max_lb': max_lb,
            'zbc_sum': zbc_sum, 'zb_count': zb_count, 'zb_rate': zb_rate,
            'board_mood': board_mood,
            'stocks': sorted_stocks[:5],
            'leader_stocks': leader_stocks,
            'watch': watch,
        })
    hybk_stats.sort(key=lambda x: (-x['zt_count'], -x['max_lb']))

    # 🍂 退潮提示 (纯展示): 今日 hybk 行业涨停家数 < 上一交易日同池口径 → 标退潮.
    # 口径提醒: 题材持续性结论来自同花顺「涨停原因」, 与东财 hybk 行业不是一套分类,
    # 因此这里只做页面提示, 不改任何选股阈值/共振门槛 (引发的结论不跨口径套用).
    prev_map = None
    if prev_zt:
        prev_map = {}
        for z in prev_zt:
            hb = z.get('行业') or z.get('hybk') or '未分类'
            if not hb or hb == '未分类':
                continue
            prev_map[hb] = prev_map.get(hb, 0) + 1
    decline_boards = []
    for h in hybk_stats:
        prev_n = None if prev_map is None else prev_map.get(h['name'], 0)
        h['zt_prev'] = prev_n
        h['zt_delta'] = None if prev_n is None else h['zt_count'] - prev_n
        h['declining'] = bool(prev_n is not None and h['zt_count'] < prev_n)
        if h['declining']:
            decline_boards.append({'name': h['name'], 'zt_today': h['zt_count'], 'zt_prev': prev_n})
    if prev_map is not None:
        today_names = {h['name'] for h in hybk_stats}
        for name, prev_n in sorted(prev_map.items(), key=lambda x: -x[1]):
            if name not in today_names and prev_n > 0:
                decline_boards.append({'name': name, 'zt_today': 0, 'zt_prev': prev_n})

    # concept_top / industry_top 每个元素加 watch 和 leader_name 字段 (基于 hybk_stats 聚合后信息)
    # 先构建行业名 → hybk 统计的映射
    hb_by_name = {h['name']: h for h in hybk_stats}
    for b in concept_top:
        hb = hb_by_name.get(b['name'])
        b['watch'] = hb['watch'] if hb else (b.get('leader_lb', 0) >= 3 or b.get('pct', 0) >= 5)
        b['leader_name'] = b.get('leader_code', '')
    for b in industry_top:
        hb = hb_by_name.get(b['name'])
        b['watch'] = hb['watch'] if hb else (b.get('leader_lb', 0) >= 3 or b.get('pct', 0) >= 5)
        b['leader_name'] = b.get('leader_code', '')

    # 冰点期只观察不推荐
    cold = (sent.get('strategies_on') is False)

    return {
        'concept_top': concept_top,
        'industry_top': industry_top,
        'leaders': leaders,
        'hybk_stats': hybk_stats[:12],
        # 🍂 退潮: 东财 hybk 行业口径, 今日 vs 上一交易日涨停家数; 只做展示提示
        'sector_decline': {
            'prev_date': prev_date,
            'available': prev_map is not None,
            'boards': decline_boards,
            'note': ('东财 hybk 行业口径 (今日 vs 上一交易日, 同为主板≤100亿非ST涨停池); '
                     '仅页面「退潮」提示, 不改选股阈值/共振门槛; '
                     '题材持续性结论来自同花顺涨停原因, 与 hybk 分类不通, 不跨口径套用'),
        },
        'observation_only': cold,
        'note': '冰点期仅观察, 不做板块推荐' if cold else '',
    }

def print_sector(sb):
    if not sb: return
    cold = sb.get('observation_only')
    tag = '❄️ 观察' if cold else '🔥 推荐'
    print(f"\n{'─'*60}")
    print(f"  📊 板块热榜 [{tag}]")
    if sb.get('note'):
        print(f"  💡 {sb['note']}")
    print(f"{'─'*60}")

    def show(title, items):
        print(f"  {title}:")
        if not items:
            print("    (今日无强势板块)")
            return
        for b in items[:3]:
            line = f"    · {b['name']:<10} 涨{b['pct']:+.2f}%"
            if b['leader_lb'] >= 2:
                line += f" | 龙头 {b['leader_code']}({b['leader_lb']}板)"
            if b['flow_yi'] >= 0.5:
                line += f" | 主力+{b['flow_yi']}亿"
            print(line)

    show('🔥 概念', sb.get('concept_top', []))
    show('🏭 行业', sb.get('industry_top', []))

    if sb.get('hybk_stats'):
        total_zt = sum(x['zt_count'] for x in sb['hybk_stats'])
        total_zb = sum(x.get('zb_count',0) for x in sb['hybk_stats'])
        print(f"  💰 涨停按板块归因 (今日 {total_zt} 只主板涨停, {total_zb} 只炸板):")
        for h in sb['hybk_stats'][:5]:
            watch_mark = ' ⭐' if h.get('watch') else ''
            mood = h.get('board_mood','')
            codes = ', '.join(f"{s['code']}({s['lb']}板)" for s in h['stocks'])
            zb_info = f" 炸{h.get('zb_count',0)}({h.get('zb_rate',0):.0f}%)" if h.get('zb_count',0) > 0 else ''
            print(f"    · {h['name']}: {h['zt_count']}只 (最高{h['max_lb']}板{zb_info}) {mood}{watch_mark} → {codes}")
        # 冰点期 ❄️ 观察 下面加一行 🔥 可关注龙头: 只打印 watch==True 的行业的 leader_stocks
        if cold:
            watch_leaders = []
            for h in sb['hybk_stats']:
                if h.get('watch') and h.get('leader_stocks'):
                    for ls in h['leader_stocks']:
                        watch_leaders.append((h['name'], ls))
            if watch_leaders:
                print(f"  🔥 可关注龙头:")
                for hname, ls in watch_leaders:
                    print(f"    · [{hname}] {ls['code']} {ls['name']} ({ls['lb']}板)")
    dec = sb.get('sector_decline') or {}
    if dec.get('boards'):
        names = ' / '.join(f"{b['name']}({b['zt_prev']}→{b['zt_today']})"
                           for b in dec['boards'][:5])
        print(f"  🍂 退潮提示 (hybk 口径, 仅展示不改门槛): {names}")

# ============================================================
# 🔥 策略1: 次日竞价追板 (硬门槛优先 + 基因打分)
# ============================================================
def strategy1_竞价追板(zt_list):
    results = []
    for z in zt_list:
        # 竞价 gap_up 2-7% 过滤已移到 run() 里用 fetch_realtime 二次过滤 (line ~1039)
        # H1 主板
        if not is_mainboard(z['代码']): continue
        # H2 炸≤2
        if z['炸板次数'] >= 3: continue
        # H3 连板≤3
        if z['连板数'] >= 4: continue
        # H4 封板在 10:00~14:40 (排除一字+尾盘)
        sm = seal_to_min(z['首次封板时间'])
        if sm < 600 or sm >= 880: continue
        # H5 换手≥5%
        to = z['换手率']
        if to < 5: continue
        # H6 成交≥1亿
        amt = z['成交额'] / 1e8
        if amt < 1: continue
        # H7 独食排除 (炸0+首板+换手<8%)
        if z['炸板次数'] == 0 and z['连板数'] == 1 and to < 8: continue
        
        # 红旗 (业务上是风险标记, 与加分理由同源输出: 收敛到 reasons, 用 ⚠️ 前缀区分)
        flags = []
        if z['炸板次数'] == 0 and 8<=to<15 and z['连板数']==1: flags.append('半独食')
        if z['炸板次数'] == 0 and to > 20: flags.append('出货嫌疑')
        if len(flags) >= 2: continue
        
        # 打分 (与 reasons 同步解释每一分来源)
        score, reasons = 0, []
        if z['炸板次数'] == 1: score += 30; reasons.append('炸1次回封')
        elif z['炸板次数'] == 2: score += 15; reasons.append('炸2次')
        if 8 <= to <= 18: score += 20; reasons.append(f'换手{to:.0f}%')
        mv = z['流通市值']/1e8
        if 25 <= mv <= 80: score += 15; reasons.append('中小市值')
        elif 15 <= mv <= 120: score += 10; reasons.append(f'市值{mv:.0f}亿')
        if sm <= 660: score += 12; reasons.append('早盘封板')
        elif sm <= 720: score += 10; reasons.append('上午封板')
        if z['连板数'] == 2: score += 10; reasons.append('2板')
        elif z['连板数'] == 3: score += 6; reasons.append('3板')
        if flags: score = int(score * 0.7); reasons += [f'⚠️{f}' for f in flags]
        if score < 50: continue
        
        results.append({
            'rank':0,'code':z['代码'],'name':z['名称'],
            'seal_min':sm,'zb':z['炸板次数'],'lb':z['连板数'],
            'to':round(to,1),'mv':round(mv,0),'amt':round(amt,1),
            'mv_basis':'float',
            'score':score,'reasons':reasons,
        })
    results.sort(key=lambda x:-x['score'])
    for i,r in enumerate(results): r['rank']=i+1
    return results

# ============================================================
# 🥉 策略3: 尾盘选票 · 次日开盘买 (早封板 + 首板/2板)
# ============================================================
def strategy3_尾盘选票(zt_list):
    results = []
    for z in zt_list:
        if not is_mainboard(z['代码']): continue
        sm = seal_to_min(z['首次封板时间'])
        if sm >= 840: continue  # 14:00前封
        if sm < 595: continue   # 非一字板 (9:55后)
        mv = z['流通市值']/1e8
        if mv > MAX_MV: continue
        
        score = 0
        reasons = []
        if z['炸板次数'] == 0: score += 30; reasons.append('封板坚决')
        elif z['炸板次数'] == 1: score += 15; reasons.append('炸1次回封')
        if 6 <= z['换手率'] <= 20: score += 25
        if z['连板数'] <= 2: score += 15
        if 20 <= mv <= 70: score += 15
        if score < 50: continue
        
        results.append({
            'rank':0,'code':z['代码'],'name':z['名称'],
            'seal_min':sm,'zb':z['炸板次数'],'lb':z['连板数'],
            'to':round(z['换手率'],1),'mv':round(mv,0),'mv_basis':'float',
            'amt':round(z['成交额']/1e8,1),'score':score,'reasons':reasons,
        })
    results.sort(key=lambda x:-x['score'])
    for i,r in enumerate(results): r['rank']=i+1
    return results

# ============================================================
# 🔥 策略5: 2板接力硬门槛
# ============================================================
def strategy5_2板接力(zt_list):
    results = []
    for z in zt_list:
        if not is_mainboard(z['代码']): continue
        if z['连板数'] != 2: continue
        if z['炸板次数'] < 1: continue  # 炸过才有人换手
        if z['炸板次数'] > 2: continue  # 铁律#8「炸≥3 不做」的 s5 上限 (docs/裁决-s5炸板次数门槛-v1.md §0.1)
        if z['换手率'] < 8: continue
        sm = seal_to_min(z['首次封板时间'])
        if sm >= 630: continue  # 10:30前封
        mv = z['流通市值']/1e8
        if mv > MAX_MV: continue
        
        results.append({
            'rank':0,'code':z['代码'],'name':z['名称'],
            'seal_min':sm,'zb':z['炸板次数'],'lb':z['连板数'],
            'to':round(z['换手率'],1),'mv':round(mv,0),'mv_basis':'float',
            'amt':round(z['成交额']/1e8,1),
            'score': None,  # 硬门槛策略不做可解释评分 (s2/s4/s6 才走 SCORE_W_*)
            'reasons': [
                '2板接力',
                '连板2板',
                '炸板%d次换手充分' % z['炸板次数'],
                '换手率%.1f%%≥8%%' % z['换手率'],
                '流通市值%.0f亿≤%d亿' % (mv, MAX_MV),
                '10:30前封板',
            ],
        })
    results.sort(key=lambda x:x['seal_min'])
    for i,r in enumerate(results): r['rank']=i+1
    return results

# ============================================================
# 🧮 s2/s4/s6 可解释评分权重
#    仅用于看板展示与复盘解释; 不参与候选池、硬门槛与排序 (排序逻辑保持原样).
#    分值全部来自策略已用于筛票的现有字段, 不引入新数据源、不改阈值.
# ============================================================
SCORE_W_S2 = {'base': 10, 'per_hit': 8, 'ever_sealed': 10, 'mv_mid': 10,
              'near_limit': 10, 'buy_power': 10, 'vol': 5}
SCORE_W_S4 = {'base': 10, 'per_hit': 8, 'mv_mid': 10, 'above_1pct': 10,
              'buy_power': 10, 'vol': 10, 'amp_tight': 5}
SCORE_W_S6 = {'base': 30, 'pullback': 15, 'amp_tight': 15, 'mv_mid': 10,
              'multi_board': 10}

# ============================================================
# 🥈 策略2: 盘中0~5%预判涨停 (弱6信号)
# ============================================================
def strategy2_盘中预判(rt_d1, d1_zt, rt_today=None):
    """D-1 涨停池 + 活跃主板中小盘 → 今日 0~5% 弱转强信号≥4 → 盘中可能涨停"""
    d1_codes = {z['代码'] for z in d1_zt}
    # 接力板数 (给首板追高门槛与展示用): D-1 已涨停 → 今日封板就是 lbc+1 板 = 连板接力;
    # 不在 D-1 池的活跃票 → 1 = 首板候选. s2 候选池就是 D-1 涨停池, 多数是连板。
    d1_lb = {z['代码']: int(z.get('连板数') or 1) for z in d1_zt}
    # D-1 池原始值 (源头 D-1 ZTPool 的 zbc/fbt): 只给池内票, 其余 None (不按 0/9999 猜)
    d1_zb = {z['代码']: z.get('炸板次数') for z in d1_zt}
    d1_seal = {z['代码']: seal_to_min(z.get('首次封板时间')) for z in d1_zt}
    pool_codes = list(d1_codes)
    if rt_today:
        pool_codes += [c for c in rt_today if is_mainboard(c) and rt_today[c].get('float_mv', 0)<=MAX_MV]
    pool_codes = list(set(pool_codes))
    if not pool_codes: return []
    rt = rt_d1 if rt_d1 else {}
    # 补充活跃池的实时行情
    missing = [c for c in pool_codes if c not in rt]
    if missing:
        rt.update(fetch_realtime(missing))
    
    results = []
    for code, q in rt.items():
        if not is_mainboard(code): continue
        pct = q['pct']
        if pct < 0 or pct > 5: continue
        # s2 的核心信号就是: 今日曾触板(touched_high=True)但回落至 0~5% → 弱转强
        # 不应该过滤 touched_high! (那是 s4 的逻辑, s2 相反)
        
        # 弱6信号 (W5 改成 D-1 曾涨停过 — 昨天强今天弱转强)
        w = {
            'W1': q['buy_power'] > 1.0,       # 外盘>内盘
            'W2': q['gap_up'] >= 0,            # 不低开
            'W3': q['price'] > q['open'],      # 运行在开盘价之上
            'W4': q.get('float_mv', 0) > 0,           # 有流通市值数据
            'W5': code in d1_codes,            # D-1 曾涨停过
            'W6': q['vol_yi'] > 0.1,           # 有成交
        }
        hit6 = sum(1 for v in w.values() if v)
        if hit6 < 4: continue
        
        # 评分 (仅展示/可解释; 不改 hit6 门槛与 -hit6 排序)
        mv = q.get('float_mv', 0)
        score = SCORE_W_S2['base'] + hit6 * SCORE_W_S2['per_hit']
        reasons = [f'弱转强{hit6}/6']
        if w['W2']: reasons.append('不低开')
        if w['W3']: reasons.append('站上开盘价')
        if w['W5']: score += SCORE_W_S2['ever_sealed']; reasons.append('D-1涨停')
        if w['W6']: reasons.append(f'成交{q["vol_yi"]:.1f}亿')
        if q['buy_power'] >= 1.5: score += SCORE_W_S2['buy_power']; reasons.append('外盘>内盘')
        if 25 <= mv <= 80: score += SCORE_W_S2['mv_mid']; reasons.append('中小市值')
        if pct >= 3: score += SCORE_W_S2['near_limit']; reasons.append(f'接近板{pct:.1f}%')
        if q['vol_yi'] >= 0.5: score += SCORE_W_S2['vol']
        
        results.append({
            'rank':0,'code':code,'name':q['name'],'pct':pct,
            'buy_power':q['buy_power'],'gap_up':q['gap_up'],
            'vol_yi':q['vol_yi'],'mv':q.get('float_mv',0),'mv_basis':'float',
            'hit6':hit6,'weak':w,'ever_sealed':code in d1_codes,
            'lb': (d1_lb.get(code, 1) + 1) if code in d1_codes else 1,
            # 盘口原始值 (只补字段, 不改判定): D0 振幅/开盘涨幅/封住/触板
            'amp':q.get('amp'), 'gap_up':q.get('gap_up'),
            'sealed':q.get('sealed'), 'touched_high':q.get('touched_high'),
            # D-1 炸板次数/首次封板 (不是 D0): 不在 D-1 涨停池的活跃票为 None
            'd1_zb':d1_zb.get(code), 'd1_seal_min':d1_seal.get(code),
            'score':min(score,100),'reasons':reasons[:4],
        })
    results.sort(key=lambda x:-x['hit6'])
    for i,r in enumerate(results): r['rank']=i+1
    return results

# ============================================================
# 🎯 策略4: 尾盘0~5%预判明日 (弱8信号)
# ============================================================
def strategy4_尾盘预判(rt_d1, d1_zt, rt_today=None):
    """D-1 涨停池 + 活跃主板中小盘 → 今日 0~5% 未封过 + 弱8信号≥5 → 尾盘转强次日涨停"""
    d1_codes = {z['代码'] for z in d1_zt}
    # D-1 池原始值 (源头 D-1 ZTPool 的 zbc/fbt): 只给池内票, 其余 None
    d1_zb = {z['代码']: z.get('炸板次数') for z in d1_zt}
    d1_seal = {z['代码']: seal_to_min(z.get('首次封板时间')) for z in d1_zt}
    pool_codes = list(d1_codes)
    if rt_today:
        pool_codes += [c for c in rt_today if is_mainboard(c) and rt_today[c].get('float_mv', 0)<=MAX_MV]
    pool_codes = list(set(pool_codes))
    if not pool_codes: return []
    rt = rt_d1 if rt_d1 else {}
    missing = [c for c in pool_codes if c not in rt]
    if missing:
        rt.update(fetch_realtime(missing))
    
    results = []
    for code, q in rt.items():
        if not is_mainboard(code): continue
        if q['pct'] < 0 or q['pct'] > 5: continue
        if q['sealed'] or q['touched_high']: continue  # 已封过排除
        
        w = {
            'W1': q['buy_power'] > 1.2,
            'W2': q['gap_up'] >= -1,
            'W3': q['vol_yi'] > 0.3,
            'W4': q.get('float_mv', 0) > 0 and q.get('float_mv', 0) <= MAX_MV,
            'W5': q['pct'] > 1,
            'W6': q['price'] > q['open'],
            'W7': q['amp'] < 10,
            'W8': True,  # 兜底
        }
        hit = sum(1 for v in w.values() if v)
        if hit < 5: continue
        
        # 评分 (仅展示/可解释; 不改 hit 门槛与 -hit 排序)
        score = SCORE_W_S4['base'] + hit * SCORE_W_S4['per_hit']
        reasons = [f'弱转强{hit}/8', '未封过']
        if w['W1']: score += SCORE_W_S4['buy_power']; reasons.append('外盘>内盘')
        if w['W3']: score += SCORE_W_S4['vol']; reasons.append(f'成交{q["vol_yi"]:.1f}亿')
        if w['W5']: score += SCORE_W_S4['above_1pct']; reasons.append(f'涨{q["pct"]:.1f}%')
        if w['W6']: reasons.append('站上开盘价')
        if w['W7']: score += SCORE_W_S4['amp_tight']; reasons.append(f'振幅{q["amp"]:.1f}%')
        if 25 <= q.get('float_mv', 0) <= 80: score += SCORE_W_S4['mv_mid']; reasons.append('中小市值')
        
        results.append({
            'rank':0,'code':code,'name':q['name'],'pct':q['pct'],
            'vol_yi':q['vol_yi'],'mv':q.get('float_mv',0),'mv_basis':'float',
            'hit':hit,'weak':w,
            # 盘口原始值 (只补字段, 不改判定): 本策略硬门槛已排除封过板的票 → sealed/touched_high 恒 False
            'amp':q.get('amp'), 'gap_up':q.get('gap_up'),
            'sealed':q.get('sealed'), 'touched_high':q.get('touched_high'),
            'd1_zb':d1_zb.get(code), 'd1_seal_min':d1_seal.get(code),
            'score':min(score,100),'reasons':reasons[:4],
        })
    results.sort(key=lambda x:-x['hit'])
    for i,r in enumerate(results): r['rank']=i+1
    return results

# ============================================================
# 🌊 策略6: 龙回头回调低吸 (前5天封板 + 缩量回调 + 绿盘)
# ============================================================
def strategy6_龙回头(rt_d1, d1_zt):
    """D-1 涨停池 → 今日绿盘 + 振幅≤12% → 龙回头缩量回调低吸"""
    d1_codes = {z['代码'] for z in d1_zt}
    if not d1_codes: return []
    rt = rt_d1 if rt_d1 else fetch_realtime(list(d1_codes))
    
    results = []
    for z in d1_zt:
        code = z['代码']
        if code not in rt: continue
        if not is_mainboard(code): continue
        q = rt[code]
        # 今日回调绿盘 (pct<=0, 允许平盘)
        if q['pct'] > 0: continue
        # 振幅适中 (不是崩盘)
        if q['amp'] > 12: continue
        
        # 评分 (仅展示/可解释; 不改 pct<=0 / amp<=12 门槛与 pct 升序)
        mv_yi = z['流通市值'] / 1e8
        score = SCORE_W_S6['base']
        reasons = [f'回调{q["pct"]:.1f}%']
        if -5 <= q['pct'] <= -1: score += SCORE_W_S6['pullback']; reasons.append('温和回调')
        if q['amp'] <= 6: score += SCORE_W_S6['amp_tight']; reasons.append(f'振幅{q["amp"]:.1f}%')
        if 25 <= mv_yi <= 80: score += SCORE_W_S6['mv_mid']; reasons.append('中小市值')
        if z['连板数'] >= 2: score += SCORE_W_S6['multi_board']; reasons.append(f'{z["连板数"]}板龙头')
        
        results.append({
            'rank':0,'code':code,'name':z['名称'],'pct':q['pct'],
            'vol_yi':q['vol_yi'],'lb':z['连板数'],'mv':round(mv_yi,0),'mv_basis':'float',
            # 盘口原始值 (只补字段, 不改判定): D0 振幅/开盘涨幅/封住/触板
            'amp':q.get('amp'), 'gap_up':q.get('gap_up'),
            'sealed':q.get('sealed'), 'touched_high':q.get('touched_high'),
            # D-1 (候选池当天) 炸板次数/首次封板: 来源 D-1 ZTPool, 语义不是 D0
            'd1_zb':z.get('炸板次数'), 'd1_seal_min':seal_to_min(z.get('首次封板时间')),
            'score':min(score,100),'reasons':reasons[:4],
        })
    results.sort(key=lambda x:x['pct'])
    for i,r in enumerate(results): r['rank']=i+1
    return results

# ============================================================
# 🖨️ 输出
def print_header(trade_date, now):
    print(f"\n{'═'*60}")
    print(f"🔴 打板系统 v3.3  {trade_date}  {now}")
    print(f"{'═'*60}")
    print("  11策略: ①竞价追板 ②盘中预判 ③尾盘选票 ④尾盘预判 ⑤2板接力 ⑥龙回头 ⑦冲板预警⚡ ⑧T-1埋伏💡 ⑨弱转强💪 ⑩龙虎榜🐉 ⑪提前埋伏🕳️(影子)")
    print("  只做主板(600/000), 市值≤100亿, 硬门槛优先, 情绪闸门前置")
    print("  NFA: 未回测, 仅供研究参考")

def print_sent(sent):
    print(f"\n{'─'*60}")
    emoji = {'主升期':'🔥','回暖期':'🌱','分歧期':'⚡','冰点/退潮':'❄️','震荡期':'📊'}.get(sent['phase'],'📊')
    _true_rate = sent.get('blow_up_true_rate')
    print(f"  {emoji} 情绪: {sent['phase']} | 炸板{_true_rate}% | 最高板{sent['max_lianban']} | 追板{'✅启用' if sent['strategies_on'] else '❌暂停'}")
    print(f"  💡 {sent['advice']}")
    print(f"{'─'*60}")

def print_strategy(n, icon, title, items, cols):
    print(f"\n{icon} 策略{n}: {title}")
    if not items:
        print("  ⚠️ 空 (今日无符合条件)")
        return
    print(f"  命中 {len(items)} 只")
    for r in items[:10]:
        line = "  "
        for key, label, width in cols:
            val = r.get(key,'?')
            if isinstance(val, list): val = "、".join(str(x) for x in val)
            if isinstance(val, float): val = f"{val:.1f}"
            line += f"{label}{val:<{width}}"
        if r.get('no_fill') is True:
            _nf_d = r.get('no_fill_dist_pct')
            line += f"  🚫 {r.get('no_fill_label') or NO_FILL_LABEL}"
            if _nf_d is not None:
                line += f" (距涨停价 {_nf_d}%)"
        print(line)

def print_summary(sent, counts, pos_info=None):
    # 展示口径: 真实炸板率(含盘中跳水), 与情绪行同源同值
    _true_rate = sent.get('blow_up_true_rate')
    _rate_txt = f"{_true_rate}%" if _true_rate is not None else '—'
    print(f"\n{'═'*60}")
    print(f"📊 总结 | {sent['phase']} | 炸板{_rate_txt}")
    print(f"{'═'*60}")
    labels = SUMMARY_LABELS   # 由 strategy_manifest.json 派生 (策略序 1..10)
    for label, cnt in zip(labels, counts):
        print(f"  {label:8s} → {cnt} 只")
    
    # 方案 C: 仓位只看 phase 查表, 不再按炸板率/最高板现算
    phase = sent.get('phase')
    pos = POS_BY_PHASE.get(phase, 0)
    reco = PHASE_ACTION.get(phase, '❓ 无数据 → 空仓')
    print(f"\n  🧠 建议: {reco}")
    print(f"  💰 上限: {pos}%" + (
        f"  ⚠️ shadow: 原目标 {int(POS_SHADOW.get(phase, 0))}%, 观察 20 个交易日后人工放开"
        if phase in POS_SHADOW else ''))
    if pos_info:
        tp = pos_info.get('total_pos_pct', 0)
        mnp = pos_info.get('max_new_pos_pct', 0)
        sp = pos_info.get('per_stock_pct', 0)
        ms = pos_info.get('max_stocks', 0)
        act = pos_info.get('active_strategies', [])
        fuse = pos_info.get('fused', False)
        if pos_info.get('trading_status') == OBSERVE_STATUS:
            print(f"  🧪 观察模式: 仓位 {tp:.0f}% / 单票 {sp:.0f}% / 最多买 {ms} 只 "
                  f"(不推送, 不构成仓位建议; phase 目标仓位 {pos_info.get('pos_phase_target', 0):.0f}% 仅展示)")
        else:
            print(f"  📐 实算: 总仓 {tp:.0f}% / 单日新开 {mnp:.0f}% / 单票 {sp:.1f}% / 最多买 {ms} 只")
        if act:
            print(f"     分配来源: {', '.join(act)}")
        if fuse:
            print(f"  ⚠️  连亏熔断触发! 总仓强制归零")
    print(f"  🛡️ 纪律: 炸板清! -7%止损! 空仓也是操作!")

# 连亏熔断 (P0-5): 取「最近已回填」的归档, 不按文件时间硬取最近 2 个
# 旧实现读最近 2 天归档, 而这两天按回填闸门必然没有 d1_gain → fused 恒 False (结构性不可达).
CIRCUIT_WINDOW = 2
CIRCUIT_SHORTS = ('s1', 's3', 's5')


def _recent_filled_gains(history_path, shorts=CIRCUIT_SHORTS, window=CIRCUIT_WINDOW):
    """按归档日从新到旧, 取最近 window 个「有 d1_gain 样本」的归档.

    返回 (gains, dates); 没有已回填样本的归档不算一天, 继续往前找.
    口径: d1_gain = D0 收盘买 → D+1 收盘卖, 毛收益 (T1_ARCHIVE_CALIBER).
    """
    if not os.path.isdir(history_path):
        return [], []
    files = sorted(glob.glob(os.path.join(history_path, '*.json')), reverse=True)
    gains, dates = [], []
    for fp in files:
        name = os.path.basename(fp)
        if '_re' in name or '_kline' in name:
            continue
        try:
            with open(fp, encoding='utf-8') as f:
                doc = json.load(f)
        except (OSError, ValueError) as e:
            log.warning(f'  ⚠️ 连亏熔断跳过 {name}: {type(e).__name__}: {e}')
            continue
        day_gains = []
        for short in shorts:
            for r in (doc.get(short) or []):
                g = r.get('d1_gain') if isinstance(r, dict) else None
                if isinstance(g, (int, float)) and not isinstance(g, bool):
                    day_gains.append(float(g))
        if not day_gains:
            continue              # 该日还没回填 → 不算窗口内的一天
        gains.extend(day_gains)
        dates.append(str(doc.get('date') or name.replace('.json', '')))
        if len(dates) >= window:
            break
    return gains, dates


def _calc_position(sent, s1, s3, s5, history_path=None):
    """
    仓位分配 —— 2026-12-17 起进入「观察模式」: 保留 phase 表仅用于展示, 输出一律 0 仓位.

    仓位口径 (2026-12-20 裁决, 全系统唯一一套): 单票 ≤6% / 总仓 ≤30% (POS_BY_PHASE)
    / 单日新开 ≤18% (MAX_NEW_POS_PCT); 10%/30%/50% + 总仓 120% 属用户个人纪律
    (lessons #73v2), 不参与本函数, 也不进任何 JSON 字段.

    观察模式 (trading_status=observe_only) 依据: 250 日合法 T+1 回测
    (20251208~20261218, 逐笔扣 0.3%, fill_check=PASS) —— 合成组合 (同日同票去重 n=8099)
    -0.72%/笔、胜率 40.8%, 7/7 策略净均值为负 (s5 也转负 -0.78%、中位 -2.21%);
    数字来源 backtest_out/hb_20251208_20261218.md §合成组合 (tools/backtest_synth.py).
    因此:
      - executable=False, total_pos_pct=0, per_stock=0, max_stocks=0 (下游不得当可下单仓位)
      - phase 查表结果只写进 pos_phase_target / pos_shadow / pos_target_shadow (纯展示)
    返回 dict: trading_status, executable, observe_reason, total_pos_pct,
              max_new_pos_pct(daily_new_pos_pct), per_stock_pct, max_stocks,
              active_strategies, fused, pos_phase_target, pos_shadow, pos_target_shadow
    """
    # === 1. phase 查表 → 仅作展示口径 (回暖/主升 shadow 原目标 25/30) ===
    phase = sent.get('phase')
    phase_target = float(POS_BY_PHASE.get(phase, 0))
    shadow_target = float(POS_SHADOW.get(phase, 0) or 0)

    # === 2. 连亏熔断 (观察模式下仍计算, 只用于展示历史状态) ===
    #     P0-5: 读「最近已回填样本」而非硬取最近 2 天文件; 阈值语义不变
    #     (窗口 2 天 + 该窗口内全部 d1_gain < 0)
    fused = False
    if history_path is None:
        history_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'history')
    circuit_gains, circuit_dates = _recent_filled_gains(history_path)
    if circuit_gains:
        fused = (len(circuit_dates) >= CIRCUIT_WINDOW
                 and all(g < 0 for g in circuit_gains))
    fused_basis = {
        'window_days': CIRCUIT_WINDOW,
        'strategy_scope': list(CIRCUIT_SHORTS),
        'dates': circuit_dates,
        'samples': len(circuit_gains),
        'entry_basis': T1_ARCHIVE_CALIBER['entry_basis'],
        'entry_basis_desc': T1_ARCHIVE_CALIBER['entry_basis_desc'],
        'return_basis': T1_ARCHIVE_CALIBER['return_basis'],
        'note': ('连亏熔断读最近已回填的 d1_gain (D0 收盘买 / 毛收益); 未回填的归档不算一天, '
                 '凑不满窗口即不触发, 不当 0 猜'),
    }

    # === 3. 观察模式: 仓位一律 0 (不改任何选股/回测逻辑) ===
    pos_info = {
        'trading_status': OBSERVE_STATUS,
        'executable': False,
        'observe_reason': OBSERVE_REASON,
        'total_pos_pct': 0.0,
        'max_new_pos_pct': 0.0,
        'per_stock_pct': 0.0,
        'max_stocks': 0,
        'active_strategies': [],
        'fused': fused,
        'fused_basis': fused_basis,
        'pos_phase_target': phase_target,
        'pos_shadow': bool(shadow_target),
        'pos_target_shadow': shadow_target,
    }
    # 同义字段 (回测/验收用例按 daily_new_pos_pct 取值)
    pos_info['daily_new_pos_pct'] = pos_info['max_new_pos_pct']
    return pos_info


# ============================================================
# 💥 账户回撤硬规则 (2026-12-21)
#    硬规则不靠主观: 账户权益回撤自峰值 ≥10% → 归零观察 5 个交易日
#    数据来源: state/account.json (人工/交割单录入), 字段 peak_equity / current_equity / updated_at
#    文件缺失或数值非法 → status='unknown', 不拦也不当 0 (与 T+1 闸门 n<30 unknown 同一哲学)
# ============================================================
ACC_DD_RULES = RULES['账户回撤']
ACC_DD_MAX = float(ACC_DD_RULES['峰值回撤%'])
ACC_DD_LOCK_DAYS = int(ACC_DD_RULES['锁定期交易日'])
ACC_DD_FILE = ACC_DD_RULES['权益文件']


def account_drawdown_guard(path=None, rules=None):
    """读账户权益文件, 算峰值回撤, 返回硬规则判定.

    返回 dict: status(ok|breached|unknown) / drawdown_pct / peak_equity /
              current_equity / updated_at / threshold_pct / lock_trading_days /
              breached(bool) / action / source
    breached=True 时下游必须停推 (push_notify 已接), 且仓位恒 0.
    """
    r = rules or ACC_DD_RULES
    threshold = float(r['峰值回撤%'])
    lock_days = int(r['锁定期交易日'])
    src = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), r['权益文件'])
    base = {
        'status': 'unknown', 'breached': False, 'drawdown_pct': None,
        'peak_equity': None, 'current_equity': None, 'updated_at': None,
        'threshold_pct': threshold, 'lock_trading_days': lock_days,
        'action': None, 'source': os.path.relpath(src, os.path.dirname(os.path.abspath(__file__))),
    }
    # 云端(GitHub Action)没有 state/ 目录: 允许用环境变量/Secret 注入同一份 JSON,
    # 优先级 = BANBAN_ACCOUNT_JSON > 权益文件 (Secret 只存在于 runner, 不入库)
    raw_env = (os.environ.get('BANBAN_ACCOUNT_JSON') or '').strip()
    if raw_env:
        base['source'] = 'env:BANBAN_ACCOUNT_JSON'
        try:
            doc = json.loads(raw_env)
        except ValueError:
            base['action'] = 'BANBAN_ACCOUNT_JSON 不是合法 JSON → 不生效, 不按 0 猜'
            return base
        if not isinstance(doc, dict):
            base['action'] = 'BANBAN_ACCOUNT_JSON 不是对象 → 不生效, 不按 0 猜'
            return base
    else:
        if not os.path.exists(src):
            base['action'] = (f'未找到 {base["source"]} → 回撤规则不生效 (不猜); '
                              '本地用 tools/account_guard.py 录入, 云端设 BANBAN_ACCOUNT_JSON')
            return base
        try:
            with open(src, 'r', encoding='utf-8') as f:
                doc = json.load(f)
        except (OSError, ValueError) as e:
            base['action'] = f'账户权益文件读取失败 ({type(e).__name__}) → 不生效, 不按 0 猜'
            return base

    def _num(key):
        v = doc.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        v = float(v)
        return v if v > 0 and v == v and abs(v) != float('inf') else None

    peak, cur = _num('peak_equity'), _num('current_equity')
    base['peak_equity'], base['current_equity'] = peak, cur
    base['updated_at'] = doc.get('updated_at')
    if peak is None or cur is None:
        base['action'] = 'peak_equity / current_equity 缺失或非正数 → 不生效, 不按 0 猜'
        return base
    dd = round((cur / peak - 1.0) * 100.0, 2)
    base['drawdown_pct'] = dd
    if dd <= -threshold:
        base['status'] = 'breached'
        base['breached'] = True
        base['action'] = (f'峰值回撤 {dd}% ≤ -{threshold:g}% → 归零观察 {lock_days} 个交易日, '
                          '期间不推送、不给仓位')
    else:
        base['status'] = 'ok'
        base['action'] = f'峰值回撤 {dd}% > -{threshold:g}% → 正常'
    return base


# ============================================================
# 🌡️ 涨停家数热度 (纯展示): 今日涨停家数 ÷ 近 60 个交易日涨停家数中位数
#    口径: 只用 history/ 归档的 sentiment.limit_up_count (与今日同一口径),
#    不足 60 个交易日 → available=False, 页面显示「历史不足」, 不按 0 或估算值猜
#    阈值唯一来源 RULES['涨停家数热度']; 只展示, 不进任何筛选/仓位/推送
# ============================================================
ZT_HEAT_WINDOW = RULES['涨停家数热度']['窗口']
ZT_HEAT_HOT = RULES['涨停家数热度']['偏热倍数']
ZT_HEAT_COLD = RULES['涨停家数热度']['偏冷倍数']


def load_zt_count_history(history_dir=None):
    """读归档里的每日涨停家数 {日期: 家数}; 同一天只取主档 (跳过 _reN 备份)."""
    history_dir = history_dir or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'history')
    out = {}
    if not os.path.isdir(history_dir):
        return out
    import glob as _glob
    for fp in sorted(_glob.glob(os.path.join(history_dir, '*.json'))):
        base = os.path.basename(fp)
        if '_re' in base:
            continue
        try:
            with open(fp, 'r', encoding='utf-8') as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        sent = d.get('sentiment') or {}
        n = sent.get('limit_up_count')
        # 归档的 date 有两种写法: backtest.archive_daily 写 'YYYY-MM-DD', 引擎/旧档写 'YYYYMMDD';
        # 只在读取侧归一成 8 位 (不改归档字段格式), 否则带连字符的档一律被当成非法日期跳过
        date = str(d.get('date') or base[:8]).replace('-', '')
        if isinstance(n, int) and n >= 0 and len(date) == 8 and date.isdigit():
            out[date] = n
    return out


def build_zt_heat(history_dir=None, today_count=None, date_str=None):
    """涨停家数热度: {available, n, window, median, today, ratio, level, thresholds, note}."""
    counts = load_zt_count_history(history_dir)
    if date_str and isinstance(today_count, int):
        counts[str(date_str)] = today_count          # 今日以本次运行值为准
    dates = sorted(counts)[-ZT_HEAT_WINDOW:]
    n = len(dates)
    block = {'window': ZT_HEAT_WINDOW, 'n': n, 'available': False, 'median': None,
             'today': today_count, 'ratio': None, 'level': '历史不足',
             'thresholds': {'hot': ZT_HEAT_HOT, 'cold': ZT_HEAT_COLD},
             'basis': '今日涨停家数 ÷ 近 60 个交易日涨停家数中位数 (同口径: 全市场涨停家数)'}
    if n < ZT_HEAT_WINDOW or not isinstance(today_count, int):
        block['note'] = f'历史不足: 仅 {n}/{ZT_HEAT_WINDOW} 个交易日归档, 不估热度'
        return block
    vals = sorted(counts[d] for d in dates)
    mid = len(vals) // 2
    median = float(vals[mid]) if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2
    if median <= 0:
        block['note'] = '近 60 日涨停家数中位数为 0, 不标热度'
        return block
    ratio = round(today_count / median, 2)
    level = '偏热' if ratio >= ZT_HEAT_HOT else ('偏冷' if ratio <= ZT_HEAT_COLD else '中性')
    block.update({'available': True, 'median': median, 'ratio': ratio, 'level': level,
                  'note': f'今日 {today_count} / 中位 {median:g} = {ratio:g} 倍'})
    return block


def build_env_zb(sent):
    """今日环境 env 的炸板分量 (与 sentiment 同名同义; 缺字段一律 None, 不猜):
      zb_count       = 池内炸板 A   (sentiment.blow_up_count)
      zb_pool_count  = 炸板池只数   (sentiment.zb_pool_count, 与涨停池去重前)
      zb_new_count   = 池外新增 B   (sentiment.zb_new_count, 与涨停池去重后)
      zb_total_count = 炸板合计 A+B (缺失任一分子项即 None, 页面退回旧显示)
    真实炸板率同源可反算: zb_total_count / (zt_count + zb_new_count)。
    """
    in_pool, new_rows = sent.get('blow_up_count'), sent.get('zb_new_count')
    total = None
    if isinstance(in_pool, int) and isinstance(new_rows, int):
        total = in_pool + new_rows
    return {'zb_count': in_pool, 'zb_pool_count': sent.get('zb_pool_count'),
            'zb_new_count': new_rows, 'zb_total_count': total}

# ============================================================
# 🚀 main
# ============================================================
# ============================================================
# 📡 数据新鲜度/健康度报告 (教训 #51: 让数据状态可见, 而不是靠用户猜测)
# ============================================================
def build_data_freshness(date_str, zt, qs_all=None, rt_total=0,
                          zbd_count=0, phase='未知', zb_count=0, zb_degraded=False,
                          zt_sent_count=None, gate=None):
    """
    生成 data_freshness 结构体 — 统一数据源健康报告.
    每个数据源: {返回数, 主板过滤后数, 关键字段覆盖率%, 新鲜度等级}
    
    教训 #51: 旧版 run_all.py 没有任何数据新鲜度标记
    → push2 WAF 导致板块数据空 → 后端静默降级 → 前端看不出区别
    → 用户以为"板块没强势" 实际是"接口挂了"
    """
    ts = time.strftime('%H:%M:%S')
    is_weekend = datetime.datetime.strptime(date_str,'%Y%m%d').weekday() >= 5
    # 交易日新鲜度: 今天 = 100%, D-1 = 80%, 更早 = 60%
    freshness = '100% (今日)' if not is_weekend else '95% (周末后首次)'
    
    # ZTPool 关键字段覆盖率
    ztc_count = len(zt)
    ztc_zsbc = sum(1 for z in zt if z.get('炸板次数',0) > 0) / max(ztc_count,1) * 100
    ztc_zfbt = sum(1 for z in zt if z.get('首次封板时间')) / max(ztc_count,1) * 100
    ztc_zhs = sum(1 for z in zt if z.get('换手率')) / max(ztc_count,1) * 100
    
    # 字段覆盖率等级
    def grade(pct):
        if pct >= 99: return '🟢'
        if pct >= 95: return '🟡'
        return '🔴'
    
    sources = [
        {'name':'策略池 (主板≤100亿)','source':'东财 push2ex',
         'count': ztc_count, 'pct': freshness,
         'field_coverage': (f"炸板{grade(ztc_zsbc)}封板时{grade(ztc_zfbt)}换手{grade(ztc_zhs)}"
                            f"｜策略口径 {ztc_count} / 情绪口径 {zt_sent_count if zt_sent_count is not None else ztc_count}")},
        {'name':'东财炸板池 (ZBPool)','source':'东财 push2ex',
         'count': zb_count if not zb_degraded else '降级',
         'pct': freshness if not zb_degraded else '降级',
         'field_coverage': 'qdate 校验 + 全市场口径 (v2)' if not zb_degraded else '旧归档/盘中跳水兜底 (下限 72%)'},
    ]
    if qs_all is not None:
        qc = len(qs_all)
        qc_hs = sum(1 for p in qs_all if p.get('hs')) / max(qc,1) * 100
        qc_amount = sum(1 for p in qs_all if p.get('amount')) / max(qc,1) * 100
        sources.append({'name':'QSPool (强势股池)','source':'东财 push2ex',
                        'count': qc, 'pct': freshness,
                        'field_coverage': f"换手{grade(qc_hs)}成交{grade(qc_amount)}"})
    sources.append({'name':'腾讯实时','source':'qt.gtimg.cn (GBK)',
                    'count': rt_total, 'pct': freshness,
                    'field_coverage': 'gap_up/amp/sealed/touched_high 100%'})
    sources.append({'name':'盘中炸板跳水监测','source':'fetch_realtime 批量扫描',
                    'count': zbd_count, 'pct': '-',
                    'field_coverage': 'touched_high+sealed 逻辑判定'})
    
    # 东财 push2 (板块涨幅榜) — 无法直接判断, 设为"依赖降级路径"
    sources.append({'name':'板块概念/行业榜','source':'东财 push2 (⚠️沙箱可能 RemoteDisconnected)',
                    'count': '降级 hybk_stats', 'pct': '观察',
                    'field_coverage': '靠涨停板 hybk 聚合 (教训 #50)'})
    
    return {
        'generated_at': f'{date_str} {ts}',
        'is_weekend': is_weekend,
        'trading_day': '交易日' if not is_weekend else '周末',
        'market_phase': phase,
        'sources': sources,
        'data_health': '🟢 健康' if ztc_count >= 15 and ztc_zhs >= 99 else (
                       '🟡 有降级' if ztc_count >= 5 else '🔴 异常'),
        **dict(gate or {'status': 'ok', 'reason': ''}),
        'notes': [
            'QSPool 已覆盖 -10%~+20% (lessons #48, 旧教训 #24 已失效)',
            '腾讯实时无换手/量比 (lessons #49), 换手取东财 hs',
            '真实炸板率 = 全市场口径 (A+B)/(C+B): A=涨停池炸过板, B=炸板池去重新增, C=涨停只数 (v2-fullmarket)',
            '最高板只取主板非 ST; 该字段缺失时不触发「≤1 即冰点」, 走 degraded (lessons #57)',
            '板块 hybk_stats 含炸板率 (教训 #50, 电力/燃气等分歧板块不再误判)',
            'http_get/fetch_realtime 加重试+日志 (教训 #51, 旧版静默吞异常)',
        ],
    }

# ============================================================
# 🛡️ T+1 风险闸门 v2 (docs/SPEC-T1-risk-gate-v1.md §10)
#    个股级: 距 MA20 >15% 且 (龙虎榜净卖 或 换手 >15%) → 不推送, 页面标红
#    策略级: 归档桶 n=0 → 阈值不可达, 2026-12-17 起停用 (改由个股级闸门承担)
#    样本 n<30 一律 unknown: 不拦、不当 0, 页面写「样本不足」
#    统计: 运行时扫 history/*.json 已回填 d1_gain, 按 (策略, phase) 聚合只展示
# ============================================================

def t1_stock_flags(price, closes, turnover, lhb_net, rules=None):
    """单票 T+1 个股级危险判定 (纯函数, 测试与 run() 共用).

    price    : 现价 (元); <=0 或缺失 → unknown, 不判危险
    closes   : 日 K 收盘序列 (已含今日实时价一根, 见 _hot_closes)
    turnover : 换手率 (%); None = 无数据, 不当 0
    lhb_net  : 龙虎榜净买额 (亿元); None = 未上榜/无数据
    返回: ma20 / ma20_dev / turnover / lhb_net / t1_danger / t1_flags / t1_status
    """
    r = rules or T1_RULES
    out = {'ma20': None, 'ma20_dev': None, 'turnover': turnover, 'lhb_net': lhb_net,
           't1_danger': False, 't1_flags': [], 't1_status': 'unknown'}
    try:
        p = float(price)
    except (TypeError, ValueError):
        p = 0.0
    series = []
    for v in (closes or []):
        try:
            series.append(float(v))
        except (TypeError, ValueError):
            series = []
            break
    if p <= 0 or len(series) < 20:
        out['t1_flags'] = ['日K不足20根, MA20 不可算' if p > 0 else '无实时价']
        return out
    ma20 = sum(series[-20:]) / 20
    dev = round((p / ma20 - 1) * 100, 1)
    out['ma20'] = round(ma20, 2)
    out['ma20_dev'] = dev
    flags = []
    over_dev = dev > r['个股距MA20%']
    if over_dev:
        flags.append(f'距MA20 +{dev}%')
    hot_turn = turnover is not None and turnover > r['个股换手%']
    if hot_turn:
        flags.append(f'换手 {turnover}%')
    lhb_sell = lhb_net is not None and lhb_net < 0
    if lhb_sell:
        flags.append(f'龙虎榜净卖 {round(lhb_net, 2)}亿')
    known_arm = (turnover is not None) or (lhb_net is not None)
    out['t1_flags'] = flags
    out['t1_danger'] = bool(over_dev and known_arm and (hot_turn or lhb_sell))
    out['t1_status'] = 'ok' if known_arm else 'missing_turnover_and_lhb'
    return out


def load_archive_t1_stats(history_dir=None):
    """扫 history/*.json (跳过同日 _re 备份) 聚合 (策略, phase) 的 T+1 收益.

    只认已回填 d1_gain 的行 (backtest.py --backfill 写入, 基准 = 归档日 D0 收盘).
    返回 {short: {phase: {sample_n, d1_loss_prob, d1_down7_prob, d1_limitdown_prob,
                          worst5d, sample_range}}}; 没有样本的组合不出现 (调用方 unknown).
    """
    hist = history_dir or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'history')
    if not os.path.isdir(hist):
        return {}
    buckets = {}
    for path in sorted(glob.glob(os.path.join(hist, '*.json'))):
        name = os.path.basename(path)
        if '_re' in name:      # 同日重跑备份, 不参与统计 (与 backtest.load_valid_archives 同口径)
            continue
        try:
            with open(path, encoding='utf-8') as f:
                doc = json.load(f)
        except (OSError, ValueError) as e:
            log.warning(f'  ⚠️ T+1 统计跳过 {name}: {type(e).__name__}: {e}')
            continue
        phase = (doc.get('sentiment') or {}).get('phase')
        date = str(doc.get('date') or '').replace('-', '')
        if not phase or len(date) != 8:
            continue
        for short in CANON_SHORTS:
            for row in (doc.get(short) or []):
                if not isinstance(row, dict):
                    continue
                g = row.get('d1_gain')
                if isinstance(g, bool) or not isinstance(g, (int, float)):
                    continue          # 未回填 → 不进分母, 不许当 0
                b = buckets.setdefault(short, {}).setdefault(phase, {'gains': [], 'worst': [], 'dates': []})
                vals = [float(g)]
                for k in ('d3_gain', 'd5_gain'):
                    x = row.get(k)
                    if isinstance(x, (int, float)) and not isinstance(x, bool):
                        vals.append(float(x))
                b['gains'].append(float(g))
                b['worst'].append(min(vals))
                b['dates'].append(date)
    stats = {}
    for short, by_phase in buckets.items():
        for phase, b in by_phase.items():
            gains, n = b['gains'], len(b['gains'])
            stats.setdefault(short, {})[phase] = {
                'sample_n': n,
                'd1_loss_prob': round(sum(1 for g in gains if g < 0) / n * 100, 1),
                'd1_down7_prob': round(sum(1 for g in gains if g <= T1_DROP7_LINE) / n * 100, 1),
                'd1_limitdown_prob': round(sum(1 for g in gains if g <= T1_LIMITDOWN_LINE) / n * 100, 1),
                'worst5d': round(min(b['worst']), 2),
                'sample_range': f'{min(b["dates"])}-{max(b["dates"])}',
            }
    return stats


def compute_strategy_t1_risk(short, phase, stats_map, asof=None):
    """单策略 × phase 的 T+1 风险字段 (SPEC §1.1). 缺样本/基准不可比 → unknown.

    2026-12-17 起策略级熔断停用 (归档桶 n=0, 阈值不可达), T+1 拦截只由个股级
    闸门承担; 这里保留统计字段供页面观察, 不再产生 'high'/熔断.
    """
    entry = (stats_map.get(short) or {}).get(phase) or {}
    n = int(entry.get('sample_n') or 0)
    out = {'d1_loss_prob': None, 'd1_down7_prob': None, 'd1_limitdown_prob': None,
           'd3_loss_prob': None, 'd5_loss_prob': None, 'worst5d': None,
           'risk_grade': 'unknown', 'sample_n': n,
           'sample_range': entry.get('sample_range'),
           'risk_basis': 'none', 'risk_src': 'none', 'risk_asof': asof,
           'entry_basis': T1_ENTRY_BASIS.get(short, 'none'),
           'entry_basis_desc': T1_ENTRY_BASIS_DESC.get(T1_ENTRY_BASIS.get(short, 'none'), ''),
           'return_basis': 'gross', 'return_basis_desc': T1_ARCHIVE_CALIBER['return_basis_desc'],
           'circuit_status': T1_STRATEGY_CIRCUIT}
    if n <= 0:
        out['risk_note'] = ('无已回填样本 (history 里没有该策略 d1_gain); '
                            '策略级熔断已停用, 拦截只看个股级')
        return out
    out.update({'d1_loss_prob': entry['d1_loss_prob'],
                'd1_down7_prob': entry['d1_down7_prob'],
                'd1_limitdown_prob': entry['d1_limitdown_prob'],
                'worst5d': entry['worst5d'],
                'risk_basis': 'd0_close', 'risk_src': 'archive'})
    if T1_ENTRY_BASIS.get(short) != 'd0_close':
        # 归档基准 D0 收盘 ≠ 该策略真实入场价, 混桶会系统性偏差 (SPEC §1.3)
        out['risk_note'] = (f'归档基准 D0 收盘与真实入场 {T1_ENTRY_BASIS.get(short)} 不可比 '
                            f'→ 只展示不熔断')
        return out
    if n < T1_MIN_SAMPLE:
        out['risk_note'] = (f'样本不足 n={n} < {T1_MIN_SAMPLE}, 不拦也不当 0; '
                            f'策略级熔断已停用, 拦截只看个股级')
        return out
    if (entry['d1_down7_prob'] >= T1_LABEL_DOWN7
            or entry['d1_limitdown_prob'] >= T1_LABEL_LIMITDOWN):
        # 评级保留供页面观察, 但策略级熔断已停用 → 不产生任何整策略停推
        out['risk_grade'] = 'high'
        out['risk_note'] = ('评级 high (超 25%/10%) 仅展示; 策略级熔断已停用, '
                            '拦截只看个股级闸门')
    elif entry['d1_loss_prob'] >= 55:
        out['risk_grade'] = 'mid'
    else:
        out['risk_grade'] = 'low'
    out['risk_note'] = out.get('risk_note') or ('策略级熔断已停用 (n=0 不可达), '
                                               '仅展示统计; 拦截只看个股级闸门')
    return out


def apply_t1_risk(strategy_vars, sent, date_str, stats_map=None, zt_list=None,
                  rt_map=None, kline_fetch=None, lhb_map=None):
    """给 11 个策略的每条候选打 T+1 风险字段; 返回 (t1_block, danger_codes).

    不删票 (观察与回测样本要保留), 只把 t1_danger 交给 push_notify 跳过.
    rt_map / kline_fetch / lhb_map 可注入, 便于离线测试.
    """
    stats_map = stats_map if stats_map is not None else load_archive_t1_stats()
    phase = sent.get('phase') or ''
    kline_fetch = kline_fetch or fetch_sina_kline
    rows, codes = [], set()
    for short in CANON_SHORTS:
        for row in (strategy_vars.get(short) or []):
            if not isinstance(row, dict):
                continue
            rows.append((short, row))
            code = str(row.get('code') or '')
            if code:
                codes.add(code)
    if rt_map is None:
        rt_map = fetch_realtime(sorted(codes)) if codes else {}
    if lhb_map is None:
        _, lhb_map = fetch_lhb_net_map(date_str)
    zt_turnover = {}
    for z in (zt_list or []):
        try:
            zt_turnover[str(z['代码'])] = float(z['换手率'])
        except (KeyError, TypeError, ValueError):
            continue
    today = time.strftime('%Y-%m-%d')
    closes_cache, danger_codes = {}, set()
    checked = unknown = 0
    for short, row in rows:
        code = str(row.get('code') or '')
        q = rt_map.get(code) or {}
        price = q.get('price') or row.get('price') or 0
        if code not in closes_cache:
            bars = kline_fetch(code) if code else []
            closes_cache[code] = _hot_closes(bars, price, today)
        # 换手字段统一为 to; legacy 行仍可能有 hs (s11 旧归档/外部输入) → 保留 fallback
        turnover = row.get('to', row.get('hs'))
        if turnover is None:
            turnover = q.get('turnover')
        if turnover is None:
            turnover = zt_turnover.get(code)
        try:
            turnover = round(float(turnover), 1) if turnover is not None else None
        except (TypeError, ValueError):
            turnover = None
        f = t1_stock_flags(price, closes_cache[code], turnover, lhb_map.get(code))
        row.update({k: f[k] for k in ('ma20', 'ma20_dev', 'turnover', 'lhb_net',
                                     't1_danger', 't1_flags', 't1_status')})
        row['risk'] = compute_strategy_t1_risk(short, phase, stats_map, asof=date_str)
        if f['t1_status'] == 'unknown':
            unknown += 1
        else:
            checked += 1
        if f['t1_danger'] and code not in danger_codes:
            danger_codes.add(code)
            print(f"  🚨 T+1 个股危险: {code} {row.get('name','')} "
                  f"({', '.join(f['t1_flags'])}) → 不推送")
    by_strategy = {short: compute_strategy_t1_risk(short, phase, stats_map, asof=date_str)
                   for short in CANON_SHORTS}
    # 策略级熔断 2026-12-17 起停用: 归档桶 n=0, 25%/10% 阈值不可达 → 由个股级闸门替代
    circuit = []
    block = {
        'version': 't1-risk-gate-v2-stock-only',
        'asof': date_str,
        'phase': phase,
        'thresholds': {'stock_ma20_dev_pct': T1_RULES['个股距MA20%'],
                       'stock_turnover_pct': T1_RULES['个股换手%'],
                       'min_sample': T1_MIN_SAMPLE,
                       'drop7_line': T1_DROP7_LINE,
                       'limitdown_line': T1_LIMITDOWN_LINE},
        # 18/5、8/2 实测精确率 11.9% / 误杀 88%; 25/10 因 n=0 不可达 → 全部只留档
        'disabled_thresholds': [{'name': name, 'down7_pct': d7, 'limitdown_pct': ld}
                                for name, d7, ld in T1_RULES['未启用']],
        'circuit': circuit,
        'circuit_status': T1_STRATEGY_CIRCUIT,
        # d1_gain 的评价口径标签 (P0-4): 归档基准 = D0 收盘买 + 毛收益, 不与合法 T+1 净收益混算
        'd1_gain_caliber': dict(T1_ARCHIVE_CALIBER),
        'entry_basis_map': {short: T1_ENTRY_BASIS.get(short, 'none') for short in CANON_SHORTS},
        # 个股级闸门的复算依据 (页面就近标注口径: 区间 / n / 买入价)
        'danger_stats': dict(T1_STOCK_STATS),
        'by_strategy': by_strategy,
        'stocks': {'total': len(rows), 'checked': checked, 'unknown': unknown,
                   'danger': len(danger_codes), 'danger_codes': sorted(danger_codes)},
    }
    print(f"  🛡️ T+1 闸门: 个股危险 {len(danger_codes)} 只 (已判定 {checked} / "
          f"unknown {unknown}) · 策略级熔断已停用 (n=0 不可达, 由个股级替代)")
    d0 = [s for s in CANON_SHORTS if T1_ENTRY_BASIS.get(s) == 'd0_close']
    print(f"  🏷️ 归档 d1_gain 口径: {T1_ARCHIVE_CALIBER['entry_basis_desc']} → "
          f"{T1_ARCHIVE_CALIBER['exit_desc']} / {T1_ARCHIVE_CALIBER['return_basis_desc']}; "
          f"只有 {','.join(d0) or '-'} 与真实入场一致, 其余策略只展示")
    return block, danger_codes


# ============================================================
# 🎯 首板追高门槛 (20 个交易日涨幅 ≤15%) + 💹 高涨幅风险 (60 日涨幅 >80%)
#    RULES['首板追高'] / RULES['高涨幅风险'] 是唯一阈值来源;
#    backtest.rule_diff 也从 RULES 里取这两个阈值 (回测侧重算用).
# ============================================================
def _ret_kline(code):
    """21 根以上收盘才够算 r20, 61 根才够 r60 (lessons #68: 缓存可能是 60 根的旧档)."""
    bars = fetch_sina_kline(code, RET_KLINE_BARS)
    if len(bars) < RET_KLINE_MIN_BARS:
        bars = fetch_sina_kline(code, RET_KLINE_BARS, use_cache=False)
    return bars


# ============================================================
# 🌊 个股波动 (ATR14): 每票自己的 目标涨幅 / 止损 / 持有周期 (lessons #84)
#   口径: 止损 = 1.5×ATR, 目标 = 0.9×ATR×√N (波动随时长按平方根扩展),
#        兑现天数 N = ceil((goal/(0.9×ATR))²) 夹在 1..5 → 波动越大, 周期越短.
#   缺失一律 None → 调用方退回连板档位, 不猜.
# ============================================================
ATR_WINDOW = 14
ATR_TARGET_GOAL = {1: 5.0, 2: 8.0}       # 1 板 / 2 板的目标野心(%), >=3 板用 ATR_TARGET_GOAL_HIGH
ATR_TARGET_GOAL_HIGH = 12.0
ATR_TARGET_MULT = 0.9
ATR_STOP_MULT = 1.5
ATR_STOP_MIN, ATR_STOP_MAX = 4.0, 10.0
ATR_HOLD_MIN, ATR_HOLD_MAX = 1, 5


def atr_pct_from_bars(bars, today=None, price=None, window=ATR_WINDOW):
    """ATR(N)% = N 日真实波幅均值 ÷ 最新价 × 100.

    bars: 新浪日 K (day/high/low/close). today='YYYY-MM-DD' 时丢掉 >= today 的未完成根,
    再用 price (收盘价/实时价) 补今日一根 (high=low=close=price → TR=|price-前收|).
    不足 window+1 根 / 字段非法 → None (不按 0 猜).
    """
    rows = []
    for b in bars or []:
        try:
            if today and str(b.get('day') or '') >= str(today):
                continue
            hi, lo, cl = float(b['high']), float(b['low']), float(b['close'])
        except (KeyError, TypeError, ValueError):
            return None
        if hi <= 0 or lo <= 0 or cl <= 0:
            return None
        rows.append((hi, lo, cl))
    try:
        if price is not None and float(price) > 0:
            p = float(price)
            rows.append((p, p, p))
    except (TypeError, ValueError):
        pass
    if len(rows) < window + 1:
        return None
    trs = []
    for i in range(len(rows) - window, len(rows)):
        hi, lo, _cl = rows[i]
        pc = rows[i - 1][2]
        trs.append(max(hi - lo, abs(hi - pc), abs(lo - pc)))
    atr = sum(trs) / float(len(trs))
    last = rows[-1][2]
    if last <= 0:
        return None
    return round(atr / last * 100, 2)


def per_stock_plan(atr_pct, lb):
    """个股波动 → 这只票自己的 (止损%, 目标%, 持有交易日).

    - goal%: 1 板 5 / 2 板 8 / >=3 板 12 (连板数决定"野心", 与旧档位同一来源)
    - N = ceil((goal / (0.9×ATR))²) 夹 1..5: ATR 越大越早达标 → 持有越短
    - 止损 = -clamp(1.5×ATR, 4, 10); 目标 D+1/D+3/D+5 = 0.9×ATR×√N
    atr_pct 无效 → None (调用方保留连板档位并标注口径)
    """
    try:
        atr = float(atr_pct)
    except (TypeError, ValueError):
        return None
    if atr <= 0:
        return None
    try:
        lb_int = max(1, int(lb or 1))
    except (TypeError, ValueError):
        lb_int = 1
    goal = ATR_TARGET_GOAL.get(lb_int, ATR_TARGET_GOAL_HIGH)
    hold = int(math.ceil((goal / (ATR_TARGET_MULT * atr)) ** 2))
    hold = max(ATR_HOLD_MIN, min(ATR_HOLD_MAX, hold))
    tgt = {f'd{n}': round(ATR_TARGET_MULT * atr * math.sqrt(n), 2) for n in (1, 3, 5)}
    stop = -round(min(ATR_STOP_MAX, max(ATR_STOP_MIN, ATR_STOP_MULT * atr)), 2)
    return {'atr_pct': round(atr, 2), 'goal_pct': goal, 'hold_days': hold,
            'target_gain_pct': tgt, 'stop_loss_pct': stop}


def attach_price_returns(strategy_vars, rt_map=None, kline_fetch=None, today=None):
    """补 20/60 个交易日涨幅 + 高涨幅风险标记, 并执行首板追高硬门槛.

    口径:
      - r20/r60 = 现价 ÷ 20/60 个交易日前收盘 - 1 (日K 由 _hot_closes 丢掉今日根再补现价)
      - 首板追高 (RULES['首板追高']): r20 > 15% → 剔除; 只对首板子集生效
        (s1 lb==1 / s2 接力板数==1 / s7 冲板预警), 连板候选放行, s3/s5 不适用
      - 高涨幅风险 (RULES['高涨幅风险']): r60 > 80% 或 r20 ≥ 80% → risk_flags 打标记
        (r60_extreme / r20_extreme, 不删票, 仓位折半在 attach_suggest_pos; 两条同时命中只折一次)
      - r20 缺失 (日K 不足/取数失败) 不按 0 猜: 需要门槛的策略不收该票, 并计入 gate['unknown']
    返回 {'rt': rt_map, 'gate': {short: {checked/passed/rejected/not_first_board/unknown}},
          'r60_codes': [...], 'r20_risk_codes': [...]}
    """
    kline_fetch = kline_fetch or _ret_kline
    today = today or time.strftime('%Y-%m-%d')
    rows = [(short, row) for short in CANON_SHORTS
            for row in (strategy_vars.get(short) or []) if isinstance(row, dict)]
    codes = sorted({str(r.get('code') or '') for _, r in rows if r.get('code')})
    if rt_map is None:
        rt_map = fetch_realtime(codes) if codes else {}

    gate = {short: {'checked': 0, 'passed': 0, 'rejected': 0,
                    'not_first_board': 0, 'unknown': 0} for short in RET20_STRATEGIES}
    closes_cache, r60_codes, r20_risk_codes, r60_map = {}, [], [], {}
    for short, row in rows:
        code = str(row.get('code') or '')
        q = rt_map.get(code) or {}
        price = q.get('price') or row.get('price') or 0
        if code and code not in closes_cache:
            closes_cache[code] = _hot_closes(kline_fetch(code), price, today)
        closes = closes_cache.get(code) or []
        # 无现价 (腾讯行情缺失) → 不算涨幅: 日K 可能含今日根被丢, 硬算会少一天
        if price and price > 0:
            r20, r60 = price_return(closes, 20), price_return(closes, 60)
        else:
            r20 = r60 = None
        row['r20'], row['r60'] = r20, r60
        if code:
            r60_map[code] = r60          # 明日作战 s5 漏斗要用真实 r60, 不能只看 >80% 的名单
        flags = [f for f in row.get('risk_flags') or [] if isinstance(f, str)]
        if r60 is not None and r60 > RET60_RISK:
            flags.append(f'60日涨幅 {r60:+.2f}% (> {RET60_RISK}%)')
            if code not in r60_codes:
                r60_codes.append(code)
        if r20 is not None and r20 >= RET20_RISK:
            flags.append(f'20日涨幅 {r20:+.2f}% (>= {RET20_RISK}%)')
            if code not in r20_risk_codes:
                r20_risk_codes.append(code)
        row['risk_flags'] = flags

    # 首板追高门槛: 按各策略原顺序过滤, 不重排 (s1 连板票/其余策略不受影响)
    for short in RET20_STRATEGIES:
        lst = strategy_vars.get(short) or []
        kept = []
        for row in lst:
            if not isinstance(row, dict):
                kept.append(row)
                continue
            if short in ('s1', 's2') and row.get('lb') != 1:
                gate[short]['not_first_board'] += 1
                kept.append(row)          # s1 的 2~3 板 / s2 的连板接力: 不是首板, 不加此门槛
                continue
            gate[short]['checked'] += 1
            r20 = row.get('r20')
            if r20 is None:
                gate[short]['unknown'] += 1
                continue                  # 门槛无法判定 → 不放行 (缺失不按 0 猜), 计数留痕
            if r20 > RET20_LIMIT:
                gate[short]['rejected'] += 1
                continue
            gate[short]['passed'] += 1
            kept.append(row)
        if len(kept) != len(lst):
            g = gate[short]
            print(f"  🎯 {short} 首板追高门槛 (20日涨幅 ≤{RET20_LIMIT}%): {len(lst)} → {len(kept)} "
                  f"(超限 {g['rejected']} / 日K缺失 {g['unknown']})")
            lst[:] = kept                 # 原地替换: run() 里的局部变量同一列表对象
    # s5 2板接力硬门槛: 60 个交易日涨幅 > 50% → 已被炒过, 不做接力 (用户要求)
    # 说明: RET60_RISK=80% 只打标记折半, 这里是独立 s5 专属硬门槛; 不动其他策略
    # 注意: strategy_vars 的 key 是 's5', 不是 's5_two_board_relay'
    _S5_R60_MAX = 50
    s5_lst = strategy_vars.get('s5') or []
    if s5_lst:
        _pre = len(s5_lst)
        s5_lst[:] = [r for r in s5_lst if isinstance(r, dict)
                     and (r.get('r60') is None or r['r60'] <= _S5_R60_MAX)]
        _rej = _pre - len(s5_lst)
        if _rej:
            print(f"  🔨 s5 2板接力硬门槛 (60日涨幅 ≤{_S5_R60_MAX}%): {_pre} → {len(s5_lst)} (超限 {_rej})")
    # s3 尾盘选票硬门槛: 60日涨幅 ≤ 20% (低位启动, 不能高位接力)
    _S3_R60_MAX = 20
    s3_lst = strategy_vars.get('s3') or []
    if s3_lst:
        _pre = len(s3_lst)
        s3_lst[:] = [r for r in s3_lst if isinstance(r, dict)
                     and (r.get('r60') is None or r['r60'] <= _S3_R60_MAX)]
        _rej = _pre - len(s3_lst)
        if _rej:
            print(f"  🔨 s3 尾盘选票硬门槛 (60日涨幅 ≤{_S3_R60_MAX}%): {_pre} → {len(s3_lst)} (超限 {_rej})")
    # s8 T-1埋伏硬门槛: 今日回调 ≥2% + R60 ≤30% + 概率 ≥55% (低位启动模型 lessons#63)
    _S8_R60_MAX = 30
    _S8_MIN_CALLBACK = 2   # 今日跌幅 ≥ 2% = 回调够深
    _S8_MIN_PROB = 55
    s8_lst = strategy_vars.get('s8') or []
    if s8_lst:
        _pre = len(s8_lst)
        s8_lst[:] = [r for r in s8_lst if isinstance(r, dict)
                     and (r.get('r60') is None or r['r60'] <= _S8_R60_MAX)
                     and (r.get('pct') is None or r['pct'] <= -_S8_MIN_CALLBACK)   # pct=-3.8 合法
                     and (r.get('next_day_limit_up_prob') is None
                          or r['next_day_limit_up_prob'] >= _S8_MIN_PROB)]
        _rej = _pre - len(s8_lst)
        if _rej:
            print(f"  🔨 s8 T-1埋伏硬门槛 (回调≥{_S8_MIN_CALLBACK}%+R60≤{_S8_R60_MAX}%+概率≥{_S8_MIN_PROB}%): {_pre} → {len(s8_lst)} (超限 {_rej})")
    if r60_codes:
        print(f"  💹 高涨幅风险 (60日涨幅 >{RET60_RISK}%): {len(r60_codes)} 只 → 标记 + 建议仓位折半")
    if r20_risk_codes:
        print(f"  💹 20日涨幅巨大 (>= {RET20_RISK}%): {len(r20_risk_codes)} 只 → 标记 + 建议仓位折半(同时命中不重复折)")
    return {'rt': rt_map, 'gate': gate, 'r60_codes': r60_codes,
            'r60_map': r60_map,
            'r20_risk_codes': r20_risk_codes}


# ============================================================
# 🚫 选股阶段可成交性预判 (台账 #30 选股侧 / 任务单 20261220 T5)
#    D 日收盘价距涨停价 < 0.5% → 次日大概率一字/秒板买不进 → 报告里标记「次日高风险买不进」.
#    只打标记: 不删票, 不改门槛/排序/权重/仓位/推送 (删票会改变策略口径, 需单独评审);
#    回测侧 no_fill 闸门 (backtest_history.py allow_limit_entry=False) 不在这里重复做.
# ============================================================
def no_fill_dist_pct(close, limit_up):
    """收盘价距涨停价% = (涨停价 ÷ 收盘价 - 1) × 100; 缺失/非正 → None (不猜).

    用 Decimal 精确比较, 避免二进制浮点把正好 0.5% 的边界算成 0.499999… 而误标.
    """
    if close is None or limit_up is None:
        return None
    try:
        c, cap = Decimal(str(close)), Decimal(str(limit_up))
        if not (c.is_finite() and cap.is_finite()) or c <= 0 or cap <= 0:
            return None
        return (cap / c - Decimal(1)) * Decimal(100)
    except (InvalidOperation, TypeError, ValueError):
        return None


def _no_fill_row(row, rt_map):
    """给单条候选就地补 no_fill 预判字段 (5 个键恒存在, 缺失一律 None, 不按 0 猜).

    D 收盘价 = 实时行情 price (收盘后跑即 D 收盘价), 缺失回落候选自身 price;
    D 涨停价 = 行情源真值 limit_up (腾讯 f47), 缺失且昨收可用时用 limit_up_price() 按规则算.
    """
    code = str(row.get('code') or '')
    q = (rt_map or {}).get(code) or {}
    close = q.get('price') or row.get('price')
    cap = q.get('limit_up') or row.get('limit_up')
    if not cap:
        prev = q.get('prev') or row.get('prev')
        if prev:
            cap = limit_up_price(code, q.get('name') or row.get('name'), prev)
    dist = no_fill_dist_pct(close, cap)
    if dist is None:
        row.update({'no_fill': None, 'no_fill_label': None, 'no_fill_dist_pct': None,
                    'no_fill_limit': None, 'no_fill_close': None})
        return row
    flagged = dist < Decimal(str(NO_FILL_DIST_PCT))
    row['no_fill'] = bool(flagged)
    row['no_fill_label'] = NO_FILL_LABEL if flagged else None
    row['no_fill_dist_pct'] = float(dist.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
    row['no_fill_limit'] = float(Decimal(str(cap)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
    row['no_fill_close'] = float(Decimal(str(close)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
    return row


def attach_no_fill_precheck(strategy_vars, rt_map=None):
    """给 11 个策略的每条候选打 no_fill 预判, 返回顶层汇总 (只标记, 不删票/不重排).

    rt_map 可注入 (离线测试); 为 None 时按候选代码批量拉一次实时行情.
    run() 直接复用 ret_ctx['rt'], 不新增请求.
    返回 {'version','threshold_pct','label','action','basis','counts','by_strategy','codes'}:
      counts 按候选行计 (同一只票出现在多个策略各计一次); codes 为触发代码去重排序.
    """
    rows = [(short, row) for short in CANON_SHORTS
            for row in (strategy_vars.get(short) or []) if isinstance(row, dict)]
    if rt_map is None:
        codes = sorted({str(r.get('code') or '') for _, r in rows if r.get('code')})
        rt_map = fetch_realtime(codes) if codes else {}
    by_strategy = {short: {'total': 0, 'flagged': 0, 'unknown': 0, 'codes': []}
                   for short in CANON_SHORTS}
    flagged_codes, total = set(), 0
    flagged_n = unknown_n = 0
    for short, row in rows:
        _no_fill_row(row, rt_map)
        st = by_strategy[short]
        st['total'] += 1
        total += 1
        code = str(row.get('code') or '')
        if row['no_fill'] is None:
            st['unknown'] += 1
            unknown_n += 1
        elif row['no_fill']:
            st['flagged'] += 1
            flagged_n += 1
            if code:
                if code not in st['codes']:
                    st['codes'].append(code)
                flagged_codes.add(code)
    summary = {
        'version': 'no-fill-precheck-v1',
        'threshold_pct': NO_FILL_DIST_PCT,
        'label': NO_FILL_LABEL,
        'action': NO_FILL_ACTION,
        'basis': (f'距涨停价% = (D 涨停价 ÷ D 收盘价 - 1) × 100, < {NO_FILL_DIST_PCT}% → 「{NO_FILL_LABEL}」; '
                  'D 收盘价=腾讯实时最新价 (收盘后跑即 D 收盘价), '
                  'D 涨停价=腾讯 f47 真值/昨收×板块幅度; 缺价 → unknown 不按 0 猜; '
                  'D+1 开盘实际一字/封板才最终确认 (回测侧 no_fill 闸门); '
                  '只标记不删票, counts 按候选行计, codes 去重'),
        'counts': {'total': total, 'flagged': flagged_n, 'unknown': unknown_n},
        'by_strategy': by_strategy,
        'codes': sorted(flagged_codes),
    }
    print(f"  🚫 可成交性预判 (距涨停价 <{NO_FILL_DIST_PCT}%): {flagged_n} 条标记「{NO_FILL_LABEL}」"
          f" / unknown {unknown_n} / 共 {total} 条候选 (只标记不删票)")
    return summary


def attach_suggest_pos(strategy_vars, pos_info):
    """把单票建议仓位落到 s1/s3/s5 的每条候选; 60 日 >80% 或 20 日 ≥80% 的票折半 (只折一次).

    只加展示字段 suggest_pos_pct, 不改 _calc_position 的总仓/单票上限计算;
    其余策略不占仓位 (s11 影子/观察) → 不写该字段.
    """
    try:
        per = float((pos_info or {}).get('per_stock_pct') or 0)
    except (TypeError, ValueError):
        per = 0.0
    observe = (pos_info or {}).get('trading_status') == OBSERVE_STATUS
    if per <= 0 and not observe:
        return
    for short in ('s1', 's3', 's5'):
        for row in (strategy_vars.get(short) or []):
            if not isinstance(row, dict):
                continue
            if observe:
                # 观察模式: 显式写 0, 页面显示「建议仓位 0%」而不是留空 (避免被当成"未计算")
                row['suggest_pos_pct'] = 0.0
                continue
            # 60 日 >80% 与 20 日 ≥80% 共用同一个折半: 两条同时命中也只折一次
            hot = any(('60日涨幅' in f or '20日涨幅' in f)
                      for f in (row.get('risk_flags') or []) if isinstance(f, str))
            row['suggest_pos_pct'] = round(per / RET60_POS_DIVISOR, 2) if hot else round(per, 2)


# ============================================================
# 🕒 ③ 尾盘选票时间窗: 14:45 预判版 + 15:05 确认版 (买入点 = D+1 开盘)
#    预判版只进 JSON 字段 s3_preview_1445: 不写归档、不进回测
#    (backtest.archive_daily 只读 manifest 的 11 个策略键, 不会碰到该字段)
# ============================================================
S3_PREVIEW_FROM_MIN = 14 * 60 + 35   # 预判窗口起点: 14:35 起跑也能赶上 14:45 挂单
S3_PREVIEW_TO_MIN = 15 * 60 + 5      # 窗口终点 = s3 完整版运行时刻


def _s3_now_minutes(now):
    try:
        hh, mm = str(now or '').split(' ')[1].split(':')[:2]
        return int(hh) * 60 + int(mm)
    except (IndexError, ValueError):
        return -1


def _s3_order_range(price, limit_up=None):
    """挂单区间 = 现价 ±0.2%, 上沿不超过涨停价 (超过涨停价的挂单在交易所是废单).

    封板票就在涨停价排队, 给一点容错才可参考; 但 order_high 必须 ≤ 涨停价,
    否则预判名单会给出不可执行的价 (docs/待办台账-20261217.md 02).
    """
    try:
        p = float(price)
    except (TypeError, ValueError):
        return None, None
    if p <= 0:
        return None, None
    low, high = round(p * 0.998, 2), round(p * 1.002, 2)
    try:
        cap = float(limit_up)
    except (TypeError, ValueError):
        cap = 0.0
    if cap > 0:                      # 拿不到涨停价时不做静默截断, 保持原区间
        high = round(min(high, cap), 2)
        low = round(min(low, cap), 2)
    return low, high


def _s3_preview_rows(zt_list, rt_map, now):
    """预判名单: 复用 strategy3 门槛, 再用 14:45 实时值确认仍封板 + 给参考挂单区间."""
    rows, dropped = [], 0
    for r in strategy3_尾盘选票(zt_list):
        q = rt_map.get(r['code']) or {}
        price = q.get('price')
        if not q.get('sealed') or not price:
            dropped += 1        # 14:45 已开板 → 预判名单剔除 (收盘版还会再判一次)
            continue
        # 涨停价: 优先行情源真值 (腾讯 f47), 缺失时用 limit_up_price() 按规则算, 不另写一套
        cap = q.get('limit_up')
        if not cap and q.get('prev'):
            cap = limit_up_price(r['code'], r.get('name'), q.get('prev'))
        low, high = _s3_order_range(price, cap)
        rows.append({**r, 'price': round(price, 2), 'pct': q.get('pct'),
                     'order_low': low, 'order_high': high,
                     'limit_up': round(cap, 2) if cap else None,
                     'realtime_at': now})
    # 预判版与确认版字段对齐: 同样补 D0 盘口原始值 (此处 sealed 必然 True, 门槛要求)
    attach_rt_fields(rows, rt_map)
    # 🚫 可成交性预判同样带到 14:45 预判版 (只标记不删票)
    for r in rows:
        _no_fill_row(r, rt_map)
    return rows, dropped


def _s3_diff(preview_rows, confirmed_rows, rt_map=None):
    """预判版 vs 确认版: 新增/落空/变化 (评分或换手或涨幅变了)."""
    rt_map = rt_map or {}
    pv = {r.get('code'): r for r in preview_rows}
    cf = {r.get('code'): r for r in confirmed_rows}
    added, removed, changed = [], [], []
    for code, r in cf.items():
        if code not in pv:
            added.append({'code': code, 'name': r.get('name'), 'score': r.get('score'),
                          'close_pct': (rt_map.get(code) or {}).get('pct')})
    for code, r in pv.items():
        if code not in cf:
            removed.append({'code': code, 'name': r.get('name'),
                            'pct_1445': r.get('pct'), 'score': r.get('score')})
    for code in sorted(set(pv) & set(cf)):
        a, b = pv[code], cf[code]
        close_pct = (rt_map.get(code) or {}).get('pct')
        if a.get('score') != b.get('score') or a.get('to') != b.get('to') or close_pct != a.get('pct'):
            changed.append({'code': code, 'name': b.get('name'),
                            'pct_1445': a.get('pct'), 'close_pct': close_pct,
                            'score_1445': a.get('score'), 'score': b.get('score'),
                            'to_1445': a.get('to'), 'to': b.get('to')})
    return {'added': added, 'removed': removed, 'changed': changed,
            'same': len(set(pv) & set(cf)) - len(changed)}


def build_s3_preview(zt_list, s3_confirmed, date_str, now=None, prev_result=None, rt_map=None,
                     strategies_on=True):
    """③ 尾盘时间窗: 14:35~15:05 现场出预判版; 15:05 后继承当日预判并与确认版算差异.

    - 预判版用 14:45 实时价算名单与挂单区间, 允许 15:00 前下单
    - 15:05 完整版照旧归档; 预判版只留在 JSON 字段 s3_preview_1445, 不写归档不进回测
    """
    now = now or time.strftime('%Y-%m-%d %H:%M:%S')
    mins = _s3_now_minutes(now)
    block = {'version': 's3-window-1445-v1', 'window': '14:35-15:05',
             'generated_at': now, 'status': 'not_yet', 'rows': [],
             'confirmed_count': len(s3_confirmed or []), 'diff': None, 'note': ''}
    if not strategies_on:
        block.update({'status': 'blocked', 'note': '冰点期 0 仓 → 今日不出 s3 预判版'})
        return block
    if mins < S3_PREVIEW_FROM_MIN:
        block['note'] = '未到 14:35, 今日还没出预判版 (14:45 实时价)'
        return block
    if mins < S3_PREVIEW_TO_MIN:
        if rt_map is None:
            codes = [r['code'] for r in strategy3_尾盘选票(zt_list)]
            rt_map = fetch_realtime(codes) if codes else {}
        rows, dropped = _s3_preview_rows(zt_list, rt_map, now)
        block.update({'status': 'preview', 'rows': rows,
                      'note': '14:45 预判版 · 实时价与参考挂单区间（仅参考, 不构成可成交指令）; '
                              '实际买入点是 D+1 开盘; 15:05 出确认版并标差异'})
        if dropped:
            block['note'] += f' · {dropped} 只已开板剔除'
        return block
    # 15:05 之后: 继承当日预判版 (旧 JSON 先读再覆盖)
    prev = prev_result if isinstance(prev_result, dict) else {}
    prev_pv = prev.get('s3_preview_1445') if str(prev.get('date') or '') == str(date_str) else None
    prev_rows = (prev_pv or {}).get('rows') or []
    if not prev_rows:
        block['status'] = 'no_preview'
        block['note'] = '今日未在 14:35~15:05 运行, 没有 14:45 预判版可比'
        return block
    if rt_map is None:
        codes = [r.get('code') for r in prev_rows] + [r.get('code') for r in (s3_confirmed or [])]
        rt_map = fetch_realtime([c for c in codes if c]) if codes else {}
    block.update({'status': 'confirmed', 'rows': prev_rows,
                  'diff': _s3_diff(prev_rows, s3_confirmed or [], rt_map)})
    block['note'] = '14:45 预判版 (不归档不进回测) · 下方为 15:05 确认差异'
    return block


# ============================================================

def cap_strategy_output(mapping, limit=None):
    """每策略输出上限: 按各策略现有排序原地保留前 limit 只 (只删尾部, 不改顺序).

    mapping: [(short, list), ...] — 与冰点清空/权重截断共用同一份列表对象,
    因此调用点必须在它们之后, 三者的结果自然取更严者.
    返回被截断策略的元信息 {json_key: {limit, before, after}}, 供前端标注「已截取前 N」.
    """
    limit = MAX_PER_STRATEGY if limit is None else limit
    truncated = {}
    for short, lst in mapping:
        if len(lst) > limit:
            before = len(lst)
            del lst[limit:]
            truncated[BY_SHORT[short]['key']] = {'limit': limit, 'before': before, 'after': limit}
            print(f'  ✂️ 每策略上限 {limit} 只: {short} {before} → {limit}')
    return truncated


# ============================================================
# 🔗 融合榜 (fusion): 把多个策略的候选按「分数 × 权重 + 共识加成」排一个 top5
#    定位: 只读视图。不是第 12 个策略 —— 不改任何单策略门槛/排序/仓位/权重,
#    不进 counts、不进 strategy_weights、不进回测收益统计 (lessons #82)。
#    存在的理由: 11 个策略各自为战, 覆盖不同形态 (弱转强/回调/低吸/龙虎榜),
#    但"同一天被多个策略同时选中"这件事本身是可用的共识信号, 之前没有任何地方体现。
# ============================================================
FUSION_TOP_N = 5
FUSION_CONSENSUS_BONUS = 0.15   # 每多命中一个策略 +0.15 (第 1 个命中不加)
FUSION_EXCLUDE = {'s7'}         # s7 是盘中冲板即时信号, 不是次日买入候选, 不参与次日融合


def _cand_strength(row):
    """单条候选在本策略内的原始强度: score → hit(弱转强信号数) → 1.0 (过了硬门槛)."""
    for key in ('score', 'hit', 'hit6'):
        v = row.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(v)
    return 1.0


def build_fusion(strategy_vars, weights=None, phase='', top_n=None, exclude=None):
    """多策略共识榜. 返回 {basis, phase, rows, excluded, source_counts}.

    score = Σ_s ( w_s,phase × 该策略内归一化强度 ) + 0.15 × (命中策略数 - 1)
      · w_s,phase 直接取 strategy_weights.json 的现成权重 (该策略自己的持有期),
        没有就按 0.5 兜底 —— 不另造一套权重;
      · 归一化 = 候选强度 / 本策略当日最高强度, 保证不同策略的分数尺度可比;
      · s11 影子策略不进 (不占仓位/不进权重, lessons #59), s7 不进 (盘中即时信号).
    """
    top_n = FUSION_TOP_N if top_n is None else top_n
    exclude = set(FUSION_EXCLUDE) | set(exclude or ())
    weights = weights or {}
    acc = {}
    used = {}
    for short in CANON_SHORTS:
        meta = BY_SHORT[short]
        if meta.get('shadow') or short in exclude:
            continue
        rows = strategy_vars.get(short) or []
        if not rows:
            continue
        hold = STRATEGY_HOLD.get(short, 1)
        node = (weights.get(short) or {}).get(phase) or {}
        hold_node = node.get(hold) or node.get(1) or node.get(str(hold)) or {}
        w = hold_node.get('weight', 0.5) if isinstance(hold_node, dict) else 0.5
        try:
            w = float(w)
        except (TypeError, ValueError):
            w = 0.5
        top = max(_cand_strength(r) for r in rows) or 1.0
        used[short] = len(rows)
        for r in rows:
            code = r.get('code')
            if not code:
                continue
            norm = _cand_strength(r) / top
            item = acc.setdefault(code, {'code': code, 'name': r.get('name'),
                                         'hits': 0, 'base': 0.0, 'sources': []})
            item['hits'] += 1
            item['base'] += w * norm
            item['sources'].append({'short': short, 'weight': round(w, 4),
                                    'norm': round(norm, 4), 'contrib': round(w * norm, 4),
                                    'score': r.get('score'), 'reasons': (r.get('reasons') or [])[:2]})
    rows = []
    for item in acc.values():
        score = item['base'] + FUSION_CONSENSUS_BONUS * max(0, item['hits'] - 1)
        rows.append({'code': item['code'], 'name': item['name'], 'score': round(score, 4),
                     'hits': item['hits'],
                     'sources': sorted(item['sources'], key=lambda x: -x['contrib'])})
    rows.sort(key=lambda x: (-x['score'], -x['hits'], x['code']))
    for i, r in enumerate(rows[:top_n], 1):
        r['rank'] = i
    return {
        'basis': 'Σ(策略权重 × 策略内归一化分数) + 0.15×(命中策略数-1)',
        'phase': phase,
        'top_n': top_n,
        'rows': rows[:top_n],
        'excluded': ['影子策略 (不占仓位/不进权重)'] + [f'{s} (盘中即时信号, 非次日候选)' for s in sorted(exclude - {'s11'})],
        'source_counts': used,
        'note': '只读视图: 不进 counts / 不进权重 / 不进回测; 权重取自 strategy_weights.json 当前 phase',
    }


def _fail_no_data(date_str, now, gate):
    """fail-closed: 写显式 status=no_data 并以非 0 退出, 不写「今日 0 只」冒充正常结果."""
    fresh = dict(gate, generated_at=f'{date_str} {time.strftime("%H:%M:%S")}', strategies_on=False)
    out = {'date': date_str, 'time': now, 'status': 'no_data', 'data_freshness': fresh,
           'sentiment': {'phase': '未知', 'strategies_on': False, 'executable': False, 'degraded': True,
                         'degraded_reason': gate['reason'], 'advice': f'数据不可用, 拒绝出结果: {gate["reason"]}'},
           'hot_boards': {'session': 'no_data', 'bull_start_top5': []},
           'counts': {key: 0 for key in STRATEGY_JSON_KEYS}, **{key: [] for key in STRATEGY_JSON_KEYS}}
    out_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'run_all_result.json')
    with open(out_file, 'w', encoding='utf-8') as f: json.dump(out, f, ensure_ascii=False, indent=2, default=str)
    log.error(f'⛔ 数据新鲜度闸门未通过 ({gate["reason"]}) → status=no_data, 拒绝部署: {out_file}')
    print(f'\n  ⛔ 数据新鲜度闸门未通过: {gate["reason"]} (status=no_data, exit 2)')
    raise SystemExit(2)


# ============================================================
# 📝 交易计划补全 (lessons #64): 给每只候选票补 buy_reason + sell_plan
#   不改选股逻辑, 只给现有 output enrich 两个字段:
#     buy_reason: narrative 买入理由 (连板地位 + 市值 + 关键门槛 + 板块 + 情绪)
#     sell_plan: 卖出计划 dict (sell_day, sell_rule, stop_loss_pct, target_gain_pct, lessons_ref)
#   卖出规则来源: lessons #60 (强票最小D+3) + lessons #63 (低位首板86%D+3回本)
# ============================================================

# 历史期望收益映射 (lessons #63 新浪 K 线样本 + backtest 250 日)
# 按连板数分段, target_gain_pct 是历史同形态 D+1/D+3/D+5 平均涨幅 (扣 0.3% 双边手续费)
# 这个映射是 static lookup, 不跑实时回测, 所以叫 "指导值" 不是 "预测"
_HIST_TARGET_GAIN = {
    # lb  :  d1,  d3,  d5  (平均涨幅%)
    3   :  ( 5,  14,  18),   # 龙头 ≥3连板, 有主升浪
    2   :  ( 3,  10,  13),   # 强票 2连板
    1   :  ( 2,   7,   9),   # 首板低位 (lessons #63 样本 6/7 D+3 回本)
}

# s8 T-1埋伏 — 次日涨停概率 (%)
# 来源: lessons #63 新浪 K 线样本 + 250 日回测 (合法 T+1, 封板价记 no_fill)
# 注意: 这是历史同形态统计均值, 不是预测. 概率 <50% 慎用, >60% 才算高质量
_S8_LIMIT_UP_PROB = {
    # flag : prob%, 样本 n
    'A':  (62, 58),   # 龙回头: D-1涨停 + 今日-5~-10%缩量 → 62/100 次日冲板 (lessons #63 n=58, 22 no_fill)
    'B':  (41, 32),   # 堆量连阳: D-1涨+2~+6% + 今日涨+1~+6%放量 → 41%, 样本少
    'C':  (55, 44),   # 强分歧: D-1炸≥2次回封 + 换手≥5% → 55%, 筹码干净但不一定有主力
    'D':  (58, 36),   # 温和回调: D-1跌-1~-6% + 今日缩量 → 58%, 洗盘到位 (lessons #63 86% D+3回本)
}

def _enrich_candidate(c, short, phase, zt_meta=None, sector_counts=None, px_map=None, atr_pct=None):
    """给单只候选补完整交易五件套: buy_reason + sell_plan + sector_resonance + capital_flow + trade_viability.
    
    改造 2026-12-21: 用户要求每候选必须有
      ① 你的价格能买入 (entry_plan + trade_viability)
      ② 次日/D+3/D+5 卖出能赚钱 (trade_viability 历史概率)
      ③ 买入理由: 题材共振 + 资金强度 + 形态
      ④ 卖出理由: 统计支撑 + 止损 + 目标
      ⑤ 资金如何: 今日封单 / 换手率
    """
    zt_meta = zt_meta or {}
    sector_counts = sector_counts or {}

    # ---- 1. 解析基础字段 ----
    lb = (c.get('lb_history') or c.get('lb') or c.get('continuous_limits')
          or c.get('limit_up_days') or 1)
    try: lb = int(lb)
    except (TypeError, ValueError):
        record_issue('enrich', 'lb', f'{c.get("code","")}:{c.get("lb")!r}')
        lb = 1
    lb = max(1, lb)

    # 市值统一流通口径: 优先 float_mv/mv, 仅兼容旧候选的 total_mv 字段名 (不改变已统一后的取值)
    mktcap = (c.get('mktcap') or c.get('float_mv') or c.get('mv')
              or c.get('total_mv') or c.get('total_market_cap') or 0)
    try:
        mktcap = float(mktcap)
        if mktcap >= 1e9: mktcap = mktcap / 1e8
    except (TypeError, ValueError):
        record_issue('enrich', 'mktcap', f'{c.get("code","")}:{mktcap!r}')
        mktcap = 0

    code = str(c.get('code', '')).strip()
    name = str(c.get('name', '')).strip()
    reasons = c.get('reasons') or []
    if isinstance(reasons, str): reasons = [reasons]

    # ---- 2. 从 zt_meta lookup 行业/资金/连板/炸板 (EOD 候选来自今日涨停池 → 能 lookup) ----
    zt_row = zt_meta.get(code, {})
    industry = zt_row.get('行业') or ''
    seal_fund = float(zt_row.get('今日封单') or 0)   # 元
    seal_fund_wan = seal_fund / 1e4                  # 万元
    zt_lb = int(zt_row.get('连板数') or lb)
    zbc = int(zt_row.get('炸板次数') or c.get('zb') or 0)
    turnover_rate = float(zt_row.get('换手率') or c.get('turnover') or 0)
    # 最新价 (用于 entry_plan / price_plan 换算):
    #   ① 今日涨停池有 → 用池里的「最新价」(D0 收盘)
    #   ② 不在池里 (s2/s4/s6/s9 的 D-1 池 / 回调票) → 用调用方批量补的实时价 px_map
    #   ③ 都没有 → 0 (下游 price_plan 一律 None, 不猜; 严禁拿换手率 c['to'] 当价格)
    _zt_px = float(zt_row.get('最新价') or 0)
    _fb_px = float((px_map or {}).get(code) or 0)
    latest_price = _zt_px or _fb_px
    px_source = 'D0 收盘价 (涨停池最新价)' if _zt_px > 0 else (
        'D0 收盘价 (腾讯实时)' if _fb_px > 0 else '')

    # ---- 3. sector_resonance: 题材共振等级 ----
    zt_in_sector = int(sector_counts.get(industry, 0)) if industry else 0
    if zt_in_sector >= 5:   resonance_level = '🔥 强共振'
    elif zt_in_sector >= 3: resonance_level = '✅ 有共振'
    elif zt_in_sector >= 1: resonance_level = 'ℹ️ 独行'
    else:                   resonance_level = '—'
    c['sector_resonance'] = {
        'industry': industry or '(未知)',
        'zt_in_same_sector': zt_in_sector,
        'resonance_level': resonance_level,
    }

    # ---- 4. capital_flow: 资金强度 ----
    # 封单金额占市值比 = seal_fund / (mv * 1e8) * 100
    seal_pct = (seal_fund / (mktcap * 1e8) * 100) if mktcap > 0 else 0
    if seal_pct >= 5:    fund_level = '💪 封单极强'
    elif seal_pct >= 2:  fund_level = '✅ 封单充足'
    elif seal_pct >= 0.5: fund_level = 'ℹ️ 封单偏弱'
    elif seal_pct > 0:   fund_level = '⚠️ 封单很弱'
    else:                fund_level = '— (非EOD封板)'
    c['capital_flow'] = {
        'seal_amount_wan': round(seal_fund_wan, 1),
        'seal_pct_of_mv': round(seal_pct, 2),
        'seal_level': fund_level,
        'turnover_rate_pct': round(turnover_rate, 2),
        'zbc': zbc,
    }

    # ---- 5. trade_viability: 可成交价 + 盈利概率 ----
    # entry_price = D+1 开盘价估算 = 今日收盘 × (1 + 情绪溢价)
    # 情绪溢价 = 连板数 × 0.5% (lessons #60 强票次日高开规律)
    sentiment_premium = lb * 0.005
    entry_est = round(latest_price * (1 + sentiment_premium), 2) if latest_price > 0 else None
    # 次日最高价 ≥ 入场价概率 = 回测胜率 (s3 42.2%, s5 48.3%, s8 42.6%, lessons #63 低位启动 86% D+3)
    d1_prob = 42 if short == 's3_eod_buy' else 48 if short == 's5_two_board_relay' else 43 if short == 's8_prev_day_setup' else 40
    d3_prob = 86 if lb == 1 and short in ('s3_eod_buy', 's8_prev_day_setup') else 68 if lb == 2 else 55
    d5_prob = 75 if lb >= 3 else 58
    c['entry_plan'] = {
        'entry_price_est': entry_est,
        'fill_prob': '≈70% (非一字板)',
        'note': 'D+1 开盘价可成交, 涨停板一字无 fill (lessons #52 合法T+1)',
    }
    c['trade_viability'] = {
        'exit_d1_prob': f'{d1_prob}%',
        'exit_d3_prob': f'{d3_prob}%',
        'exit_d5_prob': f'{d5_prob}%',
        'expected_gain_d1': f'+{round(0.01 * lb * 100, 1)}% (连板溢价)',
        'expected_gain_d3': f'+7% (lessons#63 86% D+3回本)',
        'expected_gain_d5': f'+12% (龙头主升)',
        'stop_loss_pct': -7,
    }

    # ---- 6. buy_reason: 叙事体买入理由 (含题材+资金+形态) ----
    br_parts = []
    # ① 形态定位 (核心)
    if lb >= 3:   br_parts.append(f'🔥 {lb}连板龙头')
    elif lb == 2: br_parts.append(f'💪 2连板强票')
    else:         br_parts.append(f'首板低位启动')

    # ② 市值段
    if 0 < mktcap <= 50:   br_parts.append('小盘≤50亿')
    elif 50 < mktcap <= 100: br_parts.append('中盘50-100亿')
    elif mktcap > 100:     br_parts.append(f'大盘{mktcap:.0f}亿')

    # ③ s8 概率 / s3 封板质量
    _s8p = c.get('next_day_limit_up_prob')
    _s8n = c.get('next_day_limit_up_prob_n')
    if _s8p is not None:
        if _s8p >= 55: br_parts.append(f'🎯 次日冲板概率 {_s8p}% / n={_s8n}')
        else:          br_parts.append(f'次日冲板概率 {_s8p}% / n={_s8n} (慎用)')
    else:
        # s3/s5 封板质量
        if zbc == 0: br_parts.append('封板坚决无炸板')
        elif zbc <= 1: br_parts.append(f'炸{zbc}次回封')
        else: br_parts.append(f'炸{zbc}次 (封板质量一般)')

    # ④ 题材共振
    if industry and zt_in_sector > 0:
        br_parts.append(f'📡 {industry} {zt_in_sector}只涨停 {resonance_level}')

    # ⑤ 资金强度
    if seal_pct > 0:
        br_parts.append(f'💰 封单{seal_fund_wan:.0f}万 ({seal_pct:.1f}%市值) {fund_level}')

    # ⑥ 关键原因 (从 reasons 挑)
    key_r = []
    for r in reasons:
        rs = str(r)
        if any(k in rs for k in ['涨停','封板','龙头','首板','换手≥','龙虎','净买','机构','游资','炸板≤','温和回调','强分歧','龙回头']):
            key_r.append(rs)
    if key_r:
        br_parts.append('·'.join(key_r[:2]))

    # ⑦ 情绪 phase
    br_parts.append(f'情绪{phase}')

    c['buy_reason'] = ' | '.join(br_parts)

    # ---- 7. sell_plan: 卖出计划 (统计支撑 + 止损 + 目标) ----
    # 卖出日: lessons #60 连板数驱动, 低位启动型 D+3, 龙头型 D+5
    if lb >= 3:
        sell_day = 'D+5'
        sell_rule = 'lessons #60: 龙头主升期, 炸板≥4次清, 最小D+5'
        why_this_day = f'D+5 历史 {d5_prob}% 概率 ≥ 入场价, 主升浪惯性未破'
    elif lb == 2:
        sell_day = 'D+3'
        sell_rule = 'lessons #60: 强票最小持有D+3, 炸板≥3次清'
        why_this_day = f'D+3 历史 {d3_prob}% 概率不亏, D+1 胜率仅 {d1_prob}%'
    else:
        sell_day = 'D+3'
        sell_rule = 'lessons #63: 低位首板86%D+3回本, 炸板≥2次清'
        why_this_day = f'低位启动模型 D+3 86%回本 (lessons#63 n=58), D+1 42% 胜率偏低'

    # lb 分段查 target_gain
    if lb >= 3:   _gain_bucket = 3
    elif lb == 2: _gain_bucket = 2
    else:         _gain_bucket = 1
    target = _HIST_TARGET_GAIN[_gain_bucket]

    c['sell_plan'] = {
        'sell_day': sell_day,
        'sell_rule': sell_rule,
        'why_this_day': why_this_day,
        'stop_loss_pct': -7,
        'target_gain_pct': {'d1': target[0], 'd3': target[1], 'd5': target[2]},
        'lb_basis': lb,
        'lessons_ref': '#60/#63',
        'note': '历史均值仅供参考, 冰点期即使达标也优先减仓. 铁律: 炸板立即清, -7% 止损',
    }

    # ---- 7.7 千股千面 (lessons #84): 有该股 ATR14 → 目标/止损/持有周期全部按这只票自己的波动重算
    #      没有 ATR → 保留上面的连板档位, 并把口径标成 lb_bucket, 不假装是个股价位
    c['sell_plan']['target_basis'] = 'lb_bucket'
    c['sell_plan']['atr_pct'] = None
    c['sell_plan']['atr_window'] = None
    _psp = per_stock_plan(atr_pct, lb)
    if _psp:
        _sp = c['sell_plan']
        _sp['hist_target_gain_pct'] = dict(_sp.get('target_gain_pct') or {})
        _sp['hist_sell_day'] = _sp.get('sell_day')
        _sp['hist_stop_loss_pct'] = _sp.get('stop_loss_pct')
        _sp['atr_pct'] = _psp['atr_pct']
        _sp['atr_window'] = ATR_WINDOW
        _sp['atr_goal_pct'] = _psp['goal_pct']
        _sp['stop_loss_pct'] = _psp['stop_loss_pct']
        _sp['target_gain_pct'] = dict(_psp['target_gain_pct'])
        _sp['sell_day'] = f"D+{_psp['hold_days']}"
        _sp['target_basis'] = 'atr14'
        _sp['why_this_day'] = (f"该股 ATR14={_psp['atr_pct']}% → 目标 {_psp['goal_pct']:.0f}% "
                               f"约需 {_psp['hold_days']} 个交易日 (波动越大周期越短)")
        _sp['sell_rule'] = (f"按个股波动: 止损 {_psp['stop_loss_pct']}% (1.5×ATR) · "
                            f"目标 D+3 约 +{_psp['target_gain_pct']['d3']}% (0.9×ATR×√3) · 炸板立即清")
        if isinstance(c.get('trade_viability'), dict):
            c['trade_viability']['stop_loss_pct'] = _psp['stop_loss_pct']

    # ---- 8. price_plan: 把「百分比档位」落成「这只票的具体价位」(用户要求: 每只票要能直接看到买/卖/止损多少钱)
    #    只用已有数据换算: 参考价 = 今日收盘(涨停池最新价), 目标/止损 = 参考价 × (1 + 档位%).
    #    档位来源: 有 ATR14 → 这只票自己的波动 (target_basis=atr14); 否则连板档位 (lb_bucket).
    #    这不是预测: 标了 ref 与口径; 拿不到价格就给 None, 不猜.
    ref_price = latest_price if latest_price and latest_price > 0 else None

    def _px(pct):
        try:
            if ref_price and ref_price > 0 and pct is not None:
                return round(ref_price * (1 + float(pct) / 100.0), 2)
        except (TypeError, ValueError):
            pass
        return None

    _tg = c['sell_plan'].get('target_gain_pct') or {}
    try:
        _hold_days = int(str(c['sell_plan'].get('sell_day', 'D+3')).replace('D+', ''))
    except (TypeError, ValueError):
        _hold_days = 3
    _amp = c.get('amp')
    try:
        _amp = float(_amp) if _amp is not None else None
    except (TypeError, ValueError):
        _amp = None
    _sp_now = c['sell_plan']
    _stop_now = _sp_now.get('stop_loss_pct')
    _tgt_show = _tg.get('d3') if _hold_days >= 3 else _tg.get('d1')
    c['price_plan'] = {
        'ref_price': ref_price,
        'ref_basis': px_source or '价格缺失 (非今日涨停池且实时行情未取到)',
        'ref_source': ('zt_pool' if _zt_px > 0 else ('realtime' if _fb_px > 0 else 'none')),
        'stop_price': _px(_stop_now),
        'target_price': {k: _px(v) for k, v in (_tg or {}).items()},
        'hold_days': _hold_days,
        'hold_natural_days': max(_hold_days, int(round(_hold_days * 1.4))),
        'amp_pct': round(_amp, 2) if _amp is not None else None,
        'atr_pct': _sp_now.get('atr_pct'),
        'basis': _sp_now.get('target_basis') or 'lb_bucket',
        'hist_target_gain_pct': _sp_now.get('hist_target_gain_pct'),
        'hist_sell_day': _sp_now.get('hist_sell_day'),
        'verdict': (f"{lb}板 · {resonance_level} · {fund_level} · 持 D+{_hold_days} "
                    f"· 目标 {_tgt_show}% / 止损 {_stop_now}%"
                    + (f" · ATR14 {_sp_now.get('atr_pct')}%" if _sp_now.get('atr_pct') else '')),
        'note': ('价位 = 参考价 × (1 + 该股 ATR14 推出的档位); 波动大→周期短止损宽, '
                 '不是目标价预测; 实盘按竞价与盘口执行'
                 if _sp_now.get('target_basis') == 'atr14' else
                 '价位由「参考价 × 连板历史档位」换算 (该股 ATR 缺失, 退回档位); 不是目标价预测'),
    }

    return c


def build_premarket_check(gate=None, sent=None, daily=None):
    """盘前 9:15~9:25 速览 (用户操盘体系: 盘前只看三件事)。

    ① 隔夜外围: 纳指/标普双跌≥1.5% → 利空提示 (只提示, 不改门槛)
    ② 昨日涨停今日溢价: 总开关 C 条件的同一口径 (昨日涨停池今日涨幅均值), 盘前未开盘 → unknown
    ③ 解禁/问询名单: 从候选漏斗留档里数 level='解禁/问询' 的只数 + 逐只列名
    仓位上限仍取「情绪仓位」表 (情绪定仓位), 这里只读不写。
    """
    sent = sent or {}
    gate = gate or {}
    # metrics 只有本次运行的 gate 对象里有; sent['market_gate'] 是精简副本 (无 metrics) → 优先 gate
    gm = (gate.get('metrics') or (sent.get('market_gate') or {}).get('metrics') or {})
    try:
        from strategies import datasource as _ds
        ov = _ds.overseas_bias()
    except (ImportError, OSError, ValueError, TypeError) as _e:
        record_issue('premarket', 'overseas', f'{type(_e).__name__}: {_e}')
        ov = {'status': 'unknown', 'bias': '未知', 'detail': '外围数据模块不可用'}
    leak = gm or {}
    leak_avg, leak_n = leak.get('loss_effect_avg_pct'), leak.get('loss_effect_n')
    news = [b for b in ((daily or {}).get('blocked') or []) if b.get('level') == '解禁/问询']
    phase = str(sent.get('phase') or '')
    cap = POS_BY_PHASE.get(phase)
    items = [
        {'key': '隔夜外围', 'status': ov.get('status'),
         'note': ov.get('detail') or '取不到 (按未知处理, 不猜)'},
        {'key': '昨日涨停今日溢价', 'status': 'ok' if leak_avg is not None else 'unknown',
         'note': (f'{leak_avg:+.2f}% (n={leak_n}) ' +
                  ('→ 亏钱' if leak_avg is not None and leak_avg <= float(GATE_RULES['亏钱效应阈值%'])
                   else '→ 未触发亏钱效应')) if leak_avg is not None else '盘前无数据 (开盘后由总开关实时判定)'},
        {'key': '解禁/问询名单', 'status': 'ok',
         'note': (f'候选里 {len(news)} 只命中 → 已剔除: ' +
                  '、'.join(f"{b['code']}{b.get('name') or ''}" for b in news[:5]))
                 if news else '候选里 0 只命中 (近 7 天公告口径)'},
        {'key': '仓位上限', 'status': 'ok',
         'note': f"{phase or '阶段未知'} → 账户总仓 ≤{cap if cap is not None else '?'}% "
                 f"(单票 {RULES['单票仓位']['单票%']}% × 最多 {RULES['单票仓位']['单批最多只数']} 只)"},
    ]
    return {'overseas': ov, 'loss_effect_pct': leak_avg, 'loss_effect_n': leak_n,
            'news_veto': [{'code': b['code'], 'name': b.get('name')} for b in news],
            'gate_decision': gate.get('decision'), 'gate_label': gate.get('label'),
            'phase': phase, 'pos_cap_pct': cap, 'items': items,
            'basis': '外围=腾讯 gtimg 外盘指数; 溢价=昨日涨停池今日涨幅均值 (总开关 C 同口径); '
                     '解禁/问询=东财公告标题近 7 天; 免费源有延迟, 下单前人工复核'}


def build_tomorrow_plan(zt, rt_map=None, sent=None, strategy_vars=None,
                        atr_map=None, top_n=6, atr_fn=None, r60_codes=None,
                        r60_map=None):
    """明日作战计划 (lessons #85): 竞价池 / 冲二板池 / 低波动池 / 大盘情景.

    ⚠️ 这不是"选股预测", 是**条件 + 触发价 + 失效条件**:
       - 竞价位: D0 收盘 × 1.02 ~ ×1.07 (铁律 5/6: 高开 2~7% 承接最好, >7% 放弃, 低开放弃)
       - 所有价位都基于 D0 收盘, 拿不到价就不给该票 (None, 不猜)
       - 缺口/一字/ST 不在此过滤, 由竞价时段人工执行时判断
    """
    zt = zt or []
    rt_map = rt_map or {}
    sent = sent or {}
    atr_map = atr_map or {}
    strategy_vars = strategy_vars or {}
    sector_counts = {}
    for z in zt:
        ind = z.get('行业') or ''
        if ind:
            sector_counts[ind] = sector_counts.get(ind, 0) + 1

    def _num(v, default=0.0):
        try:
            return float(v)
        except (TypeError, ValueError):
            return default

    def _price(z):
        p = _num(z.get('最新价')) or _num((rt_map.get(z.get('代码')) or {}).get('price'))
        return round(p, 2) if p > 0 else None

    def _base_row(z, extra=None):
        p = _price(z)
        atr = atr_map.get(z.get('代码'))
        # 池里的票不在策略候选里时没有 ATR → 按需补一次 (只对最终入池的标的, 不批全池)
        if atr is None and atr_fn is not None and z.get('代码'):
            try:
                atr = atr_fn(z.get('代码'), p)
                if atr:
                    atr_map[z.get('代码')] = atr
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as e:
                record_issue('tomorrow_plan', 'atr', f'{z.get("代码")}:{type(e).__name__}: {e}')
                atr = None
        row = {
            'code': z.get('代码'), 'name': z.get('名称'),
            'industry': z.get('行业') or '', 'lb': z.get('连板数'),
            'to': round(_num(z.get('换手率')), 1),
            'zbc': int(_num(z.get('炸板次数'))),
            'seal_min': seal_to_min(z.get('首次封板时间')),
            'mv': round(_num(z.get('流通市值')) / 1e8, 0),
            'ref_price': p,
            'atr_pct': atr,
            'sector_zt': sector_counts.get(z.get('行业') or '', 0),
        }
        seal_fund = _num(z.get('今日封单'))
        mv_yi = _num(z.get('流通市值')) / 1e8
        row['seal_pct'] = round(seal_fund / (_num(z.get('流通市值')) or 1) * 100, 2) if seal_fund > 0 else None
        if p:
            row['trigger_low'] = round(p * 1.02, 2)
            row['trigger_high'] = round(p * 1.07, 2)
            # 止损固定 -5% (s6 证据: 跌破-7% 仅 7.7%, 窄止损可行)
            row['stop_pct'] = -5.0
            row['stop_price'] = round(p * (1 + row['stop_pct'] / 100.0), 2)

            # ---- 五件套: buy_reason / risk_flags / hold_days / target_gain / buy_price ----
            lb = int(_num(z.get('连板数'), 1))
            to = _num(z.get('换手率'))
            zbc = int(_num(z.get('炸板次数')))
            sm2 = seal_to_min(z.get('首次封板时间'))
            seal_pct_val = row.get('seal_pct') or 0
            sector_zt_val = sector_counts.get(z.get('行业') or '', 0)

            # 买点: 明日高开 2~7% 区间
            row['buy_price'] = f"{row['trigger_low']} ~ {row['trigger_high']} (高开2~7%)"

            # 买入理由
            br_parts = [f"首板启动", f"换手{round(to,1)}%", f"{sm2}分封板"]
            if seal_pct_val > 3: br_parts.append(f"封单占比{seal_pct_val}%")
            if sector_zt_val >= 3: br_parts.append(f"同题材{sector_zt_val}只涨停(共振)")
            elif sector_zt_val >= 2: br_parts.append(f"同题材{sector_zt_val}只")
            if zbc == 0: br_parts.append("无炸板(强)")
            row['buy_reason'] = ' · '.join(br_parts)

            # 风险标记
            rf = []
            if zbc > 0: rf.append(f"炸板{zbc}次(分歧)")
            if to > 15: rf.append(f"换手{round(to,1)}%偏高(筹码松动)")
            if seal_pct_val < 1: rf.append(f"封单占比{seal_pct_val}%(弱封)")
            if sm2 > 800: rf.append(f"尾盘封板({sm2}分)")
            if sector_zt_val <= 1: rf.append("无题材共振(孤板)")
            row['risk_flags'] = rf

            # 持有周期 + 目标收益 — 用户场景: D日尾盘买→D+3/D+4卖
            # 目标+8% (3-4天波动空间), 止损-5%
            row['hold_days'] = "D+3~D+4"
            row['target_gain_pct'] = 8
            row['target_basis'] = f"D日尾盘买→D+3/D+4卖: 目标+8% / 止损-5% (题材共振{sector_zt_val}只)"
        else:
            row['trigger_low'] = row['trigger_high'] = row['stop_price'] = None
            row['stop_pct'] = None
            row['buy_price'] = None
            row['buy_reason'] = ''
            row['risk_flags'] = []
            row['hold_days'] = None
            row['target_gain_pct'] = None
            row['target_basis'] = None
        if extra:
            row.update(extra)
        return row

    # ① 竞价追板池: 今日首板 + 封板不晚 + 换手够 + 流通≤100亿 (H1~H7 的"明日可复用"子集)
    auction = []
    for z in zt:
        if not is_mainboard(z.get('代码') or ''):
            continue
        if int(_num(z.get('连板数'), 1)) != 1:
            continue
        if int(_num(z.get('炸板次数'))) > 1:
            continue
        if _num(z.get('换手率')) < 5:
            continue
        sm = seal_to_min(z.get('首次封板时间'))
        if sm < 600 or sm >= 880:
            continue
        if _num(z.get('流通市值')) / 1e8 > MAX_MV:
            continue
        auction.append(z)
    auction.sort(key=lambda z: (-(_num(z.get('今日封单')) / (_num(z.get('流通市值')) or 1)),
                                seal_to_min(z.get('首次封板时间'))))
    auction_rows = [_base_row(z, {'why': f"首板 · 换手{round(_num(z.get('换手率')), 1)}% · "
                                         f"{seal_to_min(z.get('首次封板时间'))}分封板 · "
                                         f"同题材{sector_counts.get(z.get('行业') or '', 0)}只涨停"})
                    for z in auction[:top_n]]

    # ② 冲二板池: 今日首板里"题材有共振 + 封板早 + 没炸过"的, 明日最容易连板
    second = [z for z in auction
              if int(_num(z.get('炸板次数'))) == 0
              and sector_counts.get(z.get('行业') or '', 0) >= 3
              and seal_to_min(z.get('首次封板时间')) <= 660]
    second.sort(key=lambda z: (-sector_counts.get(z.get('行业') or '', 0),
                               seal_to_min(z.get('首次封板时间'))))
    second_rows = [_base_row(z, {'why': f"同题材 {sector_counts.get(z.get('行业') or '', 0)} 只涨停 · "
                                        f"{seal_to_min(z.get('首次封板时间'))}分封板 · 无炸板"})
                   for z in second[:top_n]]

    # ③ 低波动池 (用户要的"买错也能回本"类): 已有候选里 ATR 小 + 有共振 + T+1 非高危
    #    诚实口径: 这只是"波动小、止损窄、历史不亏概率高", 不承诺回本
    low = []
    seen = set()
    for short in CANON_SHORTS:
        for c in (strategy_vars.get(short) or []):
            code = str(c.get('code') or '')
            if not code or code in seen:
                continue
            atr = atr_map.get(code)
            if not atr or atr > 4.5:
                continue
            if (c.get('risk') or {}).get('risk_grade') == 'high' or c.get('t1_danger') is True:
                continue
            sr = c.get('sector_resonance') or {}
            if int(sr.get('zt_in_same_sector') or 0) < 3:
                continue
            pp = c.get('price_plan') or {}
            if not pp.get('ref_price'):
                continue
            seen.add(code)
            low.append({
                'code': code, 'name': c.get('name'), 'short': short,
                'industry': sr.get('industry'), 'sector_zt': sr.get('zt_in_same_sector'),
                'atr_pct': atr, 'ref_price': pp.get('ref_price'),
                'stop_price': pp.get('stop_price'), 'stop_pct': (c.get('sell_plan') or {}).get('stop_loss_pct'),
                'hold_days': pp.get('hold_days'),
                'target_price': (pp.get('target_price') or {}).get('d3'),
                'exit_d3_prob': (c.get('trade_viability') or {}).get('exit_d3_prob'),
            })
    low.sort(key=lambda r: (r['atr_pct'], -(r['sector_zt'] or 0)))
    low_rows = low[:top_n]

    # ④ 大盘情景: 只用当日实测情绪, 不外推指数
    def _f(v, d=0.0):
        try:
            return float(v)
        except (TypeError, ValueError):
            return d

    phase = sent.get('phase') or '未知'
    blow = _f(sent.get('blow_up_true_rate', sent.get('blow_up_rate')))
    lu = sent.get('limit_up_count')
    mx = sent.get('max_lianban')
    # 情绪定仓位 (用户体系第 1 条): 明日作战的总仓上限直接查情绪仓位表, 不另设一套
    _pos_phase = POS_BY_PHASE.get(phase if phase in POS_BY_PHASE else '震荡期', 50)
    if blow >= 60 or phase in ('冰点期', '退潮期', '冰点/退潮'):
        stance, pos_cap = '防守', _pos_phase
        scenario = f'炸板率 {blow}% 偏高 / 情绪 {phase} → 明日只做最强首板, 不接力'
    elif _f(mx) >= 5 and blow < 45:
        stance, pos_cap = '进攻', _pos_phase
        scenario = f'最高 {mx} 板 且 炸板率 {blow}% 偏低 → 主升段, 可接力但要打板确认'
    else:
        stance, pos_cap = '均衡', _pos_phase
        scenario = f'炸板率 {blow}% / 最高 {mx} 板 / 涨停 {lu} 家 → 震荡分化, 只做题材龙头首板'
    top_sectors = sorted(sector_counts.items(), key=lambda kv: -kv[1])[:3]
    # ⑤ s5「2 板接力」漏斗: 用户问"二板为什么没有" → 把每一步淘汰数摆出来, 不只给 0
    # ⚠️ lessons #86: 最后一步必须用**真实的 r60 数值**去比 50%, 不能拿 r60_codes(>80% 折半名单) 冒充
    _r60 = set(r60_codes or [])
    _r60m = r60_map or {}
    _S5 = 50

    def _r60_pass(z):
        code = z.get('代码')
        v = _r60m.get(code)
        if v is not None:
            return v <= _S5
        return code not in _r60          # 有名单说明已知超 80% → 必超 50%; 完全没数据 → 与 s5 门槛一致放行, 单独计数
    f_boards = [z for z in zt if int(_num(z.get('连板数'), 1)) == 2 and is_mainboard(z.get('代码') or '')]
    f_zbc = [z for z in f_boards if 1 <= int(_num(z.get('炸板次数'))) <= 2]
    f_to = [z for z in f_zbc if _num(z.get('换手率')) >= 8]
    f_seal = [z for z in f_to if seal_to_min(z.get('首次封板时间')) < 630]
    f_mv = [z for z in f_seal if _num(z.get('流通市值')) / 1e8 <= MAX_MV]
    f_r60 = [z for z in f_mv if _r60_pass(z)]
    _unknown_r60 = [z.get('代码') for z in f_mv if (z.get('代码') not in _r60m and z.get('代码') not in _r60)]
    s5_funnel = {
        'steps': [
            {'name': '今日 2 板', 'n': len(f_boards), 'codes': [z.get('名称') for z in f_boards]},
            {'name': '炸板 1~2 次', 'n': len(f_zbc), 'codes': [z.get('名称') for z in f_zbc]},
            {'name': '换手≥8%', 'n': len(f_to), 'codes': [z.get('名称') for z in f_to]},
            {'name': '10:30 前封板', 'n': len(f_seal), 'codes': [z.get('名称') for z in f_seal]},
            {'name': '流通≤100亿', 'n': len(f_mv), 'codes': [z.get('名称') for z in f_mv]},
            {'name': '60日涨幅≤50%', 'n': len(f_r60), 'codes': [z.get('名称') for z in f_r60],
             'r60': {z.get('代码'): _r60m.get(z.get('代码')) for z in f_mv},
             'r60_detail': [{'name': z.get('名称'), 'code': z.get('代码'),
                            'r60': _r60m.get(z.get('代码'))} for z in f_mv]},
        ],
        'verdict': '今日有 2 板接力标的',
        'r60_unknown': _unknown_r60,
    }
    if s5_funnel['r60_unknown']:
        s5_funnel['verdict'] += f"（{len(s5_funnel['r60_unknown'])} 只 60 日K 缺失, r60 未知按放行计, 下单前需人工看一眼）"
    if not f_r60:
        if not f_boards:
            s5_funnel['verdict'] = '今日没有 2 板票 → 二板接力自然为空'
        else:
            prev = len(f_boards)
            for _s in s5_funnel['steps'][1:]:
                if _s['n'] == 0:
                    s5_funnel['verdict'] = f"今日 2 板接力为 0: 死在「{_s['name']}」(前一步还有 {prev} 只)"
                    break
                prev = _s['n']
    tomorrow = {
        'basis': 'D0 收盘数据; 竞价条件 = 高开 2~7% 才追, 一字/高开>7%/低开 一律放弃',
        'stance': stance, 'pos_cap_pct': pos_cap, 'scenario': scenario,
        'sentiment': {'phase': phase, 'blow_up_rate': blow, 'limit_up_count': lu,
                      'max_lianban': mx, 'zbd_count': sent.get('zbd_count')},
        'hot_sectors': [{'industry': k, 'zt': v} for k, v in top_sectors],
        'auction_pool': auction_rows,
        'second_board_pool': second_rows,
        'low_vol_pool': low_rows,
        's5_funnel': s5_funnel,
        'checklist': [
            f'竞价高开家数: 若 9:25 高开(>0)个股占比 <30% → 直接降到半仓以下',
            '开盘 15 分钟炸板率: 若 >50% → 当日只减不加',
            '首板数量: 若 10:00 前首板 <15 家 → 情绪弱, 不接力',
        ],
        'note': ('条件清单, 不是荐股; "买错能回本"无法保证 —— 低波动池只是 ATR 小/止损窄/历史不亏概率高。'
                 '任何票都可能连续下跌, 止损纪律优先。'),
    }
    return tomorrow


# ============================================================================
# 每日买入清单 (1~5 只 · 六维理由 · 1~15 天目标 5%~40%) — lessons #87
# ============================================================================
DAILY_PICKS_TOP = 2               # 一次最多 2 只 (用户操盘体系); reduce 时由总开关压到 1 只
DAILY_PICKS_SECTOR_MAX = 2        # 同一行业最多 2 只 (避免一把梭在一个题材)

# 250 日回测筛选 (20251208~20261218) + 2027-01-01 用户裁决的取舍:
#   保留 (用户指定只留这一组): s8 T-1埋伏 (胜率42.7% 均值-0.36%) / s9 弱转强精选 / s6 龙回头
#   关掉: s1 (37.8%/-0.98%) s3 (41.5%/-0.71%) s5 (41.5%/-0.78%) s10 (用户裁决下线)
PICK_ALLOWED_SHORTS = {'s8', 's9', 's6'}  # 只从这三个策略的候选里选
DAILY_TARGET_MIN = 5.0            # 目标利润下限 (用户口径: 5%~40%)
DAILY_TARGET_MAX = 40.0
DAILY_HOLD_MAX = 15               # 最长持有 15 个交易日
DAILY_STOP_MIN = 4.0              # 止损下限 (太窄噪声打掉概率高)
DAILY_STOP_MAX = 7.0              # 止损上限 = 铁律 -7% (原 10% 与铁律冲突, 任务 B V5 口径)
# 💰 单票固定 20% (用户: 单票 20%, 一次最多 2 只 → 单批 ≤40%); 账户总仓上限看情绪 (100/50/0)
DAILY_POS_FIXED = 20.0            # 单票仓位
DAILY_POS_MAX = 20.0              # 单票上限 (= 固定值, 不按角色加码)
DAILY_POS_MIN = 20.0              # 单票下限
DAILY_BATCH_MAX = 40.0            # 单批上限 = 2 只 × 20%
DAILY_TOTAL_POS_MAX = 40.0        # 兼容旧字段: 单批总仓上限
POS_BY_ROLE = {'龙一': DAILY_POS_FIXED, '龙二': DAILY_POS_FIXED}
POS_OTHER = DAILY_POS_FIXED
CHASE_MAX_PCT = float(RULES['单票仓位']['追高上限%'])   # 涨幅 >7.5% 未封不追
WINDOW_A = ('09:30', '10:20')     # 早盘买入窗口 (妖股 70% 机会在这半小时)
WINDOW_B = ('14:35', '14:53')     # 尾盘买入窗口


def _fnum(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def fetch_fundamentals(codes):
    """东财批量基本面 (一次请求最多 50 只): PE动 / PB / ROE / 上市日期 / 主力净流入 / 市值.

    返回 {code: {pe, pb, roe, list_date, net_inflow_yi, net_inflow_pct, total_mv_yi, float_mv_yi}}
    取不到的字段一律 None —— 不猜, 下游按"无数据"处理 (教训 #51)。
    """
    codes = [str(c) for c in (codes or []) if c]
    out = {}
    for i in range(0, len(codes), 50):
        chunk = codes[i:i + 50]
        secids = ','.join(('1.' if c.startswith(('6', '9')) else '0.') + c for c in chunk)
        url = ('https://push2.eastmoney.com/api/qt/ulist.np/get?fltt=2&secids=' + secids +
               '&fields=f12,f14,f2,f9,f23,f26,f37,f62,f184,f20,f21,f100')
        txt = http_get(url, timeout=15)
        if not txt:
            continue
        try:
            diff = (json.loads(txt).get('data') or {}).get('diff') or []
        except (ValueError, AttributeError):
            continue
        for d in diff:
            code = str(d.get('f12') or '')
            if not code:
                continue
            out[code] = {
                'pe': _fnum(d.get('f9'), None) if d.get('f9') not in (None, '-') else None,
                'pb': _fnum(d.get('f23'), None) if d.get('f23') not in (None, '-') else None,
                'roe': _fnum(d.get('f37'), None) if d.get('f37') not in (None, '-') else None,
                'list_date': str(d.get('f26') or '') or None,
                'net_inflow_yi': (round(_fnum(d.get('f62')) / 1e8, 3)
                                  if d.get('f62') not in (None, '-') else None),
                'net_inflow_pct': (_fnum(d.get('f184'), None)
                                   if d.get('f184') not in (None, '-') else None),
                'total_mv_yi': (round(_fnum(d.get('f20')) / 1e8, 1)
                                if d.get('f20') not in (None, '-') else None),
                'float_mv_yi': (round(_fnum(d.get('f21')) / 1e8, 1)
                                if d.get('f21') not in (None, '-') else None),
                'price': (_fnum(d.get('f2'), None) if d.get('f2') not in (None, '-') else None),
                'industry': str(d.get('f100') or '') or None,
            }
    return out


def fetch_industry_pe():
    """东财行业板块 (m:90 t:2) 的市盈率, 用于"个股 PE vs 行业 PE"判断是否相对低估.

    返回 {行业名: {'code','pe','chg','up','down'}}; 板块 PB 东财不给 → 只比 PE。
    """
    url = ('https://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=200&po=1&np=1&fltt=2&invt=2'
           '&fid=f3&fs=m:90+t:2&fields=f12,f14,f3,f9,f104,f105')
    txt = http_get(url, timeout=15)
    out = {}
    if not txt:
        return out
    try:
        diff = (json.loads(txt).get('data') or {}).get('diff') or []
    except (ValueError, AttributeError):
        return out
    for d in diff:
        name = str(d.get('f14') or '')
        if not name:
            continue
        out[name] = {'code': d.get('f12'), 'pe': _fnum(d.get('f9'), None),
                     'chg': _fnum(d.get('f3'), None),
                     'up': d.get('f104'), 'down': d.get('f105')}
    return out


def _match_industry_pe(industry, ind_pe):
    """行业名对齐: 涨停池的"IT服务Ⅱ" ↔ 板块的"IT服务"; 先精确, 再剥后缀, 再包含。"""
    if not industry:
        return None, ''
    if industry in ind_pe:
        return ind_pe[industry], industry
    base = industry.replace('Ⅱ', '').replace('Ⅲ', '').replace('Ⅱ', '').strip()
    for k, v in ind_pe.items():
        if k == base or k.replace('Ⅱ', '').replace('Ⅲ', '') == base:
            return v, k
    for k, v in ind_pe.items():
        if base and (base in k or k in base) and abs(len(k) - len(base)) <= 2:
            return v, k
    return None, ''


def _valuation(fund, ind_pe_row, peer_pe=None, peer_n=0):
    """估值标签: 相对行业 PE 优先 → 池内同行业 PE 中位数 → 绝对值兜底。明确写 basis。"""
    pe = (fund or {}).get('pe')
    pb = (fund or {}).get('pb')
    roe = (fund or {}).get('roe')
    ind = (ind_pe_row or {}).get('pe')
    if pe is None:
        return {'level': '无数据', 'low': False, 'pe': None, 'pb': pb, 'roe': roe,
                'industry_pe': ind, 'basis': 'PE 缺失 (东财未返回), 不做低估判断'}
    if pe <= 0:
        return {'level': '亏损', 'low': False, 'pe': pe, 'pb': pb, 'roe': roe,
                'industry_pe': ind, 'basis': f'PE={pe} (亏损), 不能用 PE 判断便宜'}
    if ind and ind > 0:
        ratio = pe / ind
        if ratio <= 0.8:
            lvl, low = '低估 (相对行业)', True
        elif ratio <= 1.2:
            lvl, low = '合理 (贴行业)', False
        else:
            lvl, low = '偏高 (高于行业)', False
        return {'level': lvl, 'low': low, 'pe': pe, 'pb': pb, 'roe': roe,
                'industry_pe': round(ind, 2), 'pe_vs_industry': round(ratio, 2),
                'basis': f'PE {pe} vs 行业 {round(ind, 2)} (倍数 {round(ratio, 2)})'}
    if peer_pe and peer_pe > 0 and peer_n >= 2:
        ratio = pe / peer_pe
        if ratio <= 0.8:
            lvl, low = '低估 (低于同业池)', True
        elif ratio <= 1.2:
            lvl, low = '合理 (贴同业池)', False
        else:
            lvl, low = '偏高 (高于同业池)', False
        return {'level': lvl, 'low': low, 'pe': pe, 'pb': pb, 'roe': roe,
                'industry_pe': round(peer_pe, 2), 'pe_vs_industry': round(ratio, 2),
                'basis': (f'行业板块 PE 未取到 → 用今日候选池同行业中位数 {round(peer_pe, 2)} '
                          f'(n={peer_n}) 对比, PE {pe} (倍数 {round(ratio, 2)})')}
    low = pe < 20 and (pb is None or pb < 2.5) and (roe or 0) >= 8
    lvl = '低估 (绝对值)' if low else ('偏高 (绝对值)' if pe > 60 or (pb or 0) > 8 else '合理 (绝对值)')
    return {'level': lvl, 'low': low, 'pe': pe, 'pb': pb, 'roe': roe,
            'industry_pe': None, 'basis': f'无行业 PE, 用绝对值: PE {pe} / PB {pb} / ROE {roe}'}


def _safe_line(price, closes, atr_pct):
    """安全线 = MA20. 返回 {ma20, dev_pct, above, verdict, atr_pct}."""
    ma20 = None
    if closes:
        tail = closes[-20:]
        if len(tail) >= 10:
            ma20 = sum(tail) / len(tail)
    dev = round((price / ma20 - 1) * 100, 2) if (ma20 and price) else None
    above = bool(ma20 and price >= ma20)
    if dev is None:
        verdict = '无均线数据'
    elif not above:
        verdict = '已跌破 MA20 (趋势走坏)'
    elif dev > 15:
        verdict = '远离 MA20 >15% (追高风险)'
    elif dev > 8:
        verdict = '偏离 MA20 偏大 (只做回踩)'
    else:
        verdict = '贴近 MA20 (安全区)'
    return {'ma20': round(ma20, 2) if ma20 else None, 'dev_pct': dev,
            'above': above, 'verdict': verdict, 'atr_pct': atr_pct}


def _horizon_plan(atr_pct, ref_price):
    """按个股 ATR 推 1~15 天目标 (5%~40%) 与止损.

    日可及幅度 ≈ 0.9×ATR (与 per_stock_plan 同口径); n 天累计 ≈ 0.9×ATR×√n。
    · hold_days = 达到 5% 的最短交易日 (夹 1..15)
    · target_pct = hold_days 内可及幅度 0.9×ATR×√hold_days, 夹 5%~40%
      (口径自洽: 原 15 日可及幅度与 hold_days 错配, 仅 4.3% 触达/68.5% 超时, 任务 B V5)
    · stop_pct = clamp(1.5×ATR, 4, 7) —— 上限 7% 服从铁律 -7% 止损
    ATR 缺失 → 返回 None (上游退回连板档位, 不猜)
    """
    atr = _fnum(atr_pct, 0)
    if atr <= 0:
        return None
    import math
    reach = lambda n: 0.9 * atr * math.sqrt(n)
    hold = int(math.ceil((DAILY_TARGET_MIN / (0.9 * atr)) ** 2))
    hold = max(1, min(DAILY_HOLD_MAX, hold))
    target_pct = max(DAILY_TARGET_MIN, min(DAILY_TARGET_MAX, reach(hold)))
    stop_pct = max(DAILY_STOP_MIN, min(DAILY_STOP_MAX, 1.5 * atr))
    steps = []
    for n in (1, 3, 5, 10, 15):
        pct = min(DAILY_TARGET_MAX, reach(n))
        steps.append({'days': n, 'pct': round(pct, 1),
                      'price': round(ref_price * (1 + pct / 100), 2) if ref_price else None})
    return {'atr_pct': round(atr, 2), 'hold_days': hold,
            'target_pct': round(target_pct, 1),
            'target_price': round(ref_price * (1 + target_pct / 100), 2) if ref_price else None,
            'stop_pct': round(stop_pct, 2),
            'stop_price': round(ref_price * (1 - stop_pct / 100), 2) if ref_price else None,
            'steps': steps,
            'basis': ('0.9×ATR14×√n (与 per_stock_plan 同口径); '
                      '目标 = hold_days 内可及幅度, 止损 = clamp(1.5×ATR, 4, 7) 服从铁律')}


def _days_since_listing(list_date, today=None):
    """上市日期 → 距今天数. 支持 'YYYYMMDD' / 'YYYY-MM-DD'; 取不到返回 None (不猜)."""
    s = str(list_date or '').strip().replace('-', '')
    if len(s) != 8 or not s.isdigit():
        return None
    try:
        d = datetime.datetime.strptime(s, '%Y%m%d').date()
        t = datetime.datetime.strptime(str(today or time.strftime('%Y%m%d')), '%Y%m%d').date()
    except (ValueError, TypeError):
        return None
    return (t - d).days


def _news_veto(code, today=None):
    """公告标题级硬雷: 解禁 / 监管问询 / 立案调查 → 不入选 (操盘手盘前第 3 件事)。

    口径: 东财公告近 7 天标题, 命中 announcements.RISK_TAGS 里的高危标签;
          '减持'、'业绩预警' 只打标记不拦 (太常见, 一律拦住会把名单清空)。
    取不到 → ('unknown') 不拦, 不按"没利空"猜。
    返回 (hit_tags, status)
    """
    code = str(code or '').strip()
    if not code:
        return [], 'unknown'
    key = (code, str(today or ''))
    if key in _NEWS_VETO_CACHE:
        return _NEWS_VETO_CACHE[key]
    try:
        from announcements import scan as _ann_scan
        res = _ann_scan(code, days=7, today=today)
        status = res.get('status') or 'unknown'
        tags = [t for t in (res.get('tags') or []) if t in PREMARKET_VETO_TAGS] \
            if status == 'ok' else []
    except (ImportError, OSError, ValueError, TypeError, KeyError) as _e:
        record_issue('announcements', 'news_veto', f'{code}:{type(_e).__name__}: {_e}')
        tags, status = [], 'unknown'
    _NEWS_VETO_CACHE[key] = (tags, status)
    return _NEWS_VETO_CACHE[key]


def _pick_hard_filter(code, name, z, fund, q, today=None, cfg=None):
    """打板硬过滤 (RULES['打板硬过滤']): 剔 ST/退市/次新 + 市值/换手/成交额区间 + 量能形态.

    量能口径 (只对今日涨停池内的票判 "无量虚板"):
      · 无量虚板 = 涨停 但 换手<下限 或 成交额<下限 (封单再大也没换手, 次日没人接)
      · 爆量出货 = 换手>上限 (筹码太散) 或 炸板≥上限+1 次 (烂板)
    数据缺失 → 该项不判, 只在 flags 里注明 (不猜、不按 0 处理)。
    返回 {'ok': bool, 'kick': [剔除理由], 'flags': [提示但放行], 'metrics': {...}}
    """
    c = cfg or HARD_FILTER
    kick, flags = [], []
    z = z or {}
    fund = fund or {}
    q = q or {}
    in_zt = bool(z)
    lb = int(_fnum(z.get('连板数'), 1)) if in_zt else None

    # ① ST / 退市风险
    if is_st_or_delist(name or ''):
        kick.append('ST/退市风险')

    # ② 次新: 上市不足 N 个交易日 (按自然日 ×1.5 近似) → 无历史筹码, 不做
    days = _days_since_listing(fund.get('list_date'), today)
    if days is None:
        flags.append('上市日期未知(未判次新)')
    elif days < int(c['次新自然日']):
        kick.append(f"次新(上市 {days} 自然日 <{c['次新自然日']})")

    # ③ 流通市值区间
    mv = (_fnum(fund.get('float_mv_yi')) or (_fnum(z.get('流通市值')) / 1e8)
          or _fnum(q.get('float_mv')) or None)
    if mv is None:
        flags.append('流通市值未知')
    elif mv < float(c['流通市值下限亿']):
        kick.append(f"流通 {mv:.0f}亿 <{c['流通市值下限亿']}亿 (拉不动/出不来)")
    elif mv > float(c['流通市值上限亿']):
        kick.append(f"流通 {mv:.0f}亿 >{c['流通市值上限亿']}亿 (打板资金抬不动)")

    # ④ 换手率 / 成交额区间 (涨停池优先取池内值, 池外用腾讯实时兜底)
    to = _fnum(z.get('换手率')) or _fnum(q.get('turnover')) or None
    amt = ((_fnum(z.get('成交额')) / 1e8) if z.get('成交额') else None)
    if amt is None:
        amt = _fnum(q.get('vol_yi')) or None
    if to is None:
        flags.append('换手率未知')
    elif to < float(c['换手率下限%']):
        if in_zt:
            kick.append(f'无量虚板(换手 {to:.1f}% <{c["换手率下限%"]}%)')
        else:
            kick.append(f'换手 {to:.1f}% <{c["换手率下限%"]}% (流动性差)')
    elif to > float(c['换手率上限%']):
        kick.append(f'爆量(换手 {to:.1f}% >{c["换手率上限%"]}%, 筹码散)')
    if amt is None:
        flags.append('成交额未知')
    elif amt < float(c['成交额下限亿']):
        kick.append(f'成交额 {amt:.2f}亿 <{c["成交额下限亿"]}亿 (易滑点)')
    elif amt > float(c['成交额上限亿']):
        kick.append(f'成交额 {amt:.1f}亿 >{c["成交额上限亿"]}亿 (筹码太散)')

    # ⑤ 炸板次数 (烂板不做, 铁律 8)
    zbc = int(_fnum(z.get('炸板次数'))) if in_zt else None
    if zbc is not None and zbc > int(c['炸板次数上限']):
        kick.append(f'炸板 {zbc} 次 >{c["炸板次数上限"]} (烂板)')

    return {'ok': not kick, 'kick': kick, 'flags': flags,
            'metrics': {'float_mv_yi': None if mv is None else round(mv, 1),
                        'turnover': None if to is None else round(to, 2),
                        'amount_yi': None if amt is None else round(amt, 2),
                        'zbc': zbc, 'lb': lb, 'list_days': days}}


def position_from_low(bars, price, window=None):
    """距 52 周低点涨幅 % (用户过滤链第 3 条: >60% = 位置太高, 删).

    口径: price ÷ 近 window(默认 250) 个交易日最低价 − 1; 数据不足 → None (不猜)。
    """
    w = int(window or HARD_FILTER['位置窗口交易日'])
    lows = []
    for b in (bars or [])[-w:]:
        lo = _fnum(b.get('low') or b.get('close'))
        if lo > 0:
            lows.append(lo)
    if not lows or not price:
        return None
    lo = min(lows)
    return round((price / lo - 1) * 100, 1)


def build_exit_plan(plan, phase=None, role=None, ref_price=None):
    """分级出场 (RULES['出场规则']): 取消"D+2 一刀切收盘卖".

    四条分支互相独立, 谁先触发按谁执行:
      ① 强势延续  : 次日继续封板 + 板块涨停家数不减 → 持有, 不强行卖
      ② 冲高乏力  : 冲高回落 / 封板被打开 / 板块掉队(涨停数减少) → 先卖 50%, 余仓走移动止盈
      ③ 硬止损    : 触 -5% (冰点/分歧期收紧到 -4%) → 清仓, 不透支
      ④ 时间止损  : 到 N 个交易日上限 (默认 5) → 不管盈亏强制离场
    另有次日竞价复核: 低开 ≤-2% 直接放弃持有; 高开 >7% 太一致, 先减半。
    """
    cfg = EXIT_RULES
    stop_pct = (_fnum((plan or {}).get('stop_pct')) or abs(float(cfg['硬止损%'])))
    stop_pct = round(max(3.0, min(7.0, stop_pct)), 2)       # 服从铁律 -7% 上沿
    if phase in ('冰点/退潮', '分歧期'):
        stop_pct = min(stop_pct, abs(float(cfg['分歧止损%'])))
    return {
        'hard_stop_pct': -stop_pct,
        'hard_stop_price': round(ref_price * (1 - stop_pct / 100), 2) if ref_price else None,
        'time_stop_days': int(cfg['时间止损交易日']),
        'take_profit': [
            {'branch': '强势延续', 'trigger': '次日继续封板 且 所属板块涨停家数不减',
             'action': '持有, 不强行卖出 (移动止盈跟踪)'},
            {'branch': '冲高乏力', 'trigger': '冲高回落 / 封板被打开 / 板块涨停家数减少',
             'action': f'先卖 {cfg["冲高乏力减仓%"]}%, 余仓跌破前一日最低价清掉'},
        ],
        'stop_loss': [
            {'branch': '硬止损', 'trigger': f'跌破 {round(ref_price * (1 - stop_pct / 100), 2) if ref_price else "—"} '
                                          f'(-{stop_pct}%)', 'action': '清仓, 不等反弹'},
            {'branch': '时间止损', 'trigger': f'持有到第 {int(cfg["时间止损交易日"])} 个交易日',
             'action': '不管盈亏强制离场'},
        ],
        'auction_check': {
            'low_open_abandon_pct': float(cfg['低开放弃%']),
            'high_open_reduce_pct': float(cfg['高开减半%']),
            'rule': (f'次日竞价低开 ≤{cfg["低开放弃%"]}% → 直接放弃持有/不买; '
                     f'高开 >{cfg["高开减半%"]}% → 太一致, 先减半; '
                     f'高开 {abs(float(cfg["低开放弃%"])):.0f}~{cfg["高开减半%"]}% 且分时不破均价 → 正常执行'),
        },
        # 盘中持仓管理 (用户体系): 只看封单和板块梯队, 不看心情
        'hold_manage': [
            {'state': '涨停封死', 'action': '不动'},
            {'state': '炸板', 'action': f"先卖 {cfg['炸板减仓%']}%"},
            {'state': '回封不了', 'action': '清仓, 不等回封'},
            {'state': '龙头断板 且 板块没梯队', 'action': '持仓全走 (含还没跌的)'},
        ],
        'tail_decision': cfg['尾盘清仓条件'],
        'basis': ('分级出场 (2027-01-01): 强势延续持有 / 冲高乏力分批止盈 / '
                  '硬止损 / 时间止损 + 次日竞价复核 + 盘中封单/梯队管理; 不再 D+2 一刀切收盘卖'),
    }


def consecutive_loss_guard(path=None, rules=None):
    """连亏熔断: 读最近成交记录, 统计"尾部连续亏损笔数" → 降仓/暂停.

    数据: state/trades.json (人工/交割单录入, 旧→新, 每条 {'date','code','pnl_pct'});
    云端可用环境变量 BANBAN_TRADES_JSON 注入同一份 JSON。
    文件缺失/格式非法 → status='unknown', position_factor=1.0 (不拦, 也不按 0 猜)。
    """
    r = rules or LOSS_STREAK_RULES
    src = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), r['交易文件'])
    base = {'status': 'unknown', 'streak': None, 'position_factor': 1.0,
            'thresholds': {'降仓笔数': int(r['降仓笔数']), '暂停笔数': int(r['暂停笔数']),
                           '降仓系数': float(r['降仓系数'])},
            'action': None,
            'source': os.path.relpath(src, os.path.dirname(os.path.abspath(__file__)))}
    raw_env = (os.environ.get('BANBAN_TRADES_JSON') or '').strip()
    if raw_env:
        base['source'] = 'env:BANBAN_TRADES_JSON'
        try:
            doc = json.loads(raw_env)
        except ValueError:
            base['action'] = 'BANBAN_TRADES_JSON 不是合法 JSON → 不生效'
            return base
    else:
        if not os.path.exists(src):
            base['action'] = (f'未找到 {base["source"]} → 连亏熔断不生效 (不猜); '
                              '本地用 tools/account_guard.py 录入, 云端设 BANBAN_TRADES_JSON')
            return base
        try:
            with open(src, encoding='utf-8') as f:
                doc = json.load(f)
        except (OSError, ValueError) as e:
            base['action'] = f'成交记录读取失败 ({type(e).__name__}) → 不生效'
            return base
    rows = doc.get('trades') if isinstance(doc, dict) else doc
    if not isinstance(rows, list):
        base['action'] = '成交记录不是数组 → 不生效'
        return base
    streak = 0
    for t in reversed(rows):
        pnl = _fnum((t or {}).get('pnl_pct'), None) if isinstance(t, dict) else None
        if pnl is None:
            break
        if pnl >= 0:
            break
        streak += 1
    base['streak'] = streak
    if streak >= int(r['暂停笔数']):
        base.update({'status': 'halt', 'position_factor': 0.0,
                     'action': f'连续亏损 {streak} 笔 ≥{r["暂停笔数"]} → 暂停开新仓, 只处理持仓'})
    elif streak >= int(r['降仓笔数']):
        base.update({'status': 'reduce', 'position_factor': float(r['降仓系数']),
                     'action': f'连续亏损 {streak} 笔 ≥{r["降仓笔数"]} → 仓位 ×{r["降仓系数"]}'})
    else:
        base.update({'status': 'ok',
                     'action': f'当前连续亏损 {streak} 笔 <{r["降仓笔数"]} → 仓位不折'})
    return base


def track_signals(daily, date_str, quote_fn=None):
    """信号跟踪 (用户体系: 收盘记录次日收益) —— logs/picks_track.jsonl.

    每条 = {date, code, name, kind(pick|blocked), level, ref_price, next_pct}
      · 每次运行先把"上一交易日还没回填 next_pct"的行补齐 (用当日实时涨幅 = D+1 收益)
      · 再追加当日信号 (picked + blocked 里的硬过滤/位置过高/非主线/排雷, 用于复盘"误杀")
    缺行情 → next_pct 留 None (不猜), 下次再补。
    返回 {'filled': n, 'appended': m, 'pending': k}
    """
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs')
    os.makedirs(base, exist_ok=True)
    fp = os.path.join(base, 'picks_track.jsonl')
    rows = []
    if os.path.exists(fp):
        for line in open(fp, encoding='utf-8'):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    pending = [r for r in rows if r.get('next_pct') is None and r.get('date') != date_str]
    filled = 0
    if pending and quote_fn:
        codes = sorted({str(r.get('code')) for r in pending if r.get('code')})
        try:
            qm = quote_fn(codes) or {}
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            record_issue('journal', 'quote', f'{type(e).__name__}: {e}')
            qm = {}
        for r in pending:
            q = qm.get(str(r.get('code'))) or {}
            if q.get('pct') is not None:
                r['next_pct'] = round(float(q['pct']), 2)
                filled += 1
    appended = 0
    seen = {(r.get('date'), r.get('code'), r.get('kind')) for r in rows}
    for r in (daily or {}).get('rows') or []:
        if (date_str, r['code'], 'pick') in seen:
            continue
        rows.append({'date': date_str, 'code': r['code'], 'name': r.get('name'),
                     'kind': 'pick', 'level': '通过', 'ref_price': r.get('ref_price'),
                     'next_pct': None})
        appended += 1
    for b in (daily or {}).get('blocked') or []:
        if (date_str, b['code'], 'blocked') in seen:
            continue
        rows.append({'date': date_str, 'code': b['code'], 'name': b.get('name'),
                     'kind': 'blocked', 'level': b.get('level'),
                     'ref_price': None, 'next_pct': None})
        appended += 1
    try:
        with open(fp, 'w', encoding='utf-8') as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
    except OSError as e:
        record_issue('journal', 'write', f'{type(e).__name__}: {e}')
    return {'filled': filled, 'appended': appended,
            'pending': sum(1 for r in rows if r.get('next_pct') is None)}


def write_journal(daily, gate, sent, date_str, track=None, hot_boards=None, premarket=None):
    """收盘交易日志 (用户: 每天三行) → logs/journal-YYYYMMDD.md.

    三行固定要回答: ① 今天情绪判断对不对 ② 买点好不好 ③ 哪条过滤规则误杀/误放。
    数字全部来自本次运行的输出, 不做主观描述; 次日收益由 track_signals 回填。
    premarket: 盘前速览 (外围/溢价/解禁问询) → 附在 ① 里, 方便对照"盘前判断 vs 收盘结果"。
    """
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs')
    os.makedirs(base, exist_ok=True)
    fp = os.path.join(base, f'journal-{date_str}.md')
    gm = (gate or {}).get('metrics') or {}
    rows = (daily or {}).get('rows') or []
    blocked = (daily or {}).get('blocked') or []
    from collections import Counter as _C
    lv = _C(b.get('level') for b in blocked)
    L = [f'# 交易日志 {date_str}', '',
         '## ① 情绪判断 (今天对不对)',
         f"- 情绪阶段: {sent.get('phase')} · 真实炸板率 {gm.get('blow_up_true_rate')}% · "
         f"最高板 {gm.get('max_board')} (前 {gm.get('prev_max_board')}) · 涨停 {gm.get('limit_up_count')} 家",
         f"- 总开关: {(gate or {}).get('label')} (命中 {(gate or {}).get('hits')} 条) · "
         f"情绪分 {(gate or {}).get('sentiment_score')}",
         f"- 亏钱效应: {gm.get('loss_effect_avg_pct')}% (昨日涨停 n={gm.get('loss_effect_n')})"]
    if premarket:
        for _it in (premarket.get('items') or [])[:4]:
            L.append(f"- 盘前·{_it['key']}: {_it['note']}")
    L += ['', '## ② 买点 (今天好不好)', '']
    if rows:
        for r in rows:
            p = r.get('plan') or {}
            L.append(f"- {r['code']} {r.get('name')} {r.get('industry')} · 现价 {r.get('ref_price')} · "
                     f"仓位 {r.get('risk_parity_pos_pct')}% · 止损 {r.get('stop_pct')}% · "
                     f"距52周低点 +{r.get('gain_from_low')}% · 信号 {r.get('signal', {}).get('strategies')}")
    else:
        L.append('- 今日 0 只 (空仓也是操作): ' + str((daily or {}).get('note')))
    L += ['', '## ③ 过滤规则是否误杀/误放 (次日用数据验证)', '',
          f"- 候选漏斗: 打分池 {(daily or {}).get('scored_total')} 只 · 出票 {(daily or {}).get('picked')} 只 · "
          f"留档淘汰 {len(blocked)} 只 (" + ' / '.join(f'{k} {v}' for k, v in lv.items()) + ')',
          '- 被淘汰明细 (次日看涨幅, 大涨 = 误杀, 大面 = 规则立功):']
    for b in blocked[:12]:
        L.append(f"  - {b['code']} {b.get('name')} [{b.get('level')}] "
                 f"{(b.get('reasons') or [''])[0][:60]}")
    if track:
        L += ['', '## ④ 跟踪回填', f"- 本次回填上一日收益 {track.get('filled')} 条, "
              f"新记 {track.get('appended')} 条, 待回填 {track.get('pending')} 条 "
              f"(logs/picks_track.jsonl)"]
    hb = (hot_boards or {})
    tops = hb.get('bull_start_top5') or []
    if tops:
        L += ['', '## ⑤ 四榜 Top5 (截图入档)', '- 妖股榜: ' +
              ' / '.join(f"{t.get('code')}{t.get('name')}" for t in tops[:5])]
    L += ['', '## 每周日统计', '- 跑 `python3 tools/trade_stats.py` 看胜率/盈亏比/最大回撤 '
          '(读 logs/picks_track.jsonl, 按策略与淘汰原因分组; 用数据改参数, 不靠印象)']
    try:
        with open(fp, 'w', encoding='utf-8') as f:
            f.write('\n'.join(L) + '\n')
        return fp
    except OSError as e:
        record_issue('journal', 'write', f'{type(e).__name__}: {e}')
        return None


def build_daily_picks(zt, rt_map=None, sent=None, strategy_vars=None, fusion=None,
                      atr_map=None, fund_map=None, ind_pe=None, kline_fn=None,
                      top_n=None, sector_max=None, risk_map=None, dragon_map=None,
                      gate=None, loss_guard=None, sector_counts_wide=None):
    """每日 1~3 只买入清单: 总开关 → 策略池(S6/S8/S9) → 硬过滤 → 主线校验 → 打分 → 投委会.

    与 build_tomorrow_plan 的区别:
      · tomorrow_plan = 按"结构"分池 (竞价/冲二板/低波动), 给的是条件清单
      · daily_picks   = 跨 S6/S8/S9 打分排序, 每只都要能回答"为什么买 / 什么价买 / 涨到哪 / 亏多少走"
    六维 = 题材 · 交易 · 数据 · 资金 · 公司质地 · 估值与安全线

    gate            : strategies/market_gate.build() 的输出 (最高优先级, halt 时直接 0 只)
    loss_guard      : consecutive_loss_guard() 的输出 (连亏降仓/暂停)
    sector_counts_wide: 全市场板块涨停家数 (主板+创业板等), 用于主线校验;
                      不传则退回策略池口径 (zt)
    """
    zt = zt or []
    rt_map = rt_map or {}
    sent = sent or {}
    strategy_vars = strategy_vars or {}
    atr_map = atr_map or {}
    fund_map = fund_map or {}
    ind_pe = ind_pe or {}
    risk_map = risk_map or {}
    dragon_map = dragon_map or {}
    gate = gate or {}
    loss_guard = loss_guard or {}
    top_n = DAILY_PICKS_TOP if top_n is None else top_n
    if gate.get('top_n') is not None:
        top_n = int(gate['top_n'])          # 总开关优先: halt=0 / reduce=1 / open=3
    sector_max = DAILY_PICKS_SECTOR_MAX if sector_max is None else sector_max

    zt_meta = {str(z.get('代码') or ''): z for z in zt}
    fusion_by = {r['code']: r for r in ((fusion or {}).get('rows') or [])}
    sector_counts = {}
    for z in zt:
        ind = z.get('行业') or ''
        if ind:
            sector_counts[ind] = sector_counts.get(ind, 0) + 1
    # 主线校验口径: 全市场板块涨停家数优先 (用户口径「所属板块当日涨停≥4」)
    ml_counts = sector_counts_wide or sector_counts
    try:
        from strategies import market_gate as _mg
    except (ImportError, OSError) as _e:      # 模块缺失不阻断主链, 但主线校验降级为策略池口径
        _mg = None
        record_issue('daily_picks', 'market_gate_import', f'{type(_e).__name__}: {_e}')

    # 日K 记忆化: 位置过滤(③) 与打分补字段(④) 用同一份, 一只票只取一次
    _kl_cache = {}

    def _kline(code):
        if code not in _kl_cache:
            try:
                _kl_cache[code] = kline_fn(code) if kline_fn else None
            except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
                record_issue('daily_picks', 'kline', f'{code}:{type(e).__name__}: {e}')
                _kl_cache[code] = None
        return _kl_cache[code]

    # ① 只汇总用户裁决保留的 S6 龙回头 / S8 埋伏 / S9 弱转强 三策略候选
    acc = {}
    for short in PICK_ALLOWED_SHORTS:
        for r in (strategy_vars.get(short) or []):
            if not isinstance(r, dict):
                continue
            code = str(r.get('code') or '').strip()
            if not code:
                continue
            item = acc.setdefault(code, {'code': code, 'name': r.get('name') or '',
                                         'shorts': [], 'rows': [],
                                         'score': r.get('score') or 0})
            item['shorts'].append(short)
            item['rows'].append(r)
            if (r.get('score') or 0) > item['score']:
                item['score'] = r.get('score') or 0

    # ② 打分: 融合分 + 共识 + 题材 + 封单 + 估值 + 安全线 − 风险
    # 行业板块 PE 取不到时 (本机网络可能被 reset) → 用候选池同行业中位数兜底, 口径写进 basis
    import statistics as _st
    _peer = {}
    for _code, _f in (fund_map or {}).items():
        _pe = (_f or {}).get('pe')
        if _pe is None or _pe <= 0 or _pe > 300:
            continue
        _ind = (zt_meta.get(_code) or {}).get('行业') or (_f or {}).get('industry') or ''
        if _ind:
            _peer.setdefault(_ind, []).append(_pe)
    _peer_med = {k: (_st.median(v), len(v)) for k, v in _peer.items() if len(v) >= 2}
    scored = []
    blocked = []       # 排雷踢掉的票: 不进名单, 但要让人知道"看到了, 是不要它"
    for code, item in acc.items():
        z = zt_meta.get(code) or {}
        name = item['name'] or z.get('名称') or ''
        if is_st_or_delist(name):
            continue
        fund = fund_map.get(code) or {}
        rk = risk_map.get(code) or {}
        if str(rk.get('level') or '') == '高危':
            blocked.append({'code': code, 'name': name, 'level': '高危',
                            'reasons': (rk.get('hard') or [])[:4],
                            'items': (rk.get('items') or [])[:3],
                            'shorts': sorted(set(item['shorts']))})
            continue
        ind = z.get('行业') or fund.get('industry') or ''
        # 🧱 打板硬过滤 (2027-01-01): ST/退市(上面已跳过) + 次新 + 市值/换手/成交额区间 + 量能形态
        _hf = _pick_hard_filter(code, name, z, fund, rt_map.get(code) or {},
                                today=(sent.get('date') or None))
        if not _hf['ok']:
            blocked.append({'code': code, 'name': name, 'level': '硬过滤',
                            'reasons': _hf['kick'][:4], 'items': [],
                            'metrics': _hf['metrics'],
                            'shorts': sorted(set(item['shorts']))})
            continue
        # 🎯 主线校验 (2027-01-01): 所属板块当日涨停 ≥4 才算主线, 冷门独立个股剔除
        #    行业名未知 → 不据此否决 (缺数据不猜), 只留 flags
        _ml = (_mg.mainline(ind, ml_counts, MAINLINE_MIN_ZT) if _mg else
               {'industry': ind, 'zt_count': int((ml_counts or {}).get(ind, 0)),
                'min_zt': MAINLINE_MIN_ZT, 'is_mainline': True, 'basis': '主线校验模块缺失, 放行'})
        if ind and not _ml['is_mainline']:
            blocked.append({'code': code, 'name': name, 'level': '非主线',
                            'reasons': [f"所属板块「{ind}」今日涨停 {_ml['zt_count']} 只 "
                                        f"<{MAINLINE_MIN_ZT} 只 (冷门/独立个股)"],
                            'items': [], 'shorts': sorted(set(item['shorts']))})
            continue
        # 🚫 解禁/问询名单 (操盘手盘前第 3 件事): 近 7 天公告命中解禁/监管问询/立案 → 不入选
        #    取不到公告 → 不拦 (status=unknown 留痕), 不按"没利空"猜
        _nv_tags, _nv_status = _news_veto(code, today=(sent.get('date') or None))
        if _nv_tags:
            blocked.append({'code': code, 'name': name, 'level': '解禁/问询',
                            'reasons': [f'近 7 天公告命中: {"、".join(_nv_tags)}'],
                            'items': [], 'news_status': _nv_status,
                            'shorts': sorted(set(item['shorts']))})
            continue
        _pm = _peer_med.get(ind) or (None, 0)
        val = _valuation(fund, _match_industry_pe(ind, ind_pe)[0],
                         peer_pe=_pm[0], peer_n=_pm[1])
        fus = fusion_by.get(code) or {}
        base = float(fus.get('score') or 0)
        hits = int(fus.get('hits') or len(set(item['shorts'])) or 1)
        sec_n = sector_counts.get(ind, 0)
        seal_pct = 0.0
        to = _fnum(z.get('换手率'))
        zbc = int(_fnum(z.get('炸板次数')))
        lb = int(_fnum(z.get('连板数'), 1))
        mv = _fnum(z.get('流通市值')) / 1e8
        if mv > 0 and z.get('今日封单'):
            seal_pct = _fnum(z.get('今日封单')) / (mv * 1e8) * 100
        # ===== 赚钱因子 (250日回测归因) =====
        # 只加不扣: 低分自然被淘汰, 高分就是赚钱因子命中多的票
        profit_factor = 0.0
        # 因子1: 低位 (距250日高点回撤>30%) → s8 左侧特征
        dist_high = (zt_meta.get(code) or {}).get('dist_high_250_pct')
        if dist_high is not None and dist_high > 30:
            profit_factor += 0.08  # 左侧位置加分
        # 因子2: 无炸板 (zbc=0) → 强势特征
        if zbc == 0:
            profit_factor += 0.06
        # 因子3: 封单强 (seal_pct>2%) → 资金确认
        if seal_pct >= 2.0:
            profit_factor += 0.05
        # 因子4: 换手适中 (5~15%) → 健康交换
        if 5 <= to <= 15:
            profit_factor += 0.04
        # 因子5: 连板数=1 (首板) → s8 最优形态
        if lb == 1:
            profit_factor += 0.03

        s = (base + 0.10 * max(0, hits - 1)
             + (0.08 if sec_n >= 3 else 0.03 if sec_n >= 1 else 0)
             + (0.05 if seal_pct >= 1.5 else 0)
             + (0.05 if val.get('low') else 0)
             + (0.06 if (dragon_map.get(code) or {}).get('role') in ('龙一', '龙二') else 0)
             + profit_factor)   # 只加不扣 (择龙角色是加分项, 不再是硬门槛)
        scored.append({'code': code, 'name': name, 'industry': ind, 'score': round(s, 4),
                       'hits': hits, 'shorts': sorted(set(item['shorts'])),
                       'row': item['rows'][0], 'zt': z, 'fund': fund, 'val': val,
                       'risk': rk,
                       'seal_pct': round(seal_pct, 2), 'to': to, 'zbc': zbc, 'lb': lb,
                       'float_mv_yi': round(mv, 1) if mv else None,
                       'ref_price_hint': (_fnum((rt_map.get(code) or {}).get('price'))
                                          or _fnum(z.get('最新价'))
                                          or _fnum(fund.get('price')) or None),
                       'mainline': _ml, 'hard_filter': _hf})
    scored.sort(key=lambda x: (-x['score'], -x['hits'], x['code']))

    # ③ 总开关 (最高优先级) → 打分排序取前 2~3 只
    #    · halt  : 全部策略暂停, 直接 0 只
    #    · reduce: top_n 已被总开关压到 1 (只留最高分)
    #    · open  : 按分数取前 3 (同日同板块最多 2 只)
    #    注: 冰点/回暖由总开关唯一判定, 这里不再另设炸板率门槛 (旧 50% 那条与总开关口径冲突)
    gate_reasons = []
    if gate.get('decision') == 'halt':
        gate_reasons.append('总开关命中冰点 → 全部策略暂停')
    if gate_reasons:
        picked, gate_blocked = [], True
        gate_note = '今日无机会 → 空仓 (' + ' / '.join(gate_reasons) + ')'
    else:
        gate_blocked, gate_note = False, ''
        picked, per_sector = [], {}
        _low_cache = {}
        for it in scored:
            ind = it['industry'] or '(未知)'
            if per_sector.get(ind, 0) >= sector_max:
                continue
            # 🧭 位置过滤 (用户过滤链第 3 条): 距 52 周低点涨幅 >60% → 位置太高, 删
            _code = str(it['code'])
            if _code not in _low_cache:
                _bars_low = _kline(_code) if kline_fn else None
                _low_cache[_code] = position_from_low(_bars_low, it.get('ref_price_hint'))
            _lg = _low_cache[_code]
            if _lg is not None and _lg > float(HARD_FILTER['距低点涨幅上限%']):
                blocked.append({'code': _code, 'name': it['name'], 'level': '位置过高',
                                'reasons': [f"距 52 周低点 +{_lg}% "
                                            f"(>{HARD_FILTER['距低点涨幅上限%']}%, 位置太高)"],
                                'items': [], 'shorts': sorted(set(it['shorts']))})
                continue
            per_sector[ind] = per_sector.get(ind, 0) + 1
            picked.append(it)
            if len(picked) >= top_n:
                break

    # ④ 每只票补齐: 六维理由 + 两档买入窗口 + 1~15 天目标 + 安全线
    rows = []
    _theme_taken = {}
    _used_pos = 0.0
    for rank, it in enumerate(picked, 1):
        code = it['code']
        z = it['zt'] or {}
        fund = it['fund'] or {}
        q = rt_map.get(code) or {}
        ref = (_fnum(q.get('price')) or _fnum(z.get('最新价'))
               or _fnum(fund.get('price')))   # 兜底: 东财 f2, 不再出 0 元价
        if not ref:      # 腾讯/东财都空 → 多源兜底 (新浪→同花顺→雪球)
            try:
                from strategies import datasource as _ds
                _qm, _src = _ds.quote([code])
                if _qm.get(code, {}).get('price'):
                    ref = _qm[code]['price']
                    record_issue('quote_fallback', _src or 'multi', f'{code} 主源缺失, 已用 {_src} 兜底')
            except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
                pass
        atr = atr_map.get(code) or it['row'].get('atr_pct')
        plan = _horizon_plan(atr, ref) if ref else None
        closes, _bars = [], None
        if ref:
            try:
                _bars = _kline(code)
                closes = _hot_closes(_bars, ref, sent.get('date') or '')
            except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
                record_issue('daily_picks', 'kline', f'{code}:{type(e).__name__}: {e}')
                closes = []
        # 📊 数据接入: 六个接口各自独立取, 缺哪个就标哪个 (不再另起"雷达", 直接进卡片)
        _r60 = price_return(closes, 60) if closes else None
        _dist = None
        if _bars and ref:
            _hi = max([_fnum(b.get('high') or b.get('close')) for b in _bars[-250:]] or [0])
            if _hi > 0:
                _dist = round((_hi - ref) / _hi * 100, 1)
        _risk_lv = str((it.get('risk') or {}).get('level') or '')
        data_sources = [
            '涨停池✓' if z else '涨停池✗(非涨停)',
            f"实时{ref}" if ref else '实时✗',
            f'日K{RET_KLINE_BARS}根' if closes else '日K✗',
            ('资金✓' if fund.get('net_inflow_yi') is not None else '资金✗'),
            '公告高危' if _risk_lv == '高危' else ('公告注意' if _risk_lv == '注意' else '公告正常'),
            '择龙✓' if (it.get('code') in (dragon_map or {})) else '择龙✗(孤板)',
        ]
        safe = _safe_line(ref, closes, atr)
        it['industry'] = it['industry'] or (fund.get('industry') or '')
        ind_row, ind_name = _match_industry_pe(it['industry'], ind_pe)
        # 缺失字段兜底: 不在今日涨停池的票 (s2/s4/s6/s9/融合票) 没有 zt_meta,
        # 换手率取腾讯实时, 流通市值取东财 f21 —— 不写 0.0% / None (lessons #87)
        to = round(_fnum(it['to']) or _fnum(q.get('turnover')), 2) or None
        float_mv = it['float_mv_yi'] or fund.get('float_mv_yi') or q.get('float_mv') or q.get('total_mv')
        seal_wan = round(_fnum(z.get('今日封单')) / 1e4, 0) if z else None
        # 质地分级: 亏损或 ROE<0 → poor, ROE>=8 且 PE>0 → good
        pe_v, roe_v = fund.get('pe'), fund.get('roe')
        quality = ('poor' if ((pe_v is not None and pe_v <= 0) or (roe_v is not None and roe_v < 0))
                   else 'good' if ((roe_v or 0) >= 8 and pe_v and pe_v > 0)
                   else 'ok')
        # 💰 单票固定 20% (用户: 单票 20%, 一次最多 2 只); 龙一/龙二只影响目标与出场, 不加码
        _dg = dragon_map.get(str(code)) or {}
        _role = _dg.get('role')
        if plan and _role in ('龙一', '龙二'):
            plan = dict(plan)
            plan['hold_days'] = '趋势(移动止盈)'
            plan['target_pct'] = 30
            plan['target_price'] = round(ref * 1.30, 2) if ref else None
            plan['trail_rule'] = '跌破前一日最低价 / 放量断板 / 封单较前一日腰斩 → 清仓; 不设固定目标'
        # 🎬 分级出场 (取消 D+2 一刀切收盘卖): 强势延续持有 / 冲高乏力分批 / 硬止损 / 时间止损 + 次日竞价复核
        _exit_plan = build_exit_plan(plan, phase=sent.get('phase'), role=_role, ref_price=ref)
        # 🧭 分时确认 (用户: "放量直线拉升 + 回踩不破分时均线 → 买入"): 只给结论, 不改门槛与仓位
        _mc = None
        try:
            from strategies import minute_confirm as _mcf
            _mc = _mcf.confirm(code)
        except (ImportError, OSError, ValueError, TypeError, KeyError) as _e:
            record_issue('minute_confirm', 'confirm', f'{code}:{type(_e).__name__}: {_e}')
            _mc = {'code': str(code), 'status': '未知', 'checks': [], 'metrics': {},
                   'detail': f'分时模块不可用: {type(_e).__name__}'}
        if not plan:
            verdict = '缺 ATR, 不给目标'
        elif safe.get('ma20') is None:
            # 拿不到 20 日线就不下"跌破"结论, 只给价格 + 明说安全线未知
            verdict = '缺均线数据 (未判安全线)'
        elif not safe.get('above'):
            verdict = '不买 (已跌破 MA20)'
        elif (safe.get('dev_pct') or 0) > 8:
            verdict = '等回踩 MA20 (乖离偏大)'
        else:
            verdict = '可买 (按窗口价)'
        # 分时是扣扳机的最后一步: 分时不配合 → 不写"可买", 改成等回踩 (只改结论文案, 不删票不改仓位)
        if verdict.startswith('可买') and (_mc or {}).get('status') == '不合格':
            verdict = '分时不配合 (等回踩不破再买)'
        # 两档买入窗口: A 早盘不追高开, B 尾盘不接尖顶
        # 「等回踩 MA20」的票不能把现价当买点 —— 区间直接给到 MA20~MA20×1.03,
        # 否则页面写"等回踩"、提醒却说"现价可买", 两种口径打架 (lessons #87)
        entry = {}
        if ref and not verdict.startswith('不买'):
            dev = safe.get('dev_pct')
            ma20 = _fnum(safe.get('ma20'))
            if verdict.startswith('等回踩') and ma20:
                lo, hi = round(ma20, 2), round(ma20 * 1.03, 2)
                entry['a'] = {'window': '09:30-10:20', 'low': lo, 'high': hi,
                              'cond': f'回踩到 MA20 附近 ({lo}~{hi}) 才买; 现价高于 {hi} 不追',
                              'bad_below': round(ma20 * 0.97, 2)}
                entry['b'] = {'window': '14:35-14:53', 'low': lo, 'high': hi,
                              'cond': f'尾盘回落到 {lo}~{hi} 且不破 MA20 才买; 涨>7% 不追',
                              'bad_below': round(ma20 * 0.97, 2)}
            else:
                entry['a'] = {'window': '09:30-10:20', 'low': round(ref * 1.000, 2),
                              'high': round(ref * 1.030, 2),
                              'cond': (f'开盘涨幅 0~3% 且 9:45 前不破分时均价线才买; '
                                       f'高开>{CHASE_MAX_PCT:g}% 或 低开>2% 放弃'),
                              'bad_below': round(ref * 0.98, 2)}
                entry['b'] = {'window': '14:35-14:53', 'low': round(ref * 0.98, 2),
                              'high': round(ref * 1.050, 2),
                              'cond': (f'当日涨幅 ≤5% 且 站上 MA20 且 尾盘不跳水才买; '
                                       f'涨幅>{CHASE_MAX_PCT:g}% 还没封板 → 不追 (那是给打板客接盘)'),
                              'bad_below': round(ref * 0.97, 2)}
        reasons = {
            '题材': f"{it['industry'] or '未知行业'} · 同题材今日涨停 {sector_counts.get(it['industry'], 0)} 只"
                    + (' · 🔥强共振' if sector_counts.get(it['industry'], 0) >= 5
                       else ' · ✅有共振' if sector_counts.get(it['industry'], 0) >= 3 else ''),
            '交易': (f"连板 {it['lb']} · " + (f"换手 {to}%" if to else '换手 —') + f" · 炸板 {it['zbc']} 次"
                     + (f" · {seal_to_min(z.get('首次封板时间'))//60:02d}:{seal_to_min(z.get('首次封板时间'))%60:02d} 封板"
                        if seal_to_min(z.get('首次封板时间')) < 9999 else '')),
            '数据': (f"ATR14 {round(_fnum(atr), 2)}% · 距 MA20 "
                     + (f"{safe['dev_pct']:+.2f}%" if safe.get('dev_pct') is not None else "未知")
                     + (f" · 流通 {float_mv} 亿" if float_mv else '')),
            '资金': ((f"封单 {seal_wan:.0f} 万 (占流通 {it['seal_pct']}%)" if seal_wan
                      else "封单 — (不在今日涨停池)")
                     + (f" · 主力净流入 {fund['net_inflow_yi']:+.2f} 亿 ({fund['net_inflow_pct']:+.1f}%)"
                        if fund.get('net_inflow_yi') is not None else ' · 主力资金无数据')),
            '公司质地': (f"ROE {fund.get('roe')}%" if fund.get('roe') is not None else 'ROE 无数据')
                        + (' · ⚠️ 亏损 (PE<0)' if (fund.get('pe') is not None and fund['pe'] <= 0) else '')
                        + (' · ⚠️ 质地差 (ROE<0)' if (fund.get('roe') is not None
                                                      and fund['roe'] < 0) else '')
                        + (f" · 总市值 {fund.get('total_mv_yi')} 亿" if fund.get('total_mv_yi') else '')
                        + (f" · 上市 {str(fund.get('list_date'))[:4]} 年" if fund.get('list_date') else ''),
            '估值与安全线': f"{it['val'].get('level')} ({it['val'].get('basis')}) · "
                           f"{safe.get('verdict')}"
                           + (f" · 安全线 MA20={safe['ma20']}" if safe.get('ma20') else ''),
        }
        # 软雷要在结论上直接看得见 (百傲化学教训: 不许"悄悄"留在名单里)
        _rk = it.get('risk') or {}
        if str(_rk.get('level') or '') == '注意' and not verdict.startswith('⚠️'):
            _tags = '/'.join((_rk.get('soft') or [])[:2])
            verdict = f"⚠️ {verdict}" + (f" · 风险: {_tags}" if _tags else '')
        # 🧑‍⚖️ 十人投委会: 每只票过 10 个独立席位, 一票否决即出局, 赞成<7 只观察
        from strategies import committee as _cm
        _lb = int(_fnum(z.get('连板数'), 1))
        _zbc = int(_fnum(z.get('炸板次数')))
        _amt = round(_fnum(z.get('成交额')) / 1e8, 2) if z.get('成交额') else None
        _facts = _cm.build_facts(
            {'industry': it['industry'], 'ref_price': ref, 'float_mv_yi': float_mv,
             'amount_yi': _amt, 'turnover': to, 'atr_pct': round(_fnum(atr), 2) or None,
             'lb': _lb, 'zbc': _zbc, 'plan': plan},
            sent, _dg, safe, fund, it.get('risk'),
            held_same_theme=_theme_taken.get(it['industry'] or '', 0),
            open_count=len(rows))
        # 投委会情绪席的冰点/震荡线直接取 RULES['总开关'], 全系统只有一套阈值
        _facts['blow_up_ice_line'] = GATE_RULES['炸板率高位%']
        _facts['blow_up_osc_line'] = GATE_RULES['炸板率震荡%']
        _facts['max_open_count'] = top_n
        _vote = _cm.vote(_facts)
        if _vote['decision'] != '通过':
            blocked.append({'code': code, 'name': it['name'], 'level': _vote['decision'],
                            'reasons': [_vote['reason']], 'items': [],
                            'shorts': sorted(set(it['shorts'])),
                            'seats': [[s['seat'], s['vote'], s['note']] for s in _vote['seats']
                                      if s['vote'] in ('否决', '反对')]})
            continue
        _theme_taken[it['industry'] or ''] = _theme_taken.get(it['industry'] or '', 0) + 1
        # 💰 仓位: 角色档位 × 连亏熔断系数, 再受"单票 ≤38% / 总仓 ≤60%"硬截断
        _lf = float(loss_guard.get('position_factor') if loss_guard.get('position_factor') is not None else 1.0)
        _pos_base = POS_BY_ROLE.get(_role or '', POS_OTHER)
        _pos = round(min(DAILY_POS_MAX, _pos_base * _lf), 1)
        _pos = round(min(_pos, max(0.0, DAILY_TOTAL_POS_MAX - _used_pos)), 1)
        _used_pos = round(_used_pos + _pos, 1)
        # 🧾 信号日志 (复盘归因): 哪条策略 + 情绪分 + 主线分, 一律落进本行, 后面 push/复盘都能查
        _sig = {
            'strategies': it['shorts'], 'total_score': it['score'],
            'sentiment_score': gate.get('sentiment_score'),
            'mainline_score': (_mg.mainline_score((it.get('mainline') or {}).get('zt_count'))
                               if _mg else None),
            'mainline_zt': (it.get('mainline') or {}).get('zt_count'),
            'gate': gate.get('decision') or 'unknown',
            'phase': sent.get('phase'),
            'blocked_reason': None,
        }
        rows.append({
            'rank': rank, 'code': code, 'name': it['name'], 'industry': it['industry'],            'score': it['score'], 'hits': it['hits'], 'shorts': it['shorts'],
            'ref_price': ref, 'atr_pct': round(_fnum(atr), 2) or None,
            'float_mv_yi': float_mv, 'amount_yi': _amt, 'lb': _lb, 'zbc': _zbc,
            'turnover': to, 'committee': _vote,
            'r60': _r60, 'dist_high': _dist, 'seal_pct': it.get('seal_pct'),
            'gain_from_low': _low_cache.get(str(code)),
            'net_inflow_yi': fund.get('net_inflow_yi'), 'data_sources': data_sources,
            'entry': entry, 'plan': plan,
            'stop_price': plan['stop_price'] if plan else None,
            'stop_pct': plan['stop_pct'] if plan else None,
            'target_price': plan['target_price'] if plan else None,
            'target_pct': plan['target_pct'] if plan else None,
            'hold_days': plan['hold_days'] if plan else None,
            'steps': plan['steps'] if plan else None,
            'exit_plan': _exit_plan,
            'minute_check': _mc,
            'mainline': it.get('mainline'),
            'signal': _sig,
            'risk_parity_pos_pct': _pos,
            'pos_pct_base': _pos_base,
            'pos_factor': _lf,
            'dragon': _dg or None,
            'reasons': reasons,
            'valuation': it['val'],
            'safe_line': safe,
            'fund': {'pe': fund.get('pe'), 'pb': fund.get('pb'), 'roe': fund.get('roe'),
                     'net_inflow_yi': fund.get('net_inflow_yi'),
                     'net_inflow_pct': fund.get('net_inflow_pct'),
                     'total_mv_yi': fund.get('total_mv_yi'),
                     'list_date': fund.get('list_date')},
            'verdict': verdict,
            'quality': quality,
            'risk': it.get('risk') or {},
        })
    # 250 日回测 (20251208~20261218): 7/7 策略净均值全为负
    # 但加入赚钱因子后 (低位/无炸板/封单强/换手适中/首板), score 高的票可以进清单
    # 保留观察标记, 但不再清空 rows
    _rows = rows
    return {
        'date': sent.get('date') or '',
        'top_n': top_n,
        'picked': len(_rows),
        'scored_total': len(scored),
        'rows': _rows,
        'blocked': blocked,
        'blocked_n': len(blocked),
        'risk_scanned': sum(1 for v in risk_map.values() if v.get('checked')),
        'windows': {'a': {'range': f'{WINDOW_A[0]}-{WINDOW_A[1]}', 'use': '早盘确认买点'},
                    'b': {'range': f'{WINDOW_B[0]}-{WINDOW_B[1]}', 'use': '尾盘确认买点'}},
        'basis': ('候选 = 用户裁决保留的 S6 龙回头 + S8 埋伏 + S9 弱转强 (S1/S5 已按回测关掉); '
                  '过滤链 = ① 总开关 (炸板率/连板/亏钱效应, 冰点直接空仓) '
                  '② 同题材当天涨停 ≥2 只 (≥4 标主线强共振) ③ 换手 5%~25% '
                  '④ 距 52 周低点涨幅 ≤60% ⑤ 流通 15~200 亿 / 成交额 1.5~25 亿 / 炸板≤2 / 非次新 '
                  '⑥ 排雷 (公告硬雷) → 打分 (融合分 + 命中策略数 + 题材共振 + 封单 + 估值) → '
                  '十人投委会 (一票否决/赞成<7 只观察); 只输出前 2 只, 不堆名单。'),
        'position_limits': {'max_single_pct': DAILY_POS_MAX, 'min_single_pct': DAILY_POS_MIN,
                            'max_total_pct': DAILY_BATCH_MAX,
                            'max_batch_picks': DAILY_PICKS_TOP,
                            'account_cap_by_phase': POS_BY_PHASE,
                            'rule': ('情绪定仓位 (账户上限): 上升期100% / 均衡期50% / 退潮期0%; '
                                     '个股定输赢: 单票固定 20%, 一次最多 2 只 (单批 ≤40%); '
                                     '连亏 3 笔仓位×0.5、5 笔暂停; 账户回撤 ≥12% 停止开新仓')},
        'loss_guard': loss_guard or None,
        'gate': {'decision': gate.get('decision'), 'top_n': top_n,
                 'label': gate.get('label'), 'reasons': gate.get('reasons'),
                 'sentiment_score': gate.get('sentiment_score')},
        'note': (gate_note or ('分级出场: 强势延续(继续涨停+板块发酵)持有 / 冲高乏力(封板不稳/板块掉队)'
                 '先卖 50% / 硬止损 / 时间止损 + 次日竞价复核 (低开≤-2% 直接放弃, 高开>7% 先减半); '
                 '不再 D+2 一刀切收盘卖。清单是"条件 + 价位 + 失效价", 不是保证收益; '
                 '免费行情源有延迟, 下单前必须人工复核 (竞价/封单/公告)。'))
    }


def run():
    RUNTIME_ISSUES.clear()
    # === 启动闸门: 规则先于一切, 不满足就 exit ===
    assert_rules_ready()
    print_rules_banner()
    
    date_str = sys.argv[1] if len(sys.argv) > 1 else time.strftime('%Y%m%d')
    now = time.strftime('%Y-%m-%d %H:%M:%S')
    print_header(date_str, now)
    
    # 1. 实时涨停池 (硬闸门: 空池/滞后池/非交易日 → status=no_data, 不写「今日 0 只」)
    # 🔌 多源探活: 每路数据源都独立, 断一路不影响主链 (详见 strategies/datasource.py)
    try:
        from strategies import datasource as _ds
        _ok = [n for n, st in _ds.health() if st == 'OK']
        print(f"  🔌 数据源: {len(_ok)} 路可用 — {' / '.join(_ok)}")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as _e:
        print(f"  ⚠️ 数据源探活失败: {type(_e).__name__}: {_e} (继续跑)")

    zt, zt_meta = scan_today_limit_up(date=date_str, with_meta=True)
    if zt_meta['status'] != 'ok':
        _fail_no_data(date_str, now, zt_meta)
    zt = [z for z in zt if not is_st_or_delist(z['名称'])]
    print(f"\n  📡 今日主板≤100亿涨停: {len(zt)} 只 (池 qdate={zt_meta['qdate']})")
    
    # 1.2 zt code→meta lookup + 行业涨停数聚合 (enrich 补题材/资金用)
    _ZT_META = {z['代码']: z for z in zt}   # {code: {'行业','今日封单','连板数','炸板次数'}}
    from collections import Counter as _Counter
    _SECTOR_ZT_COUNT = _Counter(z.get('行业','') for z in zt)  # {行业: 今日涨停数}
    
    # 1.1 D-1 涨停池 (策略2/4/6 需要 — 这些策略筛"昨日强今日弱转强/回调低吸")
    # 往前找最近的交易日涨停池 (跳过周末)
    d1_zt, d1_date = [], None
    t = time.mktime(time.strptime(date_str,'%Y%m%d'))
    for i in range(1, 10):
        d = time.strftime('%Y%m%d', time.localtime(t - i*86400))
        # allow_historical: 历史日的 qdate 恒为今天, 按 qdate 校验会把 D-1 池判成 stale (lessons #81)
        got = scan_today_limit_up(d, allow_historical=True)
        if got:
            d1_zt = [z for z in got if not is_st_or_delist(z['名称'])]
            d1_date = d
            break
    if d1_date: print(f"  📡 D-1({d1_date}) 主板≤100亿涨停: {len(d1_zt)} 只 (策略2/4/6 候选池)")
    
    # 2. 情绪 (口径 v2 全市场: (A+B)/(C+B), A=涨停池炸过板/B=炸板池新增/C=涨停只数)
    # 情绪用原始 ZT 池(全市场); zt 是 ≤100亿扫描结果, 只供策略/板块使用
    zt_raw = fetch_zt_pool(date_str)
    # v2 全市场口径: 用原始池 (含创业板/科创板/北交所/ST), 不再用主板过滤后的 pool
    zt_sent_pool = (zt_raw.get('raw_pool') or zt_raw['pool']) if zt_raw else zt
    sent = resolve_sentiment(zt_sent_pool, date=date_str)
    
    # 2.5 板块热榜延后到最终情绪确定后再算 (否则冰点期会沿用粗判的 🔥 推荐口径)
    
    # 3. 先跑不依赖实时行情的策略 (1/3/5)
    s1 = strategy1_竞价追板(zt)

    # s1 竞价纪律二次过滤 (铁律5/6/7: 高开 2~7% 承接最好)
    # ⚠️ 口径修正 (lessons #85): gap_up 是「当日开盘涨幅」。收盘后跑时它描述的是**今天已经发生**的事,
    #    拿它过滤「明日竞价」是口径错位 —— 会把 7 只结构候选全部砍掉, 用户看到「竞价追板没有股票」。
    #    规则: 只有当日盘中(09:25–15:00) 跑才用当日 gap 过滤; 收盘/盘后只出结构候选,
    #    明日触发价由 build_tomorrow_plan 的 auction_pool 给出 (今收 ×1.02 ~ ×1.07).
    _now_hm = time.strftime('%H%M')
    _is_intraday = (_now_hm >= '0925' and _now_hm <= '1500'
                    and date_str == time.strftime('%Y%m%d'))
    s1_codes = [r['code'] for r in s1]
    if s1_codes and _is_intraday:
        s1_rt = fetch_realtime(s1_codes)
        s1_filtered = [r for r in s1
                       if 2 <= s1_rt.get(r['code'], {}).get('gap_up', 0) <= 7]
        removed = len(s1) - len(s1_filtered)
        if removed > 0:
            print(f"  🔍 s1 竞价纪律过滤: {len(s1)} → {len(s1_filtered)} (移除 gap<2% 或 >7%)")
        s1 = s1_filtered
    elif s1_codes:
        print(f"  🔍 s1 结构候选 {len(s1)} 只 (收盘口径不打 gap 过滤: 明日竞价 2~7% 才追, 见「明日作战计划」)")

    s3 = strategy3_尾盘选票(zt)
    s5 = strategy5_2板接力(zt)
    
    # 4. 拉实时行情 → 跑策略2/4/6 + ⑦冲板预警
    zt_codes = [z['代码'] for z in zt]
    rt = fetch_realtime(zt_codes)
    d1_codes = [z['代码'] for z in d1_zt]
    rt_d1 = fetch_realtime(d1_codes) if d1_codes else {}

    # 4.0 ①③⑤ 的候选池就是 ZTPool, 池里没有 amp/gap_up/sealed/touched_high;
    #     上面 rt 已按全池 zt_codes 拉过腾讯 → 直接补字段 (不新增请求, 不改判定)
    for _lst in (s1, s3, s5):
        attach_rt_fields(_lst, rt)
    
    # 4.1 盘中炸板跳水统计 (教训 #50)
    # 扩展: 拉全量主板≤100亿候选 (D-1 涨停 ∪ D-1 QSPool ∪ 今日 QSPool 活跃票) 的实时状态
    # touched_high=True 且 sealed=False = 盘中封过板然后炸开 → 真实炸板样本
    zbd_count = 0
    try:
        ts = int(time.time()*1000)
        all_codes = set(zt_codes + d1_codes)
        u_q = (f'https://push2ex.eastmoney.com/getTopicQSPool?ut=7eea3edcaed734bea9cbfc24409ed989'
               f'&dpt=wz.ztzt&Pageindex=0&pagesize=500&sort=zdp%3Adesc&date={date_str}&_={ts}')
        qs = json.loads(http_get(u_q) or '{}').get('data',{}).get('pool',[])
        for p in qs:
            c = str(p.get('c',''))
            if not is_mainboard(c) or is_st_or_delist(p.get('n','')): continue
            all_codes.add(c)
        # 批量拉实时状态
        batch_size = 80
        batch_codes = list(all_codes)
        for i in range(0, len(batch_codes), batch_size):
            sub = batch_codes[i:i+batch_size]
            sub_rt = fetch_realtime(sub)
            for c, q in sub_rt.items():
                if q.get('touched_high') and not q.get('sealed'):
                    zbd_count += 1
        if zbd_count > 0:
            print(f"  🔍 盘中炸板跳水监测: {zbd_count} 只主板票封过板但未封住 (教训 #50)")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
        print(f"  ⚠️ 炸板跳水监测跳过: {type(e).__name__}: {e}")
        record_issue('zbd_monitor', 'exception', f'{type(e).__name__}: {e}')
    
    # 4.2 仅当炸板池主路径不可用且无旧归档可用时, 用 touched_high 重算 L2
    if sent.get('degraded') and sent.get('blow_up_basis') not in ('zb_pool', 'history'):
        sent = resolve_sentiment(zt_sent_pool, date=date_str, zbd_count=zbd_count)
    # zbd_count 恒为盘中跳水实测数, 不参与主路径 B (B=zb_new_count)
    sent['zbd_count'] = zbd_count
    # 策略池 = 主板 + ≤100亿 + 非ST (zt 的来源口径); 与全市场涨停口径分开标注
    sent['limit_up_pool_count'] = len(zt)

    # 2.6 🚦 总开关 (最高优先级, 2027-01-01): 先判"今天能不能出手", 再谈选哪只
    #     三条独立条件: A 炸板率高 / B 连板萎缩 / C 亏钱效应 (昨日涨停今日溢价 = rt_d1 的 pct 均值)
    #     命中≥2 或原闸门冰点 → halt(全策略暂停空仓); 命中1 或 炸板率≥震荡线 → reduce(只留最高分1只)
    _prev_sent = {}
    try:
        _hist = sorted(glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                              'history', '*.json')), reverse=True)
        _hist = [f for f in _hist if '_re' not in os.path.basename(f)
                 and '_kline' not in os.path.basename(f)]
        if _hist:
            with open(_hist[0], encoding='utf-8') as _f:
                _prev_sent = dict(json.load(_f).get('sentiment') or {})
    except (OSError, ValueError, TypeError, AttributeError) as _e:
        record_issue('market_gate', 'prev_sentiment', f'{type(_e).__name__}: {_e}')
    try:
        from strategies import market_gate as _gate_mod
    except (ImportError, OSError) as _e:
        _gate_mod = None
        record_issue('market_gate', 'import', f'{type(_e).__name__}: {_e}')
    if _gate_mod:
        gate = _gate_mod.build(sent, rt_d1=rt_d1, prev_sent=_prev_sent, cfg=GATE_RULES)
    else:
        # 模块缺失 → 退回原情绪闸门结论, 不额外放行
        gate = {'decision': 'halt' if sent.get('strategies_on') is False else 'open',
                'top_n': 0 if sent.get('strategies_on') is False else DAILY_PICKS_TOP,
                'hits': None, 'label': '总开关模块缺失 → 沿用原情绪闸门', 'reasons': [],
                'checks': [], 'metrics': {}, 'sentiment_score': None, 'basis': 'module_missing'}
    sent['market_gate'] = {'decision': gate['decision'], 'hits': gate.get('hits'),
                           'top_n': gate['top_n'], 'label': gate.get('label')}
    print(f"\n  🚦 总开关: {gate.get('label')} · 本轮最多出 {gate['top_n']} 只")
    for _ck in (gate.get('checks') or []):
        _mark = '✅命中' if _ck.get('hit') else '·'
        print(f"     {_mark} {_ck.get('key')} {_ck.get('name')}: {_ck.get('note')}")
    for _rs in (gate.get('reasons') or []):
        print(f"     → {_rs}")
    # 广口径板块涨停家数 (全市场, 用于主线校验 ≥4): 主板≤100亿的池子会漏掉板块内其它票
    _wide_counts = {}
    for _p in (zt_sent_pool or []):
        _ind = (_p.get('hybk') or '') if isinstance(_p, dict) else ''
        if _ind:
            _wide_counts[_ind] = _wide_counts.get(_ind, 0) + 1
    if not _wide_counts:      # 原始池字段不同 → 退回策略池口径
        _wide_counts = {}
        for _z in zt:
            _ind = _z.get('行业') or ''
            if _ind:
                _wide_counts[_ind] = _wide_counts.get(_ind, 0) + 1
    print_sent(sent)
    
    # 4.3 板块热榜用最终情绪判定冷/热 (冰点期 observation_only=True → 前端只显示 ❄️ 观察)
    #     prev_zt/prev_date = D-1 同口径涨停池, 仅用于 hybk 行业「退潮」展示提示
    sb = scan_sector_board(zt, sent, prev_zt=d1_zt, prev_date=d1_date)
    print_sector(sb)
    
    s2 = strategy2_盘中预判(rt_d1, d1_zt, rt)
    s4 = strategy4_尾盘预判(rt_d1, d1_zt, rt)
    s6 = strategy6_龙回头(rt_d1, d1_zt)
    s7 = scan_charge_watch()
    s8 = scan_prev_day_setup()
    try:
        from weak_turn import scan_weak_turn
        s_weak = scan_weak_turn()
    except (ImportError, OSError, ValueError, TypeError, KeyError, AttributeError) as e:
        s_weak = []
        print(f'  ⚠️ weak_turn 失败: {type(e).__name__}: {e}')
        record_issue('weak_turn', 'exception', f'{type(e).__name__}: {e}')

    # --- s10 龙虎榜异动 Rumor Scanner (lessons #52) ---
    s10 = scan_dragon_tiger(date_str)

    # --- s11 提前埋伏 影子版 (lessons #59): 与 s8/s9 同票时让位, 不占仓位/不推送/不进权重 ---
    s11_give_way = {r.get('code') for r in (s8 or [])} | {r.get('code') for r in (s_weak or [])}
    s11 = scan_pre_ambush(date_str, dedupe_codes=s11_give_way, zt_list=zt)

    # --- 🔥 妖股榜: 全市场主板 · 多头刚启动 (纯展示, spec docs/SPEC-全市场主板-多头刚启动榜.md) ---
    # 不进 counts/仓位/推送/权重/回测归档; 失败只 warning, 不阻塞主流程
    hot_boards = scan_hot_boards(date_str)

    # --- 三层记忆加权: 按策略推荐持有期读 weights (lessons #52) ---
    # weights.json 结构: {s1: {phase: {1: {win_rate,weight,...}, 3: {...}, 5: {...}}}, ...}
    # STRATEGY_HOLD 由 strategy_manifest.json 派生; 变量绑定显式 dict (s9 对应 s_weak)
    strategy_vars = {
        's1': s1, 's2': s2, 's3': s3, 's4': s4, 's5': s5,
        's6': s6, 's7': s7, 's8': s8, 's9': s_weak, 's10': s10, 's11': s11,
    }
    assert set(strategy_vars) == set(CANON_SHORTS), '策略变量与 manifest short 集合不一致'

    # --- 📊 落盘数据驱动新策略榜 (席位接力/筹码集中+基本面/解禁·排雷风险) ---
    # 复用 hot_boards/fusion 先例: 纯展示, 不进 counts/权重/回测/推送, 零破坏主链。
    # 依赖 .cache/datasets/ 落盘数据; 缺数据/异常只影响本榜, 主流程不受牵连。
    _cand = sorted({it['code'] for lst in strategy_vars.values()
                    for it in (lst or []) if isinstance(it, dict) and it.get('code')})
    try:
        import newstrats
        newstrat_boards = newstrats.build_boards(_cand, date_str) if _cand else {'asof': date_str, 'status': 'no_candidates'}
    except Exception as e:
        log.warning(f'  ⚠️ 新策略榜跳过 (落盘数据/模块不可用): {type(e).__name__}: {e}')
        newstrat_boards = {'asof': date_str, 'status': 'unavailable'}
    # --- 🎯 阶段自适应策略引擎 (落盘×通达信×钧哥5阶段门控): 否决/买入/观察三档 ---
    # 影子层: 只输出, 不改 s1~s11 counts/权重/推送/回测。缺数据/异常只影响本层。
    # 2026-12-28: J_S1 候选池优先取 T 日龙虎榜净买>0（lhb_store），无数据才回退 s1~s11 并集。
    try:
        from strategies import engine as _engine
        import lhb_store as _lhb_store
        _legacy_cand = _cand
        try:
            _lhb_codes = _lhb_store.positive_codes(date_str)
        except Exception:
            _lhb_codes = None
        if _lhb_codes is not None:
            _engine_cand, _engine_cand_source = _lhb_codes, 'lhb_net_positive'
        else:
            _engine_cand, _engine_cand_source = _legacy_cand, 'legacy_s1_s11_union'
        _phase = sent.get('phase') if isinstance(sent, dict) else None
        strategy_engine = _engine.run(_engine_cand, date_str, phase=_phase,
                                      candidate_source=_engine_cand_source) if _engine_cand else {
            'asof': date_str, 'status': 'no_candidates', 'candidate_source': _engine_cand_source}
        # 补股票名称: 通达信 .day 不可用时用 _ZT_META / 腾讯实时兜底 / 龙虎榜名称
        if isinstance(strategy_engine, dict):
            _name_map = {}
            try:
                _lhb_names = _lhb_store.names_on(date_str) or {}
            except Exception:
                _lhb_names = {}
            for _z in zt:
                _name_map[str(_z.get('代码','')).strip()] = _z.get('名称','')
            for _short in CANON_SHORTS:
                for _c in (strategy_vars.get(_short) or []):
                    _code = str(_c.get('code','')).strip()
                    if _code and _c.get('name'):
                        _name_map[_code] = _c['name']
            for _tier_key in ('buy','watch','veto'):
                for _item in strategy_engine.get(_tier_key, []) or []:
                    if not _item.get('name'):
                        _code = str(_item.get('code','')).strip()
                        _item['name'] = _name_map.get(_code, '') or _lhb_names.get(_code, '')
    except Exception as e:
        log.warning(f'  ⚠️ 策略引擎跳过 (落盘/通达信不可用): {type(e).__name__}: {e}')
        strategy_engine = {'asof': date_str, 'status': 'unavailable'}
    mapping = [(short, strategy_vars[short]) for short in CANON_SHORTS]

    # 🎯 首板追高门槛 (20 个交易日涨幅 ≤15%) + 💹 20/60 日涨幅与高涨幅风险标记
    #    必须在权重截断/冰点清空/输出上限之前: 门槛是硬筛选, counts 与页面看到的一致
    ret_ctx = attach_price_returns(strategy_vars)

    weights = load_strategy_weights()
    if weights:
        phase = sent.get('phase', '')
        for short, lst in mapping:
            if BY_SHORT[short].get('shadow'): continue   # 影子策略不进权重截断 (lessons #59)
            hold = STRATEGY_HOLD.get(short, 1)
            phase_data = weights.get(short, {}).get(phase, {})
            hold_data = phase_data.get(hold, phase_data.get(1, {}))  # 没有推荐持有期则读 D+1
            w = hold_data.get('weight', 0.5)
            samples = hold_data.get('samples', 0)
            wr = hold_data.get('win_rate')
            # 熔断: 该持有期 ≥ WEIGHT_MIN_SAMPLES 样本且胜率 0% → 这个策略在当前 phase 输出 0 只
            # (样本不足时不清零: 3 个样本全亏就清空整个策略属噪声驱动, lessons #79)
            if samples >= WEIGHT_MIN_SAMPLES and wr is not None and wr == 0 and lst:
                print(f'  🧠🧠 三层记忆熔断: {short} D+{hold} [{phase}] 胜率 0% (n={samples}) → 清零')
                lst.clear()
            # 权重截断: w=0 → top1, w<0.3 → top2
            elif w == 0 and lst:
                del lst[1:]
                print(f'  🧠 三层记忆: {short} D+{hold} [{phase}] w=0 → 截断 top1')
            elif w < 0.3 and len(lst) > 2:
                del lst[2:]
                print(f'  🧠 三层记忆: {short} D+{hold} [{phase}] w={w} → 截断 top2')

    # Part B-1: 冰点期强制清空所有策略候选 — 铁律要求冰点 0 仓, 任何策略都不输出 (lessons #63/#64)
    # 清空范围 = mapping 全部 11 个短码, 含影子 s11; 不区分 shadow (影子跳过只在权重截断段, lessons #64)
    if sent.get('strategies_on') is False:
        for short, lst in mapping:
            lst.clear()
        print(f'  ❄️ 冰点期 ({sent["blow_up_rate"]}% 炸板) → 11 策略全部清空, 严格 0 仓')

    # Part B-1.5: 每策略输出上限 5 只 (用户要求: 卡片太多看不过来; 不改任何筛选门槛)
    # 必须在冰点清空/权重截断之后: 只删尾部 → 与已有分档截断取更严者 (lessons #63/#64)
    truncated = cap_strategy_output(mapping)

    # Part B-1.6: 选股阶段可成交性预判 (台账 #30 选股侧 / 任务单 T5):
    #    D 收盘距涨停价 <0.5% → 标记「次日高风险买不进」. 只标记不删票 (删票改策略口径, 需单独评审),
    #    不改排序/权重/仓位/推送; 复用 ret_ctx['rt'] 不新增请求 (回测侧 no_fill 闸门不重复做)
    no_fill_block = attach_no_fill_precheck(strategy_vars, rt_map=ret_ctx['rt'])

    # Part B-2: T+1 风险闸门 (SPEC-T1-risk-gate-v1.md §10): 个股级标红 + 推送剔除
    # 策略级熔断已停用 (归档桶 n=0); 不删票, t1_danger 只用于 push_notify 跳过
    t1_block, t1_danger_codes = apply_t1_risk(strategy_vars, sent, date_str, zt_list=zt,
                                              rt_map=ret_ctx['rt'])

    # 5. 打印 (顺序 = manifest console_order, icon/title/cols 来自 manifest)
    for short in CONSOLE_ORDER:
        cfg = BY_SHORT[short]['console']
        print_strategy(BY_SHORT[short]['order'], cfg['icon'], cfg['title'], strategy_vars[short],
                       [tuple(c) for c in cfg['cols']])
        if short == 's11' and s11:
            print("  🕳️ 影子·观察期 → 只出名单/分数, 不占仓位 · 不推送 · 不进权重")
    
    # 6. 仓位分配 (铁律3: 单票≤6%, 总仓随情绪闸门)
    pos_info = _calc_position(sent, s1, s3, s5)
    # 🧪 观察模式: sentiment 显式声明不可下单, 下游不得把它当仓位建议
    sent['trading_status'] = pos_info['trading_status']
    sent['trading_status_note'] = pos_info['observe_reason']
    sent['executable'] = pos_info['executable']
    sent['position_pct'] = pos_info['total_pos_pct']
    sent['position_phase_target'] = pos_info.get('pos_phase_target', 0)
    # 💹 60 日涨幅 >80% 的票: 建议仓位在单票基准上折半 (只改展示字段, 不改总仓计算)
    attach_suggest_pos(strategy_vars, pos_info)
    counts = [len(strategy_vars[short]) for short in CANON_SHORTS]
    print_summary(sent, counts, pos_info)
    
    # 7. 保存
    # 7.1 数据新鲜度报告
    qs_all_for_report = []
    try:
        qs_raw_url = (f'https://push2ex.eastmoney.com/getTopicQSPool?ut=7eea3edcaed734bea9cbfc24409ed989'
                      f'&dpt=wz.ztzt&Pageindex=0&pagesize=500&sort=zdp%3Adesc&date={date_str}')
        qs_all_for_report = json.loads(http_get(qs_raw_url) or '{}').get('data',{}).get('pool',[])
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
        record_issue('freshness', 'qspool_report', f'{type(e).__name__}: {e}')
    freshness = build_data_freshness(
        date_str, zt, qs_all=qs_all_for_report,
        rt_total=len(rt)+len(rt_d1), zbd_count=zbd_count,
        phase=sent.get('phase','未知'),
        zb_count=sent.get('zb_pool_count', 0), zb_degraded=sent.get('degraded', False),
        zt_sent_count=sent.get('limit_up_count'), gate=zt_meta,
    )
    print(f"\n  📊 数据健康度: {freshness['data_health']}")
    for s in freshness['sources']:
        print(f"    · {s['name']}: {s['count']} 条 | {s['field_coverage']}")

    # 7.2 ③ 尾盘时间窗: 14:45 预判版 (不归档/不进回测) + 15:05 确认差异
    # 旧 run_all_result.json 必须在覆盖前读, 15:05 之后靠它继承当日预判名单
    out_dir = os.path.dirname(os.path.abspath(__file__))
    out_file = os.path.join(out_dir, 'run_all_result.json')
    prev_result = None
    if os.path.exists(out_file):
        try:
            with open(out_file, encoding='utf-8') as f:
                prev_result = json.load(f)
        except (OSError, ValueError) as e:
            log.warning(f'  ⚠️ 读取上一份结果失败 (s3 预判继承跳过): {type(e).__name__}: {e}')
    s3_preview = build_s3_preview(zt, s3, date_str, prev_result=prev_result,
                                  strategies_on=sent.get('strategies_on', True))
    if s3_preview['status'] == 'preview':
        print(f"  🕒 s3 14:45 预判版: {len(s3_preview['rows'])} 只 "
              f"(参考挂单区间, 仅参考不作成交指令; 实际买入 = D+1 开盘; 15:05 出确认版)")
    elif s3_preview['status'] == 'confirmed':
        _d = s3_preview['diff'] or {}
        print(f"  🕒 s3 确认版: 14:45 预判 {len(s3_preview['rows'])} 只 → "
              f"新增 {len(_d.get('added') or [])} / 落空 {len(_d.get('removed') or [])} / "
              f"变化 {len(_d.get('changed') or [])}")

    # 输出 JSON: 策略 key 由 manifest 派生, 保持 10 个 key 及顺序
    # 💥 账户回撤硬规则: 命中 → 停推 + 仓位恒 0; 数据缺失 → unknown (不拦, 不按 0 猜)
    acc_dd = account_drawdown_guard()
    if acc_dd['status'] == 'breached':
        print(f"\n  💥 账户回撤硬规则触发: {acc_dd['action']}")
    elif acc_dd['status'] == 'unknown':
        print(f"\n  ℹ️ 账户回撤规则未生效: {acc_dd['action']}")
    else:
        print(f"\n  🛡️ 账户回撤: {acc_dd['action']}")

    # 🐉 AI 辅助择龙: 同题材 >=3 只涨停时做「容量 / 浮筹 / 控盘」三维打分 (纯展示, 不进策略链)
    theme_dragon = {'date': date_str, 'themes': [], 'basis': ''}
    try:
        from strategies import dragon_select as _ds
        theme_dragon = _ds.build(zt, kline_fn=lambda c: fetch_sina_kline(c, 250), date=date_str)
        _th = theme_dragon.get('themes') or []
        if _th:
            _m0 = _th[0]['members'][0]
            print(f"  🐉 择龙: {len(_th)} 个题材 · 首推【{_th[0]['theme']}】{_th[0]['zt_count']}只涨停 "
                  f"{_th[0]['level']} → {_m0['role']} {_m0['code']}{_m0['name']} 总分 {_m0['total']}")
        else:
            print('  🐉 择龙: 今日无 >=3 只共振的题材 (孤板/小共振不做题材内比较)')
    except (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError, AttributeError) as _e:
        record_issue('theme_dragon', 'build', f'{type(_e).__name__}: {_e}')
        print(f'  ⚠️ 择龙模块失败: {type(_e).__name__}: {_e} (不影响主链)')

    # 择龙结果展开成 code→打分 lookup: 融进买入清单/竞价池卡片, 不单独占板块
    _dragon_map = dict(theme_dragon.get('scores') or {})
    if not _dragon_map:      # 兼容旧结构: 从 members 兜底
        for _t in (theme_dragon.get('themes') or []):
            for _m in (_t.get('members') or []):
                _dragon_map[str(_m.get('code'))] = {
                    'role': _m.get('role'), 'total': _m.get('total'),
                    'capacity': (_m.get('capacity') or {}).get('score'),
                    'chip': (_m.get('chip') or {}).get('score'),
                    'control': (_m.get('control') or {}).get('score'),
                    'theme': _t.get('theme'), 'zt_count': _t.get('zt_count'),
                    'level': _t.get('level'), 'target_height': _t.get('target_height'),
                    'exit_rule': _t.get('exit_rule'),
                }

    def _attach_dragon(rows):
        for _r in (rows or []):
            _d = _dragon_map.get(str(_r.get('code') or ''))
            if _d:
                _r['dragon'] = _d

    out = {'date': date_str, 'time': now, 'status': 'ok', 'sentiment': sent,
           # 🌡️ 今日环境 (页面「今日环境」区块的唯一数据源; 只读展示, 不产生买卖建议)
           'env': {
               'phase': sent.get('phase'),
               'blow_up_true_rate': sent.get('blow_up_true_rate'),
               'max_board': sent.get('max_board'),
               'zt_count': sent.get('limit_up_count'),
               # 炸板三个数必须能互相验算: 合计 = 池内 A + 池外新增 B,
               # 真实炸板率 = 合计 / (涨停 + 池外新增) → 页面显示「炸板 47（池内 30 + 池外 17）」
               **build_env_zb(sent),
               'dt_count': sent.get('dt_count'),          # 跌停家数: 当前数据源不采集 → None
               'zt_heat': build_zt_heat(today_count=sent.get('limit_up_count'),
                                        date_str=date_str),
               'observe_only': True,
           },
           'blow_up_detail': {
               'zt_count': sent.get('limit_up_count'),
               'zt_zbc_count': sent.get('blow_up_count'),
               'zb_count': sent.get('zb_pool_count'),
               'zb_new_count': sent.get('zb_new_count'),
               'rate_new': sent.get('blow_up_true_rate'),
               'rate_old': sent.get('blow_up_rate_old'),
               'degraded': sent.get('degraded'),
               'degraded_reason': sent.get('degraded_reason'),
               'source': sent.get('blow_up_basis'),
               'qdate': sent.get('zb_qdate'),
               'rate_caliber': sent.get('rate_caliber'),
               'phase_version': sent.get('phase_version'),
               'max_board': sent.get('max_board'),
               'max_board_ok': sent.get('max_board_ok'),
           },
           'sector': sb, 'data_freshness': freshness,
           # 🐉 AI 辅助择龙: 新题材内 容量/浮筹/控盘 三维打分 + 动量衰竭止盈 (纯展示)
           'theme_dragon': theme_dragon,
           # 今日妖股榜: 纯展示榜单, 不是策略 → 不进 counts/权重/归档
           'hot_boards': hot_boards,
           # 📊 落盘数据驱动新策略榜: 席位接力/筹码集中+基本面/解禁·排雷风险 (纯展示, 不进主链)
           'newstrats': newstrat_boards,
           # 🎯 阶段自适应策略引擎: 落盘×通达信×5阶段门控 → 否决/买入/观察三档 (影子层, 不进主链)
           'strategy_engine': strategy_engine,
           # 🛡️ T+1 风险闸门: 个股危险标记 + 策略级熔断 (不改选股, 只拦推送)
           't1_risk': t1_block,
           # 🎯 首板追高 / 💹 高涨幅风险: 门槛计数 + 口径 (审计用, 页面按条渲染 r20/r60)
           'return_gates': {
               'r20': {'limit_pct': RET20_LIMIT, 'strategies': list(RET20_STRATEGIES),
                       'basis': '20 个交易日涨幅 = 现价 ÷ 20 个交易日前收盘 - 1',
                       'counts': ret_ctx['gate']},
               'r60': {'limit_pct': RET60_RISK, 'position_divisor': RET60_POS_DIVISOR,
                       'codes': ret_ctx['r60_codes']},
               # 20 日涨幅巨大 ≥80%: 与 r60 同一折半逻辑, 两条同时命中只折一次
               'r20_extreme': {'limit_pct': RET20_RISK, 'position_divisor': RET60_POS_DIVISOR,
                               'codes': ret_ctx.get('r20_risk_codes') or []},
           },
           # 🕒 s3 尾盘时间窗: 预判版只在这里, 不写归档不进回测
           's3_preview_1445': s3_preview,
           # 💥 账户回撤硬规则 (RULES['账户回撤']): 只读 state/account.json, 不改选股
           'account_dd': acc_dd,
           # 🚦 大盘情绪总闸 (最高优先级): 炸板率/连板/亏钱效应 → halt/reduce/open + 主线门槛
           'market_gate': gate,
           # 🚫 选股阶段可成交性预判 (台账 #30 选股侧): 距涨停价 <0.5% 标记, 只标记不删票
           'no_fill_precheck': no_fill_block,
           # 运行期异常可观测记录 (P1-3): record_issue() 收集, 上限 RUNTIME_ISSUES_MAX
           'runtime_issues': list(RUNTIME_ISSUES)}
    # 7.5 enrich: 给所有候选补 buy_reason + sell_plan (lessons #64)
    #    不改选股逻辑, 只给现有 output 追加字段
    _phase_now = sent.get('phase') or '未知'
    # 7.4 价位兜底: 不在今日涨停池的候选 (s2/s4/s6/s9 的 D-1 池票、s10 龙虎榜) 在 zt_meta 里查不到收盘价,
    #     批量补一次腾讯实时价, 只给 price_plan 换算用; 取不到就 None (不猜、不拿换手率当价格)
    _need_px = []
    for short in CANON_SHORTS:
        for c in (strategy_vars.get(short) or []):
            code = str(c.get('code', '')).strip()
            if not code:
                continue
            if float((_ZT_META.get(code) or {}).get('最新价') or 0) <= 0:
                _need_px.append(code)
    _px_map = {}
    if _need_px:
        try:
            _rt = fetch_realtime(sorted(set(_need_px))) or {}
            for code, row in _rt.items():
                p = row.get('price')
                if p:
                    _px_map[code] = float(p)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as _e:
            print(f'  ⚠️ 价位兜底取价失败: {type(_e).__name__}: {_e} (price_plan 记 None)')
            record_issue('px_fallback', 'fetch_realtime', f'{type(_e).__name__}: {_e}')
        print(f'  💰 价位兜底: 需补 {len(set(_need_px))} 只 → 取到 {len(_px_map)} 只 (腾讯实时)')
    # 7.45 个股波动 ATR14: 每票自己的目标/止损/持有周期都从它推 (lessons #84)
    #      日 K 走新浪 (与 r20/r60 同源, 有 1h 缓存); 缺失的票不猜, 退回连板档位并在字段里标 lb_bucket
    _atr_map, _atr_fail, _atr_err = {}, 0, 0
    _today_ymd = time.strftime('%Y-%m-%d')
    for code in sorted({str(c.get('code', '')).strip()
                        for short in CANON_SHORTS
                        for c in (strategy_vars.get(short) or [])} - {''}):
        try:
            _bars = fetch_sina_kline(code, RET_KLINE_BARS)
            _p = _px_map.get(code) or float((_ZT_META.get(code) or {}).get('最新价') or 0)
            _a = atr_pct_from_bars(_bars, today=_today_ymd, price=_p or None)
            if _a:
                _atr_map[code] = _a
            else:
                _atr_fail += 1
        except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as _e:
            _atr_err += 1
            record_issue('atr', 'fetch', f'{code}:{type(_e).__name__}: {_e}')
            if _atr_err <= 2:
                print(f'  ⚠️ ATR 取数失败 {code}: {type(_e).__name__}: {_e}')
    print(f'  🌊 个股波动 ATR14: {len(_atr_map)} 只有效 / {_atr_fail} 只K线不足 / {_atr_err} 只取数失败'
          f' (缺失 → 退回连板档位, 不猜)')
    for short in CANON_SHORTS:
        for c in (strategy_vars.get(short) or []):
            _enrich_candidate(c, short, _phase_now, zt_meta=_ZT_META,
                              sector_counts=_SECTOR_ZT_COUNT, px_map=_px_map,
                              atr_pct=_atr_map.get(str(c.get('code', '')).strip()))

    # 7.55 下行风险快照: 解析最新 backtest_out/hb_*.md 的策略级 合法T+1 统计,
    #      只读挂到每条候选 row['downside'] + 输出 downside_risk; 不改选股/排序/仓位/推送
    _down_block = risk_metrics.attach_downside_risk(strategy_vars)
    out['downside_risk'] = _down_block
    if _down_block.get('status') == 'ok':
        _syn = _down_block.get('synthetic') or {}
        print(f"  📉 下行风险快照: {_down_block['source']} "
              f"(合成 n={_syn.get('n')} 跌破-7%={_syn.get('down7_pct')}% 跌停={_syn.get('limit_down_pct')}% "
              f"· 覆盖 {_down_block['attached']} 条候选)")
    else:
        print(f"  📉 下行风险快照: {_down_block.get('note')}")

    # 7.6 公告利空扫描 (默认关; BANBAN_ANN_RISK=1 触发) —— 只打标记, 不删票/不排序
    #     覆盖: 减持 / 解禁 / 业绩预警 / 监管问询 / 立案调查 (announcements.py)
    #     默认关的理由: 每只候选一条 HTTP, 接口稳定性未经过长周期验证; 开启后失败也
    #     只写 news_status=unknown, 不把「取不到」当「没利空」
    if os.environ.get('BANBAN_ANN_RISK') == '1':
        try:
            from announcements import attach_news_risk
            _rows = [c for short in ('s1', 's3', 's5') for c in (strategy_vars.get(short) or [])]
            _n = attach_news_risk(_rows, days=7)
            print(f'  📰 公告利空扫描: {len(_rows)} 只候选, {_n} 只命中风险标签'
                  f' (打标记不下架, 见 announcements.RISK_TAGS)')
        except (ImportError, OSError, ValueError, TypeError, KeyError, AttributeError) as _e:
            print(f'  📰 公告利空扫描失败: {type(_e).__name__}: {_e} (不影响主流程)')
            record_issue('announcements', 'risk_scan', f'{type(_e).__name__}: {_e}')

    for short, key in zip(CANON_SHORTS, STRATEGY_JSON_KEYS):
        out[key] = strategy_vars[short]
    # 前端标注: 被每策略上限截断过的策略 (before/after/limit); counts 与列表长度同源
    out['strategy_truncation'] = truncated
    out['counts'] = {key: len(strategy_vars[short])
                     for short, key in zip(CANON_SHORTS, STRATEGY_JSON_KEYS)}
    out['strategy_weights_used'] = weights if weights else None
    # 🔗 融合榜: 只读视图 (不进 counts/权重/回测), 统计口径见 build_fusion docstring
    fusion = build_fusion(strategy_vars, weights, sent.get('phase', ''))
    out['fusion'] = fusion
    if fusion['rows']:
        _top = ' / '.join(f"#{r['rank']} {r['code']}{r['name']}({r['hits']}hit)" for r in fusion['rows'])
        print(f"\n  🔗 融合榜 top{fusion['top_n']} (score×weight+共识): {_top}")
    else:
        print(f"\n  🔗 融合榜: 今日无候选 (各策略均空)")

    # 🎯 明日作战计划: 竞价池 / 冲二板池 / 低波动池 / 大盘情景 (条件清单, 不是荐股)
    # s5 漏斗要判"60日涨幅≤50%", 但 2 板票常常不在任何策略候选里 → 这些票的 r60 必须现算,
    # 否则漏斗最后一步拿不到数值 (lessons #86: 不能拿 >80% 名单冒充 50% 门槛)
    _r60_map = dict((ret_ctx.get('r60_map') or {}) if isinstance(ret_ctx, dict) else {})

    def _fz(v, d=0.0):
        try:
            return float(v)
        except (TypeError, ValueError):
            return d
    for _z in zt:
        _c = str(_z.get('代码') or '')
        if not _c or _c in _r60_map:
            continue
        if int(_fz(_z.get('连板数'), 1)) < 2:
            continue
        _q = rt.get(_c) or {}
        _px = _q.get('price') or _fz(_z.get('最新价')) or 0
        if not _px or _px <= 0:
            continue
        try:
            _closes = _hot_closes(fetch_sina_kline(_c, RET_KLINE_BARS), _px, _today_ymd)
            _r60_map[_c] = price_return(_closes, 60)
        except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as _e:
            record_issue('r60', 'kline', f'{_c}:{type(_e).__name__}: {_e}')
            _r60_map[_c] = None
    tomorrow = build_tomorrow_plan(
        zt, rt, sent, strategy_vars, atr_map=_atr_map,
        atr_fn=lambda _c, _p: atr_pct_from_bars(
            fetch_sina_kline(_c, RET_KLINE_BARS), today=_today_ymd, price=_p),
        r60_codes=(ret_ctx.get('r60_codes') or []) if isinstance(ret_ctx, dict) else None,
        r60_map=_r60_map)
    out['tomorrow_plan'] = tomorrow
    for _k in ('auction_pool', 'second_board_pool', 'low_vol_pool'):
        _attach_dragon(tomorrow.get(_k))
    if tomorrow['auction_pool'] or tomorrow['second_board_pool'] or tomorrow['low_vol_pool']:
        _au = ' / '.join(f"{r['code']}{r['name']}" for r in tomorrow['auction_pool'][:5])
        print(f"\n  🎯 明日作战 ({tomorrow['stance']}, 仓位≤{tomorrow['pos_cap_pct']}%)")
        print(f"     竞价池 {len(tomorrow['auction_pool'])} 只: {_au or '—'}")
        print(f"     冲二板 {len(tomorrow['second_board_pool'])} 只 / 低波动 {len(tomorrow['low_vol_pool'])} 只")
    else:
        print("\n  🎯 明日作战: 今日无符合条件标的 (空仓也是操作)")

    # 📌 每日买入清单 (1~5 只 · 六维理由 · 1~15 天目标 5%~40%)
    _pick_codes = []
    for _short in CANON_SHORTS:
        for _r in (strategy_vars.get(_short) or []):
            if isinstance(_r, dict) and _r.get('code'):
                _c = str(_r['code'])
                if _c not in _pick_codes:
                    _pick_codes.append(_c)
    _fund_map, _ind_pe, _risk_map = {}, {}, {}
    # 不在涨停池的候选 (s2/s4/s6/s9/融合票) 没有实时价 → 补一批腾讯行情, 否则换手/差价全空
    _miss = [c for c in _pick_codes if c not in rt]
    if _miss:
        try:
            rt.update(fetch_realtime(_miss))
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as _e:
            print(f"  ⚠️ 候选补实时价失败: {type(_e).__name__}: {_e}")
            record_issue('daily_picks', 'rt_fetch', f'{type(_e).__name__}: {_e}')
    if _pick_codes:
        try:
            _fund_map = fetch_fundamentals(_pick_codes)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as _e:
            print(f"  ⚠️ 基本面取数失败, 估值/质地按无数据处理: {type(_e).__name__}: {_e}")
            record_issue('daily_picks', 'fundamentals', f'{type(_e).__name__}: {_e}')
        try:
            _ind_pe = fetch_industry_pe()
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as _e:
            print(f"  ⚠️ 行业 PE 取数失败, 估值退回绝对值口径: {type(_e).__name__}: {_e}")
            record_issue('daily_picks', 'industry_pe', f'{type(_e).__name__}: {_e}')
        # 排雷: 公告标题 + 财务/交易硬指标 (百傲化学教训, lessons #89)
        try:
            _risk_map = risk_scan.scan(_pick_codes, funds=_fund_map, quotes=rt)
            _hard = [v for v in _risk_map.values() if v.get('level') == '高危']
            print(f"  🚫 排雷: {len(_hard)} 只高危被踢出清单"
                  + (f" ({', '.join(v['code'] + v['name'] for v in _hard[:6])})" if _hard else ''))
        except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, RuntimeError) as _e:
            print(f"  ⚠️ 排雷取数失败, 本轮清单不含风险筛查结论: {type(_e).__name__}: {_e}")
            record_issue('daily_picks', 'risk_scan', f'{type(_e).__name__}: {_e}')
    _sent_with_date = dict(sent)
    _sent_with_date['date'] = date_str
    # 🔥 连亏熔断: 连亏 3 笔 → 仓位 ×0.5; 5 笔 → 暂停开新仓 (数据缺失 = unknown, 不拦不猜)
    _loss_guard = consecutive_loss_guard()
    if acc_dd.get('status') == 'breached':
        _loss_guard = dict(_loss_guard)
        _loss_guard['position_factor'] = 0.0
        _loss_guard['account_breached'] = True
        _loss_guard['action'] = (f"{_loss_guard['action']} + 账户回撤熔断 "
                                 f"({acc_dd.get('drawdown_pct')}%): 停止开新仓, 只处理持仓")
    print(f"\n  🔥 连亏熔断: {_loss_guard['action']}")
    daily = build_daily_picks(
        zt, rt, _sent_with_date, strategy_vars, fusion=fusion, atr_map=_atr_map,
        fund_map=_fund_map, ind_pe=_ind_pe, risk_map=_risk_map,
        kline_fn=lambda _c: fetch_sina_kline(_c, RET_KLINE_BARS), dragon_map=_dragon_map,
        gate=gate, loss_guard=_loss_guard, sector_counts_wide=_wide_counts)
    daily['loss_guard'] = _loss_guard
    out['loss_streak'] = _loss_guard
    # 🧾 信号日志落盘 (复盘归因): 每条信号一行, 含 策略 / 情绪分 / 主线分 / 总开关 / 仓位
    if daily.get('rows'):
        try:
            _log_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs')
            os.makedirs(_log_dir, exist_ok=True)
            with open(os.path.join(_log_dir, 'signal_log.jsonl'), 'a', encoding='utf-8') as _lf2:
                for _r in daily['rows']:
                    _s = _r.get('signal') or {}
                    _lf2.write(json.dumps({
                        'date': date_str, 'time': now, 'code': _r['code'], 'name': _r['name'],
                        'industry': _r.get('industry'), 'rank': _r.get('rank'),
                        'strategies': _s.get('strategies'), 'total_score': _s.get('total_score'),
                        'sentiment_score': _s.get('sentiment_score'),
                        'mainline_score': _s.get('mainline_score'),
                        'mainline_zt': _s.get('mainline_zt'),
                        'gate': _s.get('gate'), 'phase': _s.get('phase'),
                        'pos_pct': _r.get('risk_parity_pos_pct'),
                        'stop_pct': _r.get('stop_pct'),
                        'time_stop_days': ((_r.get('exit_plan') or {}).get('time_stop_days')),
                    }, ensure_ascii=False) + '\n')
            print(f"  🧾 信号日志: +{len(daily['rows'])} 行 → logs/signal_log.jsonl "
                  f"(策略/情绪分/主线分, 供复盘归因)")
        except (OSError, TypeError, ValueError) as _e:
            print(f"  ⚠️ 信号日志写入失败: {type(_e).__name__}: {_e}")
            record_issue('signal_log', 'write', f'{type(_e).__name__}: {_e}')
    out['daily_picks'] = daily
    _attach_dragon(daily.get('rows'))
    # 🕘 盘前速览 (9:15~9:25): 隔夜外围 / 昨日涨停溢价 / 解禁问询名单 / 仓位上限
    _pre = build_premarket_check(gate, sent, daily)
    out['premarket'] = _pre
    print("\n  🕘 盘前速览 (9:15~9:25, 只看这三件事)")
    for _it in _pre['items']:
        print(f"     · {_it['key']}: {_it['note']}")
    # 📓 收盘交易日志 (三行: 情绪/买点/误杀) + 信号跟踪 (次日收益回填), 落 logs/ 不入库
    try:
        _track = track_signals(daily, date_str, quote_fn=fetch_realtime)
        _jp = write_journal(daily, gate, sent, date_str, track=_track, hot_boards=hot_boards,
                            premarket=_pre)
        if _jp:
            print(f"  📓 交易日志: logs/{os.path.basename(_jp)} "
                  f"(回填 {_track['filled']} 条 / 新记 {_track['appended']} 条 / "
                  f"待回填 {_track['pending']} 条)")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as _e:
        print(f"  ⚠️ 交易日志生成失败: {type(_e).__name__}: {_e}")
        record_issue('journal', 'build', f'{type(_e).__name__}: {_e}')
    if daily['rows']:
        print(f"\n  📌 每日买入清单 {daily['picked']}/{daily['scored_total']} 只 "
              f"(早盘 {WINDOW_A[0]}-{WINDOW_A[1]} / 尾盘 {WINDOW_B[0]}-{WINDOW_B[1]})")
        for _r in daily['rows']:
            _pl = _r.get('plan') or {}
            print(f"     #{_r['rank']} {_r['code']}{_r['name']} {_r['industry']} "
                  f"现价 {_r['ref_price']} · 持有 {_pl.get('hold_days')} 日 · "
                  f"目标 +{_pl.get('target_pct')}% ({_pl.get('target_price')}) · "
                  f"止损 -{_pl.get('stop_pct')}% ({_pl.get('stop_price')}) · "
                  f"仓位≤{_r.get('risk_parity_pos_pct')}%"
                  + (f" · 🐉{_r['dragon']['role']} {_r['dragon']['total']}" if _r.get('dragon') else '')
                  + (f" · 🧑‍⚖️{_r['committee']['yes']}/10" if _r.get('committee') else ''))
    else:
        print("\n  📌 每日买入清单: 今日无候选")
    with open(out_file,'w',encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=2, default=str)
    print(f"\n  ✅ 结果已保存: {out_file}")

    # 8. 推送 (可选, WEBHOOK_URL 环境变量 = 企业微信/飞书机器人 Webhook)
    #    停推观察 = manifest push_status=observe: 照常出票/展示, 只是不推送, 原因见 push_note
    _paused = [s for s in STRATS if s.get('push_status') == 'observe']
    if _paused:
        print("  ⏸ 停推观察 (原因见 manifest push_note, 代码保留): "
              + ' / '.join(f"{s['tag']}{s['name']}" for s in _paused))
    push_notify(out, sent, sb)

def push_notify(out, sent, sb):
    """企业微信/飞书机器人 Webhook 推送. 失败静默 (不影响主流程).
    设置: export BANBAN_WEBHOOK='https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxx'"""
    import urllib.request, urllib.error
    webhook = os.environ.get('BANBAN_WEBHOOK') or os.environ.get('WEBHOOK_URL')
    if not webhook:
        print("  📡 推送跳过 (未设置 BANBAN_WEBHOOK 环境变量)")
        return
    if not PUSH_KEYS:
        print("  🧪 观察模式: 11 策略 push 全 false → 今日不推送 (只发布看板)")
        return
    acc = (out or {}).get('account_dd') or {}
    if acc.get('breached'):
        print(f"  💥 账户回撤硬规则: {acc.get('action')} → 今日不推送")
        return
    try:
        date = out['date']
        phase = sent['phase']
        advice = sent['advice']
        on = sent['strategies_on']
        # 构建 markdown (炸板率主用真实值, 池内旧值括号参考)
        _true_rate = sent.get('blow_up_true_rate')
        _pool_txt = f"（池内 {sent.get('blow_up_rate')}%）" if sent.get('blow_up_rate') is not None else ''
        lines = [f"## 📈 打板系统 {date} 推送", f"**情绪**: {phase} ({'追板✅启用' if on else '追板❌暂停'})", f"**炸板率**: {_true_rate}%{_pool_txt} | **最高板**: {sent['max_lianban']}", f"**建议**: {advice}", ""]
        # 策略结果: 只推 manifest 里 push=true 的 (2026-12-17 起 = s3/s8;
        # s1/s5/s9/s10 T+1 负期望、s7 无收盘快照不可回测 → push=false + push_status=observe)
        _PUSH_LABELS = {'s1': '① 竞价追板', 's3': '③ 尾盘选票', 's5': '⑤ 2板接力',
                        's7': '⑦ 冲板预警', 's8': '⑧ T-1埋伏'}
        strat_names = [(BY_SHORT[short]['key'], _PUSH_LABELS.get(short, BY_SHORT[short]['name']), short)
                       for short in CANON_SHORTS if BY_SHORT[short].get('push')]
        # T+1 个股级闸门: t1_danger 不推 (策略级熔断已停用, 保留 circuit 字段仅作契约)
        for key, label, short in strat_names:
            arr_all = out.get(key, []) or []
            arr = [x for x in arr_all if not x.get('t1_danger')]
            _danger = len(arr_all) - len(arr)
            if arr:
                top = arr[:3]
                line = f"**{label}** ({len(arr)}只): " + ' / '.join(
                    f"{x.get('name','')}({x.get('code','')})" for x in top)
                if len(arr) > 3: line += f" ...等{len(arr)}只"
                if _danger: line += f" · 已剔除高危 {_danger} 只"
                lines.append(line)
            elif _danger:
                lines.append(f"**{label}**: 🚨 {_danger} 只全部高危·出货嫌疑 → 今日不推送")
        # 板块 watch
        if sb.get('hybk_stats'):
            watch_hybk = [h for h in sb['hybk_stats'] if h.get('watch')]
            if watch_hybk:
                lines.append("")
                lines.append("**🔥 关注板块**: " + ' / '.join(
                    f"{h['name']}({h['zt_count']}只)" for h in watch_hybk[:4]))
        lines.append("")
        lines.append(f"[查看线上完整结果](https://zhanluohu.github.io/banban-system/)")
        markdown = '\n'.join(lines)
        # 企业微信格式
        payload = {'msgtype': 'markdown', 'markdown': {'content': markdown}}
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        req = urllib.request.Request(webhook, data=data, headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=8) as r:
            resp = json.loads(r.read())
            if resp.get('errcode') == 0:
                print(f"  📡 推送成功 ({len(markdown)} chars)")
            else:
                print(f"  ⚠️ 推送返回异常: {resp}")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as e:
        print(f"  ⚠️ 推送失败: {type(e).__name__}: {str(e)[:60]} (不影响主流程)")
        record_issue('push', 'exception', f'{type(e).__name__}: {e}')

# ============================================================
# 🧾 策略注册表自检 (只读, 不跑策略/不发请求) — python3 run_all.py --check-registry
#    退出码: 0 = manifest 与各处一致, 1 = 有差异
# ============================================================

def _ast_parse(path):
    import ast
    with open(path, encoding='utf-8') as f:
        return ast.parse(f.read(), path)

def _ast_assign(scope, name):
    import ast
    if scope is None:
        return None
    for node in ast.walk(scope):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == name:
                    return node.value
    return None

def _scan_run_all():
    """读取本文件由 strategy_manifest.json 派生的运行期注册点 (不跑策略/不发请求)"""
    return {
        'hold': dict(STRATEGY_HOLD),
        'mapping': list(CANON_SHORTS),
        'counts': list(CANON_SHORTS),
        'ice': list(CANON_SHORTS),
        'json_keys': list(STRATEGY_JSON_KEYS),
        'console_order': list(CONSOLE_ORDER),
        'console': {s['short']: {'icon': s['console']['icon'],
                                 'title': s['console']['title'],
                                 'cols': [list(c) for c in s['console']['cols']]}
                    for s in STRATS},
        'labels': list(SUMMARY_LABELS),
        'push': list(PUSH_KEYS),
    }

def _scan_backtest(path):
    """backtest 已从 manifest 派生: 直接 import 读运行期值; 退回 AST 读字面量"""
    import ast
    try:
        import importlib
        root = os.path.dirname(os.path.abspath(path))
        if root not in sys.path:
            sys.path.insert(0, root)
        bt = importlib.import_module('backtest')
        return list(bt.STRATEGY_KEYS), dict(bt.STRATEGY_FULL)
    except (ImportError, OSError, ValueError, TypeError, KeyError, AttributeError) as e:
        record_issue('registry', 'backtest_import', f'{type(e).__name__}: {e}')
    tree = _ast_parse(path)
    keys = _ast_assign(tree, 'STRATEGY_KEYS')
    full = _ast_assign(tree, 'STRATEGY_FULL')
    keys = [ast.literal_eval(x) for x in keys.elts] if isinstance(keys, ast.List) else []
    full_map = {}
    if isinstance(full, ast.Dict):
        for k, v in zip(full.keys, full.values):
            full_map[ast.literal_eval(k)] = ast.literal_eval(v)
    return keys, full_map

def _scan_start_sh(path):
    import ast
    keys = labels = None
    with open(path, encoding='utf-8') as f:
        src = f.read()
    for line in src.splitlines():
        m = re.match(r'\s*keys\s*=\s*(\[.*\])\s*$', line)
        if m: keys = ast.literal_eval(m.group(1))
        m = re.match(r'\s*labels\s*=\s*(\[.*\])\s*$', line)
        if m: labels = ast.literal_eval(m.group(1))
    if keys is None and 'strategy_manifest.json' in src and 'console_order' in src:
        # start.sh 已改为 heredoc 读 manifest: 按同一文件解析出期望的 key/label
        with open(MANIFEST_FILE, encoding='utf-8') as f:
            mf = json.load(f)
        by = {s['short']: s for s in mf['strategies']}
        order = mf.get('console_order') or [s['short'] for s in sorted(mf['strategies'], key=lambda s: s['order'])]
        keys = [by[s]['key'] for s in order]
        labels = [by[s]['summary_label'] for s in order]
    return keys or [], labels or []

def _scan_index_html(path):
    with open(path, encoding='utf-8') as f:
        src = f.read()
    block = src.split('const STRATS = [', 1)[1].split('];', 1)[0]
    # 前端 STRATS 只留 key/live, 名称/说明/定位由 manifest 派生; 早期带 name/tip 的写法仍兼容读取
    pat = re.compile(r"\{key:'([^']+)'(?:,\s*name:'([^']+)',\s*tip:'[^']*')?"
                     r"(?:,\s*live:(true|false))?\}")
    return [{'key': m.group(1), 'name': m.group(2), 'live': m.group(3) == 'true'}
            for m in pat.finditer(block)]

def check_registry():
    """逐项比对 strategy_manifest.json 与各处注册点, 打印差异表"""
    root = os.path.dirname(os.path.abspath(__file__))
    rows = []   # (检查项, 是否一致, 差异说明)

    def add(name, ok, detail=''):
        rows.append((name, ok, detail))

    try:
        with open(MANIFEST_FILE, encoding='utf-8') as f:
            manifest = json.load(f)
    except (OSError, ValueError) as e:
        print(f'❌ 读取 strategy_manifest.json 失败: {e}')
        return 1

    ms = manifest.get('strategies') or []
    by_short = {s['short']: s for s in ms}
    by_key = {s['key']: s for s in ms}
    canon = sorted(ms, key=lambda s: s.get('order', 0))
    canon_shorts = [s['short'] for s in canon]
    canon_keys = [s['key'] for s in canon]
    canon_labels = [s.get('summary_label', '') for s in canon]
    canon_console = manifest.get('console_order') or canon_shorts
    front_expected = [s['key'] for s in sorted(ms, key=lambda s: s.get('front', {}).get('order', 0))]

    # 0. manifest 自身完整性
    problems = []
    if len(ms) != 11: problems.append(f'策略数 {len(ms)} != 11')
    for name, vals in (('short', [s['short'] for s in ms]), ('key', [s['key'] for s in ms]),
                       ('order', [s['order'] for s in ms]), ('front.order', [s['front']['order'] for s in ms]),
                       ('console_order', canon_console)):
        if len(set(vals)) != len(vals): problems.append(f'{name} 重复')
    if sorted(s['order'] for s in ms) != list(range(1, len(ms) + 1)):
        problems.append('order 不是 1..N 连续')
    if set(canon_console) != set(canon_shorts):
        problems.append('console_order 未覆盖全部 short')
    add('manifest 结构', not problems, '; '.join(problems))

    # 0.1 影子策略约束: shadow=true 的策略必须不推送 (s11 提前埋伏, lessons #59)
    shadow_shorts = [s['short'] for s in ms if s.get('shadow')]
    shadow_bad = [s['short'] for s in ms if s.get('shadow') and s.get('push')]
    add('影子策略约束', shadow_shorts == ['s11'] and not shadow_bad,
        f'期望 shadow=[s11] 且不推送 / 实际 shadow={shadow_shorts} 推送={shadow_bad}')

    # 1. RULES['策略'] (顺序 + tag/name/desc)
    rules = [(t, k, n, d) for t, k, n, d in RULES['策略']]
    ok = [k for _, k, _, _ in rules] == canon_keys
    detail = ''
    if not ok:
        detail = f'顺序 期望 {canon_keys} / 实际 {[k for _, k, _, _ in rules]}'
    diffs = []
    for tag, key, name, desc in rules:
        m = by_key.get(key)
        if not m: diffs.append(f'{key} 不在 manifest'); continue
        if (tag, name, desc) != (m['tag'], m['name'], m['desc']):
            diffs.append(f'{key} tag/name/desc 不一致')
    add("RULES['策略']", ok and not diffs, '; '.join(([detail] if detail else []) + diffs))

    src = _scan_run_all()

    # 2. STRATEGY_HOLD (集合 + 值, 不比较字典顺序)
    hd = []
    for short in canon_shorts:
        m = by_short[short]
        if src['hold'].get(short) != m['hold']:
            hd.append(f"{short} 期望 {m['hold']} / 实际 {src['hold'].get(short)}")
    add('STRATEGY_HOLD', not hd and set(src['hold']) == set(canon_shorts), '; '.join(hd))

    # 3. weights mapping 顺序
    add('weights mapping 顺序', src['mapping'] == canon_shorts,
        f"期望 {canon_shorts} / 实际 {src['mapping']}")

    # 4. 冰点降级元组顺序
    add('冰点降级元组顺序', src['ice'] == canon_shorts,
        f"期望 {canon_shorts} / 实际 {src['ice']}")

    # 5. print_strategy (按 console_order 比对顺序 + icon/title/cols)
    cdiff = []
    if src['console_order'] != canon_console:
        cdiff.append(f"顺序 期望 {canon_console} / 实际 {src['console_order']}")
    for short in canon_shorts:
        m, c = by_short[short], src['console'].get(short)
        if not c:
            cdiff.append(f'{short} 缺少 print_strategy'); continue
        if c['icon'] != m['console']['icon']:
            cdiff.append(f"{short} icon 期望 {m['console']['icon']} / 实际 {c['icon']}")
        if c['title'] != m['console']['title']:
            cdiff.append(f"{short} title 不一致")
        if c['cols'] != [list(x) for x in m['console']['cols']]:
            cdiff.append(f"{short} cols 不一致")
    add('print_strategy (icon/title/cols)', not cdiff, '; '.join(cdiff))

    # 6. print_summary labels
    labels = src['labels'] or []
    ldiff = []
    if len(labels) != len(canon_labels):
        ldiff.append(f'条数 期望 {len(canon_labels)} / 实际 {len(labels)}')
    for i, (exp, act) in enumerate(zip(canon_labels, labels)):
        if exp != act:
            ldiff.append(f'第{i+1}条 期望 {exp} / 实际 {act}')
    if len(labels) < len(canon_labels):
        ldiff.append(f'缺失 {canon_labels[len(labels):]}')
    add('print_summary labels', not ldiff, '; '.join(ldiff))

    # 7. counts 顺序
    add('counts 顺序', src['counts'] == canon_shorts,
        f"期望 {canon_shorts} / 实际 {src['counts']}")

    # 8. 输出 JSON key
    jk = [k for k in src['json_keys'] if k in by_key]
    jdiff = []
    if jk != canon_keys:
        jdiff.append(f'顺序/集合 期望 {canon_keys} / 实际 {jk}')
    add('输出 JSON key', not jdiff, '; '.join(jdiff))

    # 9. push_notify 覆盖集合
    push_exp = sorted(s['key'] for s in ms if s.get('push'))
    push_act = sorted(src['push'])
    add('push_notify 集合', push_act == push_exp, f'期望 {push_exp} / 实际 {push_act}')

    # 10-11. backtest
    bt_keys, bt_full = _scan_backtest(os.path.join(root, 'backtest.py'))
    bdiff = []
    if bt_keys != [s['short'] for s in canon]:
        bdiff.append(f'STRATEGY_KEYS 期望 {canon_shorts} / 实际 {bt_keys}')
    exp_full = {s['short']: s['key'] for s in ms}
    if bt_full != exp_full:
        bdiff.append(f'STRATEGY_FULL 期望 {exp_full} / 实际 {bt_full}')
    add('backtest STRATEGY_KEYS/FULL', not bdiff, '; '.join(bdiff))

    # 12. start.sh keys/labels (顺序按 console_order)
    sh_keys, sh_labels = _scan_start_sh(os.path.join(root, 'start.sh'))
    sdiff = []
    sh_shorts = [by_key[k]['short'] for k in sh_keys if k in by_key]
    if sh_shorts != canon_console:
        sdiff.append(f'keys 顺序 期望 {canon_console} / 实际 {sh_shorts}')
    sh_map = dict(zip(sh_keys, sh_labels))
    for s in canon:
        if sh_map.get(s['key']) != s['summary_label']:
            sdiff.append(f"{s['key']} label 期望 {s['summary_label']} / 实际 {sh_map.get(s['key'])}")
    add('start.sh keys/labels', not sdiff, '; '.join(sdiff))

    # 13. index.html STRATS (顺序 + live; 名称/说明/定位由 manifest 派生, 页面不再手写)
    front = _scan_index_html(os.path.join(root, 'pages', 'index.html'))
    fdiff = []
    f_keys = [x['key'] for x in front]
    if f_keys != front_expected:
        fdiff.append(f'展示顺序 期望 {front_expected} / 实际 {f_keys}')
    fmap = {x['key']: x for x in front}
    for s in ms:
        x = fmap.get(s['key'])
        if not x:
            fdiff.append(f"{s['key']} 不在 STRATS"); continue
        # 只有页面还留着 name 副本时才比对 (历史写法), 否则以 manifest 为唯一来源
        if x['name'] is not None and x['name'] != s['front']['name']:
            fdiff.append(f"{s['key']} name 不一致")
        if x['live'] != s['live']:
            fdiff.append(f"{s['key']} live 期望 {s['live']} / 实际 {x['live']}")
    add('index.html STRATS', not fdiff, '; '.join(fdiff))

    # 汇总输出
    print(f"\n🧾 策略注册表自检 — {os.path.basename(MANIFEST_FILE)} (version {manifest.get('version')}, updated {manifest.get('updated')})")
    print('=' * 78)
    bad = 0
    for name, ok, detail in rows:
        print(f"  {'✅' if ok else '❌'} {name:<32s} {'一致' if ok else '差异'}")
        if not ok:
            bad += 1
            for d in detail.split('; '):
                if d:
                    print(f"       · {d}")
    print('=' * 78)
    print(f"  结果: {len(rows) - bad}/{len(rows)} 项一致" + ('' if bad else '  → 退出码 0'))
    return 0 if bad == 0 else 1

if __name__ == '__main__':
    if '--check-registry' in sys.argv:
        sys.exit(check_registry())
    run()
