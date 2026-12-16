# banban-system 存量改造第一期实施方案

> 定位：只做分析与方案。本文不改代码、不提交、不推送、不建分支。
> 基线：分支 `trae/agent-324bd8f80cf9686b`，HEAD `9a9872a`，工作区干净。
> 依据：INDEX.md、memory/lessons.md（#47~#56）、run_all.py / server.py / backtest.py / start.sh / pages/index.html 实读，以及 2026-12-16 对东财涨停池的一次实测。

---

## 0. 结论先行

1. **P0 比已知的更严重**：`server.py` 的 `_LOCK` 是普通 `threading.Lock`，而 `refresh_loop()`、`api_run()`、`api_refresh_light()` 都在**持锁状态下调用**内部还会再次加锁的 `light_refresh()` / `full_refresh()` → 必然自死锁。结果是盘中第一次 5 分钟轻量刷新就把后台线程永久卡死，`/api/dashboard` 的 `phase` 实际是**启动那一刻的冻结值**；`POST /api/run`、`POST /api/refresh-light` 会挂住请求线程并连带阻塞后续 `/api/dashboard`。所以 P0 的第一项不是"统一口径"，而是**先让轻量刷新真的跑起来**，否则口径改了也验证不了。
2. 口径差异不止"主板过滤"一处。server 的情绪分母是**东财原始涨停池**（不筛市值、不筛 ST、含 300/301/688），run_all 的分母是**主板 + 流通市值≤100亿 + 非 ST**。2026-12-16 实测：原始池 32 只，run_all 过滤后 20 只（其中 3 只是 300/301/688，其余为大市值/ST）。分母差约 60%，炸板率必然跨档（阈值 35/50）。
3. server 的 `_calc_phase()` 与 run_all 的阶段语义**有两处是反的**：`<25% 且最高板≥3` 在 run_all 是"主升期"，server 判成"回暖期"；`<25% 且最高板≤2` 在 run_all 是"震荡期"，server 判成"主升期"（最宽松档，仓位上限差 10 个百分点）。
4. `run_all.py` 自身也有同源问题：`phase` 用真实炸板率（含盘中跳水），但 `print_summary`（L1095-L1100）和 `_calc_position`（L1128-L1135）仍用旧的 ZTPool-only `blow_up_rate`。今日 JSON 里 `blow_up_rate=45.0`、`blow_up_true_rate=59.3`，前端 banner 显示 45%，同一屏的 `advice` 文案却写着 59.3% —— 这是**用户可见**的矛盾，属于同一类 P0。
5. P1 的"5 处注册表"实测是 **7 处**：除已知的 5 处，还有 `print_summary` 的 `labels`（L1089，只有 9 个，s10 的条数被静默丢弃）和 `push_notify` 的 `strat_names`（L1502-L1508，只有 5 个策略）。后两处不加进注册表，s11 还会再漏一次。

### 优先级总表

| 阶段 | 编号 | 内容 | 涉及文件 | 风险 | 单次可回滚 |
|---|---|---|---|---|---|
| P0 | P0-0 | 修 `_LOCK` 自死锁 + 刷新重入 | server.py | 低（行为从"卡死"变"能跑"） | 是 |
| P0 | P0-A | 涨停池归一 + `count_zbd()` 抽成单一来源，server 改为调用 run_all | run_all.py, server.py | 中（分母口径变化 → 炸板率变化） | 是 |
| P0 | P0-B | 接入 zbd + 降级棘轮 + `degraded/phase_source` 字段 + 前端炸板率显示改为真实口径 | server.py, pages/index.html | 中（情绪档位可能收紧） | 是 |
| P0 | P0-C | run_all 内部仓位口径统一到 `blow_up_true_rate` | run_all.py | 中高（**改变仓位建议，需业务确认**） | 是 |
| P1 | P1-1 | 策略注册表单源化（7 处消费点）+ 前端一致性闸门 | run_all.py, backtest.py, start.sh, pages/index.html | 中（打印/摘要格式变化） | 是 |
| P1 | P1-2 | HTTP 层与腾讯行情单一来源 | run_all.py, server.py | 中（SSL/返回契约） | 是 |
| P2 | P2-1~7 | 死代码、无效接线、重复产物、文档漂移 | 多文件（按文件分给不同人） | 低 | 是 |

---

## 1. 现状数据流（带分歧点标注）

```
东财 push2ex ZTPool ─┬─ run_all.scan_today_limit_up()  ← is_mainboard + MAX_MV=100 + fbt/zbc/lbc 归一
                     │     ↓ 再过滤 ST
                     │   zt(≈20) ──→ analyze_sentiment(zt, zbd_count) ← 真实炸板率 = (zbc>0 + zbd)/(total+zbd)
                     │                          │
                     │                          └─→ run_all_result.json.sentiment  {phase, blow_up_rate(旧), blow_up_true_rate, zbd_count}
                     │
                     └─ server.fetch_eastmoney_pool('zt') ← ❌ 不筛主板/市值/ST，原始池(≈32)
                           ↓
                       light_refresh() 自算 blow_up_rate = zbc/原始池  ❌ 无 zbd
                           ↓
                       _calc_phase()  ❌ 阈值档位与 run_all 语义相反
                           ↓
                       /api/dashboard {phase, blow_up_rate, ...}  ← 与 result.sentiment.phase 不同源
                           ↓
                       前端 loadStatic(): d = j.result  ← ❌ 丢掉顶层 phase/light_refreshed_at
                           ↓
                       banner 用 result.sentiment.blow_up_rate(45%)，与 advice 文案(59.3%) 打架
```

