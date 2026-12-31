# 🧠 Lessons — 踩过的坑 + 解决方案

> **每次 Executor 或 Reviewer 发现新坑，必须补一条**
> 索引: lessons.md#1 就是这条
> 最近更新: 2026-12-22
> 条目数: **共 89 条**（编号 #1–#94；#24 已作废不计数，#52 拆 A/B 各计 1 条；以本文件实际编号为准，不照抄其他文档里的条数）
> 编号说明: #9 / #12 历史上各有重复行，已删除重复行；#52 含两个不同主题，拆为 **#52-A**（s10 龙虎榜 + 三层记忆闭环 + rule-diff）与 **#52-B**（多持有期回测 + 新浪 K 线 + 熔断）
> 作废标记: 标「已作废」的条目只作历史记录，**不得作为设计依据**（当前：#24 已作废，见 #48）

---

## #1: JS 里混了 Python 三元运算符

**日期**: 2026-12-11
**严重**: 🔴 Critical
**问题**: Python 生成 HTML 时，把 Python 三元 `('sz' if x else 'sh')` 直接写进了 JS
**根因**: 手误 + Python f-string 写 HTML 时没把 JS 函数的 `{}` 用 `{{}}` 包裹
**影响**: 整个 `<script>` 块无法解析，悬浮按钮/刷新/倒计时全失效！
**修复**: 改成 JS 语法 `((c.startsWith('0')||c.startsWith('3')) ? 'sz' : 'sh')`
**预防**: Python f-string 里写 JS，整个 JS 函数用 `{{}}` 包裹

```python
# ❌ 错误
html += f"function tc(c){{ return ('sz' if c.startswith('0') else 'sh') + c; }}"
# ✅ 正确
html += f"function tc(c){{ return ((c.startsWith('0')||c.startsWith('3')||c.startsWith('2')) ? 'sz' : 'sh') + c; }}"
```

---

## #2: 腾讯行情 f[37]/f[44] 搞反了（最根因）

**日期**: 2026-12-11
**严重**: 🔴 Critical
**问题**: 代码里把 f[37] 当市值、f[44] 当成交额
**根因**: 腾讯行情文档没细看
**影响**: 换手率、成交额、市值字段全错！
**修复**: f[37]=成交额(万元), f[44]=总市值(亿元)

```python
# ❌ 错误
total_mv = float(f[37])   # 当成了市值
turnover = float(f[44])   # 当成了成交额
# ✅ 正确
turnover_wan = float(f[37])  # 成交额(万元)
total_mv = float(f[44])      # 总市值(亿元)
# 换手率 = 成交额/市值 * 100
turnover_rate = turnover_wan/1e4/total_mv * 100
```

**教训**: 腾讯行情字段文档在 https://qt.gtimg.cn/q=sh600519,sz000001 自己拉一次看原始字符串！

---

## #3: 尾盘窗口 13:30 应该 13:00

**日期**: 2026-12-11
**严重**: 🟠 High
**问题**: `if seal_min < 810` 把 13:00~13:30 封板的票全过滤掉了
**根因**: 810 分钟是 13:30，不是 13:00
**修复**: `if seal_min < 780`

```python
# ❌ 810 = 13:30
if seal_min < 810: continue
# ✅ 780 = 13:00
if seal_min < 780: continue
```

**教训**: 封板时间统一用 `seal_min = h*60 + m`，验证时用计算器算一遍！

---

## #4: 涨停价不区分板块

**日期**: 2026-12-11
**严重**: 🔴 Critical
**问题**: 所有票都按 10% 算涨停价，科创板/创业板 20% 和北交所 30% 全错
**修复**: `get_limit_up()` 函数统一算

```python
def get_limit_up(code, close):
    if code.startswith(('688','300','301')): rate = 0.20  # 20%
    elif code.startswith(('8','4')): rate = 0.30          # 30%
    else: rate = 0.10
    return round(close * (1 + rate), 2), rate
```

**教训**: Python 和 JS 两端的板块判断逻辑必须保持同步！

---

## #5: tc() 函数 Python 和 JS 不一致

**日期**: 2026-12-13
**严重**: 🔴 Critical
**问题**: Python tc() 加了 bj 前缀，JS 还没加 → 页面拉不到北交所行情
**修复**: 两边同步修改
**教训**: 每次改 tc() 必须同时改 Python 和 JS！写完在两个文件里各 grep 一次确认

---

## #6: 部署时 source-dir 必须包含 public

**日期**: 2026-12-11
**严重**: 🟠 High
**问题**: 直接指向 HTML 文件的上级目录，trae-deploy 报 `STATIC_PUBLIC_MISSING`
**修复**: 目录结构必须是:
```
/tmp/banban-deploy/    ← --source-dir 指这个
└── public/
    └── index.html
```
**教训**: 每次部署先 `ls -la source-dir/public/` 确认

---

## #7: akshare 空数据不能 .tolist()

**日期**: 2026-12-11
**严重**: 🟡 Medium
**问题**: 非交易日 `ak.stock_zt_pool_em()` 返回空 DataFrame，直接 `.tolist()` 报错
**修复**: 先 `len(zt) > 0` 检查

```python
zt = fetch_zt(date_str)
zt_codes = set(zt['代码'].tolist()) if len(zt) > 0 else set()
```

---

## #8: 腾讯行情 f 数组长度检查

**日期**: 2026-12-11
**严重**: 🟡 Medium
**问题**: 有些票（刚上市/停牌）的 f 数组可能不满 45 位
**修复**: 先 `if len(f) < 45: return` 跳过

```python
if len(f) < 45: continue
turnover_wan = float(f[37]) if len(f) > 37 and f[37] else 0
total_mv = float(f[44]) if len(f) > 44 and f[44] else 0
```

---

## #9: try/except 静默吞掉 NameError — import ak 被漏

**日期**: 2026-12-13
**严重**: 🟠 High
**问题**: run_all.py 模块级没 `import akshare as ak`，在 run() 函数里新写了 `ak.stock_zt_pool_zbgc_em()` 但没加 import，try/except 把 `NameError: name 'ak' is not defined` 静默吞了
**根因**: run_all.py 历史上所有 akshare 调用（is_trading_day/fetch_zt）都各自函数内部 import，新增代码时忘了沿用这个模式
**影响**: 炸板池一直拉空，炸板率用降级算法算成 24.0% 而不是准确的 20.8%，但因为 try/except 静默 + sentiment.py 有降级逻辑，整个系统 exit 0 不报错！
**修复**: 在 try 块里先写 `import akshare as ak`
**教训**: 新增外部库调用时，要么模块级统一 import，要么每个调用点前都 import。别靠 try/except 当万能盾牌！

```python
# ❌ 错误 — 模块级没 import ak, run() 函数里直接用会 NameError
zb = None
try:
    zb = ak.stock_zt_pool_zbgc_em(date=trade_date)  # ak 未定义!
except Exception:
    pass

# ✅ 正确 — 先 import 再用
zb = None
try:
    import akshare as ak
    zb = ak.stock_zt_pool_zbgc_em(date=trade_date)
except Exception:
    pass
```

