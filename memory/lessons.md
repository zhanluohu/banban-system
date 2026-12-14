# 🧠 Lessons — 踩过的坑 + 解决方案

> **每次 Executor 或 Reviewer 发现新坑，必须补一条**
> 索引: lessons.md#1 就是这条
> 最近更新: 2026-12-13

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

#9: try/except 静默吞掉 NameError — import ak 被漏 (2026-12-13)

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

#12: 拍脑袋胜率数字 + 无 NFA 免责 + 固定优先级 (2026-12-14)  ← 芥审查发现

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

## 🔍 经验检索

任何时候遇到类似问题，先搜 lessons.md：
- `grep -n "f\[37\]" lessons.md` → 看 #2
- `grep -n "tc()" lessons.md` → 看 #5
- `grep -n "涨停" lessons.md` → 看 #4