关键位置（供开发同事核对）：

| 事实 | 位置 |
|---|---|
| 主板判定唯一权威 | run_all.py L138-L141 `is_mainboard()`，被 L167、L207、L1337 复用 |
| 涨停池归一（主板+市值+字段格式） | run_all.py L165-L186（`scan_today_limit_up` 内联，**不可直接复用**） |
| 情绪单一权威 | run_all.py L569-L615 `analyze_sentiment()` |
| 盘中跳水统计（内联在 run()） | run_all.py L1323-L1351，zbd_count 只在 run() 局部变量 |
| 情绪重算 | run_all.py L1354-L1356 |
| server 情绪自算 | server.py L294-L298 + L275-L280 |
| server 原始池 | server.py L44-L57 |
| 自死锁点 | server.py L263（Lock）、L300 / L333（函数内加锁）、L357-L361 / L367-L369 / L399-L400 / L408-L409（持锁调用） |
| 前端丢弃顶层字段 | pages/index.html L333-L341（`d = j.result`）、L386-L387（读 `d.light_refreshed_at`） |
| 前端炸板率显示 | pages/index.html L170（`s.blow_up_rate`） |

---

## 2. P0：情绪闸门单一来源

### P0-0 修 `_LOCK` 自死锁（建议第一件做）

**改动点**（只动 server.py）

- `refresh_loop()` L357-L361、L367-L369：删除外层 `with _LOCK`，改为"非重入标志 + 直接调用"：
  ```python
  _RUNNING = threading.Event()   # 新增, 防重入
  def _run_once(fn):
      if _RUNNING.is_set(): return
      _RUNNING.set()
      try: fn()
      finally: _RUNNING.clear()
  ```
- `api_run()` L399-L400、`api_refresh_light()` L408-L409：删除外层 `with _LOCK`（这两个函数内部自己会加锁）。
- 保留 `_LOCK` 为普通 Lock，只保护 `_MEM` 读写（临界区已是毫秒级）。
- `full_refresh()` 的 180s subprocess 不要放在锁里（现在 L333 的 `with _LOCK` 只包 `_MEM` 写入，是对的，保持）。

**理由**：当前代码在盘中第一次轻量刷新即死锁，`/api/dashboard` 的 `phase` 从此冻结；`/api/run` 会挂死 Flask 线程并连带阻塞所有请求。这是 P0-A/B 的**可观测性前提**。

**风险**：低。唯一行为变化是"不再卡死"；并发上可能出现两次刷新重叠，用 `_RUNNING` 挡住。不要在 `_LOCK` 上改 `RLock` 了事——那会让 180s 的 `run_all.py` 子进程持锁，`/api/dashboard` 全部排队超时。

**验收**
```bash
cd /workspace/banban-system-im5jkd1c && python3 server.py &   # 或 bash start_flask.sh
timeout 5 curl -s -o /dev/null -w '%{http_code}\n' -X POST localhost:5055/api/refresh-light   # 期望 200；修复前是 000(超时)
timeout 200 curl -s -o /dev/null -w '%{http_code}\n' -X POST localhost:5055/api/run             # 期望 200
curl -s localhost:5055/api/dashboard | grep -c '"phase"'                                        # ≥1，且请求 <3s
grep -c '轻量刷新 OK' flask.log                                                                 # 盘中 5 分钟内 ≥1
```

**回滚**：`git revert <sha>`（单文件，无数据/契约变更）。

---

### P0-A 涨停池归一 + `count_zbd()` 单一来源

**改动点**

1. run_all.py：从 `scan_today_limit_up()` L165-L186 抽出纯函数
   ```python
   def normalize_zt_pool(pool):
       """东财原始 pool → 标准化 list（应用 is_mainboard + MAX_MV=100 + fbt 格式化）。
       纯函数, 不联网, server 与 run_all 共用。"""
   def scan_today_limit_up(date=None):
       raw = http_get(url); ...; return normalize_zt_pool(pool)
   ```
2. run_all.py：从 run() L1323-L1351 抽出
   ```python
   def count_zbd(zt_list, qs_raw=None, extra_codes=(), date_str=None, batch_size=80):
       """盘中炸板跳水数。返回 (zbd_count, ok)。
       ok=False 表示 QSPool 或腾讯实时至少一个失效 → 调用方必须走降级口径。
       内部复用 is_mainboard / is_st_or_delist / fetch_realtime, 不重复实现。"""
   ```
   `run()` 改为 `zbd_count, zbd_ok = count_zbd(zt, qs_raw=qs, extra_codes=d1_codes, date_str=date_str)`，打印文案保持原样（L1348-L1349）。