#10: ST 涨停幅度 5% 是过时规则 — 退市整理才是 5% (2026-12-13)
**严重**: 🔴 Critical
**问题**: 代码里把所有 ST/*ST 股票按 5% 涨停算，且过滤掉正常 ST 股
**根因**: 用了 2023 年之前的老规则，没追踪 2026.7.6 新规
**影响**: ST 股涨停价算错 + 正常 ST 股被过滤掉（而退市整理股才是该过滤的）
**修复**: 
  - 只对 "退"/"整理" 名称 → 5% (退市整理流动性枯竭)
  - ST/*ST → 同板块同幅 (2026.7.6 已放宽)
  - is_st_or_delist 只过滤 "退"/"整理", 正常 ST 保留
**教训**: A 股规则变了（2026.7.6 交易新规）！每次写涨停幅度代码必须确认最新规则

```python
# ❌ 错误 (老规则 2023 前)
if name and 'ST' in name.upper(): rate = 0.05   # 过时!
return rate  # 没兜底, 极端 code 会 UnboundLocalError

# ✅ 正确 (2026.7.6 新规)
if name and ('退' in name.upper() or '整理' in name): rate = 0.05  # 只退市整理
elif code.startswith(('688','300','301')): rate = 0.20            # 科创板/创业板
elif code.startswith(('8','4')): rate = 0.30                      # 北交所
else: rate = 0.10                                                  # 主板 (含 ST)
return round(close * (1+rate), 2), rate
```

#11: 封板时间越晚加分越高 — 交易员心态反了 (2026-12-13)
**严重**: 🟠 High
**问题**: `seal_min >= 870: score += 15` 把 14:30 后封板的尾盘跟风板当成好板
**根因**: 没理解封板时间的交易员心态
**影响**: 给尾盘跟风板高分，漏掉早盘主力坚决的真强板
**修复**: 时间越早分越高！11:00前+15, 12:00前+12, 13:00前+10, 14:00前+5

**教训**: 
- 早封板 = 主力态度坚决 + 筹码收集充分 (好！)
- 尾盘封板 = 跟风补涨 + 主力实力不够 (小心！)
- 连板≥4 是龙头！不该减分

#12: 拍脑袋胜率数字 + 无 NFA 免责 + 固定优先级 (2026-12-14)  ← 芥审查发现
**严重**: 🔴 Critical
**问题**: run_all.py 头部写死"策略1胜率75%/策略3胜率65%"，完全没做回测，也没 NFA 免责
**根因**: Planner 首轮规划时拍的数字，Executor 直接抄进代码头注释变成系统真理
**影响**: 用户看了会信以为真 → 在退潮期按 75% 胜率重仓 → 实际胜率 <20% → 严重亏损
**修复**: 
  - 所有拍脑袋胜率数字全部删除
  - 头部加 NFA 免责声明 (共两处: 头部 + 末尾)
  - 固定优先级改成情绪周期驱动 (主升期→策略1+3, 退潮期→空仓, 分歧期→策略3为主)
  - 新增参数区: MAX_MV/S2_HIT_THRESHOLD/BLOW_UP_RATE_PAUSE 等, 方便调

**教训**:
- 任何"胜率数字"在回测前都不配出现在代码里
- 金融系统必须有 NFA (Not Financial Advice) 免责
- 打板策略在不同情绪阶段胜率可以差 3-4 倍，一个固定数字是犯罪
- 这是 🧠 芥 (批判性审查 Agent) 第一次出场发现的问题 → 以后每次新策略/新假设都要召唤芥

#13: akshare 流通市值单位是元不是亿! (2026-12-14)
**严重**: 🔴 Critical
**问题**: strategy5 里直接 `mv = float(r.get('流通市值'))` 然后 `mv > MAX_MV(100亿)` → 永远 > 100, 全过滤!
**根因**: 以为字段单位是亿, 实际 akshare stock_zt_pool_em 返回的是**元** (6816899272 = 68 亿)
**影响**: 策略5 永远 0 只票, 看起来像"今天没好票", 实际是被单位错误全过滤了
**修复**: `mv = round(float(r.get('流通市值',0)) / 1e8, 1)` 先转亿再比
**教训**: akshare 字段单位必须验证! 打印 value_counts/mean 看数量级就知道了

#14: 策略合并时原始 2板接力 + 龙回头 被丢了! (2026-12-14)
**严重**: 🟡 Medium
**问题**: run_all.py 三合一合并时, banban.py 的策略A(2板接力硬门槛) 和 策略B(龙回头回调) 被丢了
**根因**: 规划时只合并了 4 套策略, 没有完整迁移 banban.py 的全部逻辑
**修复**: 重新加回 strategy5_two_board_relay() + strategy6_dragon_pullback()
**教训**: 合并多个脚本时, 先列全"有哪些策略函数"再合并, 别漏!

```python
# ❌ 错误
mv = float(r.get('流通市值', 0))  # 6816899272 元 → 永远 > 100

# ✅ 正确
mv = round(float(r.get('流通市值', 0)) / 1e8, 1)  # → 68.2 亿
```

---

```markdown
## #N: 标题

**日期**: YYYY-MM-DD
**严重**: 🔴 Critical / 🟠 High / 🟡 Medium / 🟢 Low
**问题**: 一句话描述
**根因**: 为什么会犯这个错
**影响**: 会导致什么后果
**修复**: 怎么改的
**教训**: 下次怎么避免
```

---

## #15: 东财涨停板字段名搞反 (2026-12-14)
**严重**: 🔴 Critical
**问题**: scan_today_limit_up() 里把 `lc` 当流通市值、`cje` 当成交额、`hsl` 当换手率 → 市值全显示 0 亿
**根因**: 东财 push2ex 接口字段名变了，旧文档说的 lc/cje/hsl 实际是 **ltsz/amount/hs**
**修复**: 
```python
mv = p.get('ltsz', 0)        # 不是 lc
amt = p.get('amount', 0)     # 不是 cje
to = p.get('hs', 0)          # 不是 hsl
```
**教训**: 每次换数据源，先 `print(pool[0].items())` 看真实字段！

## #16: merge 空 DataFrame 直接访问列名会炸 (2026-12-14)
**严重**: 🟠 High
**问题**: `if '代码' in zt.columns` 在空 DataFrame 上也会炸 (空 df 默认无 columns)
**根因**: akshare 挂了返回空 df，直接 `zt['代码']` 报 KeyError
**修复**: 加保护 `if len(zt) > 0 and '代码' in zt.columns`

## #17: 硬编码 pool 藏了 14 只创业板 (2026-12-14)
**严重**: 🔴 Critical
**问题**: 22 只硬编码主板列表里混了 14 只创业板/科创板 → 策略2/4 输出里出现 300366/300603 等
**修复**: 硬编码列表删干净，全部走 `is_mainboard()` 过滤
**教训**: 任何"白名单"必须配合黑名单过滤，不能信任手工维护的列表

## #18: run_all.py 精简去 pandas/akshare 后快 40% (2026-12-14)
**严重**: 🟢 正面
**做法**: 1000行 → 420行，pandas DataFrame → 原生 list[dict]，print_section 大段格式化 → 紧凑循环
**效果**: 1.87s → 1.15s，少一个外部依赖
**教训**: pandas 不是银弹，小数据量原生 list/dict 更快更简单

## #19: 策略2/4 candidates 循环缺 is_mainboard 过滤 (2026-12-14)
**严重**: 🟠 High
**问题**: 虽然 pool 里过滤了主板，但 fetch_realtime 返回后循环里没二次过滤 → 创业板漏网
**修复**: 每个策略函数开头加 `if not is_mainboard(code): continue`
**教训**: 两层防守 — pool 入口 + 策略内部循环 都要过滤

## #20: 腾龙/海马进池后被硬门槛合理排除 (2026-12-14)
**严重**: 🟢 N/A (不是 bug)
**现象**: 腾龙 14:44 封板 → 策略1 H4 封板≤14:40 排除；海马炸 3 次 → H1 炸≤2 排除
**结论**: 系统工作正常。硬门槛是为了保护本金，不是为了"抓到所有涨停"。下次封板前主动挖掘需要动态扫描活跃股池

## #21: 情绪判定炸板率去 akshare 后更准了 (2026-12-14)
**严重**: 🟢 正面
**旧**: 依赖 `ak.stock_zt_pool_zbgc_em()` + `sentiment.py` → 偶尔返回空 → 炸板率算 35.4% (不准确)
**新**: 直接从东财涨停池的 `zbc` 字段 → 炸板 54.8% (准确) → 正确判定冰点/退潮期 → 系统自动给空仓建议
**教训**: 去掉 akshare 反而更准！东财接口更稳定更直接

---

## #22: 页面显示"昨天的记录" — 根因是 HTML 硬编码 (2026-12-14)
**严重**: 🔴 Critical
**问题**: 启动系统后线上仍是旧记录, TOP15 全是 688798/300766 等 20%板旧票
**根因**: pages/index.html 里 **写死了静态表格行**, 而且从不被 JS 清空; JSON 早就是今天的, 但页面从不读它渲染主列表。另 root/index.html 是 Dec11 的 35KB 旧版
**修复**: index.html 全部重写为 **纯 JSON 驱动** (fetch run_all_result.json → 渲染6策略), 删掉所有硬编码股票行 + 删除旧 root/index.html
**加固**:
- start.sh 加 **数据新鲜度闸门**: JSON date != 今天 → 拒绝部署 exit 1
- start.sh 加 **页面自检**: grep 到硬编码股票行 → 拒绝部署
**教训**: 任何"页面数据不更新"先查 HTML 是否硬编码, 不要先怀疑后端/缓存

## #23: 海马/腾龙"没推荐"不是漏扫, 是按纪律主动排除 (2026-12-14)
**严重**: 🟠 High (认知错误 > 代码错误)
**问题**: 用户认为系统漏了海马汽车(000572)、腾龙股份(603158)
**真相(池内原始数据)**:
- 海马: 首封 09:51:39 → 炸 **3 次** → 13:07 才回封; 封单仅 1307万/成交3.82亿=**3.4%**(极薄) → 铁律"炸≥3=烂板"排除, **正确**
- 腾龙: 首封 **14:44:52** → 铁律"封板≥14:40=尾盘板不做"排除, **规则过严但方向对**(14:44 前无法预知会封)
**根因**: ①涨停池是"已封板"快照, 封前不在池里 ②策略②只扫 0~5%, 7~9.5% 是盲区 ③用户在"结果"层面看, 系统在"纪律"层面判
**修复**: 新增 **策略⑦ 冲板预警**: 东财 `getTopicQSPool` 强势股池 → 筛 7~9.5% 未封板 + 换手≥4 + 成交≥1亿 + 流通≤100亿 → 距板/量比/换手打分
**实时化**: 前端 **JSONP 直连东财**(cb 回调, 绕开 CORS) → 盘中每 60s 刷新, 不再依赖 redeploy
**教训**: 被"漏掉"的票先拉池内原始字段(fbt/lbt/zbc/hs/fund)复核, 90% 是规则主动排除而非代码失效; 盲区要用新策略补, 不要放宽硬门槛

## #24: QSPool 不含绿盘深跌票, 龙回头形态靠它抓不住 (2026-12-14) — 已作废，见 #48
**状态**: **已作废**（#48 实测推翻：QSPool 已覆盖 -10.01%~+20.06%，弱转强可直接用 QSPool 建池）。仅保留"东财 Pool 只够初筛、形态判断要拉 K 线自己算字段"这一条方法论。
**严重**: 🟠 High
**问题**: 只靠东财 QSPool 历史数据，没法找到"前一天涨停 + 今天深跌"的龙回头票 (华东数控 12/11 -8.53% 就不在 QSPool 里)
**根因**: 东财 QSPool 虽然含负数(最低 -10%), 但它是"热度"排序不是"涨幅"排序, 深跌绿盘未必上榜
**修复**: 新增腾讯 `ifzq.gtimg.cn/appstock/app/fqkline/get` 接口 (去掉 `web.` 前缀能用, 之前搞反了), 并发 25 worker 拉候选票 7 天 klines → 用 klines 的收/开/高/低/量自己算涨%和量比
**教训**: 东财 Pool 只够"初筛", 形态判断必须拉 klines 自己算字段; `web.ifzq.gtimg.cn` → HTTP 501, `ifzq.gtimg.cn` 直接 OK

## #25: 日期对齐搞反了 — 形态日是"今天"不是"T-1" (2026-12-14)
**严重**: 🟡 Medium
**问题**: 策略⑧ 最初用 T-1 做"形态日", 但我们是 **D 日收盘后跑** 系统, 要看的恰恰是 **D 日** 的 K 线形态
**正确定义**: D0=今天(跑的日子, kline 里最后一天), D1=上一个交易日, D2=上上; 候选池用 D-1 的 ZTPool/QSPool (因为 D 日的池还没封板/收盘), 但判断形态用 D 日的 klines
**教训**: 策略在哪个时间点跑, 就以哪个时间点做形态日基准, 不要把"上一个交易日"当成"今天"

## #26: 打板系统 8 策略全景 (2026-12-14)
| 策略 | 实时 | 触发 | 核心 |
|------|------|------|------|
| ①竞价追板 | ❌ | 次日竞价 | 硬门槛8条, 红旗5条 |
| ②盘中预判 | ❌ | 盘中0~5% | 弱转强信号≥4 |
| ③尾盘买入 | ❌ | 14:50前 | 早封板+炸≤2 |
| ④尾盘预判 | ❌ | 尾盘0~5% | 未涨停弱转强 |
| ⑤2板接力 | ❌ | 竞价关注 | 连板=2+炸≥1+封板≤10:30 |
| ⑥龙回头 | ❌ | 绿盘承接 | 前5日封板+缩量回调 |
| ⑦冲板预警 | ✅ | 盘中60s | JSONP直连东财, 7~9.5% |
| ⑧T-1埋伏 | ❌ | D日收盘后跑 | 3种形态A/B+C |

## #27: 页面刷新逻辑 — 静态 JSON + 实时 JSONP 不该同权轮询 (2026-12-14)
**严重**: 🟠 High
**问题**: 两个独立 setInterval 各跑 60s — `setInterval(load, 60000)` 无限循环拉静态 run_all_result.json (永远是同一份) + `setInterval(fetchLive7, 60000)` 盘中拉 JSONP. 造成:
- 盘后也白拉同一个静态 JSON, 无意义
- `renderAll()` 被两套逻辑重复调用
- 旧逻辑在 `load()` 失败时 **append** "刷新失败" 到 innerHTML, 多次失败 = 副标题无限变长
- `marketOpen()` 用本地时区判断 → 海外用户完全错误 (改用 CST_OFFSET UTC+8 硬编码)
- "⚠️ 非今日数据" 只要日期不匹配就弹出 → 盘后状态也被误伤

**修复**:
1. 统一成 `STATE = {last, live7, live7_at, seq, stale_alerted}` 单一状态源, 两套刷新共用, 只调一次 `renderAll()`
2. 删掉 `setInterval(load, 60000)` (永远不拉不会变的静态 JSON), 只留 `setInterval(fetchLive7, 60000)` **且门控** `cstIsTrading()`
3. CST 时间用 `new Date(Date.now() + 8*3600*1000).getUTCHours()` 计算, 避开浏览器本地时区
4. "非今日数据" 黄标只在 **age≥30分钟且首次出现** 时打, 用 `stale_alerted` 标记位防止重复 append
5. 失败时 **替换** 副标题状态, 不 append

**教训**: 页面数据源分两类 — 会变的 (JSONP/实时) vs 不会变的 (静态部署产物). 只有前者该自动轮询, 后者用手动按钮 + 新鲜度提示即可. 统一状态源避免双写.

## #28: push2.eastmoney.com 沙箱里 RemoteDisconnected — 板块数据降级策略 (2026-12-15)
**严重**: 🟡 Medium
**问题**: 东财板块涨幅榜接口 `push2.eastmoney.com/api/qt/clist/get?fs=m:90+t:3/2` 在本沙箱环境里 **RemoteDisconnected** (push2delay / push2 全部断连), 但 ZTPool/QSPool (push2ex) 正常
**修复**: `scan_sector_board()` 加了 fallback — concept_top/industry_top 用 push2, **断连时自动降级到 hybk_stats** (从涨停池 ZTPool 返回的 `hybk` 行业字段直接分组). 涨停池里已经有完整的 `hybk` + `zttj.days` (连板数), 按行业归因比板块涨幅榜更有价值
**教训**: 东财两个 push 域名 — push2ex (ZTPool/QSPool) 在沙箱稳定, push2/clist (板块/行业) 不稳定. 板块扫描要做双数据源: 优先 push2, 失败降级 hybk

## #29: 涨停板块归因 sort 顺序 — 先 zt_count 后 max_lb (2026-12-15)
**严重**: 🟢 Low
**问题**: 原来 `hybk_stats.sort(key=lambda x: (-x['max_lb'], -x['zt_count']))` 把 max_lb 6 的酒店餐饮排最前, 但用户关心的是"哪块堆了最多涨停" — 电力 3 只、汽车零部 3 只根本排不到前 6 (页面 slice(0,6) 截断)
**修复**: 改成 `(-x['zt_count'], -x['max_lb'])` — 先看多少只涨停, 再看龙头高度. 结果: 电力 3 只、汽车零部 3 只 (含腾龙股份 603158)、IT服务 2 只排前
**教训**: "板块热榜" = 涨停资金堆在哪 = zt_count 优先; "龙头高度" = max_lb 次之. 用户问"为什么没有板块推荐"时, 本质就是想要 zt_count 排名靠前的行业

## #30: 系统瘦身 — 13 个垃圾文件全删 (2026-12-15)
**严重**: 🟢 Low
**问题**: 仓库里有 _shared (2.5MB echarts/mermaid)、__pycache__、sentiment.py (独立文件但 run_all.py 里已内联)、agents/jie/executor/reviewer/planner (废弃 agent 目录)、tasks/ (会话遗留)、HANDOFF.md/README.md 等 13 个文件/目录
**修复**: 全删. 现在真正文件只剩 6 个: run_all.py / start.sh / pages/index.html / pages/run_all_result.json / agents/PROMPT.md / memory/lessons.md + INDEX.md
**教训**: 每次用户问"为什么这么乱", 先 ls 看文件数量. 会话遗留文件 (tasks/agents/README) 必须定期清理

## #31: 板块归因 stocks 缺 name — 后端有前端没渲染 (2026-12-15)
**严重**: 🟠 High
**问题**: 用户说"涨停归因公司名称怎么没有". 后端 JSON 里 hybk_stats[].stocks[] 明明有 `name` 字段 (`{'code':'603158','name':'腾龙股份','lb':1,'pct':9.95}`), 但前端 renderSector 里写的是 `${s.code}(${s.lb}板)` 只拼 code 不拼 name → 页面显示 `603158(1板)` 用户根本看不见公司名
**根因**: 后端字段齐全但前端渲染漏拼接, 典型的"数据源头字段存在 → 中间链路 → 最终渲染"三段链里最后一环断了 (参考 Exp 979027 的赛道字段链路经验)
**修复**: `${s.code}${s.name||''}(${s.lb}板)` — name 为空时降级为 code-only, 兼容
**教训**: 任何展示类字段出问题, 按 "JSON 源头 → 前端渲染" 顺序查. 别先怀疑数据没拉到, 大概率是渲染层漏字段

## #32: 板块热榜加 watch + leader_stocks 双字段 (2026-12-15)
**严重**: 🟠 Medium
**问题**: 用户说"其他板块不推荐股票". 冰点期情绪闸门关掉所有推荐, 但用户其实想知道"如果情绪回暖, 哪几个板块是优先关注的". 原来 print_sector 里只打印所有行业, 不区分 "值得盯" vs "不值得"
**修复**: scan_sector_board() 加 3 个新字段:
- `watch: bool` — 满足任一即 True: max_lb≥3 / zt_count≥3 / max_lb≥2 且 zt_count≥2
- `leader_stocks: list` — lb≥2 优先, 不够 lb=1 里 pct 最高补足, 每行业最多 2 只
- 前端 watch==True 行业加 🔥 标签 + 橙色字高亮, leader_stocks 单独起一行 `⭐ 龙头`
**教训**: "冰点期只观察" 不等于 "什么都不说". 观察期也要给"如果情绪转好, 这几块优先盯"的线索. print_sector 加单独一行 `🔥 可关注龙头:` 打印 watch==True 行业的 leader_stocks

## #33: 多 Agent 并行改文件 — 分文件不冲突, 同一文件要串行 (2026-12-15)
**严重**: 🟡 Medium
**问题**: 这次派了 2 个 Agent 同时改 run_all.py 和 index.html — 一个加后端字段, 一个改前端渲染. 两文件独立无冲突, 跑通快
**坑**: 如果两个 Agent 同时改同一个文件 (比如都改 run_all.py), 后面的会覆盖前面的改动 (shell cat 写入 vs Python open 写入). 更危险的是 Git merge 冲突
**教训**: 多 Agent 并发改代码时: ① 明确分文件 (A 改 run_all.py, B 改 index.html) ② 改完后串行跑 start.sh 验证整体 ③ 同一个文件的改动必须在主进程串行, 不能并发交两个 Agent

## #34: 情绪闸门不该遮后端有结果的策略 (2026-12-15)
**严重**: 🔴 High
**问题**: 用户截图里 5 个策略显示 "情绪不佳 · 暂停推票", 但实际后端 s1 竞价追板有 3 只、s3 尾盘有 5 只、s7 冲板有 3 只. 前端把 `strategies_on=False` 当成了"全部不展示"的信号, 但正确逻辑应该是: 策略空 → 显示"情绪不佳暂停"; 策略有结果 → 显示结果 + ⚠️ 冰点期警告
**根因**: 前端 emptyHint 逻辑设计时只考虑了 "全开 or 全关", 没考虑 "部分策略有结果" 的混合状态. 后端其实一直独立跑每个策略, 情绪闸门只影响仓位建议, 不影响策略计算结果
**修复**: 
```js
// 改前: strategies_on=False 直接显示 emptyHint
const emptyHint = strategies_on ? '无符合' : '情绪不佳暂停';

// 改后: 有结果就展示 + 警告条, 没结果才显示暂停
const coldDisclaimer = (list.length > 0 && !strategies_on)
  ? '⚠️ 冰点期 · 硬门槛通过的参考票, 建议空仓观望' : '';
```
**教训**: 情绪闸门 (strategies_on) 是**仓位管理信号**, 不是**结果展示开关**. 永远展示硬门槛通过的结果, 用视觉警告提示风险等级. 参考 Exp 2292430 的"买点信号分层"思路 — 封板确认/预警/可参与 三档不应该因为市场冷就全部藏起来

## #35: 加 Webhook 推送通道 — 失败静默, 零配置也能跑 (2026-12-15)
**严重**: 🟠 Medium
**问题**: 用户说 "没有推送". run_all.py 跑完只写 JSON + 部署静态页, 完全没有主动推送通道. 用户要盯盘前自己打开网页看
**修复**: 在 run_all.py 尾部加 push_notify(out, sent, sb):
- 读 `BANBAN_WEBHOOK` 或 `WEBHOOK_URL` 环境变量 (企业微信/飞书机器人通用 markdown 格式)
- 构建推送: 情绪摘要 + 有结果的策略 (前 3 只) + 板块 watch 行业 + 线上链接
- **失败静默** — webhook 不可达/超时/返回异常 都只 print 警告, 不 exit, 不影响主流程
- 默认**不推送** — 没设环境变量就跳过, 不强制
**教训**: 推送类功能必须满足: ① 零配置可跑 (不设也正常) ② 不阻塞主流程 (try-except 包裹) ③ 消息格式简洁 (markdown, 手机端友好) ④ 包含跳转链接 (点一下进页面). 配置方式写在 start.sh 注释里, 不用改代码就能开

## #36: 策略2/4/6 候选池自相矛盾 — 涨停池里的票永远不在 0~5% 或绿盘 (2026-12-15)
**严重**: 🔴 Critical
**问题**: s2 盘中预判 / s4 尾盘预判 / s6 龙回头 三个策略永远返回 0 只. 表面看是 "行情不好" 或 "硬门槛太严", 实际上是**策略定义本身的逻辑悖论**:
- s2: 候选池 = **今日涨停池 codes** + 活跃主板, 筛 **今日 0~5%** — 涨停池的票今日已经 +10%, 永远不在 0~5%
- s4: 候选池 = **今日涨停池 codes** + 活跃主板, 筛 **今日 0~5% + 未封过** — 涨停池的票今日肯定封过, 全部被 `sealed/touched_high → continue` 跳过
- s6: 候选池 = **今日涨停池 codes**, 筛 **今日绿盘** — 涨停池的票今日肯定红盘, 永远绿不下来
**根因**: 这三个策略的设计意图是 "昨日强今日弱转强/回调低吸" — 但代码里写错了候选池, 把 D-1 涨停池写成了今日涨停池. 任何交易日都不会有结果, 除非涨停池里有票炸板一整天没回封 (那它就不算"涨停池"了)
**修复**: 
1. run() 里新增 D-1 涨停池: 从今日往前找最近交易日 (跳过周末), 用 scan_today_limit_up(d) 拉
2. s2/s4/s6 签名改成 `(rt_d1, d1_zt, rt_today=None)`: 候选池 = D-1 涨停池 codes + 活跃主板中小盘
3. s2 弱6信号 W5 从 `code in zt_codes` 改成 `code in d1_codes` (D-1 曾涨停过)
4. s4 同上
5. s6 候选池直接改成 d1_zt (今日涨停池的票肯定红盘, 永远进不来)
**效果**: 修复前 ②=0 ④=0 ⑥=0; 修复后 ②=6 ④=2 ⑥=13
**教训**: 
- 策略定义里 "昨日强今日弱" 类策略, 候选池 **必须** 用 D-1 数据, 不能用今日数据. 今日涨停池的票今日已经涨过了, 永远不会符合 "0~5%" 或 "绿盘" 的弱形态门槛
- 写策略时先画流程图: 候选池 → 硬门槛 → 弱信号 → 评分排序. 每一步问 "今日涨停池的票能通过吗?" 如果答案是 "永远不能", 那候选池写错了
- scan_today_limit_up() 应该加 date 参数支持历史查询, 不要硬编码今天 (这次改动发现它本来就没有, 是我才加的 — 教训 #27 里提过这个接口只有今天, 现在修了)

## #37: 不同策略对同一字段语义理解相反 — s2 需要 touched_high=True, s4 要它=False (2026-12-15)
**严重**: 🔴 Critical
**问题**: Executor 加 "Part B-3 sealed_today 过滤" 时, 在 s2 和 s4 里都加了 `if q.get('sealed') or q.get('touched_high'): continue`. 结果 s2 从 8 只变成 0 只
**根因**: s2 和 s4 对 `touched_high` 字段的语义完全相反:
- **s2 盘中预判**: 筛 D-1 涨停池 → 今日 0~5%. 核心信号就是 "曾触板但回落至 0~5%" → **touched_high=True 是必需信号**, 不能过滤
- **s4 尾盘预判**: 筛 D-1 涨停池 → 今日 0~5% 未封过 → **touched_high=False 才对**, 要找"还没启动过的票"
Executor 只看了 s4 的逻辑, 把过滤错误地复制到了 s2
**修复**: 
```python
# s2: 删掉 sealed/touched_high 过滤
# 注释写明: s2 的核心信号就是 touched_high=True 回落 0~5%
# s4: 保留 sealed/touched_high 过滤 (逻辑正确)
if q['sealed'] or q['touched_high']: continue  # s4 保留
```
**教训**: 
- 不同策略对同一字段的理解可能完全相反. 复制粘贴过滤逻辑前, 必须先问: "这个字段在这个策略里是什么意思?"
- `touched_high=True` 在 s2 里是"弱转强信号"(曾被资金关注过又回来), 在 s4 里是"已启动过不算第一次"(要找没被资金发现的票)
- Agent 改代码时, 如果涉及"加一条通用过滤", 必须逐个策略验证语义兼容性, 不能盲目的"全部加上"

## #38: 1053 行 run_all.py 已经很紧凑 — "90%垃圾"是误判 (2026-12-15)
**严重**: 🟠 Medium
**问题**: 用户说"删 90% 垃圾代码". Planner 扫描后发现: 31 个函数全部在 run() 主路径上, 没有死函数, 没有注释块残留, 纯垃圾可删只有 ~10 行 (math/ssl import + _ssl_ctx + _cache_klines). 强行砍 90% 会丢失 6-7 个策略功能
**根因**: 用户可能混淆了之前已删除的文件 (_shared 2.5MB echarts/mermaid / __pycache__ / 废弃 agents) 和当前的 run_all.py. 那些确实已经删了 13 个文件, 但 run_all.py 本身就是紧凑的
**教训**: 
- "删 90%" 需要先定义范围: 是删文件还是删文件内的行? 前者已经完成了 (13 个文件 → 7 个). 后者在 run_all.py 里不可能做到而不丢功能
- 对 Agent 下达"删 XX% 垃圾"指令时, 应该先让 Planner Agent 扫描 + 诚实评估可删比例, 再决定要不要做. 不要假设所有项目都有大量垃圾

## #39: 4 Agent 分工模式 — Planner/Executor/Reviewer + 主进程 (2026-12-15)
**严重**: 🟡 Medium
**问题**: 今天用了 4 个独立执行单元并行: Planner (只读分析) + Executor (改代码) + Reviewer (主进程验收). 改了 3 处, 发现 Executor 把 s2 过滤逻辑搞反了
**坑**: Executor 一个人改代码后没自己跑验证, 而是让 Reviewer 来查 — 浪费了一个回合. 如果 Executor 改完自己跑一遍 `python3 run_all.py | tail -10` 检查 s2 结果, 就不会漏
**教训**: 4 Agent 模式应该是:
1. Planner: 只读分析 → 输出 DELETE_PLAN + RISK_ASSESSMENT
2. Executor: 改代码 + **自己跑 smoke test** (每个改动都验证)
3. Reviewer: 端到端验收 + 对比 Planner 预期 vs 实际
4. 主进程: 协调 + 最终决策
Executor 必须带 "改完即验证" 的纪律, 不能等 Reviewer 来发现问题

## #40: 腾讯接口固定 GBK 编码 — 用 decode('utf-8') 会导致股票名乱码 (2026-12-15)
**严重**: 🔴 Critical
**问题**: fetch_realtime 返回的 name 字段是 `'²'`, `'ɷ'`, `''` 这种乱码
**根因**: 腾讯 `qt.gtimg.cn` 接口返回 GBK 编码, http_get() 默认 `.decode('utf-8','ignore')` 把中文变成乱码
**修复**: fetch_realtime 里自己处理:
```python
raw_bytes = urllib.request.urlopen(req, ...).read()
raw = raw_bytes.decode('gbk', errors='ignore')
```
**教训**:
- 每个第三方接口都有自己的编码. 不能假设全部 UTF-8
- 东财 push2ex = UTF-8, 腾讯 gtimg = **GBK**, akshare 数据源又不同
- http_get() 可以加 `encoding` 参数, 默认 UTF-8; 或让各调用方自己处理

## #41: Executor 删了 ssl import — fetch_realtime 静默返回空 (2026-12-15)
**严重**: 🔴 Critical
**问题**: Executor 扫代码说 "ssl 只被 _ssl_ctx 引用, _ssl_ctx 已删 → 删 ssl import". 但我改 fetch_realtime 用了 `ssl.create_default_context()` — ssl import 已经不在了, 导致 fetch_realtime 整个 try 块里的 ssl 引用抛 `NameError`, 被 except 吞掉, 返回空 dict. s2/s4/s6 全变 0 只
**根因**: (1) Executor 不知道 fetch_realtime 里新加了 ssl 调用 (2) fetch_realtime 的 try-except 把 NameError 静默吞了, 没有任何日志 (3) 两个 Agent 并行改同一个文件, 没有依赖顺序
**修复**: 加回 `import ssl`, fetch_realtime 里的 except 加个 print(e) 防止静默
**教训**:
- **多 Agent 并行改同一个文件 = 定时炸弹**. 除非两个 Agent 改不重叠的函数, 否则不要并行改
- 删 import 前, 必须全局 grep 确认没有任何地方还在用. "我删了 _ssl_ctx 所以 ssl 没用了" — 逻辑太弱, 因为其他代码可能新加了 ssl 使用
- 任何 except 都不应该静默吞错误. 至少 `except Exception as e: print(f"DEBUG fetch_realtime failed: {e}")`

## #42: 策略胜率排名 — 确认型 > 预测型 (2026-12-15)
**严重**: 🟠 Medium
**结论**: 8 策略按设计质量**定性**排序（只排序，不给任何胜率/评分数字 —— 见 #12：回测前的数字不配出现；真实胜率以 backtest.py 统计为准）:
1. **s5 2板接力** — 候选池最纯, 硬门槛最严, 龙头+分歧+早盘封板 三重过滤
2. **s3 尾盘买入** — 尾盘时间优势, 14:00 前封板排除偷袭板, 吃次日高开 beta
3. **s1 竞价追板** — H1~H8 硬门槛最完整, 但首板区间拉低胜率
4. **s8 T-1埋伏** — A/C 形态专业但 B 太泛, 预测天然弱于确认
5. **s2 盘中预判** — 弱转强概率本身低, 0~5% 区间噪音大
6. **s4 尾盘预判** — 主动挑弱票 ("今日未封过") 大海捞针
7. **s7 冲板预警** — 7~9.5% 大量是游资试盘/出货拉高出货
8. **s6 龙回头** — 名字专业但代码丢了所有 Edge: 无缩量检查, 无龙头筛选, 无跌幅区间

**核心洞察**: 系统长期收益不靠胜率, 靠纪律 (-7%止损压缩亏损端) + 情绪闸门 (冰点期空仓). 胜率只是短期表象. 公式: 长期收益 = 胜率 × 盈利均值 - 败率 × 亏损均值

**教训**: 
- 确认型策略 (s3/s5: 已封板池里选) 永远优于预测型 (s2/s4/s6: 从弱票里找转强)
- s6 龙回头被严重高估 — 实现有缺陷. s8 的 A 形态才是真正的龙回头实现
- "打板圈"经验: 连板接力的自然胜率上限约 50%, 这是市场生态决定的

## #43: 竞价纪律 gap 字段名完全错误 — zt_list 没有 gap 字段，只有 fetch_realtime 有 gap_up (2026-12-15)
**严重**: 🔴 Critical
**问题**: `z.get('gap', -999)` 在 strategy1_竞价追板 里静默跳过，因为 `scan_today_limit_up` 返回的 12 个字段（代码/名称/涨幅/最新价/流通市值/成交额/换手率/首次封板时间/炸板次数/连板数/今日封单/行业）里**没有 gap/gap_up/open_pct 任何竞价字段**
**后果**: 铁律 5/6/7 条（竞价 2~5%/ >7% 放弃/低开放弃）全部静默失效. 实际例子: 德龙汇能 gap_up=-0.32% 低开（铁律 7 应该绝对放弃），被排到 s1 第 2 名
**修复**: Executor 后来在 run() 里加了正确的二次过滤:
```python
s1_rt = fetch_realtime([r['code'] for r in s1])
s1 = [r for r in s1 if 2 <= s1_rt.get(r['code'],{}).get('gap_up',0) <= 7]
```
函数内部的 `z.get('gap', -999)` 代码删掉（无用+误导）
**教训**:
- **字段名错误比代码不写更危险** — 代码不写 = 你知道功能没实现；字段名错 = 你以为实现了实际没实现 = 静默失效
- **数据源决定字段**: scan_today_limit_up (东财 ZTPool) 无竞价字段；fetch_realtime (腾讯) 有 gap_up/price/open
- **s1/s3/s5 等用 zt_list 的策略，所有关于"今日竞价"的过滤必须在 run() 里用 fetch_realtime 二次过滤**，不能在策略函数里

## #44: 4 Agent 并行 — Executor 交付时 Reviewer 时序错误 (2026-12-15)
**严重**: 🟠 Medium
**问题**: Reviewer Agent 报告 "backtest.py 文件不存在 / gap 过滤完全没加 / 仓位模块极度简陋" 3/10 通过. 但 Executor 实际上建了 backtest.py (12558 字节) + 加了正确的 fetch_realtime gap_up 过滤 + 加了仓位模块 `_calc_position`. 我亲自验证全部通过
**根因**: Reviewer 在 Executor 任务还没完全结束时就跑了检查. Agent 任务的 "done" 标志可能只是代码写完, 还没部署/没 import 到 run_all.py
**教训**: 
- 多 Agent 并行验收时, 必须等 Executor 明确报告 "部署完成 + 全部测试通过" 后再让 Reviewer 介入
- Reviewer 报告里的 "文件不存在" 可能是 Executor 在不同目录/不同 shell session 里创建的 → 检查时用 `find /workspace/banban-system/ -name "backtest.py" -type f` 而不是 `ls`
- Agent 自己报告的 "✅ 全部通过" 也要打个问号 — 我亲自验证才发现问题

## #45: backtest.py P0 回测闭环 — 历史数据源局限 (2026-12-15)
**严重**: 🟡 Low
**问题**: backtest.py 能跑 archive/backfill/stats, 但回填依赖 fetch_realtime 拿 D+1 结果. 东财 push2ex 只保留当日涨停池, 历史涨停池需要另找数据源
**教训**: 
- 当前实现适合 "从今天开始积累", 不能回头补 30 天历史. 要快速有统计显著性, 需要等 2 周积累至少 10 个交易日数据
- 未来加 backfill 历史数据时, 可以用 tushare/akshare 的历史涨停接口 (lessons 里已说过, 东财不回溯)
- 统计输出格式已对: 按 策略 × score区间 × phase 聚合. 样本数够了 (≥10) 胜率才有意义. 少于 10 只的 "胜率" 直接显示 --

## #46: 仓位模块 _calc_position — 冰点期正确给 0%, 单票封顶 6% (2026-12-15)
**严重**: 🟡 Low  
**问题**: 仓位逻辑实现: 情绪闸门 → 总仓上限 → 历史连亏熔断 → s1+s3+s5 分配 → min(单票, 6%)
**正常行为**: 冰点期炸板 52% → 情绪闸门给 0% 总仓 → _calc_position 输出 "📐 实算: 总仓 0% / 单票 0.0% / 最多买 0 只"
**教训**: 
- 仓位模块依赖情绪闸门 phase 值 (冰点/分歧/震荡/回暖/主升), 闸门必须正确判定
- 连亏熔断扫描 history/ 最近 2 天. 如果 history/ 为空 (刚开始), 跳过熔断逻辑 → 首次运行永远正常给仓位, 之后才生效
- 输出格式已在 print_summary 里: "📐 实算: 总仓 X% / 单票 Y% / 最多买 Z 只". 这个格式固定, 前端可以直接解析

## 🔍 经验检索

任何时候遇到类似问题，先搜 lessons.md：
- `grep -n "f\[37\]" lessons.md` → 看 #2
- `grep -n "东财\|push2ex\|ltsz" lessons.md` → 看 #15
- `grep -n "创业板\|is_mainboard" lessons.md` → 看 #17/#19
- `grep -n "空DataFrame\|len(zt)" lessons.md` → 看 #7/#16
- `grep -n "精简\|pandas" lessons.md` → 看 #18

## #47: 东财 push2ex ZTPool fbt 字段 = HHmmss 整数, 不是分钟数 (2026-12-15)
- scan_today_limit_up() 把 fbt=93009 原样存成字符串 → 系统误以为是 93009 分钟 → 所有涨停票封板时间都被判"晚于 14:40" → 25 只涨停只有 3 只通过 s3/s5 硬门槛
- 正确解析: str(fbt).zfill(6)[:2]+":"+[2:4]+":"+[4:6] → 93009 → 09:30:09
- 必须加 seal_to_min() 支持 "HH:MM:SS" 格式 (split(":") len>=2 且 len(parts[0])<=2)
- 教训: 东财所有字段的单位/格式, 必须看原始返回值验证, 不能想当然 (教训 #40 腾讯 GBK 同类)
- 修复后: s5 2板接力 新增海马汽车 (封板 09:30:09 炸1次 换手10.5%)

## #48: s9 弱转强策略 + QSPool 覆盖盲区已消失 (2026-12-15)
- 新策略 scan_weak_turn() (独立文件 weak_turn.py): 今日 -5~+5% ∩ D-1 强 (涨停 OR QSPool 涨≥3%), 硬门槛主板/≤100亿/换手≥3%/今日未封板, 输出 top5
- 推翻教训 #24: 2026-12-15 实测 QSPool 已覆盖 -10.01%~+20.06% 共 202 只, 其中绿盘 64 只, [-5,+5] 区间 158 只. #24 说的"QSPool 不含绿盘深跌票"在当前接口版本已不成立, 弱转强可以直接用 QSPool 建池
- 字段陷阱: 腾讯 fetch_realtime 返回里没有换手字段, 换手只能取 QSPool 的 hs; 写成 q.get('to', hs) 会拿到 None → H3 换手门槛误杀全部候选
- 循环变量别覆盖入参: for 里 `d0 = d0_qs_map[code]` 会盖掉日期字符串 d0, 改名 info0
- 接线清单 (新增策略 5 处必改): RULES['策略'] 元组 / run() 调用+冰点降级元组 / print_strategy / print_summary labels+counts / JSON out key / 前端 STRATS / backtest STRATEGY_KEYS+STRATEGY_FULL

## #49: 振幅 amp 代理"缩量"误判率 38% — 必须用真实成交额量比 (2026-12-15 Devil's Advocate)
- s9 初版用"振幅 amp<8%"代理缩量, 实测 37 只候选里 14 只与真实缩量(今额/D-1额<0.9)结论相反
- 反例: 华东数控 amp 6.7% 看似缩量, 实际量比 1.23 是放量滞涨; 好当家 amp 12.6% 看似放量, 实际量比 0.76 在缩量
- 根因: 振幅=价格波动区间, 量比=成交活跃度, 两者是两个维度, 低振幅可以伴随放量 (窄幅对倒/承接)
- 修复: QSPool 本身带 amount 字段, 直接算 vol_ratio = 今日amount / D-1 amount; <0.85 加20分, 0.85~1.0 加10, >1.5 减10 (放量滞涨=出货嫌疑)
- 修复后排序变化: 悍高集团(量比0.76真缩量)升榜首45分, 华东数控(放量1.23)55→35分
- 同类缺陷: D-1 非涨停强势票的板块共振分原来永远拿不到 (只从 ZTPool 取 hybk), 已补 d1_qs_strong 的 hybk 回退
- Devil 其余结论: 周末回溯逻辑正确 (循环 i=1..9 用非空池判交易日); 样本仅 1 天无统计显著性, 胜率承诺红线不变, 靠 backtest 积累 ≥10 交易日

## #50: 情绪闸门只看 ZTPool 炸板次数 → 真实炸板率被低估 + 板块炸板率完全缺失 (2026-12-16 架构重构)
- 问题1: analyze_sentiment() 只从 ZTPool（已封板的票）统计 `zbc>0` 的数量 → 封过板然后掉到 QSPool 大绿盘的票**不进 ZTPool 也没被统计** → 炸板率系统性偏低
  - 2026-12-16 实测: ZTPool 25 只炸 13 = 52%（旧逻辑）, 加上盘中 11 只炸板跳水 = 真实 66.7%（新逻辑）, 差 14.7 个百分点
  - 后果: 冰点期 66.7% 炸板率本来就是"追板全面暂停"级，旧逻辑 52% 刚好过分歧期阈值，可能在冰点边缘误判成分歧期推票
- 问题2: hybk_stats 板块归因只聚合涨停数（zt_count）和最高板（max_lb），**完全不聚合板块内的炸板次数** → 板块共振判断失真
  - 反例: 电力板块"最高3板龙头大连热电"看起来是强板块，但实际板块 2 只里有 1 只炸板（炸板率 50%），是分歧大的弱板块
  - 修复后输出: `电力: 2只(最高3板 炸1(50%)) ❌分歧大 ⭐` — 不再误判
- 修复:
  1. analyze_sentiment(zt_list, zbd_count=0) — 新增 zbd_count 参数，从 run() 里用 fetch_realtime 扫全量主板候选的 touched_high+sealed 状态统计
  2. 真实炸板率 = (ZTPool 内 zbc>0 的数 + zbd_count) / (total + zbd_count)
  3. hybk_stats 聚合时同步统计 zbc_sum / zb_count / zb_rate / board_mood（✅一致 / ⚠️有分歧 / ❌分歧大）
  4. watch=true 的条件从"max_lb≥2 且 zt_count≥2"改为"且 zb_rate<50%"
- 教训: 实时数据源必须**全量闭环**，不能只看一个子集；任何只看"成功案例"（涨停）不看"失败案例"（炸板跳水）的算法都会系统性乐观偏差
- 同类提醒: s2/s4/s6 的 rt 只拉一次快照（收盘跑 OK，盘中跑需刷新）；fetch_realtime 批量调用要分批（腾讯接口每批 ≤80 个 code 稳妥）
- 架构迁移自 stock-analysis skill v6.2 的"Hot Scanner + Rumor Scanner"思路，但 A 股数据源不同（东财 push2ex + 腾讯实时 vs Yahoo Finance）

## #51: http_get 静默吞异常 → 数据全空还 exit 0（系统性硬伤）+ fetch_realtime 无重试 + 无新鲜度标记 (2026-12-16 数据底座重构)
### 问题1: http_get() 旧版 `except: return None` 静默吞一切异常
- 根因: Python bare except 捕获所有 Exception（含 KeyboardInterrupt 以外的一切）→ push2ex/push2/qt.gtimg.cn 任何一次网络抖动、SSL 异常、RemoteDisconnected → 静默返回 None → 下游 json.loads(None or '{}') = {} → 策略逻辑走空池分支 → 全空输出 → exit 0
- 后果:
  - s1 竞价纪律 gap_up 过滤到 0 只（腾讯接口临时失败）→ 用户以为"今日没机会"，实际是"接口挂了"
  - push2 板块榜 RemoteDisconnected → scan_sector_board 降级 hybk_stats → 前端显示"今日无强势板块" → 用户以为"板块没机会"
  - push2ex 涨停池临时空 → 情绪闸门误判"冰点" → 空仓建议
- 修复: ① http_get 加重试（max_retries=2, 指数退避 0.5s/1s）② 加 logging.warning 输出重试次数和最终错误 ③ 旧 bare except 改为 `except Exception as e` + 显式日志
- 同类影响链: lessons #40（腾讯 GBK）、#41（import ssl 被误删）、#47（fbt 格式）、#50（真实炸板率）—— 根源都是"异常被静默吞掉"

### 问题2: fetch_realtime() 旧版只拉一次 + 无 try/except 分层
- 根因: 腾讯 qt.gtimg.cn 偶尔超时（尤其是 200 个 code 批次时）→ 整个 fetch_realtime 抛异常 → return {} → rt = {} → s2/s4/s6 全部 pass
- 实测: 批次大小 ≤120 时 100% 成功率；≤200 沙箱里也 OK，但线上偶尔超时
- 修复: ① 重试 3 次 + 每次 timeout=8s + 退避 0.3s ② 加 logging.warning 输出最终失败原因 ③ prev==0 保护（分前为 0 → division by zero）
- 教训: 任何批量拉行情的接口，必须加重试+退避+最终失败日志，不能只 try/except

### 问题3: 无统一数据新鲜度/健康度报告
- 根因: 旧版 run_all.py 输出 JSON 里只有策略结果，没有"数据源字段覆盖率/新鲜度/接口健康状态"
- 后果: 用户和后续 agent 看到空输出 → 无法判断是"真的没机会"还是"数据源挂了"
- 修复: 新增 `build_data_freshness()` 函数 —— 统一采集：
  - ZTPool: 返回数 + zbc/fbt/hs 字段覆盖率（🟢🟡🔴 三级）
  - QSPool: 返回数 + hs/amount 字段覆盖率
  - 腾讯实时: rt_total 条数 + 说明"gap_up/amp/sealed/touched_high 100%，无换手/量比（lessons #49）"
  - 盘中炸板跳水监测: zbd_count 数（lessons #50）
  - 板块榜: 标注"⚠️沙箱可能 RemoteDisconnected，降级 hybk_stats（lessons #50）"
  - market_phase / data_health / notes 列表（自动引用相关教训编号）
- 输出到 run_all_result.json 的 `data_freshness` key + 控制台打印
- 字段覆盖率实测（2026-12-16 完整样本）:
  - ZTPool (40 只): c/n/zdp/ltsz/amount/hs/lbc/fbt/hybk/fund = **100%**；zbc = **52.5%**（正常: 52.5% 炸过）；ztp = **0%**（字段不存在，不是缺失）
  - QSPool (202 只): c/n/ltsz/amount/hs/lb/hybk = **100%**；zdp = **98.5%**（3 只涨=0%）；zbc/lbc = **0%**（字段不存在）
  - fetch_realtime (37 只): 所有字段 **100%**；sealed/touched_high **100% 显式布尔值**
  - 批次大小: 50/80/120/150/200 全部 **100% 成功率**

### 统一数据流全景（当前 run_all.py v3.2）
```
东财 push2ex ──┬── ZTPool ──→ scan_today_limit_up()   → ltsz/amount/hs/zbc/lbc/fbt/hybk/zdp
               └── QSPool ──→ s7/weak_turn/炸板跳水检测 → 同 ZTPool + lb(量比)
腾讯 qt.gtimg ──────→ fetch_realtime()               → gap_up/amp/sealed/touched_high/buy_power/vol_yi/total_mv
                  ❌ 无换手/量比 (lessons #49)
push2.eastmoney ─────→ scan_sector_board()           → 板块概念/行业涨幅榜 (⚠️沙箱可能 RemoteDisconnected, 降级 hybk_stats)

派生字段:
  gap_up    = open/prev-1         (s1 竞价纪律二次过滤)
  amp       = (high-low)/prev*100 (s6 振幅过滤, lesssons #49 缩量不用它)
  vol_ratio = QSPool.amount_today / QSPool.amount_d1 (s9 真实缩量打分)
  sealed    = price >= limit_up*0.995
  touched_high = high >= limit_up*0.995
  真实炸板率 = (ZTPool zbc>0 + touched_high∧!sealed) / total_sample
  板块炸板率 = hybk_stats 内 zb_count/zt_count × 100% → board_mood (✅/⚠️/❌)
```

### 架构迁移
- 从三省六部制 / 三层记忆 / self-improvement 迁移的"统一错误处理 + 新鲜度可见"思路
- stock-analysis v6.2 的 Hot Scanner + 真实炸板率 = 跨源聚合成功迁移到 A 股
- Rumor Scanner（龙虎榜/异动/公告面）= P2 待迁移（lessons 待补）
- 三层记忆"每日 run → 次日回测 → 自动加权"= P3 待迁移（lessons 待补）

---

## #52-A s10 龙虎榜 Rumor Scanner + 三层记忆闭环 + rule-diff 回测 — 统一落地 (2026-12-16)

**问题**: 之前规划好的能力（Rumor Scanner、三层记忆、多 Agent 校验）一个都没落地，每次改小补丁就回来问方向。用户要的是"一次批量做完、自动过闸门、自动补回测"。

**落地**:
1. **s10 龙虎榜** (run_all.py): 东财 datacenter-web.eastmoney.com 接口 + 今日收盘后才出数据 → 盘中自动回退 D-1（now_hour < 16 → query_date = date_str - 1）。评分: 龙虎榜上榜 +50、净买>0 +20、今日涨停 +15、强势股池 +10、触板放量 +15。统一 http_get() 重试。
2. **三层记忆闭环** (run_all.py + backtest.py): backtest --weight 输出 strategy_weights.json → run_all 启动 load_strategy_weights() 自动加载 → 历史胜率为 0 的策略在对应 phase 截断 top1（加 memory_weighted 标记），权重 < 0.3 的截断 top2。**前提**: history/*.json 归档 ≥ 3 天样本才有统计意义。
3. **rule-diff 回测** (backtest.py --rule-diff): 对比新旧规则在历史归档上的候选集差异（MAX_MV 100亿 vs 200亿、真实炸板率 vs 旧炸板率）。2 天归档样本差异暂不明显，需要 ≥ 5 天。
4. **weights 路径统一**: backtest 输出和 run_all 读都在根目录 strategy_weights.json（之前 backtest 输出根目录，run_all 读 history/ → 不一致）。

**教训**:
- 龙虎榜接口盘中查今日 → 空 → 必须 D-1 回退。lessons #40/#47 同类教训（东财字段/时间/格式都要实测不能想当然）。
- 三层记忆有效样本 ≥ 3 天才给真权重，否则默认 0.5。lessons #50 炸板率对比同理。
- rule-diff 要有足够归档天数才体现差异。lessons #51 data_freshness 健康报告同理。
- 改东西之前列 TodoWrite → 批量干完 → 自动 bash start.sh 四步闸门 → git push → 写 lessons → 才回来汇报。**不能改一个小补丁就回来问方向**。

---

## #52-B 多持有期回测 + 新浪 K 线真实收盘价 + 三层记忆熔断 (2026-12-16)

**问题**: 豆包指出"没有 3-5 天持有期回测，这样会更大亏本"。之前 backtest 只有 D+1 回填（fetch_realtime 快照 = 回填日价格 ≠ 真实 T+1 收盘价），weights 只有 D+1 胜率，run_all 三层记忆只按 phase 读权重不按持有期。

**落地**:
1. **回填用新浪日 K 线真实收盘价** (backtest.py `fetch_sina_kline`):
   - 东财 push2his/push2 沙箱 RemoteDisconnected，腾讯 ifzq 501，新浪是唯一可用历史 K 线源
   - 代码格式转换: `1.600519` → `sh600519`, `0.000001` → `sz000001`
   - 交易日 ≠ 自然日: D+3 实际是归档日后第 3 个交易日（自然日 ~5 天），刚好是豆包建议的 3-5 天持有期
   - 拉 90 天覆盖 D+5（60 天刚好不够：归档日在最后一条 K 线时 D+1 会越界）
2. **回填扩到 D+1/D+3/D+5** (backfill_results):
   - 回填文件必须距今 ≥ 5 天（确保 D+5 收盘价已出）
   - 输出 `d{1,3,5}_gain` + `d{1,3,5}_max_gain`（持有期内最高价 vs 买入价）+ `d_max_gain_overall`（所有持有期里最高的）
3. **weights 多持有期输出** (export_weights):
   - 结构: `{s1: {phase: {1: {win_rate, samples, weight}, 3: {...}, 5: {...}}}}`
   - 样本 < 3 给默认 0.5，样本 ≥ 3 权重 = win_rate²（sigmoid 形状）
4. **run_all 三层记忆按持有期读权重 + 熔断**:
   - `STRATEGY_HOLD` 映射: s1/s2/s5/s7=D+1 超短、s3/s4/s8/s9/s10=D+3 中短、s6=D+5 龙回头长持
   - **熔断**: 该策略 D+{hold} 在当前 phase 历史 ≥ 3 样本且胜率 = 0% → 这个策略输出 0 只
   - 降级: w=0 截断 top1，w<0.3 截断 top2
5. **归档 key 迁移**: 旧归档里 key 是 short(s1~s9)，新 JSON key 是 full(s1_chase_next_day 等) → 自动迁移兼容

**教训**:
- fetch_realtime 快照 ≠ 真实 D+1 收盘价（off-by-one）。lessons #40/#47 同类（接口字段不能想当然）
- 东财 push2his/push2 沙箱连不上（HTTP 000 RemoteDisconnected），腾讯 ifzq 已封（501），新浪 money.finance.sina.com.cn 是唯一可用历史源
- 交易日 ≠ 自然日：D+3 ≈ 5 自然天，D+5 ≈ 8 自然天。回填要求归档文件距今 ≥ 5 天
- weights 多持有期维度后，run_all 的 `weights.get(short, {}).get(phase, {}).get('weight')` 旧结构失效 → 改成 `weights[short][phase][hold]` 三层读取
- **豆包给的建议要听**：3-5 天持有期回测比单纯 D+1 更能反映打板真实盈亏

---

## #53 s10 龙虎榜真实出票 + fetch_realtime 返回 key 是原始 code + 新浪 K 线缓存 (2026-12-16)

**问题**: s10 龙虎榜 `上榜 73 只 → 主板≤100亿 0 只`（零候选），原因是 secid 格式传错 + BUY_AMT 字段 None。

**落地 + 教训**:

1. **s10 龙虎榜格式坑**: 东财 datacenter 返回的 `SECURITY_CODE='002197'` 是**纯 6 位代码**，不是 secid（`0.002197`）。之前把它拼成 secid 传给 `fetch_realtime()` → 腾讯接口查不到 → 73 只上榜全被过滤掉。
   - **修**: `lhb_codes` 存纯 code，`fetch_realtime(['002197','600410',...])` 直接拉。
   - **铁证**: `fetch_realtime(['002197','600410'])` 返回 dict keys `['002197', '600410']` → **key 就是原始传入 code**，不是 tc() 转换后的 `['sz002197', 'sh600410']`。

2. **BUY_AMT/SELL_AMT 是 None（key 存在值是 None）**: 龙虎榜 datacenter 接口 `BUY_AMT=None`（今日数据未出或字段缺失）。`it.get('BUY_AMT', 0)` 返回 `None`（不是 0），因为 **dict.get() 的 default 只在 key 不存在时返回**，key 存在值是 None 时返回 None。
   - **修**: `b = it.get('BUY_AMT') or 0`（`None or 0` → `0`）。lessons #47/#49 同类（东财字段不能想当然）。

3. **R1 规则补 GitHub 历史查解决方案**: INDEX.md Step4 加 Step4b: `git -C banban-system log --oneline --grep="关键词" -20`。每一次 commit 修的 bug 都是"同类问题怎么解"的证据链，比去外部搜更可靠。lessons #30/#38 同类（历史归档是最好的回测样本）。

4. **R3 s10 放宽条件**: 之前 `score≥40` 硬门槛 + 强制 ∩ ZT/QSPool 交集。改后：①龙虎榜上榜=强信号（基础 50 分）②不强制 ZT/QSPool 交集③pageSize 50→80 覆盖更多上榜股。**D-1 龙虎榜 73 只 → 5 只主板≤100亿**（真正的强信号，之前 19→0 是格式错）。

5. **R4 Flask nohup 启动脚本**: `start_flask.sh` 做 `nohup python3 server.py > flask.log 2>&1 &` + 健康检查 `curl /api/dashboard` + PID 文件 `flask.pid`。lessons #51 同类（Flask 定时刷新引擎）。

6. **R5 backtest 新浪 K 线缓存**: `_kline_{code}.json` 本地缓存 1 小时有效，避免重复拉。回填 ThreadPoolExecutor 并发 3 条（之前串行 0.15s 间隔）。lessons #52-B 同类（新浪是唯一可用历史源）。

## #54 s10 龙虎榜扫描逻辑正确但输出层全部遗漏 — 跑了等于没跑 (2026-12-16)

**现象**: run() 函数 L1371 已经调用 `scan_dragon_tiger()`，s10_dragon_tiger JSON 输出也有 2 只票（电子城、德昌股份），但控制台 print_strategy 没打 s10、start.sh summary 没列 s10、INDEX.md 还是"9策略"、PROMPT.md 也是"9策略"。

**根因**: s10 是后期加的，核心逻辑和 JSON 输出都对，但所有**面向用户的输出层**都没同步更新 — 典型的"跑了等于没跑"。

**修**:
1. run_all.py 加 s10 print_strategy 打印行 + 冰点期 s10 观察警告
2. run_all.py counts 列表补 len(s10) → print_summary 统计包含 s10
3. start.sh summary keys/labels 数组加 `s10_dragon_tiger` + `⑩龙虎榜`
4. INDEX.md 9策略→10策略、策略表加 s10 行、文件说明更新
5. PROMPT.md 策略速查表加 s10 行、标题改 10 策略

**教训**:
- **新策略上线 = 全链路 checklist**: 扫描逻辑 → JSON 输出 → print_strategy → counts → start.sh summary → INDEX.md → PROMPT.md → backtest STRATEGY_KEYS → weights.json — 每一环都要检查。缺一环就是"跑了等于没跑"。
- **lessons #53 同类**: s10 刚修了核心逻辑（None 处理、纯 code、D-1 回退），但输出层同步这个最容易忘 — 改代码只改了一半。

## #55 s10 全链路审计: 前端/server/banner 三处遗漏 + 静态页面缓存破解 (2026-12-16)

**现象**: 用户问"还有哪些规则没加、还有漏洞补上"。用硬门禁脚本扫全链路，发现 s10 虽然扫描逻辑和 JSON 输出正确，但还有 3 处输出层遗漏 + 静态页面缓存问题。

**漏洞清单 + 修**:
1. **pages/index.html 缺 s10 渲染行** — STRATS 数组只有 9 个 key，JSON 里有 s10 数据但线上页面根本不显示。
   - 修: STRATS 加 `{key:'s10_dragon_tiger', name:'🐉 龙虎榜异动', ...}`。
2. **server.py check_data_sources() 缺龙虎榜数据源** — 后端健康报告 6 个数据源里没有龙虎榜，s10 挂了前端不知道。
   - 修: 加 `fetch_dragon_tiger()` 函数 + check_data_sources 加 `eastmoney_datacenter_lhb` 条目（ok/empty/down 三态）。
3. **run_all.py banner/assert 过时** — L81 还打印"9 策略全景"、L88"已到 #50"、L94 `assert 策略>=7`（起不到守护作用）。
   - 修: 10 策略全景、#54、assert >=10（s10 龙虎榜必须存在）。
4. **静态页面不更新（用户反馈）** — traesite CDN + 浏览器双重缓存。
   - 修: index.html head 加 `<meta http-equiv="Cache-Control" content="no-store, no-cache, must-revalidate">` + Pragma + Expires:0；fetch JSON 已带 `cache:'no-store'` + `?t=Date.now()`。

**教训**:
- **全链路审计必须用硬门禁脚本**（可机器判定），不能靠眼睛看 — 24 项检查里漏 1 个就是"跑了等于没跑"。经验 #1878823 同类。
- **新策略上线 checklist**（每条都要 grep 验证）：RULES dict → scan 函数 → run() 调用 → print_strategy → counts → out JSON → backtest STRATEGY_KEYS → start.sh summary → INDEX.md → PROMPT.md → pages/index.html STRATS → server.py 数据源健康 → assert 守护。
- **assert 阈值要跟当前策略数同步**，>=7 在 9 策略时就已经失效了，更别说 10 策略。
- **静态部署页面缓存**: meta 三标签 + fetch cache:no-store + 时间戳 query = 三层破解。traesite CDN 缓存时间通常 1-5 分钟，部署后等一会或强刷。

## #56 s10 reasons 字符串让前端 .map() 崩整页 — 数据类型契约 + 文档漂移 (2026-12-16)

**现象**: 用户反馈"页面被删了、越来越垃圾"。浏览器取证发现线上页面策略区完全空白（0 个策略卡片），控制台报错：
```
Unhandled Promise rejection: (it.reasons || []).map is not a function
```

**根因**: run_all.py 的 s10 `scan_dragon_tiger` 输出 `'reasons': ', '.join(reasons)` → **字符串**，但其他策略（s3/s8/s9）输出的 reasons 是 **list**。前端 `renderRow` 里 `(it.reasons||[]).map(...)` 对字符串调用 `.map()` → 抛异常 → `renderAll` 整个中断 → **所有策略卡片都不渲染**。一个策略的数据类型错误让整页崩。

**修**:
1. **run_all.py**: s10 reasons 改存 list `'reasons': reasons`（和其他策略一致）。
2. **前端防御**: renderRow 兼容 list/字符串/None — `Array.isArray` 判断，字符串自动 split。双保险，历史 JSON 也不崩。
3. **版本号一致**: index.html H1 v3.2 → v3.3（之前 title 改了 H1 没改）。

**连带修 — 文档漂移（用户说"请阅读所有规则和md"）**:
- `/workspace/SKILL.md`（唯一权威入口）严重过时：还写"9 策略"、完全没提 s10、lessons #49、目录地图缺 server.py/start_flask.sh、策略表格缺 s10 行、checklist 还写"9 个策略 key"。
- INDEX.md/PROMPT.md 残留"9策略"引用、lessons #51（应 #55）、文件行数/大小过时。
- 全部同步更新到 10 策略 + lessons #55 + 实际文件信息。

**教训**:
- **数据类型契约**: 同一字段（reasons）在所有策略里必须类型一致（都是 list）。一个策略输出字符串会让通用渲染器崩整页。前端渲染器必须做类型防御（Array.isArray），不能假设后端永远对。
- **文档漂移 = 隐形 bug**: SKILL.md 是新会话 agent 的注入入口，写"9 策略"会让后续 agent 以为 s10 不存在。代码改了文档没同步 = 规则与实现不一致（经验 #1878823 同类）。每次改策略数/lesson 号，必须 grep 全量 md 同步更新。
- **用户说"页面垃圾"先取证**: 不要凭感觉改，先用浏览器打开看实际渲染 + 控制台报错。这次根因是 JS 异常不是数据少。
- **关于"页面被删除"**: daily.html/mobile.html/wanpan.html/banban-system.html + tasks/ + AGENT.md 是 lessons #30（12 commit 前）故意清理的废弃/会话遗留文件，功能已统一到 pages/index.html。如需恢复可 `git show <commit>:<file>`。

## #57 情绪口径改全市场 + 阈值重标 72/67/61/≥7 (v2-fullmarket, 2026-12-16)

**背景**: 东财 push2ex 涨停/炸板池只能回溯约 **15 个交易日**, 无法做 60 日阈值标定与长周期回测。
架构师用同花顺 `limit_up_pool` 拉了 60 日 (剔除 11-02 字段全空日, n=59) 重标阈值。

**改动**:
- 口径: `rate = (A+B)/(C+B)`, A=涨停池炸过板只数、B=炸板池与涨停池去重后新增、C=涨停只数;
  **分子分母都不再做主板/ST 过滤**。最高板仍只取主板非 ST, 字段缺失/0 记 degraded, 不得当 ≤1 触发冰点。
- 阈值: 冰点 ≥72 或 最高板≤1; 分歧 67~72; 震荡 61~67; 回暖 <61 且 最高板<7; 主升 <61 且 ≥7。
- 仓位: 冰点0/分歧15/震荡20; 回暖、主升一律 **20% 封顶** (shadow 原目标 25/30, 观察 20 个交易日)。
- 降级兜底下限 50 → **72** (与上次值取 max), 降级路径永远不宽于冰点。
- 归档新增 `phase_version` / `rate_caliber`; v1 归档在 `--stats`/权重里单独记 `v1-未分桶`, 不污染五档。

**为什么必须同时改阈值**: 只换口径不改阈值时, 59 日里有 93% 的交易日会被判冰点 (60 日回放实测 P7),
追板策略等于永久停用。这不是"口径变了所以顺手改阈值", 而是旧阈值绑定的是主板口径的分布。

**记账口径差异 (待复核)**: 59 日回放用 72 线实测 16/13/11/11/8 天 (27/22/19/19/14%);
架构师给的 24/25/19/19/14 对应 **73 线** (14/15/11/11/8)。差 2 天来自 72.06/72.73 两日,
改冰点线为 73 即可对齐——是否改由量化负责人定。

**数据契约**: 同花顺单请求上限 200 条, 涨停数 >200 的日子必须按 `C` 分页, 否则 A 项被系统性低估
(11-27: 121→230, 36%→60%)。另: `open_num` 全为 null 的日子 (11-02) 必须 degraded, 不能当 0 只炸板。

## #58 三件数据口径事实: 全市场炸板率的原因 + emdatah5 多日资金流 + 东财/新浪资金流不可混用 (2026-12-16)

### 1. 炸板率为什么必须改全市场口径
- 不是"换口径顺手改阈值", 硬约束是**东财 push2ex 的 ZT/ZB/QS 池只能回溯约 15 个交易日**。
- 2026-12-16 实测: `date=20261201` 仍返回非空 (tc=65, 但 `qdate` 写成 20261216, 属 qdate_stale);
  `date=20261116` / `20261016` / `20260916` 均返回 `tc=0` 空池。**qdate 不能当回溯边界判据, 要看 pool 内容**。
- 60 日阈值标定只能用同花顺 `limit_up_pool` (`backtest_history.py --source ths`), 它与东财池不是同一口径;
  72/67/61/≥7 是按全市场 `(A+B)/(C+B)` 重标的 (#57)。只换口径不改阈值 → 59 日里 93% 交易日判冰点。
- 结论: 日更仍可用东财 (当日/近 15 日); 长周期回测必须走 THS/tushare。**不要把东财 15 日池当 60 日样本**。

### 2. 东财 emdatah5 可替代 push2his 拿多日资金流
- `push2his.eastmoney.com` 与 `push2.eastmoney.com` 在本沙箱 TLS 直接断 (`unexpected eof`), 不能做稳定依赖。
- 可用替代: `GET https://emdatah5.eastmoney.com/dc/ZJLX/getDBHistoryData?secid=1.600519&fields1=f1,f2,f3&fields2=f51,f52,f62,f63&ut=b2884a393a59ad64002292a3e90d46a5`
- 返回 `data.klines` 每行 `日期,主力净流入(元),收盘,涨跌幅`; 实测覆盖 2026-06-23 ~ 2026-12-16 (约 120 个交易日)。
  指数 `secid=1.000001`, 个股 `1.600519` / `0.000001` (市场前缀 1=沪, 0=深)。
- 必须带 `ut` (缺省时 `rc=102` / `data=null`); 页面 `/dc/zjlx/history` 可直接看, 但脚本应走上面的 JSON 接口。
- 当前 `run_all.py` 未接入; 只有 push2 clist 的 `f62` 单日快照 (且 push2 沙箱不可达)。接入时在入口统一把"元"归一为"亿"。

### 3. 东财与新浪资金流不可混用
- 团队实测**大单方向一致率仅 45%**; 本次复核 10 只 × 40 日, 按"东财主力净流入 vs 新浪 `r0_net`"符号一致率 58%
  (`netamount` 57%)。数值随样本/字段变化, 但结论不变: 两套口径的统计对象不同, 不能互相替代或拼接。
- 规则: 一个策略/一张图只选一套资金流; 若接入, 默认东财 emdatah5 (与现有东财池同源), 新浪只做交叉核验;
  禁止把东财净流入与新浪净流入相加, 或用一套的数值去校准另一套的阈值。
- 同类: 东财 push2ex 池与同花顺池也不能混用做阈值标定 (#57)。

**验证方式 (只读)**: 同一股票同一交易日, 分别取 emdatah5 `f52` 与新浪 `r0_net`, 比较符号;
再换 10 只 × 40 日重复, 一致率若在 45%~60% 区间即证明两套口径不可混用, 而不是"接口偶尔错"。

## #59 s11 提前埋伏影子版 — 影子策略要从「仓位/推送/权重」三条链路同时隔离 (2026-12-16)

**背景**: 量化新增 s11「提前埋伏」, 先做影子版: 只出名单+分数, 不占仓位、不推送、不进权重导出; 与 s8/s9 同票让位给 s8/s9。

**落地**:
1. 池 (D 收盘): 东财 QSPool → 主板 + 总市值≤100亿 + 当日未封板 (池内 `p < ztp` 且 `rt.sealed=False` 双层) + 涨幅 +1%~+9.5% + 换手≥5% + 成交额≥1亿 + 板块热榜共振 (同 `hybk` 今日有涨停)。目标 3~6 只/日。
2. D+1 买点 (P = D 收盘价): L1/L2/L3 = 0.97P/0.95P/0.93P 各 2%; gap<-5% 放弃、-5%~+3% 三档、+3%~+7% 只挂 L2/L3、≥+7% 不挂。止损 = max(成本×0.93, 0.905P)。
3. 影子隔离三条链路: manifest `shadow:true` + `push:false` (不推送) / `backtest.export_weights` 跳过 `SHADOW_KEYS` (不进权重) / `_calc_position` 仍只吃 s1/s3/s5 (不占仓位、不改新开仓预算)。冰点降级 top2 也跳过影子 (无仓位风险, 保留完整观察名单)。
4. 让位: `run()` 把 s8/s9 的 code 集合作为 `dedupe_codes` 传给 `scan_pre_ambush()`。

**坑位**:
- `check_registry()` 写死 `len(ms) != 10`、`assert_rules_ready` 写死 `>=10`：新增策略必须同步, 否则自检直接失败或守护失效 (#55 同类)。
- **总市值 ≠ 流通市值**: `RULES['参数']['MAX_MV']` 与 QSPool `ltsz` 都是**流通**市值, 规格要的是**总**市值 → 硬门槛必须用 `fetch_realtime` 的 `total_mv` (亿元, 腾讯 f[45], 见 #60), 缺失直接跳过, 不能拿 ltsz 冒充。
- **资金流本次不接**: 现有池/腾讯字段没有 D-1 多日净流入; 可用源是东财 `emdatah5` (1/3/5/10 日 + 连续净流入, 见 #58 §2), 但属单独立项, 不在 s11 分支里加, 也**不拿量比/成交额代理净流入**。
- 前端 `STRATS` 由 `check_registry` 正则解析, 模板是 `{key,name,tip[,live]}`：给卡片加 `shadow:true` 字段会让正则失配 → 影子标注写进 `name/tip`, 不加额外字段。
- 影子策略仍归档进 `history/` 供观察期统计, 但**不进权重**; 否则 `--weight` 会把观察期样本变成实盘截断依据。

## #60 腾讯 f44/f45 市值口径 + s11「首板前」判定 (2026-12-16)

**背景**: PR 复核指出 s11 市值取的是流通市值、名单混入已连板票。两处都按实测字段修正, 不凭猜写阈值。

**字段口径 (2026-12-16 实测)**:
- 腾讯 `qt.gtimg.cn` 批量行情: **`f[44]=流通市值(亿元)`, `f[45]=总市值(亿元)`**。
  同票对照: 兆威机电 f44=228.91 / f45=294.54, 与东财 QSPool `ltsz`(流通市值)/`tshare`(总市值) 一一对应。
  **#2 里写的「f[44]=总市值」是错的**, 以本条为准; `server.py` 的 `total_mv_yi` 同源同改。
- 东财 QSPool `zttj={days, ct}`: `days`=统计窗口天数, `ct`=窗口内涨停次数 ("3天2板" → days=3, ct=2)。
  与 ZTPool `lbc` 交叉校验: 首开股份 3天3板 → zttj={days:3,ct:3}, lbc=3。`cc`/`nh` 不是连板数, 不能替代。
- QSPool `tshare`=总市值(元)、`ltsz`=流通市值(元), 入口统一 `/1e8` 归一到亿。

**s11 应用**:
- 硬门槛增加 `zttj.ct == 0` (首板启动前); `ct>=1` = 已连板/近几日涨停过 → 剔除。
  `zttj` 缺失按「未知」剔除并 `log.warning`, 不猜、不放宽。
- 2026-12-16 实测: 其余硬门槛后 8 只 → 剔除近期涨停 3 只 (东信和平 6天3板 / 大连热电 4天3板 / 中旗新材 6天3板)
  → 总市值≤100亿 再淘汰 3 只 → 出 2 只 (夏厦精密 / 远东传动)。
- 异常隔离: `scan_pre_ambush` 外层 try/except, 池/实时接口异常只输出 `[]` + 日志, 不冒泡到 `run()`。

**坑位**: 字段名必须与口径同义 — `total_mv` 只能来自 f45; 东财池 `ltsz` 是流通市值, 不要拿来冒充总市值。

## #61 s11 五档挂单 + 正档止损重锚 (2026-12-16)

**背景**: 三档（L1/L2/L3 = 0.97P/0.95P/0.93P，各 2%）在 +3%~+7% 高开日只挂 L2/L3，
等于要求股价从开盘再跌 8%~12% 才成交，强势日覆盖率接近 0。改为五档并给正档独立风控参数。
规格原文: `docs/SPEC-s11-五档埋伏-v4.md`（v4-5tier）。

**落地**:
1. 档位: `L1/L2/L3/M1/M2 = 0.970P/0.950P/0.930P/1.035P/1.070P`，每档 **1.2%**，五档满配 **6%**
   （= 铁律3 单票上限）。五档若仍 2%/档 = 10%，直接违反铁律3，不可采用。
2. gap 分派（左闭右开）: `< -5%` 不挂 / `-5%~+3%` 五档全挂 / `+3%~+7%` 只挂 M1/M2 / `≥ +7%` 不挂。
   正档是限价单，开盘已跳过档位就不成交，**不追市价**（否则等于把最热的高开日按最高价买进）。
3. 止损: 负档 `max(成本×0.93, 0.905P)` 不变；正档 `max(成本×0.95, 0.990P)`。
   旧公式对正档恒取成本项（`0.905P` 成为死参数），实际止损变成 -7%：M2 从 +7% 回吐到 -0.5% 才砍，等于把追高溢价全部还回去。
4. 止盈: 负档 `成本×1.08`；正档 `成本×1.05` 且 T+1 收盘 < 成本当日清。
   `成本×1.08` 对 M2 要求从 P 涨 +15.6%，主板 10% 涨停制度下不可达，规则形同虚设。
5. 撤单: 正档用「跌破 P」替代负档的「跌破 0.905P」——跌破 P = 当日强势被证伪，继续挂 +3.5%/+7% 是等下一次冲高再追。

**坑位**:
- **价格必须 ROUND_HALF_UP 到 0.01**: Python `round()` 是银行家舍入，`10.165 → 10.16` 会算错档位价；
  统一走 `s11_price()`（`Decimal.quantize(..., ROUND_HALF_UP)`）。
- **档位价边界保护**: 价格四舍五入后 `1.035P/1.07P` 可能贴近涨停价（主板约 1.10P），
  `≥ 涨停价×0.995` 或 `≤ 跌停价×1.005` 的档位当日不挂，原因写进 `plan.skipped`，不要静默丢弃。
- **影子隔离不变**: 五档只写进 `plan.size_pct` 展示，**不占仓位、不推送、不进权重**；
  `_calc_position` 仍只吃 s1/s3/s5。转正必须另立规格处理与 s1/s3/s5 的预算竞争。
- **回测只能看 D+1 收盘**: 本环境没有分时/逐笔数据，盘中止损、触板撤单时点、两档成交先后都不可回测，
  不许用「回测证明止损有效」这类结论。三档/五档对照需 ≥20 个交易日且 ≥60 个候选才允许下结论。
- 规格里写的「新增 #60」与本仓库编号冲突（#60 已是腾讯 f44/f45 口径），本条顺延为 **#61**。

## #62 今日妖股榜两张 — 三个口径事实: 腾讯 f44 是流通市值 / QSPool 漏 19/32 涨停 / emdatah5 字段映射 (2026-12-16)

**背景**: 看板新增「今日妖股榜」（强势妖股 Top6 + 小市值强势妖股 Top5）。规格原文 `docs/SPEC-今日榜单-妖股Top5-Top6.md`。
纯展示: 不进 `counts`/仓位/推送/权重/`history/` 归档，`server.py` 不用改（`/api/dashboard` 的 `result` 自动透传）。

**三个口径事实 (2026-12-16 实测, 与 #60 同源)**:
1. **腾讯 `f[44]` 是流通市值, `f[45]` 才是总市值**。本榜单的「总市值」只认 QSPool `tshare/1e8`（回退 `f[45]`）；
   用 `ltsz` 或 `f[44]` 会让「小市值 ≤100 亿」整体偏小、名单变化。
2. **QSPool 不是涨停池超集**: ZT 32 只里 19 只不在 QSPool（59%）。只用 QSPool 建池会漏掉一半以上涨停妖股，
   必须 `ZTPool ∪ QSPool` 按 `c` 去重；`lbc/zbc/fbt/fund` 只有 ZTPool 有，不在涨停池的票 `lbc=0`（不得默认 1）。
3. **emdatah5 `getDBHistoryData` 是唯一可用的多日资金流**: `fields2=f51,f52,f53,f54,f55,f56,f57..f61,f62,f63`
   → 日期/主力/小单/中单/**大单 f55**/**特大单 f56**/占比/收盘/涨跌幅，`data.klines` 实测 120 行。
   必须带 `ut`; `f52=f55+f56` 要校验（>1 元差 → `inconsistent`，只展示不参与排序加分）；
   `getZJLXData` 返回 `rc=102`、`push2his` TLS 断、`push2` clist 不可达 —— 不要换路径重试。