3. server.py `light_refresh()`：
   ```python
   from run_all import normalize_zt_pool, is_st_or_delist, analyze_sentiment, count_zbd  # 函数内懒加载
   zt_raw = fetch_eastmoney_pool('zt')              # 仍保留给 /api/ztpool 展示
   qs_raw = fetch_eastmoney_pool('qs')
   zt = [z for z in normalize_zt_pool(zt_raw or []) if not is_st_or_delist(z['名称'])]
   zbd, zbd_ok = count_zbd(zt, qs_raw=qs_raw) if zt else (0, False)
   sent = analyze_sentiment(zt, zbd_count=zbd)
   ```
4. 删除 `_calc_phase()`（server.py L275-L280）。阶段判定只允许来自 `analyze_sentiment`。
5. `_MEM` 里把散字段 `phase / blow_up_rate / max_lb` 换成整体 `'sentiment': sent`；`api_dashboard` 顶层字段从它派生（见 P0-B 契约）。

**这样改的理由**：主板/市值/ST/字段格式/炸板率公式/阶段阈值全部只保留一份定义；server 不需要额外请求（复用已拉到的 `zt_raw`/`qs_raw`），只多付 `count_zbd` 的腾讯批量（≈220 只 → 3 批）+ 复用 QSPool，每 5 分钟 4 个请求，可接受。

**风险**
- **炸板率会变大**（分母从 32 变 20、且加入 zbd），情绪档位可能从"分歧"收紧到"冰点" → 空仓建议变多。**这是本次改造唯一的业务语义变化，必须提前告知并让业务方确认预期**。
- `count_zbd` 失败时若直接当 0，会把情绪放宽 —— 由 P0-B 的降级规则兜底，所以 P0-A 与 P0-B 最好同一天评审、分两次提交。
- 腾讯批量从 20 只扩到 ~220 只，盘中耗时从 <1s 增到 2~4s；`light_refresh` 是后台线程，不影响接口响应（只要 P0-0 已修）。

**验收**
```bash
python3 -m py_compile run_all.py server.py
python3 run_all.py | grep -E '今日主板|炸板跳水|情绪:'
# 归一函数可独立验：server 与 run_all 对同一原始池给出同一结果
python3 - <<'PY'
from run_all import scan_today_limit_up, count_zbd, analyze_sentiment
zt = scan_today_limit_up()
print('zt', len(zt), '| zbd', count_zbd(zt)[0])
s = analyze_sentiment(zt, zbd_count=count_zbd(zt)[0])
print('phase', s['phase'], 'true', s['blow_up_true_rate'], 'zt-rate', s['blow_up_rate'])
PY
curl -s localhost:5055/api/dashboard | python3 -c "import sys,json;j=json.load(sys.stdin);print(j['phase'], j['result']['sentiment']['phase'])"  # 期望两值相等
```

**回滚**：`git revert <sha>`。run_all.py 的 `run()` 只把内联块换成一个函数调用，逻辑等价（建议对照改造前后控制台输出，`zbd_count` 必须相同）。

---

### P0-B 盘中拿不到 zbd 时的降级口径（避免档位乱跳）

先把结论写清楚：**缺失数据永远不放宽闸门，只允许收紧**（单向棘轮）。

**为什么不能简单当 0**：`blow_up_true_rate = (zbc>0 + zbd)/(total + zbd)`，把 zbd 当 0 会直接回到旧口径 —— lessons #50 实测差 14.7 个百分点，正好跨 35/50 两道阈值（今日 45.0% vs 59.3%，分歧 vs 冰点）。所以"拿不到就按 0 算"是不可接受的。

**实现（server.py，纯函数便于离线断言）**

```python
_PHASE_RANK = {'主升期':0, '回暖期':1, '震荡期':2, '分歧期':3, '冰点/退潮':4, '未知':5}

def merge_sentiment_ratchet(prev, candidate):
    """降级合并：只允许 candidate 比 prev 更紧（rank 更大），否则保留 prev。"""
    if prev is None: return candidate
    if _PHASE_RANK.get(candidate['phase'], 5) < _PHASE_RANK.get(prev['phase'], 5):
        return dict(prev)          # 保持原档，仅刷新时间戳
    return candidate
```

`light_refresh()` 的状态机：

| 情形 | 判定 | 输出 |
|---|---|---|
| zt 非空 且 `count_zbd` ok | 正常口径 | `phase` 来自 `analyze_sentiment(zt, zbd)`；记 `_MEM['zbd_max'] = max(旧值, zbd)`；`degraded=false, phase_source='light'` |
| zt 非空 但 zbd 失败 | 降级 | 用 `zbd_eff = _MEM.get('zbd_max', 0)` 重算候选值（**用当日已观测最大值，不是 0**），再过 `merge_sentiment_ratchet(当前, 候选)`；`degraded=true, phase_source='light(no-zbd)'` |
| zt 为空（早盘 9:15–9:25 或接口失败） | 冻结 | **不覆盖**情绪；沿用最近一次 `full_refresh` 的 `sentiment`；`degraded=true, phase_source='frozen'`；若从未成功过 → `phase='未知', strategies_on=False`（保守：未知不等于可以追板；注意 run_all 现状是"未知 + True"，这里只在 server 层收紧，不改 run_all 行为） |