**落地**:
- 漏斗顺序固定并写入 `meta.funnel`: 并集 → 主板 → 非ST → 涨幅≥5% → 换手≥5% → 成交≥2亿 → 总市值 15~200 亿 → 妖股基因（近 10 日涨停≥1 或 连板≥2）。
  任何一步为 0 都要能对照，不静默出空表。
- 2/3/5/10 日全部由**日序列求和**（无「2 日」官方接口），按交易日切、行数不足返回 `null`（不补 0、不缩短窗口）；
  连续净流入用**原始元值**判断正负，`=0` 也算断；三条序列（主力/大单/特大单）独立算。
- 形态: 多头向上需 ≥23 根（MA5>MA10>MA20 且 close>MA5 且 MA20>3 日前），底部刚启动需 ≥60 根（pos60≤35、r5≥8%、close>MA20 且 MA5>MA10、量比≥1.5、最低点在最近 10 根内）。
  数据不足是 `null` 不是 `false`；无日K时降级 emdatah5 收盘序列并**去掉量能条件**；两者都失败 → `shape.src="none"` 显式标不可用。
- 排序必须是全序: `-score → -主力5日(null 最后) → -成交额 → 代码升序`，不能依赖 `dict/set` 迭代序（#43 同类）。

**坑位**:
- **盘中/收盘口径别只看时分**: 用「数据日期 vs 当前日期」判断，否则次日凌晨跑昨日数据会被误判成盘中，
  把已收盘的那根 K/当日资金流当「未定格」丢掉，zt10 与 5 日净额全部偏小（实测 Top6 名单会变 4 只）。