补充两条细则：

1. `zbd` 是**累计**事件（封过板又炸开），当日只会增加；`zt` 分母增加可能稀释比率。所以"棘轮只收紧"在盘中不会长期错锁，且 15:05 的 `full_refresh` 会用完整口径自然校正。
2. `_MEM['zbd_max']` 必须跨刷新保留（不要每次 `light_refresh` 开头清零），否则一次抖动后 zbd 又回 0，等于放宽。

**输出契约**（`sentiment` 内新增，只增不删）

```
sentiment = {
  phase, advice, strategies_on,
  limit_up_count, blow_up_count,
  blow_up_rate,        # ZTPool-only 旧口径, 保留给历史消费者
  blow_up_true_rate,   # 真实炸板率 = 阶段判定依据
  zbd_count, max_lianban, lianban_count,
  degraded: bool,          # 新增
  phase_source: 'full'|'light'|'light(no-zbd)'|'frozen',   # 新增
}
```

`/api/dashboard` 顶层：`phase = sentiment.phase`，`blow_up_rate = sentiment.blow_up_true_rate`（**明确注释：顶层就是真实炸板率**），并新增 `blow_up_zt_rate`、`zbd_count`、`degraded`、`phase_source`。这样顶层与 `result.sentiment` 不可能不同源。

**前端 1 行修订**（pages/index.html L170）：banner 的"炸板率"改读 `s.blow_up_true_rate ?? s.blow_up_rate`，并在 `s.degraded` 为真时加一个 `· 口径降级` 角标。否则今日这种"显示 45% / 文案写 59.3%"的矛盾会继续存在。

**风险**：降级期间情绪可能"偏紧"（宁可空仓）——方向安全，但需要在 `advice` 或角标里让用户看到是降级状态。

**验收**（无需网络，纯函数断言）
```bash
cd /workspace/banban-system-im5jkd1c && python3 - <<'PY'
from server import merge_sentiment_ratchet
low  = {'phase':'冰点/退潮','strategies_on':False}
cand = {'phase':'主升期','strategies_on':True}
assert merge_sentiment_ratchet(low, cand)['phase'] == '冰点/退潮'      # 缺数据不放宽
cand2 = {'phase':'分歧期','strategies_on':True}
assert merge_sentiment_ratchet({'phase':'主升期'}, cand2)['phase'] == '分歧期'  # 允许收紧
print('ratchet OK')
PY
curl -s localhost:5055/api/dashboard | python3 -c "
import sys,json; j=json.load(sys.stdin); s=j['result']['sentiment']
assert j['phase']==s['phase']
assert abs(j['blow_up_rate']-s['blow_up_true_rate'])<0.05
print('同源 OK', s['phase'], s['blow_up_true_rate'], 'zbd', s['zbd_count'], 'degraded', s['degraded'])"
```

**回滚**：`git revert <sha>`；新增字段是纯增量，旧 JSON/旧前端仍可渲染（前端已有 `Array.isArray` 防御，lessons #56）。

---

### P0-C run_all 内部仓位口径统一（需业务确认后放行）

**改动点**：run_all.py `print_summary` L1095-L1100、`_calc_position` L1128-L1135，把 `sent['blow_up_rate']` 改为 `sent.get('blow_up_true_rate', sent['blow_up_rate'])`。

**理由**：阶段用真实炸板率、仓位用旧口径，同一份 JSON 自相矛盾（今日 45% vs 59.3%）；`phase` 与仓位可能落在不同档（例：old 33% / true 40% → phase 判分歧，仓位按震荡给 20%，应给 15%）。

**风险**：**会改变输出给用户的仓位建议**（收紧一档、单票仓位随之变化），属于业务规则变更，必须由业务方确认；不接受就先只改展示（`print_summary` 打印 `blow_up_true_rate`），`_calc_position` 留到二期。

**验收**：`python3 run_all.py | grep -A3 '实算'` 前后对比；`python3 -c "import json;d=json.load(open('run_all_result.json'));print(d['sentiment']['blow_up_rate'], d['sentiment']['blow_up_true_rate'])"`（字段都保留）。

**回滚**：`git revert <sha>`。

---

## 3. P1：两项结构性去重

### P1-1 策略注册表单一来源（7 个消费点）

**现状消费点**（实测，比已知的 5 处多 2 处）