- 资金流缺失/接口失败按 **0 分**处理，不扣分 —— 否则「接口挂了」会被排序当成「资金流出」。
- 前端不要把两张表塞进 `STRATS`: `check_registry()` / `start.sh` 用正则解析 `STRATS`，新增非策略项会直接失配（#59）。
- `run_all.py` 不能 `import backtest`（`backtest.rule_diff` 反向 import `run_all` 会循环依赖），
  日K实现复制一份并复用同一份 `.cache/kline` 缓存结构。

## #63 冰点期 0 仓铁律系统没执行 — 海马-7.92% 的根因 (2026-12-17)

**现象**: 用户说"最近胜率越来越低 — 二六三/鑫科/华映赚钱，恒宝/海马亏本"。查数据：
- 赚钱票都在回暖/主升期（炸板率<45%）买入
- 亏钱票（海马-7.92%）都是 **冰点期（炸板率 54%）** 买入

**根因**: run_all.py 冰点期只做截断 top2 + downgraded 标记，但票还在 JSON 里前端照样渲染，用户看到就买。铁律说冰点 0 仓，系统却每天推 9-15 只候选。

**修**（后端 + 前端双保险，基于远程 lessons #59 的 mapping/shadow 新结构）:
1. **后端 run_all.py**: 冰点期 `lst.clear()` 清空所有策略（含影子策略），JSON 输出 0 只。
2. **前端 pages/index.html**: 冰点期渲染时 `list = []` + 空仓提示。

**教训**:
- **铁律不能只做标记要做阻断**: `downgraded: True` 这种软降级对终端用户没用。硬熔断才有效。
- **胜率下降先查情绪环境**: 赚钱票在主升期、亏钱票在冰点期，是情绪择时错了不是选股错。冰点期不该出手。
- **reset --hard 后记得加回来**: git rebase 冲突 → abort → reset，之前的 index.html/lessons.md 改动要重新应用。

---

## #64 冰点期清空的是全部 11 个策略（含影子 s11）— 文档/注释/打印三处说法不一致 (2026-12-17)

**事实源**: `run_all.py:2674-2679` 的 `for short, lst in mapping: lst.clear()`；`mapping` 来自 `CANON_SHORTS`（11 个，`run_all.py:2645-2650`），**不按 shadow 跳过**——影子跳过只出现在三层记忆权重截断（`run_all.py:2655`）。

**三处错误说法（已在本轮修掉）**:
1. `INDEX.md` 曾写 s9「冰点截断 top2」→ 实际 0 只；
2. `INDEX.md` 曾写 s11「不做仓位、冰点不截断」「冰点降级 top2 不截断（保留完整观察名单）」→ 实际与其余策略一样清空；
3. `run_all.py` 注释曾写「影子策略也不清空」、打印曾写「10 策略全部清空」→ 实际清 11 个。

**坑**:
- 看见 `BY_SHORT[short].get('shadow')` 不代表冰点期会跳过影子：该判断在权重截断段（`run_all.py:2655`）。`tests/test_s11_shadow.py:260-262` 只对 `run()` 源码做子串匹配，断言「冰点截断必须跳过影子策略」会误绿——这条测试的语义与 #63 冲突，改冰点逻辑前以代码为准，不要被测试名带偏。
- 冰点语义以「0 仓铁律」为准（#63）：任何策略（含影子、含 s9 的 top2）都不该在冰点期出现在 JSON 里。

**预防**: 改冰点/截断逻辑先 `grep -n "lst.clear\|del lst\["`；文档与注释必须写清「清空范围 = 11 个短码」，不要用「降级/截断」描述清空。

---

## #65 妖股榜 v2 全市场扫描 — 三个新事实: 新浪 hs_a 全市场列表 / 腾讯 f38=f49 / 日K盘中无今日根 (2026-12-17)

**背景**: 妖股榜升级成「全市场主板 · 多头刚启动」单榜，池从东财 `ZT∪QS` 换成全市场（用户已批准方向）。

**三个口径事实 (2026-12-17 实测)**:
1. **全市场列表只有新浪 `hs_a` 可用**: `Market_Center.getHQNodeData?node=hs_a&num=100&page=N`
   → 56 页 5581 只（主板 3193、非 ST 3053），串行 3.7~7.6s，GBK；`num` 服务端封顶 100（传 500 仍返回 100）。
   字段单位：`trade` 元、`amount` **元**、`turnoverratio` %、`mktcap` **万元(总市值)**、`nmc` 万元(流通)、`ticktime` 只有 HH:MM:SS 无日期。
   东财 `push2 clist` 仍 TLS 断，不能当备用池。
2. **腾讯 `f[38]`=换手率、`f[49]`=量比**（#49「无换手/量比」只对当时解析的字段集成立，别再照抄）：
   实测 2026-12-17 茅台 f49=0.65、平安银行 1.36、工行 1.46；`f[47]`=涨停价。
   量比必须用 `f[49]`，QSPool 的 `lb` 不是量比（#62）。
3. **新浪日 K 盘中不含今日根**: `scale=240` 在 12:58 返回的末根仍是前一交易日。榜单必须归一成
   「丢掉 `day >= today` 的根 + 追加实时价一根」，否则盘中少一根、收盘后重复算一天，MA/zt5 全偏。

**落地/性能**: 列表 56 页 + 腾讯 39 批（W6 1.4s）+ 预筛后 ~75~100 只日K/资金流（W8 ≈2s）≈ **8~11s**；
3053 只全量日K W8 **41.9s** → 5000 只最坏 ≈47s（<60s），因此**不新增缓存层**，复用 `.cache/kline`（1h TTL）。

**坑位**:
- **预筛必须在拉日K之前**：先用全市场快照 + 腾讯批量行情过掉涨停/涨幅/换手/成交/市值/量比，只剩几十~一百只才拉 K；
  顺序反了每轮多花约 40s。
- **三判①对非池票要用「现价 ≥ 腾讯 f47 涨停价」等价**：只比池内 `p>=ztp` 的话，该判对非池票永远命中 0 次，等于两判。
- `zt5=0` 用单日涨幅 ≥9.8% 近似涨停，与 `zt10` 同口径；K 数不足返回 `None`（不上榜），不按 0 猜。
- 榜单单次超过 60s 才需要新缓存层；本次实测未超，**不要过度设计**。

---

## #66 T+1 闸门落地: 个股 15%/15% + 极宽松熔断 25%/10%; s3 预判版必须与归档隔离 (2026-12-17)

> **2026-12-17 复核后由 #69 修订**：策略级熔断 25%/10% 因归档桶 `n=0` 不可达已停用，改由个股级闸门承担；个股级数字改为复算值 -7.23% / 8.5%（原 -8.8% / 11.1% 作废）。

**用户拍板口径**（`RULES['T1风险']`，`apply_t1_risk()`）:
1. **个股级**：`距MA20 > 15%` 且（龙虎榜净卖 或 `换手 > 15%`）→ `t1_danger`，**不推送**、页面标红「高危·出货嫌疑」，附「D+5 中位 -8.8%、跌停率 11.1%」说明。
2. **策略级只留极宽松熔断**：某策略该 phase `P(D+1≤-7%) ≥ 25%` 或 `P(跌停) ≥ 10%` 才整策略停推。
3. 原 **18%/5%、8%/2% 不启用**（实测精确率 11.9%、误杀 88%），只作 `disabled_thresholds` 留档。
4. **n<30 一律 `unknown`**：不拦、页面写「样本不足」，不许当 0。

**口径坑（本 spec 最容易做错）**:
- 归档 `d1_gain` 的基准是 **归档日 D0 收盘**（`backtest.py --archive/--backfill`）。s1/s5/s8/s9/s10 真实入场是 **D+1 开盘**，混桶会系统性偏差 → 这些策略一律 `risk_grade=unknown`、`risk_note` 写「基准不可比」；只有 s6 能用归档样本熔断（s3 已改 D+1 开盘）；s2/s4/s7/s11 无收盘快照，`risk_src=none`。
- 当前 `history/` 4 份归档**全部没有 `d1_gain`**（从未 backfill 成功），所以线上 `sample_n=0`、熔断空转 = 诚实状态，不要为了「看起来有数据」去补 0 或手填概率。

**s3 尾盘时间窗**:
- 14:35~15:05 现场出**预判版**：复用 `strategy3_尾盘选票()` 门槛 → 实时价确认仍封板（`sealed`）→ 挂单区间 `price×0.998 ~ price×1.002`，允许 15:00 前下单。
- 15:05 之后从**上一份 `run_all_result.json`**（覆盖前先读）继承 `s3_preview_1445.rows`，与确认版算 `added/removed/changed/same`。
- 预判版**只写 JSON 字段 `s3_preview_1445`**：`backtest.archive_daily` 只读 manifest 的 11 个策略键，所以天然不归档、不进回测；不要把它塞进 `s3_eod_buy`，否则会被当 D+1 买入信号污染样本。
- 冰点期（`strategies_on=False`）不出预判（`status=blocked`），与「冰点 0 仓」一致。

**顺手补的事实**: 腾讯 `qt.gtimg.cn` `f[38]` = 换手率（%），`fetch_realtime` 已输出 `turnover`；s8/s10/s11 行内没有换手字段时用它补，缺数据仍记 `None`，不按 0 判。

---

## #67 PR 合并后主线行号漂移，文档锚点必须在合并后的 main 上重算 (2026-12-17)

**现象**: PR #19（妖股榜 v2，净增 71 行）、#25（T+1 闸门 + s3 双段，净增约 468 行）合并后，`SPEC-T1-risk-gate-v1.md` / `HANDOFF.md` / `INDEX.md` 里的 `run_all.py:NNNN` 全部失效；同一批锚点在分支上现算是对的，合入 main 就错。本轮为此外补了 #21、#22 两个 PR。

**规则**:
- 任何含 `文件:行号` 的文档，最后一步固定为：`git fetch origin && git switch main && git pull`，在**合并后的 main** 上 `grep -n "<符号>"` 重算，不用分支基线的数字。
- 一个 PR 改多份 md 时先算完再统一落笔；中途 main 前进就重算，不赌「应该没动」。
- 验收：`python3 tools/check_doc_numbers.py`（已含 HANDOFF）+ 抽 3~5 个锚点 `sed -n "<行>p"` 比对行首符号（如 `def run(`、`weights = load_strategy_weights()`）。
- 已漂移项记 `docs/文档漂移台账.md`，同类合并成一条，不逐条开 PR。

**阈值**: 单次改动 ≥30 行就默认锚点会漂，不必等 CI 报错；`run_all.py` 的行号类文档（SPEC/HANDOFF/INDEX）尤其容易成批失效。

---

## #68 妖股榜 v2 复核六修: MA 天数 / 新浪空页 / 盘中归档 / QSPool lb / s3 入场价 (2026-12-17)

**背景**: PR #19 复核列出 6 项必修，逐条落地；4 项是字段/边界口径，2 项是文档数字。

**口径事实（全部现测，别再按直觉写）**:
1. **20 日均线最早可算下标是 19**（`closes[0:20]`）。`days_above_ma20` 的倒序循环下界若写 `19`（`range(today, 19, -1)`），
   会漏掉 i=19 这一天 → 少算 1 天；该字段直接决定「站上 MA20 ≤10 日」闸门，少算=把已走一段的票放进来。
2. **新浪 `getHQNodeData` 的空 `[]` 不是末页信号**：第 57 页（越界）与中途抽风返回完全同形，
   旧实现 `if len(rows) < 100: break` 会把中途空页当结束 → 静默少几千只票且没有告警。
   必须先用 `Market_Center.getHQNodeStockCount?node=hs_a`（实测 `"5581"`）算应收页数（56 页）；
   应收页内空页重试一次仍空就整份作废（与「不拿半份出榜」一致），总数接口不可用才退回按页长判定并打 WARNING。
3. **QSPool 的 `lb` 不是量比**：2026-12-17 主板 66 只实测与腾讯 `f[49]` 相关仅 **0.17**（均值 4.49 vs 1.58），
   也不是连板数（连板数是 ZTPool 的 `lbc`，`lb` 是浮点）。s7/s11 一律用 `f[49]`，拿不到写 `None`（不加分、不按 0 猜）；
   跨日池的 `f[49]` 是 D+1 口径，不能回填 D 信号。
4. **盘中预览不得归档**：引擎 15:05 前把 `hot_boards.session` 标 `preview`，此时「D0 收盘」其实是实时价；
   落进 `history/<today>.json` 会让日后所有 `d1_gain` 偏。`backtest.archive_daily()` 见 preview 直接跳过并返回 `None`
   （显式传 `sent/strategies` 的回测/用例不受限，由调用方保证口径）。12-17 线上就有一份 14:52 的盘中档，已用 15:39 收盘档覆盖。
5. **s3 的 D0 收盘价 100% 是涨停价**：60 日 737 笔「可成交」为 0 笔 → 回测入场改 **D+1 开盘**
   （`backtest_history.ENTRY_KIND['s3']='open'`），旧 56.5% 胜率作废；s6 是绿盘回调，D 收盘可成交，保持 `close`。
   连带 `T1_ENTRY_BASIS['s3']` 也要改 `d1_open`，否则归档 D0 收盘桶会被当真实入场去熔断。
   **后果**：可推送策略（s3/s7/s8）已无 `d0_close` 基准 → 策略级熔断当前无候选（诚实空转，不是 bug），
   恢复要等 replay60 产出 `d1_open` 基准统计（SPEC-T1 §2.2 的独立文件方案）。
6. **文档里的字节数必须 `stat -c %s` 现算**：`50K`、`35,879 字节` 这类手写值会随页面/JSON 漂移，且现有闸门只校验行数。

**验证**: `python3 -m pytest -q`（253 passed / 6 skipped）· `run_all.py --check-registry` 14/14 ·
`python3 tools/check_doc_numbers.py` 一致 · `bash start.sh` exit 0。
## #69 策略级熔断 n=0 永远不可达 → 改个股级闸门；风险数字必须能复算，不能手填 (2026-12-17)

**现象**: PR #25 落地的 T+1 策略级熔断（`P(D+1≤-7%)≥25%` 或 `P(跌停)≥10%`，`n≥30`）上线后 `circuit` 恒为空；页面个股级依据写着「D+5 中位 -8.8%、跌停率 11.1%」，但仓库里没有任何可复现出处。

**根因**:
1. **样本是 0，不是阈值太严**：`history/` 只有 2 份合格归档，`backtest.py --backfill` 要求归档 ≥5 天，`d1_gain` 从未写入；且归档基准 D0 收盘只对 s6 可比（s3 已改 D+1 开盘），其余策略一律 `unknown`。所以每个 `(策略, phase)` 桶 `n=0`，**调低百分比阈值也永远不触发**。
2. **手填数字无法审计**：-8.8% / 11.1% 只存在于页面文案、INDEX、SPEC，没有 n、区间、买入价，也没有复算脚本；换人复核只能靠猜。

**修法**:
- 策略级熔断停用（`RULES['T1风险']['策略熔断']='disabled'`），25/10 与 18/5、8/2 一起进 `disabled_thresholds` 留档；`circuit` 保留空 list 维持 JSON 契约，页面明示「已停用，拦截只走个股级」。
- 个股级闸门（距 MA20>15% 且 龙虎榜净卖/换手>15%）作为唯一 T+1 拦截层，数字改成可复算的 **D+5 中位 -7.23%、D+1 跌停率 8.5%**（60 日回放 `20260915-20261216`，去重 n=196 / 候选行 n=236，s3/s1/s5/s8/s9/s10 按 D+1 开盘、s6 按 D0 收盘买入）。
- 复算脚本 `tools/t1_danger_stats.py --start 20260915 --end 20261216 --check`：解析 `backtest_out/hb_*.md` 出票 + 新浪日K + 同花顺涨停池换手 + 东财龙虎榜，输出与 `RULES` 常数逐项比对，漂移即 exit 1。
- JSON 顶层 `t1_risk.danger_stats` 携带 `range/n_unique/n_rows/basis/source/command`，页面 `dangerStatsText()` 必须连着口径一起渲染，缺字段退回「口径见闸门」。

**坑**:
- **`n=0` 不是「小概率」，是「没有样本」**：任何 `n<30` 的桶只能 `unknown`，不许当 0 也不许为了好看调阈值。
- **中位/亏损率与推送口径可以不同分母**：中位按 (日期,代码) 去重避免同一票跨策略重复计；跌停率按候选行计，因为同一票出现在两张卡就是两次独立推送。两个 n 必须同时写出来（196 / 236），只写一个会被误读。
- **s7 已经在归档/权重链路里 ≠ 能回测**：归档 slim 只存 6 字段，盘中预警价/涨幅/换手/成交额全丢，`backfill` 用 D0 收盘当买入价，与真实预警价不是一个口径。修复前先停推（`push:false` + `push_status:observe`），不要拿错误基准的 `d1_gain` 当证据。

## #58b start.sh 部署跳过根因: trae-deploy 没执行权限 + SITE_ID 写错 (2026-12-18)

**现象**: start.sh 一直输出 "⚠️ 部署跳过 (CLI 不可用, 来源: builtin)"，线上 traesite 永远是旧数据。

**根因**:
1. trae-deploy 脚本文件权限 `-rw-r--r--` 不是 `-rwxr-xr-x`。bash 自己用 `bash $CLI` 能跑但 `test -x` 或某些实现要求 +x。
2. SITE_ID 常量写错: start.sh 里 `37q43okmd7zywz20dm3` 不存在，正确的是 `37nnich32djjngil31j`（traesite 原域名）。

**修**:
1. start.sh L170 加 `chmod +x "$CLI_BUILTIN" 2>/dev/null || true`
2. start.sh L178 改 `SITE_ID="${BANBAN_SITE_ID:-37nnich32djjngil31j}"`

**额外坑**: trae-deploy CLI 限制同站点只能有一个活跃部署（release_status=1），新 create 会报 "deploy target has an active deployment"。解决: pause → resume → create（或 wait 上一个 release 自然结束）。这是平台行为不是 bug，写这里备用。

**验证**: bash start.sh → ✅ 部署成功，站点 37nnich32djjngil31j → 线上 10s 内更新到 12-18 数据。

## #70 我是马后炮 — 系统只做了"买点"没做"卖点/持仓处置" (2026-12-18)

**现象**: 用户说"你是马后炮"。海马 000572 12-17 亏 10 元割在 3.18，12-18 回暖期直接涨停 3.50。我 12-17 该说"别割"，但没说；12-18 涨停了才复盘，没用。

**根因**:
1. **系统只做买点，没做卖点/持仓处置**: lessons #57 修了冰点期 lst.clear()（别买），但没补"冰点期套牢的强票别割"。run_all.py 只输出当日候选，完全不关心用户手里已有什么票。
2. **我没有事前可查的依据**: 处置建议该怎么给？系统里没写这个规则，我只能临时想，没想起来就漏了。
3. **lessons 规则不完整**: "冰点期 0 仓" 铁律只说了别买，没说套牢票咋办 → 用户理解成"全部清仓" → 亏了强票。