| # | 位置 | 现状 |
|---|---|---|
| 1 | run_all.py L45-L56 `RULES['策略']` | 权威手写 |
| 2 | run_all.py L1089 `print_summary.labels` | **只有 9 个**，s10 条数被 zip 静默丢弃 |
| 3 | run_all.py L1384-L1388 `mapping` + L1376-L1380 `STRATEGY_HOLD` | 手写短名 |
| 4 | run_all.py L1417-L1439 `print_strategy` ×10 | 手写标签与列宽 |
| 5 | run_all.py L1445 `counts` | 手写顺序 |
| 6 | backtest.py L28-L35 `STRATEGY_KEYS` / `STRATEGY_FULL` | 手写副本 |
| 7 | start.sh L56-L57 `keys/labels` | 手写副本 |
| 8 | pages/index.html L78-L89 `STRATS` | 手写副本（静态页，无法 import） |
| 9 | run_all.py L1502-L1508 `push_notify.strat_names` | 只覆盖 5 个策略（需确认是有意子集） |

**改动设计**

1. run_all.py 新增唯一注册表（放在 `RULES` 之前，`RULES['策略']` 由它派生）：
   ```python
   STRATEGIES = [
     {'short':'s1','key':'s1_chase_next_day','tag':'①','name':'竞价追板','hold':1,
      'desc':'硬门槛H1~H8 + 红旗F1~F5 + 失败案例打分','push':True,
      'cols':[('code','','8'),('name','','8'),('score','分','6'),...]},
     ...
   ]
   ```
   派生：`RULES['策略'] = [(s['tag'], s['key'], s['name'], s['desc']) for s in STRATEGIES]`、`STRATEGY_HOLD = {s['short']: s['hold'] ...}`、`assert_rules_ready` 的 `>=10` 改用 `len(STRATEGIES)`、`print_summary.labels` 由 `tag+name` 生成、`counts` 由 `[len(list_by_short[s['short']]) for s in STRATEGIES]` 生成。
2. backtest.py L28-L35 改为派生（backtest 已 import run_all，零成本）：
   ```python
   from run_all import STRATEGIES
   STRATEGY_KEYS = [s['short'] for s in STRATEGIES]
   STRATEGY_FULL = {s['short']: s['key'] for s in STRATEGIES}
   ```
   保留这两个模块级常量名，避免动 backtest 其余 20 余处引用。
3. start.sh L56-L57：改成内联 python 从 `run_all` 读取（脚本已 `cd` 到仓库根，可直接 import）：
   ```bash
   python3 - <<'PY'
   from run_all import STRATEGIES
   ... 打印 tag/name/条数 ...
   PY
   ```
4. pages/index.html：静态页没有构建链（lessons #6：部署只 copy `pages/`），**不引入模板/构建**。保留 `STRATS` 手写，但加一道**漂移闸门**（放在 start.sh 新鲜度闸门之后、部署之前）：
   ```bash
   if ! python3 - <<'PY'
   import re, sys
   from run_all import STRATEGIES
   html = open('pages/index.html', encoding='utf-8').read()
   fe = set(re.findall(r"key\s*:\s*'([a-z0-9_]+)'", html))
   be = {s['key'] for s in STRATEGIES}
   if fe != be:
       print('❌ 策略注册表漂移, 差异:', fe ^ be); sys.exit(1)
   PY
   then echo '❌ 前端策略卡片与后端注册表不一致 — 拒绝部署'; exit 1; fi
   ```
   这是"无法消除重复，但能机器发现漂移"的最低成本方案，符合 lessons #54/#55 的 checklist 教训。
5. `push_notify.strat_names`：给注册表项加 `'push': True/False`，循环生成，顺便明确推送子集是**有意**的（只推 5 个）。

**分步建议（控制单次范围）**
- 第一步（低风险）：注册表 + `RULES['策略']` 派生 + `assert_rules_ready` + start.sh 读取 + **修 `print_summary.labels` 缺 s10** + 前端闸门。控制台不新增/删除任何策略行。
- 第二步（中风险）：`print_strategy` 改为循环（列宽来自 `cols`）。输出格式可能有细微差异，需人工比对控制台。
- `run()` 里 `s1..s10` 散变量改成 `list_by_short` 字典放到第三步，收益中等、改动面大（L1301-L1450 全段），第一期不做。

**理由**：s10 之所以出现四次"全链路补完"提交（lessons #54/#55 各有 checklist），根因就是 7 处手写副本没有任何机器校验。

**风险**：控制台摘要格式变化（不影响 JSON/闸门）；start.sh 内联 import 依赖"脚本必须 cd 到仓库根"这一既有前提（start.sh L6 写死 `/workspace/banban-system`，本次不动）。

**验收**
```bash
python3 -c "from run_all import STRATEGIES; print(len(STRATEGIES), [s['short'] for s in STRATEGIES])"   # 10 个 s1..s10
python3 -c "from backtest import STRATEGY_KEYS, STRATEGY_FULL; print(STRATEGY_KEYS); print(len(STRATEGY_FULL))"
python3 run_all.py | tail -30        # 摘要必须出现 10 行，含 ⑩龙虎榜
python3 backtest.py --stats | tail -15
# 负向验证前端闸门：临时删掉 index.html 的 s10 行 → 闸门必须 exit 1（改完立即还原，不要提交）
```

**回滚**：`git revert <sha>`。若第一步出问题，只回退 run_all.py 的注册表段落即可，backtest/start.sh 的派生代码可保留（它们引用的是同名常量）。

---

### P1-2 HTTP 层与腾讯行情单一来源

**改动点**

1. run_all.py：把 `http_get()` L101-L121 拆成
   ```python
   def http_get_raw(url, headers=None, timeout=15, max_retries=2) -> bytes|None   # 重试+日志唯一实现
   def http_get(url, ...) -> str|None: raw = http_get_raw(...); return raw.decode('utf-8','ignore') if raw else None
   ```
   这样 GBK 场景（腾讯）也能复用同一套重试/日志，而不用在 server 里再写一份。
2. server.py：删除本地 `http_get`（L27-L39）与全局 `ctx`（L29），改为 `from run_all import http_get_raw`；各 fetch 函数自行 `decode('gbk'|'utf-8')`。
   **SSL 口径**：push2ex 走 run_all 的标准 `urllib`（不关校验），腾讯走 run_all `fetch_realtime` 内联的免校验 —— 与 run_all 完全一致，不再有 server 独有的"全局关校验"。
3. server.py `fetch_tencent_realtime`（L61-L101）：替换为 `run_all.fetch_realtime` + 字段适配（`total_mv` → `total_mv_yi`，`vol_yi` 同名），**对外字段名保持不变**，避免破坏 `/api/realtime` 契约。注意 run_all 版本多出 `sealed/touched_high/amp/gap_up/buy_power`，属增量字段。
4. `check_data_sources()`（L201-L238）加 60 秒结果缓存：现在 `light_refresh` 每 5 分钟调一次、`/api/datasources` 每次请求再调一次，每次 6~7 个网络请求，纯浪费。
5. **明确不做**：`fetch_eastmoney_pool` 的 `pagesize=500 & sort=zdp desc` 与 run_all 的 `pagesize=200 & sort=fbt asc` 不合并。排序/页大小影响 s7 与前端展示顺序，收益低、回归面大，留给二期评估。

**理由**：同一份"重试 + 日志 + 错误分级"现在有两份实现（run_all 返回 str、server 返回 bytes、SSL 策略还不一样），是数据类 bug 的温床（lessons #40/#41/#51 都是这一层的问题）。

**风险**：SSL 口径变化后若沙箱内 push2ex 失败，`/api/dashboard` 的数据源徽章会显示 down —— 改造前先用 `python3 -c "from run_all import http_get; print(bool(http_get('https://push2ex.eastmoney.com/...')))"` 实测一次；腾讯免校验保留，GBK 解析沿用 run_all。前端目前**没有**消费 `realtime.tencent`（只用了 `realtime.sina` 的指数），所以字段替换的风险面很小。

**验收**
```bash
curl -s 'localhost:5055/api/realtime?codes=600519,002594&indexes=sh000001' | python3 -m json.tool | head -30
curl -s localhost:5055/api/dashboard | python3 -c "import sys,json;j=json.load(sys.stdin);print({k:v['status'] for k,v in j['datasources'].items()})"
python3 run_all.py | grep -E '今日主板|实时'
```

**回滚**：只改 server.py 与 run_all.py 的 http 层，`git revert <sha>` 即回到双实现，无数据影响。

---

## 4. P2：清理项（逐条独立，按文件分工避免并行冲突 —— lessons #33）