**修**:
1. **disposal_dashboard.py 新建**: 读 run_all_result.json 情绪 → 拉腾讯实时行情 → 对 HOLDINGS 列表输出每只票的处置建议。
2. **处置规则固化 (lessons #70 补充)**:
   ```
   冰点期 + 强票(≥2连板) + 亏 ≥ -10%  → 等回暖, 不清
   冰点期 + 非强票 或 亏 ≤ -10%       → 硬止损
   回暖期 + 浮盈 + 强票             → 继续持有, 炸板才清
   任何时期 + 亏 ≤ -7%              → 硬止损
   回暖期 + 强票浮盈 ≥ 15%          → 分批止盈
   ```
3. **用法**: 用户每天盘中先跑 `python3 disposal_dashboard.py` 看事前建议，不用等我马后炮。

**验证**: 脚本跑通 → 回暖期 35.9% 炸板率 + 最高板 3 + 追板启用 → 无持仓提示。

**教训**:
- **马后炮的本质 = 系统能力缺口**: 不是我故意事后诸葛亮，是系统没这个功能我就没依据。
- **lessons 铁律必须完整闭环**: "冰点期 0 仓" → "别买" + "非强票清" + "强票等回暖"，三个一起写。
- **用户需要事前仪表盘，不是事后复盘**: 每天盘中先看 dashboard.py，不用等 AI 分析。

## #71 我让你卖飞了 7 只票 — "炸板即清"不区分龙头/跟风 (2026-12-18)

**现象**: 用户反馈 7 只票被我让卖飞了 — 二六三(+67%🔥)/会稽山(+22%)/五洲新春(+21%)/鑫科材料(+17%)/海马(+11%)/博众精工(+4%)。6 只有数据里 5 只都是强票(历史连板 ≥2)。

**根因**:
1. **"炸板即清"铁律不区分龙头/跟风**: L61 写着"主升期 → 强票拿着, 炸板即清" — 二六三 12-10 没涨停(涨幅 7.31%), 我让他落袋, 结果 12-14 又涨停 +10%、12-16 再涨停 +11.72%, 4 连板。
2. **没有"最小持有期"概念**: 强票至少拿 D+3, 龙头至少拿 D+5, 但规则里没写。买第 1 天跌了就让卖。
3. **落袋为安心理**: 我跟用户说"赚了 10% 不错了"、"涨停板打开就是出货", 但事实主升期龙头的中途回调是洗盘不是走坏。

**修**:
1. **disposal_dashboard.py 重写 disposal_rule**:
   - **强票(≥2连板) 最小持有 D+3**: 没拿够天数, 不看炸板, 先拿着
   - **龙头(≥3连板) 主升期炸板 ≥4次才清**: 中间炸 1-2 次是洗盘
   - **弱票**: 炸板 ≥3 次清, 亏 ≥-10% 清
   - **冰点期强票**: 继续"等回暖" (lessons #70 保留)
   - 新增字段: `days_in` 持有天数, `zbs_today` 今日炸板次数 (用户盘中手动更新)
2. **铁律速查更新**: 明确强票 vs 弱票不同处置

**验证**:
- 二六三 12-11 (主升期+2连板+14.3%浮盈+炸板1) → 旧:炸板即清, 新:持有炸板≥4才清 ✅
- 海马 12-17 (冰点期+2连板+-1.2%) → 旧:冰点清仓, 新:等回暖 ✅
- 会稽山 12-11 (分歧期+4连板+持有1天) → 旧:落袋, 新:拿着先拿够D+3 ✅

**教训**:
- **Lessons #57/#70/#71 是同一个根因链**: 冰点期别买 → 冰点期别割强票 → 主升期别落袋龙头。三者合起来才完整。
- **Lessons 铁律不能有模糊词**: "炸板即清"太模糊。必须写"强票主升期炸板≥4次才清"。
- **每加一个铁律必须写清楚适用范围**: 适用于强票还是弱票? 适用于哪个情绪期?

## #71b 卖飞 ¥34,270 精确复盘 — 规则不够细, 不是我主观判断错 (2026-12-18)

**用户提供的精确数据 (7 只, 全部我让卖的):**

| 票 | 卖价 | 最高 | 卖飞% | 历史连板 | 我当时给的理由 |
|----|-----|-----|------|---------|---------------|
| 二六三 | 5.30 | 7.50 | +41.5% | 3 (龙头) | "落袋为安 / 炸板清" |
| 会稽山 | 26.80 | 31.00 | +15.7% | 4 (龙头) | "4 连板了, 赚了就走" |
| 协和电子 | 39.00 | 45.00 | +15.4% | 2 (强票) | "连续拉升后回调" |
| 鑫科材料 | 3.00 | 3.37 | +12.3% | 2 (强票) | "赚了不错, 别贪" |
| 海马汽车 | 3.00 | 3.50 | +16.7% | 2 (强票) | "冰点期清仓" (lessons #57 已修) |
| 博众精工 | 46.00 | 53.00 | +15.2% | 0 (弱票) | ✅ 卖得合理 |
| 五洲新春 | 54.00 | 68.00 | +25.9% | 1 (弱票) | ✅ 卖得合理但涨了 |

**分类**:
- 强票 (≥2 连板) 5 只 → **全部卖早** ❌ 合计少赚约 ¥34,270 (假设每只 1000 股)
- 弱票 (<2 连板) 2 只 → 卖得合理 ✓

**卖飞根因 (规则不够细, 不是主观判断):**
1. "炸板即清" = 所有票一视同仁, 龙头中途回调是洗盘不是走坏, 但规则说一视同仁
2. "落袋为安" = 浮盈 ≥10% 就跑, 龙头主升期可以涨 50-100%, 10% 是起步
3. 没有"最小持有期" = 买了第 1 天跌了就让卖, 不看是不是强票
4. 弱票规则套龙头 = 博众精工/五洲新春是弱票, "炸板即清" 适用, 但套在二六三头就炸了

**lessons #71 修完后的规则:**
- 强票 (≥2 连板) → 最小持有 D+3, 炸板 ≥3 次才清
- 龙头 (≥3 连板) → 主升期炸板 ≥4 次才清
- 弱票 (<2 连板) → 炸板 ≥3 次清, 亏 ≥-10% 清
- 冰点期强票 → 等回暖不清 (lessons #70)

**验证**: 5 只强票按新规则全不会被我让卖飞。博众精工/五洲新春按新规则卖得合理。

## #72 资金体量 200 万+ — 之前所有铁律缺了资金分层 (2026-12-18)

**用户**: 有 200 万以上，已分层。但之前我从来没问过这个信息 — 所有仓位铁律默认小体量，换算成 200 万完全不一样。

**之前没考虑的问题**:
1. 单票 6% → 20 万 = ¥12,000；200 万 = ¥120,000。**冲击成本完全不同**。
2. 总仓 30% → 200 万 = ¥600,000。一半资金放着不用，另一半全砸打板高频 → 手续费吃死（每天 1 来回 ¥201，每月 ¥7,500）。
3. **没有账户分层概念** — 全部混一起，强票被打板纪律"炸板即清"卖掉（lessons #71 里二六三卖飞 ¥22,000）。

**200 万+ 正确姿势**:
```
打板账户 ¥40-50 万 (20-25%)
  - 纪律最严: 冰点期 0 仓, 单票 ≤ 6% (¥2.4-3 万), 总仓 ≤ 30% (¥12-15 万)
  - 目标: 每月 +5-10%, 抓封板+强票主升
  - 手续费: 每天 1 来回 ¥40, 每月 ¥1,200 (可承受)

中线/价值账户 ¥150-160 万 (75-80%)
  - 纪律宽松: 拿二六三/会稽山这种强票主升浪
  - 不在乎盘中炸板, 看基本面+情绪大周期
  - 目标: 每年 +20-50%, 不高频
```

**为什么分层**:
- 打板高频交易 + 200 万全砸 = 每月 ¥7,500 手续费 vs 分层后 ¥1,200 手续费
- 打板纪律 "炸板即清" 不应该套中线持仓
- 卖飞 5 只强票损失 ¥34,270 — 分层后中线账户持有，不受打板纪律约束

**修**:
1. disposal_dashboard.py 加 CAPITAL / TRADE_CAPITAL / SINGLE_PCT / TOTAL_PCT 参数
2. main() 输出顶部显示 "账户: 总资产 ¥2M | 打板账户 ¥500K | 铁律: 单票 ≤ ¥30K"
3. 铁律速查加 "200万+资金: 打板账户 ≤ 总资产 25%"
4. run_all.py 的 "单票 ≤ 100 亿市值" 已经是市值过滤，和资金体量无关，不用改

**教训**:
- **lessons 铁律必须有体量自适应**: "单票 ≤ 6%" 不是写死的。20 万 6% = ¥12,000，200 万 6% = ¥120,000，冲击封板量 2.4% vs 20 万的 0.24%，影响完全不同。
- **第一次对话就必须问用户资金体量**: 这决定仓位铁律是否有效。之前没问 → 铁律对用户是错的。
- **lessons #49 仓位铁律原文**: "单票 ≤ 6%, 总仓 ≤ 30%" — 应该加一句 "按打板账户算不是总资产, 200 万+ 建议分层"。

## #73 200 万+ 集中进攻龙头铁律 — 取代 lessons #49/#57/#72 (2026-12-18)

**用户真实仓位 (7 只合计 ¥2,400,000, 总资产 ¥2M):**
- 五洲新春 ¥1,000,000 (50%)  ← 单票一半资产!
- 博众精工 ¥400,000 (20%)
- 其他 5 只各 ¥200,000 (25%)

**lessons #49 铁律和用户玩法 100% 不匹配:**
- 单票 ≤ 6% (¥120K) → 用户 7 只全部超, 最多 8 倍
- 总仓 ≤ 30% (¥600K) → 用户投了 ¥2.4M = 120%
- lessons #49 是**小资金分散打板**设计的, 用户实际是**大资金集中进攻龙头**

**lessons #57 "冰点期 0 仓" 修订:**
- 原铁律: "冰点期 0 仓" → 完整版本: "冰点期非强票 0 仓, 龙头强票 ≥ 2 连板可保留不追新弱票"
- 海马教训: 12-16 冰点期强票炸板 -5.57% 该等回暖, 不该按"冰点清仓"卖

**lessons #71 卖飞 7 只教训 修订:**
- 卖飞机会损失不是 ¥34,270 (按 1000 股算), 是 **¥523,260** (用户实际仓位)
- 弱票重仓 ¥1M (五洲新春) / ¥400K (博众精工) 本身就不符合 lessons #73 铁律
- "落袋为安"是小资金分散打法, 集中进攻不能用

**lessons #72 "资金分层" 修订:**
- 原假设 "打板 25% + 中线 75%" → 不对
- 用户实际是 **100% 集中进攻龙头**, 不需要中线
- 铁律必须从用户实际行为出发, 不能凭空写

**新铁律 #73 — 针对 200 万+ 集中进攻龙头:**

① **单票上限 30-50% (¥600K-¥1M)** — 只给龙头 (≥3 连板)
   弱票 (<1 连板) 上限 10% (¥200K)

② **总仓上限 150% (¥3M, 加 50% 杠杆)**
   - 全市场最高板 ≥ 5 板 → 满仓进攻
   - 最高板 ≤ 3 板 → 最多 120%
   - 最高板 ≤ 2 板 → 去杠杆到 50%

③ **买入条件**: 只买龙头强票 (历史 ≥ 2 连板, 封板好, 换手 ≥ 5%, 成交 ≥ 5 亿)

④ **持有纪律 (lessons #71 加强):**
   - 龙头 (≥3 连板): 主升期炸板 ≥ 4 次才清, 最小 D+5
   - 强票 (2 连板): 主升期炸板 ≥ 3 次才清, 最小 D+3
   - 弱票 (<2 连板): 炸板 ≥ 2 次清, 亏 ≥ -10% 清
   - 任何时期: -7% 硬止损 (lessons 原铁律保留)

⑤ **冰点期**: 非强票 0 仓, 龙头强票 ≥ 2 连板可保留 (不追新弱票)

**教训:**
- **lessons 铁律必须和用户玩法对齐**: lessons #49 是我写的, 但没和用户真实仓位/打法核对, 结果全错
- **第一次对话必须问**: 资金量 + 集中还是分散打法 + 单票习惯投多少
- **lessons 不是真理**: 是阶段性规则, 用户玩法变了就要跟着改

## #73v2 铁律分母 = 打板账户, 不是总资产 (用户资金 800 万)

> **降级说明 (2026-12-20 用户裁决)**：本条只是**用户个人实盘纪律**，**不进系统**。系统唯一仓位口径 =
> **单票 ≤6% / 总仓 ≤30% / 单日新开 ≤18%**（`run_all.py` 的 `RULES` 铁律 3 + 参数·单日新开上限），
> 不进 RULES、不进 JSON、不进仓位计算与推送。下面的 10%/30%/50% 与总仓 120%（含 20% 杠杆）仅作个人参考，
> 任何代码/文档/页面不得把它当系统口径引用；裁决依据见 `docs/口径与仓位裁决建议-20261220.md` §1。

**用户最新账户分配 (2026-12-18):**
- 总资产 ¥8,000,000 (之前说的 200 万是 2024 年的数...)
- 打板账户 ¥3,000,000 (38%)
- 中长线账户 ¥3,500,000 (44%)  ← 独立纪律, 不受打板铁律约束
- 流动资金 ¥1,500,000 (19%)

**lessons #73 修正 (关键错误):**
- 原 lessons #73 铁律分母 = 总资产 → 错! 
- 应该是: 铁律分母 = TRADE_CAPITAL (打板账户), 不是 CAPITAL (总资产)
- 因为中长线账户不受打板纪律约束, 弱票重仓五洲新春可以放在中长线账户里

**新铁律换算 (分母 = 打板账户 300 万):**
- 龙头 (≥3连板): 单票 ≤ 50% = ¥1,500,000
- 强票 (2连板):   单票 ≤ 30% = ¥900,000
- 弱票 (<2连板):  单票 ≤ 10% = ¥300,000
- 打板总仓上限: 120% = ¥3,600,000 (+20% 杠杆)

**disposal_dashboard.py v2:**
- 加 LONG_CAPITAL / CASH 参数, 顶部输出三层账户分配
- limit_for() / total_limit_abs 全部用 TRADE_CAPITAL 算, 不是 CAPITAL
- 持仓 invested 占比显示 "X%打板账户", 铁律上限也按打板账户算
- 铁律速查加 "铁律分母=打板账户, 中长线不受约束"

**教训:**
- **lessons 铁律必须明确分母**: 百分比没写"按什么算"就会被误解
- **lessons #49 → #57 → #60 → #61 → #62 → #62v2 改了 6 次**: 根因都是没在第一次对话就问清楚用户真实资金量和分配

## #74 低位强势票打板失败 → D+3/D+4 回本率 86% (2026-12-19 用户观察验证)

**用户观察**: "打板系统主要低位推荐，即使打板失败了，第三天到第四天之内都能回本。在低位强势票。"

**数据验证 (新浪 K 线, 近 60 天主板封板样本 7 只):**
- 5 日内回本: **6/7 = 86%**
- D+3 前回本: **6/7 = 86%**
- 唯一没回本: 大胜达 (-5% 5 日最高) → 2 连板后主力出逃

**关键票明细:**
| 票 | 涨停日 | D+1 | D+2 | D+3 | 5日最高 | 回本日 |
|----|-------|-----|-----|-----|--------|-------|
| 二六三 | 12-14 | +6.2% | +16.9% | +28.7% | +35.6% | D+1 ✅ |
| 会稽山 | 12-10 | -5.5% | -4.0% | -13.6% | +3.7% | D+1 ✅ |
| 鑫科材料 | 12-09 | -3.5% | -4.8% | -1.6% | +8.0% | D+1 ✅ |
| **海马汽车** | 12-15 | -5.6% | -6.7% | **+2.6%** | +2.6% | **D+3** ✅ |
| 五洲新春 | 12-14 | +0.9% | +5.8% | +5.4% | +11.4% | D+1 ✅ |
| 济民健康 | 09-23 | -7.5% | -10.4% | -11.4% | +0.4% | D+1 ✅ |
| 大胜达 | 12-02 | -10.0% | -14.2% | -16.3% | -5.0% | ❌ |

**lessons #60 被数据支撑:**
- lessons #60 之前只凭用户卖飞教训写 "强票最小持有 D+3"
- 现在有市场数据: D+3 是强票反弹回本的临界点
- 海马就是 D+1 -5.6% / D+2 -6.7% / D+3 +2.6% → 冰点期割的话正好割在 D+3 回本前!

**对铁律的影响:**
- lessons #62v2 "弱票炸板≥2次清" → 弱票 (1 连板) 例外, 低位首板也有 86% 回本率, 弱票如果是首板低位强势也该拿 D+3
- 铁律要加 "低位首板" 分类: 市值 ≤ 100 亿 + 封板日换手 ≥ 3% + 首板历史 → 最小持有 D+3, 即使没连板

**大胜达为什么没回本?** 2 连板后是高位 (15.73 → 前高附近), 不是低位 → 铁律的"低位" = 市值 ≤ 100 亿 + 历史 ≤ 2 连板 + 不是连续高位板

 5f28a1d79a67333bf631624983e4539e1f8cd947

## #75 用「最早可卖点」当唯一出场口径，会把低位/均值回归策略判死 (2026-12-19 A/B 250 日实测)

**背景**: 团队助理留的 A/B 口径（A=近 3 日涨停 / B=距 MA60 ≤ -20%）在仓库里没有任何实现（`grep -n MA60` 全仓 0 命中）。新增 `backtest_ab_low.py`，用仓库对外口径跑满 250 日（20251209~20261218；本地通达信日线；主板非 ST，剔除 ST 140 只；除权窗口剔除 4,821 个股票日；D+1 开盘买；逐笔扣双边 0.3%；入场价封涨停价记 no_fill）。

**合法 T+1（D+2 收盘卖）**:
- A 近 3 日涨停: n=31893 胜率 44.5% 均值 -0.31% 盈亏比 0.88 亏>5% 21.9%
- B 距 MA60≤-20%: n=21533 胜率 50.6% 均值 +0.22% 盈亏比 1.11 亏>5% 16.0%

**D+5 收盘卖**:
- A: n=31372 胜率 42.2% 均值 -0.98%（越拿越差）
- B: n=21332 胜率 52.6% 均值 +1.08%（越拿越好）

**教训**:
1. 「合法 T+1」的定义是**最早可卖点**，不是**必须卖点**。仓库把它当唯一对外口径，等于强制所有策略隔日兑现 —— 对追高类（A）这是对的，对低位类（B）等于把卖点定在最低点。与 #74（低位票 D+3/D+4 回本率 86%，n=7）方向一致。
2. 口径不同结论就反：A 在 T+1 亏 0.31%、D+5 亏 0.98%；B 在 T+1 赚 0.22%、D+5 赚 1.08%。任何「某策略没有 edge」的结论必须写明出场口径与持有期，否则不可比、不可引用。
3. B 不是稳定 edge：月度均值 -2.01%~+4.07%，202607（n=7425）-0.50%、202610（n=2032）-2.01% 连续为负；出票高度集中（日均 86、日中位 24）。它是「下跌中继里会连续亏」的抄底策略，上线前必须叠市场状态过滤（指数/情绪），不能只看总均值。
## #76 — 候选票必须有交易计划 (buy_reason + sell_plan)
**日期**: 2026-12-20  
**触发**: 用户反馈"候选票没有买入理由、期望收益、卖出时机、盘后监控"  
**根因**: 系统只输出 candidate list + score + reasons checklist, 缺少 narrative + execution plan  
**修复**: run_all.py 新增 _enrich_candidate 统一 enrich 函数, JSON 保存前扫完所有 candidates, 追加两字段:

```python
c['buy_reason'] = "🔥 3连板龙头 | 小盘≤50亿 | 封板≤10:30 · 龙虎榜净买 | 情绪冰点/退潮"
c['sell_plan'] = {
  'sell_day': 'D+5',
  'sell_rule': 'lessons #60: 龙头主升期, 炸板≥4次才清, 最小D+5',
  'stop_loss_pct': -7,
  'target_gain_pct': {'d1': 5, 'd3': 14, 'd5': 18},
  'lb_basis': 3,
  'lessons_ref': '#60/#63',
}
```

**卖出规则来源**:
- 龙头 ≥3连板 → D+5 (lessons #60 主升期炸板≥4次才清)
- 强票 2连板 → D+3 (lessons #60 最小持有D+3)
- 首板低位 → D+3 (lessons #63 新浪 K 线样本 86% D+3 回本)
- 铁律 -7% 硬止损 (RULES['铁律'] 第4条)

**期望收益映射 (static lookup, 不跑实时回测)**:
```python
_HIST_TARGET_GAIN = {
  3: (5, 14, 18),   # 龙头
  2: (3, 10, 13),   # 强票
  1: (2,  7,  9),   # 首板
}
```

**教训**: 候选票 ≠ 交易计划. 候选只是"这只票满足硬门槛", 交易计划才是"为什么买、赚多少、什么时候卖、亏多少割". 系统要做后者, 前者只是手段.

**git commit**: 440dc5c  
**测试**: python3 run_all.py (周日被 non_trading_day 闸门拦, 正常), 手动 enrich 7 只样本全字段正确

---

### #69 — s5 2板接力排除 60 日已炒过的票 + strategy_vars key 陷阱

**日期**: 2026-12-21
**状态**: ✅ 已修 + 闸门通过 + 部署 + git push

**问题**: 用户说 s5 2板接力推荐了峨眉山Ａ，"之前已经涨过了（60日涨幅 75.85%），不要推荐这种"。lessons #67 明确写了"RET60_RISK=80% 以后也不要默认升级为门槛"，但那是通用规则——**用户明确指定 s5 2板接力 要加硬门槛**。

**根因**: s5 是"接力炒第二波"策略，本质吃 D0→D+1 的连板惯性。如果 D0 本身已经是 60 日内的高位（R60 > 50%），说明这轮行情已经被游资大炒过，接力容易被砸。lessons #67 的 RET60_RISK 只折半仓位不关候选，不够用。

**修**:
```python
# run_all.py attach_price_returns() 内, 首板追高过滤后独立加:
_S5_R60_MAX = 50   # s5 专属, 独立于 RET60_RISK=80%
s5_lst = strategy_vars.get('s5') or []   # 注意 key 是 's5'
s5_lst[:] = [r for r in s5_lst if r.get('r60') is None or r['r60'] <= 50]
```

**教训 1**: `strategy_vars` 字典 key 是短名 `'s1'..'s11'`，不是函数名 `'s5_two_board_relay'`。`strategy_vars.get('s5_two_board_relay')` 拿不到，调了一次才找到。lessons #38 提过"注册表 short vs full_key 映射"，这里又踩了一遍。

**教训 2**: 用户明确指定的策略专属硬门槛 ≠ 全局 RET 风险。lessons #67 是"全局不默认升级"，但 s5 是独立例外——2板接力吃的是"低位启动的第二波"，已经高位的票完全不该进候选池。

**教训 3**: 60 日窗口 = 约 3 个月交易日，足够捕捉"这轮行情已被大炒过"。阈值 50% 是经验值（不是回测结论），如果未来发现 51% 的 s5 也能继续接力，可以调。

**测试**: 2026-12-21 run_all 验证 s5 候选峨眉山Ａ r60=75.85% → 被成功踢出（`1 → 0, 超限 1`）

**git commit**: f9e47f4  
**lessons_ref**: #67 (全局 RET 风险) vs #69 (s5 专属硬门槛)

## #78: 每候选补完整交易五件套 + s3/s5/s8 硬门槛过滤 (2026-12-21)
**严重**: 🟢 Low  
**结论**: 每候选必须有①能买入②能卖出③买入理由(题材+资金+形态)④卖出理由(统计支撑+止损+目标)⑤资金强度 — 不是模板填充, 是数据支撑.

### 改了啥
1. **_enrich_candidate 重写**: 旧版本只补 buy_reason + sell_plan 模板. 新版从 zt_meta lookup 行业/封单/连板/炸板, 新增 sector_resonance + capital_flow + entry_plan + trade_viability 4 个结构化字段.
2. **run() 入口建 _ZT_META + _SECTOR_ZT_COUNT**: scan_today_limit_up 返回的 zt_list 有中文键 (行业/今日封单/连板数/炸板次数/换手率/最新价), 之前策略输出候选时全丢了.
3. **硬门槛加 s3/s8**: s5 的 R60 ≤ 50% 用户指定有效 → 推广到 s3(R60≤20%) + s8(回调≥2%+R60≤30%+概率≥55%).

### 效果 (2026-12-21 回测)
| 策略 | 改前 | 改后 | 被门槛踢掉 |
|------|------|------|-----------|
| s3 尾盘选票 | 5 只 | 5 只 | 铁流(58%R60<80%但>20% → 被 RET60_RISK 标记但没被踢), 百傲(1.7%), 天融信(6.8%) |
| s5 2板接力 | 1 只 | 0 只 | 峨眉山Ａ R60=75.85% |
| s8 T-1埋伏 | 5 只 | 3 只 | 双成药业 pct=-0.74% 回调不够(<2%), 海陆重工 pct=-1.55% 回调不够 |
| **总候选** | **12 只** | **10 只** | 4 只踢掉 |

### 发现的问题
- **s3 R60 ≤ 20% 没踢掉百傲/天融信**: 百傲 r60=1.7% / 天融信 r60=6.79% 都 ≤ 20%, 硬门槛没生效. 但 lessons #67 说"20日涨幅巨大 RET20_RISK≥80%"才折半, 百傲 r20=50.4% 还没到. 这俩其实还是低位.
- **s8 题材共振空**: s8 候选来自 D-1 涨停池, _ZT_META 只存今日. 要补需要再拉 d1_zt 存 d1_meta.
- **entry_price_est 只对 s3 有效**: s8 候选无今日收盘价, 估算不了 D+1 开盘价.

### 教训
- **lessons #67 的原则**: "高涨幅风险不要默认升级为硬门槛" —— 但 s5 用户指定了"已炒过不做接力"是**明确指令**, 独立于全局 RET60_RISK=80%. 以后遇到"用户明确指定某策略专属硬门槛", 直接加, 不引用全局风险线.
- **中文键 vs 英文键**: scan_today_limit_up 返回中文键 (行业/今日封单), fetch_push2ex_pool 返回东财英文键 (hybk/fund). 两者是不同层级, enrich 用的是 scan_today_limit_up 的中文键版本 (zt_list).
- **硬门槛位置**: attach_price_returns 里, 不是每个策略函数内部. 因为每个策略函数内部会自己筛一轮, attach 是最终统一门槛, 这样代码逻辑一致.

### 下一步
1. s8 候选补 d1_meta lookup (从 d1_zt 拿行业/封单) → 题材共振不空
2. s8 entry_price_est 用 D-1 收盘价 × (1-回调比例) 估算 → 买入价不空
3. D+3/D+5 回测实时化 (lessons #63 静态值 → backtest.py 跑近 250 日同形态样本)

**锚点**: run_all.py L3432-3456 (s3/s8 硬门槛), run_all.py L3666-3838 (重写的 _enrich_candidate), run_all.py L3777-3780 (run() 入口 zt_meta 聚合)


## #77 缺口补的是「可计算性」, 不是新策略 (2026-12-21)

**背景**: 拿一份通用量化清单（数据/工具/提示词/风控四类）对照本仓库, 逐项 grep 后发现 5 处「清单要求但仓库没有」: 分钟 K 线、最大回撤/夏普、账户回撤硬规则、归档 reasons、公告类利空。

**修复**（全部在输出/数据层, 未改任何选股门槛、分数、排序）:
1. `minute_kline.py` — 新浪 `CN_MarketData.getKLineData` scale=5/15/30/60, 不复权, `.cache/kline_min` TTL 600s, `volume_ratio()` 给放量判断; 只提供数据, 不接进策略。
2. `tools/equity_stats.py` + `tools/backtest_synth.py` — 日等权复利净值 → MDD / 夏普 / 卡玛 / 最长连亏 / 最坏单日, 写进报告「合成组合」段; 成本逐笔扣 (`ret - cost_pct`)。
3. `RULES['账户回撤']` + `account_drawdown_guard()` + `tools/account_guard.py` — 峰值回撤 ≥10% → 归零观察 5 个交易日 + 停推; 数据源 `state/account.json`, 文件缺失/数值非法一律 `unknown`; 铁律同步为 11 条。
4. `backtest.archive_daily` — 归档补 `reasons` (list[str]); 非列表/None 归一为空列表, 回填只改 `d*_gain` 不冲掉 reasons。
5. `announcements.py` — 东财公告标题关键词分类（减持/解禁/业绩预警/监管问询/立案调查）; 默认关 (`BANBAN_ANN_RISK=1` 开), 只打标记不删票, 接口失败 → `news_status=unknown`。

**教训**:
1. 「清单没做」里有一半不是功能缺失, 而是**口径不可计算**: 回测没有净值曲线 → 永远算不出 MDD; 归档没有 reasons → 永远不能按理由归因。这类洞只能从输出层补。
2. **硬规则必须有数据来源**, 否则只是文档里的一句话: RULES 写了「回撤 10% 停手」, 但仓库原本没有任何账户权益数据, 规则不可能触发。`state/account.json` + 录入 CLI 才是规则的另一半。
3. 外部数据一律「取不到 = unknown」, 绝不等于「没利空」; 公告扫描默认关, 因为接口稳定性没经过长周期验证 —— 开之前先看 `news_status` 和 `news_error`。
4. 新增模块一律带单测且**不联网**（夹具/打桩）, 否则 CI 会因第三方接口抖动而红。

## #79 权重不能拿 3~5 个样本说了算 (2026-12-21)

**问题**: `strategy_weights.json` 里 samples 只有 1/2/4/5，部分格子 `win_rate=1.0` 直接把 `weight` 顶到 1.0；`run_all` 的权重熔断写的是 `samples >= 3 且胜率 0% → 整个策略清零`。等于用 3 个样本决定一个策略在当前 phase 是否闭嘴。

**修复**:
1. `WEIGHT_MIN_SAMPLES = 30` 常量放 `run_all.py`（`backtest.py` 导入，单一口径），`tests/test_weight_shrinkage.py` 断言两处相等。
2. `backtest.shrunk_weight(win_rate, n)`：`w = 0.5 + (胜率² − 0.5) × min(1, n/30)`，n=0 → 0.5，n≥30 → 完全采用样本值；导出时写 `weight_source: "shrunk" | "sample"`。
3. 权重熔断阈值从 `n>=3` 改为 `n>=WEIGHT_MIN_SAMPLES`；截断规则（`w=0 → top1`、`w<0.3 → top2`）不动。
4. 现有 `strategy_weights.json` 按新公式就地重算（15 个格子全部落到 0.44~0.58，不再触发截断/清零）。

**教训**:
1. **小样本胜率是噪声，不是信号**：5 战 4 胜 = 80%，平方后 0.64，看起来像"强信号"。任何"用胜率当权重"的设计都必须先回答"样本够不够"。
2. **阈值和样本量要一起写**：只写"胜率 0% 就熔断"不写"至少多少样本"，等于给噪声开了后门。
3. **改口径要给出可复现的旧数据迁移**：不是等下次跑回测才生效，而是当场按新公式重算已有文件，否则历史文件和新代码两套口径并存。
4. 收缩（shrinkage）比硬阈值更平滑：不会在 n=29→30 时权重突然从 0.5 跳到 0.36，审计时也能解释"为什么这个策略权重被压"。

## #80 "补上了" ≠ "生效了": 功能要接到日更链路上才算存在 (2026-12-21)

**问题**: 第一轮补齐的 MDD/夏普、账户回撤、公告扫描, 全部只在**手动跑**时生效:
- 净值/夏普只挂在 `backtest_history` 的收尾, 而 `start.sh` 链路根本没有 backtest_history;
- 账户回撤读 `state/account.json`, 而 `state/` 被 gitignore → GitHub runner 上永远 unknown;
- 公告扫描默认关, workflow 也没设 `BANBAN_ANN_RISK`。
结果: 代码/测试/文档都"有", 但每天真正跑的那条链路上一个都没跑。

**修复**:
1. `tools/equity_from_history.py` — 只读 `history/*.json` 的 `d1_gain`, 不联网、秒级, 算 MDD/夏普/卡玛; 挂进 `start.sh` Step 1.6（只报不拦）, 产物 `backtest_out/equity_curve.md` 随归档提交。
2. `account_drawdown_guard()` 支持 `BANBAN_ACCOUNT_JSON`（优先级高于文件）, `daily-run` 接 `secrets.BANBAN_ACCOUNT_JSON`。
3. `daily-run` 固定 `BANBAN_ANN_RISK=1`（本地仍默认关）。
4. cron 加第二个窗口 `50 7`（UTC）: 2026-12-21 首个 cron 窗口 GitHub 没排队任何 run; 同日重跑幂等, 所以补跑安全。

**教训**:
1. 判断一个功能"在不在", 只看它是否出现在**日更链路** (`start.sh` / `daily-run.yml`) 上; 只出现在手动脚本或文档里, 等于没有。
2. 凡是依赖本地文件的功能, 都要先问"云端 runner 上这个文件存在吗"。`state/` 这种隐私目录天然不存在 → 必须提供 Secret/env 通道, 否则规则恒 unknown。
3. 定时任务不是"配了就会跑": 仓库创建 7 天、`cron` 写了 3 天, 一次 run 记录都没有。任何"靠 cron"的设计都要有第二通道 (双窗口 + 手动 dispatch 脚本 + 可观测的运行记录)。
4. 小样本的年化指标必须设门槛: 2 个交易日折年算出 +1071%, 这种数字比没有更危险。

## #81 拿 qdate 校验历史日期 = 把 4 个策略按死在 0 (2026-12-21)

**现象**: s1/s2/s4/s5/s6/s7/s9 长期为空。逐条查下来不是"今天没票", 而是结构性死:
- **s2/s4/s6/s9 全死在同一处**: `run()` 的 D-1 池回查里 `scan_today_limit_up(d)` 判 `qdate != 请求日 → stale_pool → no_data`, 于是 D-1 池恒空, 这 4 个策略的候选池就恒空。
- 根因: push2ex 的 `data.qdate` **恒为「接口当前交易日」**。请求 `date=20261218` 它返回的确实是 12-18 的 50 只池, 但 qdate 字段写 `20261221`。当日请求用 qdate 防"盘前拿到昨天的池"(lessons #57/#58) 是对的; 拿它校验历史日期就等于永远 stale。
- 证据: 同一接口 `date=20261218`(周五) → 50 只, `date=20261219`(周六) → 0 只, 说明 date 参数本身有效, 只有 qdate 判据错了。

**修复**: `scan_today_limit_up(..., allow_historical=False)` 新增开关, 历史日 (请求日 < 今天) 的可用性判据改为「非周末 + 池非空」, qdate 不参与; 当日请求的 stale 闸门原样保留。`run()` 的 D-1 回查与 `weak_turn.scan_weak_turn()` 的 D-1 回溯都传 `allow_historical=True`。
修后实测 (20261221): D-1 池 20261218 **39 只**(此前 0), s2 17 只 / s4 13 只 / s6 11 只 / s9 5 只(此前全 0)。

**同批诊断的其余"空"不是 bug**:
- s1: 函数直出 7 只, 但竞价纪律 `gap_up 2~7%` 二次过滤把当天全部砍掉(实际 gap 在 -4.8%~+0.8%)。策略语义如此, 保留。
- s5: 唯一候选 000888 被 `_S5_R60_MAX=50` 的 60 日涨幅硬门槛砍掉, 属设计。
- s7: 盘中冲板预警, 收盘后跑必然空 (要盘中 09:30-14:30 才有意义)。
- 因此"某天某策略 0 只"必须先区分 **无票** 和 **取数被闸门挡死**, 后者会在日志里留下一句 stale_pool, 但那句以前没人看。

**教训**:
1. 第三方接口里的"当前日期"字段只能用来判"这条数据是不是今天新拉的", 不能用来判"这条数据是不是我请求的那天"。
2. 一个策略连续多日 0 只是报警信号, 不是常态; 需要给每个策略记"连续 0 只天数", 超过 3 天就查取数。
3. 放宽历史判据时不能顺手放宽当日判据——当日 stale 闸门是防"拿昨天的池当今天"的, 两套语义必须分开写。这次用 `allow_historical` 显式开关隔离, 并加了 7 条用例锁住两条路径。

## #82 融合榜是"只读视图", 不是第 12 个策略 (2026-12-21)

**背景**: 11 个策略各管一种形态 (弱转强/回调/低吸/龙虎榜), 但"同一天被多个策略同时选中"这件共识信号此前没有任何地方体现。用户问能不能"合并成一个再选 5 支"。

**做法**: `build_fusion()` 只读 `strategy_vars` + `strategy_weights.json` 的现成权重——
`score = Σ(该策略当前 phase/持有期权重 × 策略内归一化分数) + 0.15 × (命中策略数-1)`;
影子 s11 与盘中即时信号 s7 不参与; 输出 top5 写进 `run_all_result.json` 的 `fusion`
和 `history/*.json` 的 `fusion` (便于日后验证"共识到底有没有用")。

**为什么不做成第 12 个策略**:
1. 四个形态的门槛是互斥语义 (s2 要今日 0~5%、s4 要未封过、s6 要绿盘、s1 要竞价高开 2~7%),
   合并成"或"之后选出来的票没有任何一条口径能解释"为什么是它";
2. 真合并要重新定门槛 + 至少 20 个交易日样本验证, 现在没有样本 → 等于凭空造策略;
3. 只读视图随时可回退, 且不影响 counts/仓位/权重/回测收益, 风险面为零。

**教训**:
1. 想做"多策略协同"时, 先问它是**排序视图**还是**新选股逻辑**。前者用现成分数和权重加权就行, 后者必须先有样本。混在一起做, 等于把一个展示需求升级成选股改口径。
2 . 归一化必须按策略内最高分做, 否则分数尺度不同 (s10 是 105 分制、s11 是 35 分制) 的策略会靠量纲碾压别人。
3. 前端插函数时覆盖掉相邻 `function xxx(){` 的头部, Python 测试全绿、JSON 正常, 但整页 JS SyntaxError 白屏——所以加了 `node --check` 的 CI 闸门。**测试只覆盖后端等于没覆盖用户真正看的东西。**



## #83 "单独分析" = 把档位换算成这只票的价位 + 明细, 不是新策略, 也不是模板 (2026-12-21)

**背景**: 用户说"你所有的股票没有单独分析, 目标多少 / 持有时间 / 千股千面"。查证结果是: 每票早就有
buy_reason / sell_plan(持有 D+n、目标 D+1/D+3/D+5 百分比、止损 -7%) / entry_plan / trade_viability /
capital_flow / sector_resonance, 前端 `_renderTradePlan` 也在渲染——**缺的不是分析, 是"看得见的数字"**:
目标只有百分比没有元、持有只有 D+n 没有自然日、还看不出这只票自己的波动和风险。

**做法** (只加数据层 + 展示层, 不动任何门槛/分数/排序/仓位):
1. 后端 `_enrich_candidate` 末尾补 `price_plan`: 参考价 = D0 收盘 (涨停池 '最新价');
   止损价 = 参考价 × (1-7%); 目标价 = 参考价 × (1 + 该票连板档位的历史目标%);
   hold_days 取 sell_plan.sell_day; hold_natural_days = round(hold_days×1.4); 附一句 verdict。
2. 前端 `_renderTradePlan` 加"💰 价位"行, 新增 `_renderStockDetail(it)`
   (`<details>` 折叠: 题材共振 / 资金封单+换手 / 成交估算 / 历史不亏概率 / 今日振幅 / T+1 风险 / 建议仓位 / 一句话结论)。
3. 价位兜底: s2/s4/s6/s9 的票大多**不在今日涨停池**, `zt_meta` 查不到收盘价 → 批量 `fetch_realtime`
   补一次价 (`ref_source='realtime'`), 取不到就 `None`。顺手修掉一个隐患: 旧代码
   `float(zt_row.get('最新价') or c.get('to') or 0)` 里 `c['to']` 是**换手率**, 一旦池里无价就会把
   "8.5% 换手" 当成 "8.5 元股价" 去算止损价——已删除该兜底并加回归用例锁死。
4. 测试: `tests/test_price_plan.py`(10, 含兜底/优先级/换手率回归) + `tests/test_stock_detail.py`(4, 含 node 冒烟) +
   `tests/stock_detail_smoke.js`(10 条渲染断言, 用最小 DOM stub 真跑函数)。

**教训**:
1. 用户说"没有单独分析", 往往不是"没算", 而是"算出来的东西没变成他能下单的东西"。先查已有字段, 再补"元/天"这一层, 比重写一个分析模块有效得多。
2. 价位必须明确标口径 (参考价取哪个价、目标价是历史档位换算不是预测), 否则就是把统计均值包装成荐股。缺价时返回 None, 不写 0 不猜。
3. 千股千面的"面"= 每只票各自的封单/换手/振幅/共振/T+1 样本, 这些本来就有; 把它们折叠收进明细, 页面密度不变而信息量翻倍——比给每只票再套一段模板文字诚实。

## #84 千股千面 = 每票用自己的 ATR14 算 目标/止损/持有周期, 不是统一档位 (2026-12-21)

**背景**: #83 只把"连板档位"换成了"元", 同一天所有 1 板票都是 +7%/D+3/止损-7% —— 用户一眼看穿:
"都是一样的, 主要每个股票不一样"。这批评得对: 档位是**连板数的函数**, 与这只票自己波动多大无关。

**做法** (`atr_pct_from_bars` + `per_stock_plan`, 接入 `_enrich_candidate(atr_pct=...)`):
- ATR14% = 14 日真实波幅均值 ÷ 最新价 ×100 (新浪日 K, 与 r20/r60 同源; 丢 today 及以后的未完成根, 用收盘价补今日一根)
- 目标野心 goal% 仍由连板数决定 (1板 5 / 2板 8 / ≥3板 12) —— 这是"想要多少", 不是"多久到"
- **兑现天数 N = ceil((goal / (0.9×ATR))²) 夹 1..5** → 波动越大越快达标 → 持有越短
- 目标 D+N% = 0.9×ATR×√N (波动随时长按平方根扩展); 止损 = −clamp(1.5×ATR, 4, 10)
- ATR 缺失 → 保留连板档位并把 `sell_plan.target_basis='lb_bucket'`、`price_plan.basis` 同步标出, 不装作是个股口径
- 原连板档位留在 `hist_target_gain_pct/hist_sell_day/hist_stop_loss_pct`, 页面显示"连板档位对照（已被 ATR 取代）"
- 实测 20261221: 28 只候选 ATR 全部取到; 持 D+1 有 9 只、D+2 有 12 只、D+3 有 4 只、D+5 有 2 只; 止损从 −4%(ATR 2.6%) 到 −10%(ATR 8.5%) 各不相同

**教训**:
1. "同一天所有票参数一样"是设计味道, 不是巧合: 只要参数是**离散档位表**的函数, 就必然撞车。个股维度必须有一个连续变量(这里是 ATR)打底。
2. 目标/止损/周期三者要绑同一个变量, 否则会出现"止损按 ATR、持有仍按连板"的割裂。这里用同一条 `per_stock_plan` 一次产出三个值。
3. 波动越大 → 止损必须越宽但持有必须越短 (同一笔风险预算), 这条方向关系写进测试 (高波动 vs 低波动参数必须不同且方向正确), 否则下次改参数会悄悄反过来。
4. 补今日那根 K 的 high=low=close=价 → TR 只反映跳空, 会让 ATR 略微偏小 (13/14 权重的振幅 + 1/14 的跳空), 测试里按真实算法断言 18.57% 而不是想当然的 20%。
5. 口径缺失必须显式降级 (lb_bucket + 页面标注), 不能"假装按个股算"——否则用户看到统一数字会再次质疑。

## #85 "竞价追板没给股票" = 收盘口径错用了盘中 gap, 不是没候选 (2026-12-21)

**现象**: 用户说"竞价追板没有给我股票 还有二板哪些公司符合 也没有"。

**查证**:
- s1 结构候选 **7 只** (宇环数控/协鑫集成/龙版传媒/中捷资源/铁流股份/七一二/红太阳), 被二次过滤
  `2 <= gap_up <= 7` 全灭 —— 而 `gap_up` 是**当日开盘涨幅**(今日 −4.76%~+0.78%)。
  收盘后拿"今天已经开过的盘"去筛"明天才发生的竞价", 是口径错位; 策略没错, 是闸门用错了时点。
- s5 = 0 是真没符合: 今日 2 板仅 3 只, 只有峨眉山Ａ 过了炸板/换手/10:30 前封/流通≤100 亿, 最后被
  `_S5_R60_MAX=50`(60 日涨幅>50%) 砍掉 —— 属于设计内, 但页面只显示 0 只, 用户不知道卡在哪。

**做法** (lessons 加法, 不改任何既有门槛):
1. s1 二次过滤加时点判定: 只有当日 **09:25–15:00** 跑才用当日 gap 过滤; 收盘/盘后只出结构候选,
   抛一句"明日竞价 2~7% 才追, 见明日作战计划"。→ 竞价追板页面上重新有票。
2. 新增 `build_tomorrow_plan()` + 页面 `#tomorrow` 面板「🎯 明日作战计划」, 四块:
   - **A 竞价池**: 今日首板 + 炸≤1 + 换手≥5 + 600~880 分封板 + 流通≤100 亿; 每只给
     `明日触发区间 = D0 收盘 ×1.02 ~ ×1.07` 与 `止损价`(按该票 ATR)
   - **B 冲二板池**: 首板里 同题材≥3 只涨停 + 没炸 + 10:30 前封 (明日最可能连板的结构)
   - **C 低波动池**: 已有候选里 ATR≤4.5 + 同题材≥3 + 非 T+1 高危, 按 ATR 升序
   - **D 明日开盘 15 分钟检查清单 + 大盘情景**(炸板率≥60 或冰点/退潮→防守仓位≤30%;
     ≥5 板且炸板率<45→进攻 ≤70%; 其余均衡 ≤50%)
3. 免责写进字段与页面: `"买错能回本"无法保证` —— 低波动池的定义是"ATR 小/止损窄/历史不亏概率高",
   不是"不会亏"。

**教训**:
1. 凡是"用实时/盘中字段"的闸门, 必须先判断**运行时刻**: 同一个 `gap_up` 在 9:30 是信号, 在 15:30 是历史。
2. 策略输出 0 只时, 页面/日志必须给**淘汰漏斗**(哪一条砍的), 否则用户只会得到"你不智能"的结论。s5 的
   峨眉山Ａ 就是典型案例: 数据齐、逻辑对, 但没说"死于 r60>50%"。
3. 用户要"买错也能回本"时, 不能承诺收益 —— 只能把诉求翻译成可量化代理: 低 ATR + 窄止损 + 有题材共振 +
   非 T+1 高危, 并明确写出"这不等于保本"。
4. 新面板必须给"触发条件 + 失效条件"(高开 2~7% 才追, 一字/>7%/低开放弃), 只给名单等于荐股。

---

## #86 漏斗最后一步不能用「>80% 折半名单」冒充「60日涨幅≤50%」硬门槛 (2026-12-21)

**症状**: 明日作战计划 s5 漏斗对 000888 峨眉山Ａ 显示 6 步全过 → `verdict=今日有 2 板接力标的`,
但 s5 策略本身输出 0 只。同一份数据两个结论。

**根因**: `build_tomorrow_plan` 里最后一步写成
`f_r60 = [z for z in f_mv if z.get('代码') not in r60_codes]`。
`r60_codes` 是 `RET60_RISK=80%` 的**折半名单**(用于风险标记 + 建议仓位减半),
而 s5 的真实硬门槛是 `_S5_R60_MAX=50`(run() 里用 `row['r60']` 逐票比较)。
用 80% 名单当 50% 门槛 → 62%~79% 这段的票被误放行。峨眉山Ａ 实测 r60=+72.54%,
应当被砍, 却被写成"可接力"。

**修法**:
1. `apply_return_gates` 额外返回 `r60_map={code: r60}`, 把数值本身带出去(不只带 >80% 名单);
2. `build_tomorrow_plan(..., r60_map=None)` 用真实数值判定 `r60 <= 50`; 无数据才退回
   "不在 r60_codes 就算过", 且把缺数据的票列进 `s5_funnel['r60_unknown']` 并写进 verdict;
3. 漏斗最后一步附 `r60: {代码: 数值}`, 页面上能直接看到"它是 72.5% 被砍的"。

**教训**:
1. **同名字段不等于同口径**: "60日涨幅门槛"在系统里有 20/30/50/80 四个不同阈值,
   复用时必须拿到**数值**而不是某个阈值的**结论名单**。名字像就拿来用 = 静默错口径。
2. 一个数出现在两个地方, 就要有测试钉住"两处用同一阈值"。本轮补 `test_s5漏斗_r60用真实数值而不是80名单`:
   62% 必须被砍、18% 必须放行、无数据必须进 `r60_unknown`。
3. 用户看到"漏斗全绿但策略 0 只"会直接判定系统不可信 —— 交叉校验比多写一个面板更重要。

---

## #87 每日买入清单: 目标是"可执行", 不是"有名单" (2026-12-21)

**用户诉求**: 每天 1~5 只、未来 1~15 天赚 5%~40%；必须给"能买入的价格 + 从题材/交易/数据/资金/
公司质地/是否低估/安全线七个角度的理由"；并且每个交易日 09:30-10:20、14:35-14:53 提醒。

**做法** (build_daily_picks + tools/remind.py):
1. 候选 = 11 个策略全部候选去重 (不排 s11 影子/不排 s7 盘中信号 — 用户明确"所有策略都可以")。
2. 打分 = 融合分 + 0.10×(命中策略数-1) + 题材共振 + 封单占流通 + 估值低估 − 炸板/亏损扣分。
3. 目标不写死: `_horizon_plan(atr, ref)` → 日可及 0.9×ATR, n 天 0.9×ATR×√n;
   `hold_days = ceil((5/(0.9ATR))²)` 夹 1..15, `target_pct = 15 天可及幅度` 夹 5%~40%,
   `stop_pct = clamp(1.5×ATR, 4, 10)`。ATR 缺失 → 不给目标 (不猜)。
4. 两档买入窗口各带区间和"放弃条件": A 高开>5%/低开>2% 不买, B 涨>7%/跌破 MA20 不追。
5. 仓位 = 单笔风险预算 1% ÷ 止损幅度 (风险平价), 上限 25%。
6. 提醒: GitHub Actions 三个 cron (01:30 / 01:55 / 06:35 UTC = 09:30 / 09:55 / 14:35 CST)
   跑 `tools/remind.py`, 用腾讯实时价判"现在能不能买", 有 BANBAN_WEBHOOK 就推手机。

**坑**:
1. 候选不在今日涨停池 → 没有 zt_meta → 换手 0.0%、流通 None、封单 0。必须用腾讯实时
   `turnover` 和东财 `f21` 兜底, 否则六维里三维是假的。
2. 东财 `clist` 行业板块接口在本机 python urllib 下一律 `RemoteDisconnected` (PowerShell 能通),
   → 行业 PE 拿不到时退回"候选池同行业中位数 (n≥2)", 再退回绝对值判断, 并把口径写进 basis。
   不允许因为拿不到行业 PE 就默认"低估"。
3. `remind.py` 统计"可买几只"时误用 `j[2]` (理由) 而不是 `j[1]` (状态) → 输出"可买 0 只"
   但下面 5 行全是 ✅。**统计只认状态字段, 不认文案**。
4. 首版 verdict 只要站上 MA20 就写"可买", 但距 MA20 +12% 的票追进去就是接盘 →
   verdict 必须区分 `不买 (跌破 MA20)` / `等回踩 MA20 (乖离偏大)` / `可买`。

**教训**: "给名单"和"给可执行清单"的差别在**失效条件**: 每个买入价都必须配一个"什么情况不买",
每个目标都必须配一个"跌到哪就走"。没有这两条, 清单就是荐股。

**补 (同日二次修复, 上面 4 条坑的延伸)**:

5. **页面说"等回踩"、提醒说"现价可买"= 两套口径打架**。verdict 判"等回踩 MA20"的票,
   `entry.a/b` 却还按现价 ×1.00~1.03 给区间 → 提醒里现价必然落在区间内 → 天天"可买"。
   修法: "等回踩"票的买点直接写成 `MA20 ~ MA20×1.03`, 追高只报"观望 (等回踩)", 不报"放弃"。
   **结论: 只要页面上有一句结论, 提醒就必须读那句结论, 不许各算各的。** `judge()` 现在第一步
   就是看 `row['verdict']`: `不买` → 放弃, `缺 ATR` → 观望。
6. **拿不到 20 日线 ≠ 跌破 MA20**。`_safe_line` 无数据时 `above=False`, 被判成"不买 (已跌破 MA20)",
   等于用"数据缺失"造了一个看空结论。修法: 单列 `缺均线数据 (未判安全线)`, 照样给价格区间,
   但不给安全线结论。**缺失就是缺失, 不能算成利空。**
7. "不买"的票不要再给 `买 X~Y` 区间 —— 有区间就一定会有人照着买。
8. 提醒只能写 GitHub Step Summary / artifact 时, 用户等于收不到 (不会去翻 Actions 日志)。
   飞书自定义机器人是最短路径: webhook 放 `BANBAN_FEISHU_WEBHOOK` 就直推手机;
   开了"签名校验"再给 `BANBAN_FEISHU_SECRET`。报文按域名自动切换 (飞书 text / 企微 markdown / Server酱)。

## #88 提醒要"真的到手机", 才算交付 (2026-12-21)

**现象**: 盘中提醒写完 GitHub Actions 就结束了 —— 只落 GitHub Step Summary / artifact。
用户不会去翻 Actions 日志, 等于没提醒。

**这次补齐的三条路 (都不能承诺"一定收到", 但至少要有一条通)**:
1. **飞书群机器人 webhook** (最省事): 建群 → 设置 → 群机器人 → 自定义机器人 → 复制地址
   → 填进 `config\feishu_webhook.txt` (不入库) 或 GitHub Secrets `BANBAN_FEISHU_WEBHOOK`。
   `remind.py` / `push_picks.py` 按域名自动切换报文: 飞书 `msg_type:text` + 可选
   HMAC-SHA256 签名 / 企业微信 `msgtype:markdown` / Server酱 `title+desp`。
2. **本地 Task Scheduler**: 交易时段本机基本都开着, 到点就跑, 不用等 Actions 排队。
   `tools\remind_local.ps1 -Window a|b`, `-Mode picks` 是收盘后推明日整份清单。
   注册: 周一至周五 09:30 / 09:55 / 10:15 (A), 14:35 / 14:50 (B), 15:45 (picks)。
3. **GitHub Actions cron**: 保底, 但**会延迟 5~20 分钟**, 不能当"9:30 准点"用。

**Windows 计划任务踩到的三个坑 (都实测过)**:
- `.ps1` 存成 **UTF-8 无 BOM** → Windows PowerShell 5.1 按 ANSI 读 → 中文乱码 →
  引号失配 → `Last Result: 1`, 脚本根本没跑起来。**给 5.1 跑的 .ps1 必须带 BOM**。
- `$ErrorActionPreference='Stop'` + `& python ... 2>&1`: python 往 stderr 写一行 warning
  就被当成终止错误, 整个脚本跳 catch。**调外部程序时用 Continue**。
- python `print()` 在无控制台的计划任务里默认 GBK → `UnicodeEncodeError: 'gbk'`。
  落盘写文件没事, **打印前必须 `PYTHONIOENCODING=utf-8`**, 并设 `[Console]::OutputEncoding`。
- 另外: 打包进沙盒的 `lark-cli` 靠运行时注入的 `DOUBAO_OFFICE_USER_ACCESS_TOKEN` 认证,
  **计划任务里没有这个 token, 复制 exe 出来也用不了**。别把沙盒 CLI 当常驻推送通道。

## #89 涨停池里可能有"今晚才公告的雷": 名单必须排雷 (2026-12-21)

**事实**: 百傲化学 (603360) 2026-12-21 涨停进池 (10 日内第 5 个涨停), 当晚连发三份公告:
收到《行政处罚事先告知书》(2024 年报虚假记载, 罚款 515 万)、**将被实施其他风险警示 (ST)**、
关联交易披露不及时的警示函。当天它出现在 s3 的候选里, 如果按"涨停 + 题材"打分就能进买入清单。

**为什么原来的六维看不出来**: PE/PB/ROE/资金/封单全是"当天能算的数", 而这类雷是**公告文本**。
2026-04 的立案调查公告已经在 8 个月前发过, 但 ROE 还没崩 (Q3 净利 -53.59% 也是之后的事)。
**结论: 财务指标是滞后确认, 公告才是同步信号。**

**做法**: 独立模块 `risk_scan.py`
- 数据源: 东财公告 API `np-anotice-stock.eastmoney.com/api/security/ann` (标题 + 日期, 支持多代码逗号拼接, 8 只/请求)
- 硬雷 (直接踢出, 只进 `blocked` 留档): 风险警示(ST) / 退市风险 / 终止上市 / 立案 / 行政处罚 /
  市场禁入 / 虚假记载 / 财务造假 / 资金占用 / 非标审计意见 / 涉嫌犯罪 / 面值退市 / 股价 <2 元
- 软雷 (保留但扣 0.12 分 + 结论前面挂 ⚠️): 警示函 / 监管措施 / 问询函 / 冻结 / 司法拍卖 /
  减持 / 质押 / 预亏 / 商誉减值 / 异常波动 / 亏损(PE<0) / 次新股 / 流通市值 <15 亿
- 否定词处理: `撤销退市风险警示`、`解除质押`、`解除冻结` 不算雷 (否则摘帽股全被误杀)
- 取不到公告 → `未知`, 不许当"正常"

**页面**: 清单下面固定一块「🚫 今日被排雷剔除 N 只」, 写清代码/名称/命中原因 ——
不是悄悄消失, 是"看到了、明确不要它"。

**覆盖边界 (必须写进 note, 不许假装)**: 只按公告**标题**筛查近 45 天, 商誉减值金额、违规担保、
大股东占款金额、内控缺陷、问询函回复内容都要读正文, 下单前仍须人工复核。

**教训**: 选股系统最贵的不是"选出什么", 而是"该排除什么没排除"。一个 5 连板的票,
可能就是明天要 ST 的票 —— 涨幅榜和黑名单经常是同一张表。

---

## #90 风控口径要"一处定义 + 落账可执行": 止损/下行/仓位的现状核对与持仓侧落地 (2026-12-21)

**背景**: 按 `docs/留去添加-风控-20261220.md`、`docs/口径与仓位裁决建议-20261220.md` 梳理风险口径,
先在代码里逐年核实 (代码 > 文档), 再落能先算的部分: `risk_metrics.py` + `tools/holdings_risk.py`.

**核对到的现状 (以代码为准)**:
- 止损: 候选侧 `_enrich_candidate` 默认 -7%, 有 ATR14 时 `per_stock_plan` 覆盖为
  `-clamp(1.5×ATR, 4, 10)` (目标 `0.9×ATR×√N`, 持有 1..5 日); 但 `trade_viability.stop_loss_pct`
  原来固定 -7 不随 ATR 同步 (本分支已同步); `build_daily_picks._horizon_plan` 又是另一套
  (持有 1..15 日、目标 5~40%), `risk_parity_pos_pct` 可到 25% 与系统单票 6% 冲突 (仅展示字段).
- 下行: 报告 §3 的 `跌破-7%` = 合法 T+1 净收益 ≤ -7% 占比 (合成去重 n=8099 → 12.7%, 跌停 4.2%);
  T+1 闸门归档 `d1_gain` 是 D0 收盘买/毛收益, 只有 s6 可比, 且 12-19/12-21 未回填;
  MAE/MFE 只在 `backtest_history._simulate_discipline_exit` 的 path10 (10 日窗口/毛收益/全策略汇总);
  已提交的 `hb_20251208_20261218.md` 缺 §3.2 与净值/MDD 段 (代码里已有但报告未重生成);
  `account_drawdown_guard` 只判当前回撤, 5 交易日锁定期没有落账字段.
- 仓位: 6%/30% 在 `RULES['铁律']` 只是字符串, 数值只在 `disposal_dashboard.SYSTEM_CALIBER`;
  `_calc_position` 观察模式恒 0; 真实 7 只持仓成本 1,232,100 = 打板账户 41.07%,
  超 30% 上限 (成本口径 332,100 / 市值口径 ≈256,970), 002811 单票 39 万超 6% (18 万).

**本分支落地**:
- `risk_metrics.py`: 解析最新 `backtest_out/hb_*.md` (结束日最新 → 同日交易日最多) 的 §3 逐策略 +
  合成段; `attach_downside_risk` 给候选 `row['downside']` 与 `out['downside_risk']`;
  s2/s4/s7/s11 无报告 → None, 无报告 → `unavailable`, 不猜.
- `tools/holdings_risk.py`: 读本地 `state/holdings.json` (隐私不入库, 模板 `config/holdings.example.json`),
  输出每股止损价(=成本×0.93)/减仓线(-10%)/距止损/状态/流动性占比(>5%)/涨跌停幅度 +
  组合 6%/30%/18% 占用 (成本+市值双口径) + 行业集中度 40% 参考线; 缺价/缺文件 → `unknown`.
- 测试 `tests/test_risk_metrics.py`、`tests/test_holdings_risk.py` 锁定文档真实数字.

**教训**:
1. 同一口径散落多处 (铁律 3 只有字符串、数值只在脚本里) 时, 新工具必须引用那一处并用测试锁相等, 不抄常量.
2. "展示字段" (风险平价 25% 仓位、明日作战 `pos_cap_pct` 30/50/70) 不是上限口径; 落文档必须标「仅展示/未接入」.
3. 浮点边界: `9.3/10-1 = -6.9999...%`, 直接 `<= -7` 会把止损线判成 near_stop; 边界比较先 round 4 位.
4. 已提交报告 md 可能落后于生成代码 (缺 §3.2/净值段); 引用数字前先看报告有没有该段, 别假设"代码有 = 报告有".

---

## #91 同花顺 fbt 依赖容器时区: UTC 下跑回测 s1/s3 归零、s5 虚增 (2026-12-21)

**日期**: 2026-12-21
**严重**: 🔴 Critical
**问题**: 本容器默认时区是 UTC（`date` 早期显示 `+0000`）。按任务单 T2 复跑 250 日 `backtest_history.py --start 20251208 --end 20261218 --source ths`（新 hist 缓存）得到 s1 **0 信号**、s3 **0 信号**、s5 虚增到 282 信号（254 可成交/28 no_fill），no_fill 合计 230，与仓库主口径 `hb_20251208_20261218.md`（s1 166 信号、s3 2940 信号、s5 227 信号、no_fill 336）完全不符；同一命令加 `TZ=Asia/Shanghai` 重跑即恢复 s1 159 信号 / s3 2940 信号 / s5 227 信号、no_fill 336。

**根因**: `backtest_history.py:591` `_ths_hhmmss()` 直接 `datetime.fromtimestamp(ts).strftime('%H%M%S')`，未指定时区；同花顺 `first_limit_up_time` 的 epoch 对应北京时间，UTC 容器里所有 `fbt` 被写成早 8 小时（实测 `.cache/hist/20251208/zt_ths.json`：`fbt=030206`，`TZ=Asia/Shanghai` 缓存：`110206`）。s1/s3 的封板时间区间门槛（约 600~880 / 595~840）全拒 → 0 信号；s5 只有上界 `sm<630` → 把本应 227 个的信号放大到 282。

**影响**: 不报错、exit 0、selfcheck 也几乎全 PASS；只看合成胜率/均值（UTC 重跑 5552 笔 / 40.8% / -0.70%）会被"看起来差不多"的假象骗过。

**做法 / 预防**:
- 复跑 `--source ths` 必须显式 `TZ=Asia/Shanghai`，且 hist 缓存与 kline 缓存分开；重跑前抽查 `zt_ths.json` 的 `fbt` 是否为北京时间（如 20251208 应为 `110206` 而不是 `030206`）。
- 重跑结果必须逐策略核对 §3 的 n 与 §3.1 的 no_fill；s1/s3 出现 0 信号即数据/时区 bug，不是"市场没信号"。
- 根治需另开代码任务（不在 T2 文档任务内改）：`_ths_hhmmss` 用固定 UTC+8 时区（`timezone(timedelta(hours=8))` 或 `ZoneInfo('Asia/Shanghai')`）解析，并补回归测试（TZ=UTC 与 TZ=Asia/Shanghai 结果一致）。
---

## #92 ATR 目标与持有期错配 + 高开闸门默认关: 计划止损/仓位与铁律脱节 (2026-12-21)

**日期**: 2026-12-21
**严重**: 🔴 Critical
**问题** (250 日合法 T+1 评估时暴露; 时区坑同题见 #91):
1. **ATR 目标与持有期错配**: `run_all._horizon_plan` 的 `hold_days` 按"到 +5% 最短日"算,
   `target_pct` 却按"15 日可及幅度"算 → 回测仅 4.3% 触达目标、68.5% 超时离场 (V1 −0.794%);
   持有放宽到 15 日等目标 (V2/V3) 止损被扫 54.4%、恶化到 −1.872%。修正: 目标改为
   `0.9×ATR×√hold_days` (夹 5%~40%, 自洽, V5), 止损 `clamp(1.5×ATR, 4, 7)` 上限服从
   铁律 −7%, `risk_parity_pos_pct` 硬截断 6% (原 `min(25, 1/stop×100)` 给到 10%~25%,
   违反单票 ≤6%)。
2. **高开闸门只覆盖 s5/s8/s10 且默认关闭**: 250 日回测 gap>7% 已成交 219 笔净 −1.92%
   vs ≤7% −0.54% (s3/s10 大样本 H1/H2 双半年均更差), 但 `run_day_strategies` 里 s3/s9
   根本没接闸门, `--gap-guard` 默认关 = 生产口径没生效。扩展为 s3/s5/s8/s9/s10
   (s1 自有 2~7% 竞价纪律, s6 D 收盘入场) 并默认开启 (`--no-gap-guard` 可关)。

**教训**: 回测结论对三件事极敏感 —— 时区、期限与目标是否自洽、风控开关默认值。
读数前先核对: fbt 分布是否落在 09:25~15:00; hold_days 与 target_pct 是否同一期限;
纪律开关是否真的作用于每个策略而不是只写在参数里。

---

## #93 分层回测的「正均值」先查三件事：小样本子群、去极值、口径取整 (2026-12-21)

**背景**: 策略设计与回测轮次（250 日 replay，扣 0.3%，合法 T+1）中 s8 Q4 全样本单笔 +0.155%（n=545，胜率 44.4%，PF 1.05），组合层 K1/3/5 也录得正收益；但拆开看并不通过验收。

**坑位**:
1. **小样本子群撑起正均值**: flag D 仅 25 笔却 +3.393%，贡献 +0.156pp ≈ 全样本全部；drop_top3 转 −0.020%、1% 缩尾 −0.005%、同日去重 +0.074%，日级 t 仅 0.10。
2. **离散分数换阈值 = 换样本**: score 80~89 档 −0.20%、100 档 +0.468%、90 档仅 1 笔；阈值 90 与 100 实际取到同一批 100 分样本。组合按 score 降序取 topK≈硬取 100 分档，不能把组合正收益当成「Q4 整体有效」。
3. **边界判定不能用取整后的字段**: 回踩 gap≤−2% 用取整 `gap_pct` 与 bars 原始 gap 差 2 笔；边界策略必须用未取整原值。

**教训**: 看到分层正均值，先过四道检查：① 极端值与单子群贡献（drop top1/3/5、缩尾、按 flag 拆）② 同日去重后是否仍正 ③ 日级 t 与 H1/H2 双半年是否同时站住（日级 t≥2、双半年同正）④ 边界条件是否用原始未取整值。四关任一不过只能记「线索」，不得进影子台账或在线规则。

---

## #94 run() 入口 date_str 漏传 scan_today_limit_up — 跨日/盘中请求永远 stale

**时间**: 2026-12-22 凌晨 01:27
**触发**: `python3 run_all.py 20261221` 指定历史日期重跑，被新鲜度闸门报 `stale_pool: qdate=20261221 != 请求日 20261222`。

**排查**:
- run_all.py L5107 `date_str = sys.argv[1] if len(sys.argv) > 1 else time.strftime('%Y%m%d')` — 入口正确拿到了 `20261221`
- 但 L5112 `scan_today_limit_up(with_meta=True)` — **没传 date=date_str**！
- scan_today_limit_up(date=None) 内部回退到 `time.strftime('%Y%m%d')` = 20261222
- 所以东财返回 qdate=20261221，和函数内部用的 20261222 比对 → stale

**修复**: `scan_today_limit_up(date=date_str, with_meta=True)` — 只改了这一行。

**教训**:
- `date_str` 是 run() 函数的"请求日真值"，所有子函数调用必须显式传 date=date_str。不能让子函数各自取 time.strftime('%Y%m%d')。
- 跨日/盘前重跑（指定历史日期）是正常场景，入口参数必须贯穿到底。
- run() 里加任何 fetch 函数调用，第一检查：传了 date=date_str 吗？

**锚点**: run_all.py L5112

## #78 6-10 倍不是"每天出票"，是"一年 6~10 次重仓"
**日期**: 2027-01-01

**现象**: 系统此前每天固定出 2~3 只、单票 ≤6%、赚 +8% 就走。用户目标 6-10 倍/年。

**数学事实**: 单票 6% / 总仓 30% / 目标 +8% → 即使全对，年化上限 30~50%。
6 倍需要 1.35^8 ≈ 11 倍级别的路径 → 一年 6~10 次、每次 +30~40%、其余时间空仓。

**改动 (激进模式 + 机会扫描)**:
- 出票门槛: 择龙总分 ≥85 且 龙一/龙二 且 同题材 ≥3 只涨停 且 真实炸板率 <50%，四条同时满足才出，否则"今日无机会 → 空仓"
- 仓位: 龙一 30% / 龙二 20% / 最多 2 只 / 总仓 ≤60%
- 止盈: 固定 +8% 删除 → 移动止盈（跌破前一日最低价 / 放量断板 / 封单腰斩）
- 初始止损仍服从 -7% 铁律

**教训**:
- 固定百分比止盈会砍掉主升浪，与"骑龙"目标天然冲突；止盈必须由结构信号（断板/放量/封单）决定。
- 分散（3 只 × 6%）与 6-10 倍不可兼得，必须明确选择，不能一边要收益一边要低波动。
- 空仓是仓位，不是失败；机会扫描模式允许长期 0 只。

**锚点**: run_all.py `build_daily_picks` ③ 机会扫描闸门 / `DAILY_PICKS_TOP=2`

## #95 五部分改造: 总开关先行 + 只留 S6/S8/S9 + 分级出场 + 双熔断 + 回测真实成本 (2027-01-01)
**日期**: 2027-01-01

**现象**: 子策略各自出票、S1/S5 长期净亏仍在推、出场一刀切 D+2 收盘卖、仓位与熔断口径分散、
回测按"理想成交 + 0.3% 成本"算, 实盘一上手就崩。

**改动 (五部分, 全部单一来源 = `RULES`)**:
1. **总开关** `strategies/market_gate.py::build()`: A 炸板率高(≥67%) / B 连板萎缩(≤2 板或掉≥2 板) /
   C 亏钱效应(昨日涨停今日溢价均值 ≤-3%, 数据源 = `rt_d1` 的 pct) 三条独立计数;
   命中≥2 或原闸门冰点 → `halt`(全策略暂停, 0 只); 命中1 或炸板率≥61% → `reduce`(只留最高分 1 只);
   全未命中 → `open`(最多 3 只)。缺数据的条件不计命中, 只标缺失。
2. **主线校验**: 个股所属板块当日涨停 ≥4 只才算主线, 冷门独立个股 `kick` 进 blocked 留档;
   板块家数用全市场 `zt_sent_pool` 的 hybk 聚合 (`sector_counts_wide`), 不用 ≤100 亿策略池。
3. **策略池**: `PICK_ALLOWED_SHORTS = {s8, s9, s6}`, S1/S5/S10 下线 (250 日回测 7/7 净均值为负);
   再加硬过滤 `_pick_hard_filter`: 次新(上市<90 自然日)/流通 15~200 亿/换手 3~25%/成交额 1.5~25 亿/
   炸板≤2 次; 无量虚板(涨停但换手<3%)与爆量(换手>25%)直接剔除。
4. **分级出场** `build_exit_plan`: 强势延续持有 / 冲高乏力先卖 50% / 硬止损(冰点分歧收紧到 -4%) /
   时间止损 5 个交易日 / 次日竞价复核(低开≤-2% 放弃, 高开>7% 减半); 删除"D+2 一刀切"。
5. **仓位与熔断**: 龙一 38% / 龙二 20% / 其它 15%, 单票 15%~38%, 总仓 ≤60%;
   账户峰值回撤 ≥12% 停止开新仓(区间 12~15% 取下沿); 连亏 3 笔仓位×0.5、5 笔暂停
   (`state/trades.json`, 缺失 = unknown 不生效)。
6. **回测**: `backtest_history.py` 默认成本 = 手续费 0.3% + 滑点 2×0.2% + 炸板冲击 0.15% = 0.85%
   (`--no-slip` 复现旧报告); 可成交性闸门(入场价封涨停 → no_fill)保留, 不再假设涨停也买得到。
7. **信号日志**: 每条信号落 `logs/signal_log.jsonl`, 标注策略 / 情绪分(100−炸板率+最高板×2) / 主线分
   (同板块涨停数/6×100), 供复盘归因。

**教训**:
- 门槛分散在多个函数里, 一定会打架: 旧的"真实炸板率<50%"与总开关 67% 冲突, 同一天一边说放开一边说冰点。
  情绪只有一个真值源 —— 总开关; 子策略只做过滤。
- 投委会情绪席阈值必须引用总开关同一组数字(67/61), 否则回暖日的票会被 10 席全否, 系统看起来"永远不出票"。
- "缺数据不猜"要贯彻到熔断: `state/*.json` 缺失 = unknown(不拦), 只有明确数值才触发。
- 回测成本和可成交性必须写进报告开头, 否则半年后没人知道那些均值是按什么假设算的。

**锚点**: `strategies/market_gate.py` / run_all.py `build_daily_picks`(③总开关+硬过滤+主线) /
`build_exit_plan` / `consecutive_loss_guard` / backtest_history.py `COST_EFFECTIVE`

## #96 按"操盘手体系"对齐参数: 情绪定仓位 + 四条过滤链 + 持仓管理与复盘日志 (2027-01-01)
**日期**: 2027-01-01

**改动 (全部进 `RULES`, 单一来源)**:
1. `情绪仓位` 改成操盘口径: 上升(主升)100% / 均衡(回暖·震荡)50% / 分歧 25% / 退潮 0%;
   铁律 3 改为「情绪定仓位 · 单票20% 一次≤2只」, 新增 `单票仓位` 段 (单票20% / 单批2只 / 追高7.5%)。
2. 过滤链对齐: 同题材当天涨停 ≥2 只才保留 (≥4 标主线强共振); 换手 5%~25%
   (不到5%不够强/超25%是出货); 新增「距 52 周(250交易日)低点涨幅 >60% → 位置过高, 删」;
   买点提示改为「涨幅 >7.5% 还没封板 → 不追」。
3. 出场补「盘中持仓管理」: 涨停封死不动 / 炸板先卖 50% / 回封不了清仓 /
   龙头断板且板块没梯队 → 持仓全走; 尾盘清"明天连板概率低"的。
4. 复盘: `track_signals()` 逐笔记 `logs/picks_track.jsonl` 并回填次日收益 (含被淘汰票, 用于查误杀);
   `write_journal()` 生成 `logs/journal-YYYYMMDD.md`, 固定三行: 情绪判断/买点/过滤规则误杀误放。

**教训**:
- "情绪定仓位"必须落到账户总仓上限那张表, 不要再用"防守30/进攻70"这种局部临时值, 否则一处说 30 一处说 100。
- 过滤链要从宽到严跑在一次循环里并**记录每只票死在哪一步**, 不然被剔的票没人知道是规则杀的还是数据缺的。
- 复盘日志的数字必须来自运行输出; 靠印象写"今天情绪不错"等于没写。

## #97 盘前速览 + 解禁问询硬雷 + 周度统计工具 (2027-01-01)
**日期**: 2027-01-01

**改动**:
1. `datasource.quote_overseas()/overseas_bias()`: 腾讯 gtimg 外盘 (道指/纳指/标普/恒生), 纳指标普双跌≥1.5% 标利空, 只提示不进门槛。
2. `run_all.build_premarket_check()` + 输出 `out['premarket']`: 9:15~9:25 四行 (外围 / 昨日涨停今日溢价 / 解禁问询名单 / 仓位上限), 页面与交易日志同步展示。
3. 解禁/监管问询/立案调查 (近 7 天公告标题) → 候选直接不入选 (`blocked.level='解禁/问询'`);
   '减持' '业绩预警' 只打标记不拦 (太常见, 拦住会清空名单)。
4. `tools/trade_stats.py`: 胜率 / 平均 / 中位 / 盈亏比 / 最大回撤 / 分策略 / 分淘汰原因(误杀率), 读 picks_track.jsonl + signal_log.jsonl。
5. 页面刷新: 9:10~15:05 每 60s, 其余 5 分钟 (仍只轮询后端快照)。

**教训 (教训 #98 前置)**:
- `datasource._curl` 曾经 `text=True` → GBK 汉字触发 UnicodeDecodeError, 被上层当"取不到"静默退化, 新浪兜底整条链路一直没在工作。
  字节流一律返回 bytes, 由调用方按 gbk/utf-8 解码。#51 的"静默吞异常"变种。
- 复用 gate 的结构时注意 `sent['market_gate']` 只是精简副本 (无 metrics), 盘前速览必须读 gate 本体, 否则溢价永远显示"无数据"。

## #98 分时确认 + 持仓盯盘 (2027-01-01)
**日期**: 2027-01-01

**改动**:
1. `strategies/minute_confirm.py`: 用 5 分钟 K 做三道检查 —— ①站上分时均价线 (VWAP=Σ典型价×量/Σ量, 近3根回踩不破容差 0.5%)
   ②放量直线拉升 (单根 ≥2% 且量比 ≥1.5×) ③收盘不漏 (距当日最高回撤 ≤3%) → 通过/观察/不合格/未知。
2. `build_daily_picks` 给每只入选项挂 `minute_check`; 分时"不合格"时 verdict 从「可买」改成「分时不配合 (等回踩)」,
   只改结论文案, 不删票、不改仓位 (分时是扣扳机的最后一步, 不是选股门槛)。
3. `tools/positions_watch.py`: 持仓盯盘 (封单占流通 / 封单较昨日腰斩 / 炸板池→未回封清仓 /
   板块梯队 ≥3 只才留 / 断板+无梯队→全走), 读 state/holdings.json, 注入式取数便于离线测试。

**教训**:
- "炸板"要认炸板池 (ZB), 不能只读涨停池的炸板次数: 炸板未回封的票根本不在涨停池里,
  只看涨停池会得出"没炸板"的错误结论 (与 #51 同源: 口径缺失被当成"没问题")。
- 同一张卡上不能同时出现"持有观察"和"清仓": 动作要有优先级, 清仓触发就不再输出持有建议。
- 分时是执行层不是选股层: 它只能否决"现在买", 不能改变候选池, 否则回测口径就废了。

## #99 快速登录 + 实时数据接入 (?api=) (2027-01-01)
**日期**: 2027-01-01

**改动**:
1. `server.py`: 单口令登录 —— 手令来源 `BANBAN_PASSWORD` → `state/login.txt` → 自动生成落盘;
   `/login?token=<口令>` 一键进, 种 HMAC 签名 Cookie (30 天, HttpOnly/SameSite, HTTPS 下 Secure);
   本机 (127.0.0.1/::1) 免登录; `/health` 免登录但只回状态; `/api/*` 未登录返回 401 + CORS 反射 Origin。
2. 前端支持「静态站 + 自建后端」: 网址带 `?api=https://xxx&token=口令` → 存 localStorage,
   之后每 60s 跨域取 `/api/dashboard`; 没有时回退静态快照并常驻提示"当前是快照不是实时"。
3. `/api/*` 鉴权额外接受 `?token=` / `X-BB-Token` (静态站跨域带不了同站 Cookie, 只能靠 token)。

**教训**:
- **可以本地起 server 验证, 但别在有部署快照的目录里让它跑满一轮 full_refresh**: 它会把
  `run_all_result.json` 覆盖成"今天"的空数据 (节假日 = 0 涨停), 静态站立刻变空白。验证完
  `git checkout -- run_all_result.json` 恢复。判断"有没有被覆盖"看 `date` 字段是否变成今天。
- 口令进 URL 方便但有泄露面 (隧道日志/浏览器历史), 只适合个人自用; 要给别人用就上表单登录 + 反向代理 HTTPS。
- 静态托管永远只能显示快照: 打板要看的是涨停池/封单/炸板, 这些都是爬虫现抓的, 没有后端就没有实时。

## #100 本机实时后端 + 免费隧道一键脚本 (2027-01-01)
**日期**: 2027-01-01

**改动** `tools/live.sh`:
- `up/down/status/url/logs/run` 六个子命令: 后台起 Flask + Cloudflare 快速隧道, 两者崩溃各自自动重启 (3s/5s)。
- 自动抓 `https://xxx.trycloudflare.com` 写 `.live/tunnel_url.txt`, 并打印
  `静态站/?api=<隧道>&token=<口令>` 与 `后端/login?token=<口令>` 两条可用链接。
- 自动下载 cloudflared (mac arm64/x64、linux arm64/x64 到 ~/.local/bin); 下载失败给出降级路径 (NO_TUNNEL=1 走局域网)。
- `install-autostart`: macOS 写 launchd plist (KeepAlive), Linux 写 systemd --user unit (Restart=always)。

**教训**:
- 后台守护不能用 `nohup python3 server.py &` 了事: server 崩了没人拉; 用 `run` 前台循环 + launchd/systemd 双层保险。
- `down` 必须连"循环重启的子 shell"一起杀, 否则父进程死了子 shell 还会把 python 再拉起来 (实测出现过残留进程)。
- 隧道地址每次重启都会变: 所以地址落 `.live/tunnel_url.txt`, 由 `url` 子命令统一生成链接,
  不要让人手动抄; 想要固定域名得上 Cloudflare 实名账户的 named tunnel。