| 编号 | 改动点 | 理由 | 风险 | 验收 |
|---|---|---|---|---|
| P2-1 | server.py L15-L22：删 `HAS_FLASK` try/except，`from flask import ...` 直接导入 | L22 无条件 `Flask(...)`，ImportError 时 `HAS_FLASK=False` 分支根本走不到，实际是 NameError 崩溃 —— 无效接线 | 极低 | `python3 -m py_compile server.py`；`grep -n HAS_FLASK server.py` 为空 |
| P2-2 | server.py L141-L159 `fetch_tdx` + L223-L227 健康条目 | 仓库无 `tdx_scripts/`，永远返回 `available:false`，每次健康检查还白跑一次 `os.path.exists` | 低（徽章 7→6 项，前端计数是动态的） | `grep -rn tdx_scripts *.py` 为空；`curl /api/dashboard` 的 datasources 不含 `tdx` |
| P2-3 | run_all.py L1329 `from weak_turn import scan_weak_turn as _unused` | 纯无效导入，且误导读者以为在建池 | 极低 | `grep -n _unused run_all.py` 为空 |
| P2-4 | pages/index.html L333-L341、L386-L387：`d = j.result` 丢失顶层字段 | `light_refreshed_at` 从未被读到（顶层叫 `light_refreshed_at`，`/api/result` 里又叫 `_light_refreshed_at`，前端读 `d.light_refreshed_at` 永远 undefined）→ 新鲜度提示永不显示 | 低（只影响本地 dashboard 模式） | 本地 `python3 server.py` 打开 `localhost:5055`，页面出现"轻量刷新 N 秒前"；静态站点上该字段不存在则照常隐藏 |
| P2-5 | 根目录与 `pages/run_all_result.json` 双份且都被 git 跟踪（实测两者当前一致，靠 start.sh L71 `cp` 维持） | 两份 tracked 产物必然漂移；且每次跑引擎都产生 diff 噪音 | 中（影响部署产物来源，**需用户确认后再动**） | 方案：`git rm --cached pages/run_all_result.json` + `.gitignore` 加该路径，部署仍由 start.sh 拷到 `/tmp/banban-deploy/public`；验收 `bash start.sh` 后线上页面仍能取到 JSON |
| P2-6 | `flask.pid` 被 git 跟踪（内容 `45646`，陈旧），`.gitignore` 无此条 | 运行时文件不该入库；start_flask.sh L25 每次重写 | 低 | `git rm --cached flask.pid`；`.gitignore` 加 `flask.pid` / `flask.log`；`git ls-files | grep flask.pid` 为空 |
| P2-7 | 文档漂移：run_all.py docstring L4 与 print_header L1059 仍写"9策略"；banner L88 写"已到 #54"；INDEX.md L3/L53/L132 写"#55 条 / 802 行"（实际 827 行、最新 #56）、L51 `server.py 9K`（实际 24K）、L50 `start.sh 83 行`（实际 97） | 新会话 agent 以 INDEX 为事实来源（lessons #56 已因文档漂移出过事） | 极低 | 建议 INDEX 文件清单**去掉行数/大小**这类易漂数字，只写职责；`grep -rn "9策略\|9 策略" *.py *.md` 为空 |

**不做的事**（边界）：不引入 requirements.txt/CI/测试框架/数据库/容器；不动站点 ID `37nnich32djjngil31j`、部署 CLI 路径、`/workspace/banban-system` 绝对路径；不改 `RULES` 里的 50/35/25 阈值与 `MAX_MV=100`；不改策略选股逻辑。

---

## 5. 分阶段验收清单（复用现有回归线）

> 环境事实：本工作区是 `/workspace/banban-system-im5jkd1c`，而 `start.sh` L6 写死 `cd /workspace/banban-system`（团队已确认这是有意写死，不改）。所以**改造期验收先不要在别处直接跑 `bash start.sh`**（它会触发线上 traesite 部署），用下列等价命令；最终闸门回归再回到 `/workspace/banban-system` 跑。

### 阶段 0：改造前基线（不改代码，先存证）

```bash
cd /workspace/banban-system-im5jkd1c
python3 -m py_compile run_all.py server.py backtest.py weak_turn.py
python3 - <<'PY' > /tmp/baseline.txt
import json; d = json.load(open('run_all_result.json'))
print(d['date'], d['sentiment']['phase'], d['sentiment']['blow_up_rate'], d['sentiment']['blow_up_true_rate'], d['sentiment']['zbd_count'])
for k in sorted(d):
    if k.startswith('s') and isinstance(d[k], list): print(k, len(d[k]))
PY
cat /tmp/baseline.txt
```
记录：`phase=冰点/退潮, blow_up_rate=45.0, blow_up_true_rate=59.3, zbd=7`，10 个策略 key 及条数。改造后逐项对比（JSON 结构不变性回归）。

### 阶段 P0 验收（全部通过才进 P1）

```bash
# 1) 死锁
timeout 5  curl -s -o /dev/null -w 'light:%{http_code}\n' -X POST localhost:5055/api/refresh-light   # 200
timeout 200 curl -s -o /dev/null -w 'full:%{http_code}\n' -X POST localhost:5055/api/run              # 200
# 2) 同源
curl -s localhost:5055/api/dashboard | python3 -c "
import sys,json; j=json.load(sys.stdin); s=j['result']['sentiment']
assert j['phase']==s['phase'], ('phase 不一致', j['phase'], s['phase'])
assert abs(j['blow_up_rate']-s['blow_up_true_rate'])<0.05, ('炸板率口径不一致', j['blow_up_rate'], s['blow_up_true_rate'])
print('P0 同源 OK:', s['phase'], s['blow_up_true_rate'], 'zbd', s['zbd_count'], 'degraded', s['degraded'])"
# 3) 降级棘轮（纯函数，无网络）
python3 -c "from server import merge_sentiment_ratchet as m; assert m({'phase':'冰点/退潮'},{'phase':'主升期'})['phase']=='冰点/退潮'; print('棘轮 OK')"
# 4) 回归
python3 run_all.py | grep -E '今日主板|炸板跳水|情绪:|总结'
python3 backtest.py --stats | tail -15
# 5) 最终闸门（在 /workspace/banban-system 检出上）
bash start.sh
```

### 阶段 P1 验收

```bash
python3 -c "from run_all import STRATEGIES; print(len(STRATEGIES))"                      # 10
python3 -c "from backtest import STRATEGY_KEYS as k; print(k)"                            # ['s1'...'s10']
python3 run_all.py | tail -30                                                             # 摘要 10 行（含 ⑩）
python3 -c "
import re; from run_all import STRATEGIES
html=open('pages/index.html',encoding='utf-8').read()
fe=set(re.findall(r\"key\s*:\s*'([a-z0-9_]+)'\",html)); be={s['key'] for s in STRATEGIES}
assert fe==be, fe^be; print('前端注册表一致', len(fe))"
python3 backtest.py --stats | tail -15
```
负向验证（一次性，验证后立即还原，不提交）：临时删掉 `pages/index.html` 里 s10 那一行，闸门必须 `exit 1`。

### 阶段 P2 验收

```bash
grep -rn "HAS_FLASK\|tdx_scripts\|_unused" *.py                      # 空
git ls-files | grep -E 'flask.pid|pages/run_all_result'              # 空（若采纳 P2-5/6）
curl -s localhost:5055/api/dashboard | grep -o '"tdx"' | wc -l       # 0
# 前端新鲜度（唯一需要人眼/浏览器的一项）
python3 server.py & sleep 3; curl -s localhost:5055/api/dashboard | python3 -c "import sys,json;print(json.load(sys.stdin)['light_refreshed_at'])"
```

---

## 6. 建议执行顺序（给开发同事）

| 顺序 | 做什么 | 为什么是这个顺序 | 单次范围 |
|---|---|---|---|
| 1 | **P0-0 死锁** | 不修它，盘中轻量刷新 5 分钟后就永久卡住，P0-A/B 改完也没有可观测的盘中数据，验收会变成"看起来都对但没法证明"。而且这是 server.py 单文件、几乎等价重构、可一眼 revert 的一步，最适合开场 | server.py 1 文件 |
| 2 | **P0-A 归一（zbd 仍传 0）** | 先把"分母口径"（主板/市值/ST/字段）统一，`phase` 来源切到 `analyze_sentiment`，但**先不接 zbd**。这样炸板率只从"原始池口径"变成"run_all 旧口径"，变化可解释、可比对，出问题一眼能定位到归一还是 zbd | run_all.py + server.py |
| 3 | **P0-B 接 zbd + 降级棘轮 + 前端显示** | 在稳定基线上再加真实炸板率这一层。降级棘轮保证"接口抖动不会放宽闸门"，这是"盘中不乱跳"的唯一保障。上线第一天重点看 `degraded` 出现频率 | server.py + index.html |
| 4 | **P0-C（需业务确认）** | 会改变给用户的仓位建议，必须业务方先点头；技术上可以和 P0-B 同批评审但**单独提交**，方便单独回滚 | run_all.py |
| 5 | **P1-1 注册表（第一步）** | 赶在 s11 落地之前做，否则又要重复一次 lessons #54/#55 的"全链路补完"。第一步只做派生 + 补 `labels` 缺 s10 + 前端漂移闸门，控制台输出不变 | run_all.py + start.sh + backtest.py + index.html |
| 6 | **P1-2 数据层** | 与 P0 同属数据底座，但它不阻塞业务正确性；放在 P0 稳定后，避免同时改"情绪口径"和"抓取实现"导致回归定位困难 | run_all.py + server.py |
| 7 | **P2（可与 P1 并行，按文件分人）** | 纯清理，收益是降低后续改动的心智负担。同一文件不要并行（lessons #33）：P2-1/2 动 server.py，P2-3 动 run_all.py，P2-4 动 index.html，P2-5/6 动 git 索引，P2-7 动 md | 每项 1 文件 |

**给开发同事的三条硬约束**

1. 一次提交只碰 1~2 个文件；不顺手改 `RULES` 阈值、不顺手改站点 ID/部署 CLI/`/workspace/banban-system`。
2. 每次提交前 `grep -n "关键词" memory/lessons.md`（本方案涉及 #47~#56，重点 #50 真实炸板率、#51 retry、#54/#55 全链路 checklist、#56 数据类型契约）。
3. JSON 只增字段、不删不改语义；每次改动前后各跑一次第 5 节的基线脚本，把差异写进 commit message。

---

## 7. 评审检查表（给架构/Reviewer）

- [ ] 是否只用了 `run_all.is_mainboard()` / `analyze_sentiment()`，没有第二份主板判定或阶段阈值？
- [ ] 新增的 `sentiment` 字段是否纯增量？旧 JSON 是否仍能被前端渲染？
- [ ] `zbd` 缺失路径是否走棘轮（只收紧不放宽），且 `zbd_max` 是否跨刷新保留？
- [ ] 是否碰了 `_LOCK` 的临界区大小（长任务是否移出锁）？
- [ ] 策略注册表改动是否补齐了 7 个消费点，尤其 `print_summary.labels`（s10 曾被静默丢弃）与 `push_notify.strat_names`？
- [ ] 控制台/摘要/start.sh 是否都出现 10 个策略？
- [ ] 是否更新了 INDEX.md 中因本次改动而过时的描述（策略数、lessons 编号）？
- [ ] 回滚方式是否写清（单 commit revert 即可，无数据迁移）？
