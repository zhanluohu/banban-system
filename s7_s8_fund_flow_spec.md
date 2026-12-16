# s7/s8 资金流评分维度 — 调研与接入规格（仅规格，未改代码）

> 范围：只给 s7 `scan_charge_watch` / s8 `scan_prev_day_setup` 加一个「资金流」加分维度。
> 不新增策略、不迁外部页面、不改硬门槛/情绪闸门/RULES 参数、不引入依赖。
> 本文件是提案文档（不属于 INDEX.md 的 14 个文件清单），立项后请移入 `memory/` 或删除。

调研时间：2026-12-16 16:00–16:30（Asia/Shanghai，收盘后，数据为当日收盘态）

---

## 0. 结论速览

| 项 | 结论 |
|---|---|
| 东财 `push2` (f62/f66/f184/f8/f10) | **本沙箱 100% 不可用**（TLS 层被中断 / 代理 502 / 直连超时），与 UA、证书校验、http、镜像域名无关 |
| 可用替代 | **新浪 `MoneyFlow.ssi_ssfx_flzjtj`**（主力/特大单净额，单码或批量，实测稳定） |
| f8 换手 / f10 量比 | 东财不可得，但**腾讯行情已带**：`f[38]`=换手率（与东财 `hs` 完全一致）、`f[49]`=量比（与东财 `lb` 定义不同，不可互替） |
| s7 现行数据源 `push2ex` | 可用，未受影响（当日 QSPool 97 行 / ZTPool 32 行） |
| 12-16 基线 | s7 = **0 只**（唯一 7~9.5% 未封的 003013 地铁设计市值 108.7 亿 > 100 亿被砍）；s8 = **8 只**（未截断候选 15 只，`[:8]` 截断生效） |
| 评分建议 | 只在**硬门槛之后**加分，上限 s7 +15 / s8 +10，不扣分、不放宽门槛 → 票数不变，仅可能改变 top5/top8 **成员与顺序** |
| 最大风险 | ① s7 前端 60s 实时卡片是**浏览器 JS 直连东财**的独立实现，后端加的字段线上看不见；② `backtest_history.py` replay 会回落真实 `http_get`，若不拦会拿**今日**资金流冒充历史日 |

---

## 1. 数据源实测（只读探测，全部为本次现场结果）

### 1.1 东财 push2 —— 不可用（三种绕过方式全部失败）

请求：`/api/qt/stock/get?secid=0.000001&fields=f43,f62,f66,f184,f8,f10&ut=fa5fd194...`

| 方式 | 结果 |
|---|---|
| `https://push2.eastmoney.com` + UA + Referer | `curl(56) OpenSSL SSL_read: unexpected eof while reading`，`http=000` |
| `http://push2.eastmoney.com`（明文） | `http=502`，body `Forwarding error: connection closed before message completed` |
| `--noproxy '*'`（绕开出口代理直连 117.184.33.102） | `curl(28) Connection timed out after 12001 ms` |
| urllib 默认 SSL 上下文 | `RemoteDisconnected: Remote end closed connection without response`（0.09s） |
| urllib + `_create_unverified_context()`（绕过证书校验） | **同上，同样失败** → 与证书校验无关 |
| 镜像域名 `1./7./82.push2.eastmoney.com`、`push2delay`、`push2his` | 6 个主机**全部**同样 `SSL unexpected eof` |

结论：阻断发生在 TLS 握手阶段（出口代理/网络层），**不是 UA、Referer、证书、http/https 的差异**。
本沙箱无法获得 `f62`（主力净流入）、`f66`（特大单）、`f184`（主力净占比）、`f8`（换手）、`f10`（量比）。
旁证：`server.py:194-198` 早已把 `eastmoney_push2` 写死成 `status: 'down'` + `note: 沙箱 RemoteDisconnected`。

### 1.2 push2ex —— 可用（s7/s8 现有数据源未受影响）

```
getTopicQSPool  → 200, tc=97,  qdate=20261216  (含 c/n/p/ztp/zdp/amount/ltsz/hs/lb/hybk)
getTopicZTPool  → 200, tc=32,  qdate=20261216  (含 lbc/fbt/lbt/fund/zbc/hybk)
```

### 1.3 东财 datacenter-web —— 可用，但**没有**资金流报表

`RPT_DAILYBILLBOARD_DETAILSNEW` 正常返回（s10 用）。资金流报表名试了 5 个，全部失败：

```
RPT_DAILY_FUND_FLOW / RPT_STOCK_FUNDFLOW / RPT_MAIN_FUNDFLOW /
RPT_MULTI_MAIN_FUNDFLOW / RPT_FUNDFLOW_DAILY
→ {"success":false,"message":"报表配置不存在,RPT_xxx","code":9501}
```

结论：datacenter 不能作为 f62 的批量替代（个股资金流在东财侧只有 push2 一条链路）。

### 1.4 腾讯 qt.gtimg.cn —— 可用；资金流接口已下线，但换手/量比可替代

- `q=ff_sh600000` → `v_pv_none_match="1"`（旧的逐笔资金流接口已废）
- `proxy.finance.qq.com/.../dayFundFlow/get` → `Can't load controller:DayFundFlowController`（下线）
- **全量行情字段实测**（`sh600000`、`sz000001`、`sh600376` 三只交叉核对）：

| 下标 | 字段 | 例（600000） |
|---|---|---|
| `f[37]` | 成交额（万元） | 45728 |
| `f[38]` | **换手率（%）** | 0.13 |
| `f[44]` | 流通市值（亿） | 3463.81 |
| `f[49]` | **量比** | 0.73 |

换手率交叉校验：`sz300508` 腾讯 `f[38]=24.59` vs 东财 QSPool `hs=24.588` → **完全一致**，可替代 `f8`。
量比：同一只票腾讯 `f[49]=2.14` vs 东财 `lb=10.53` → **两者定义不同，不能互相替代**，s7 仍用 QSPool 的 `lb`。

### 1.5 新浪资金流 —— 主源，可用（推荐）

单码：`MoneyFlow.ssi_ssfx_flzjtj?daima=sh600000` → **单个 object**
多码：`daima=sh600000,sz000001` → **array**（长度 = 命中数，**顺序与请求顺序不一致**，详见风险 R4）
无数据（`sh999999`/指数 `sh000001`）→ 字面量 `null`
稳定性：10 个代码串行请求 **682ms** 全 200；不校验 Referer/UA（东财 Referer 也通，`run_all.http_get` 默认头可直接用）

字段语义（金额单位：元，浮点字符串）：

```
r0_in / r0_out   超大单流入 / 流出额（恒为正数）
r1_in / r1_out   大单流入 / 流出额
r2 / r3          中单 / 小单（本次不用）
netamount        全部资金净额（含中小单），run_all 现有 s10 口径未使用
volume           成交量（股）
trade            最新价
turnover         单位不明（浦发 12.85 / 平安 58.91 / 万科 209.59，与换手率、成交额均不成比例）→ 禁止使用
```

**主力口径**（必须自己算，不能直接用 `netamount`）：
`主力净流入 = (r0_in − r0_out) + (r1_in − r1_out)`；`特大单净流入 = r0_in − r0_out`。
反例校验：浦发 `netamount=4168 万`，但主力 = −2655 万 + 3369 万 = +714 万；`netamount` 含小单净流入 856 万，直接当主力会**高估 5.8 倍**并改变正负判断。

历史（D-1 及更早，供回测/回补）：`MoneyFlow.ssl_qsfx_zjlrqs?page=1&num=N&sort=opendate&asc=0&daima=sz300508`
→ 日级 `opendate / netamount / ratioamount / r0_net / r0_ratio / turnover`，可取「D-1 的主力净额 = r0_net + (netamount − r0_net − 中小单)」不利，**建议只用 `r0_net`（特大单）做历史兜底**，或历史回测直接不带资金流维度。

### 1.6 最终数据源结论

1. **本沙箱**：`push2` 不可用 → f62/f66/f184 拿不到；用**新浪 `ssi_ssfx_flzjtj` 作为唯一资金流源**。
2. **生产机需要满足**：目标机直连 `push2.eastmoney.com`（IPv4 出网不受阻、TLS 不被中间设备中断）才能用 f62/f66/f184。
   若生产也不通，则新浪方案同样可用（新浪只要求能出网 443，不校验 Referer）。
3. **本次实现按新浪写**（可测、本沙箱可验证），`push2` 只写进文档与 `data_freshness` 备注，**不写任何 push2 资金流代码**（本沙箱无法验证 = 死代码，违反「不引入不可测分支」）。
4. f8 换手 / f10 量比：**不引入**。s7 已有 QSPool 的 `hs`（换手）与 `lb`（量比），s8 不需要这两个维度；腾讯 `f[38]/f[49]` 仅作为文档记录与 s8 成交额来源（s8 已用 `vol_yi`）。

---

## 2. 字段归一（入口统一归一，不在策略函数里各自换算）

新增数据层函数（位置见 §5），返回 `(map, state)`：

| 归一字段 | 类型 | 单位 | 语义 / 符号 | 缺失 |
|---|---|---|---|---|
| `main_net` | float | **元** | `(r0_in−r0_out)+(r1_in−r1_out)`，正=净流入 | 不写 0，键不存在 |
| `xl_net` | float | 元 | `r0_in−r0_out` | 同上 |
| `main_pct` | float | **%** | `main_net / 成交额 × 100`，1 位小数 | 成交额≤0 时为 `None` |
| `src` | str | — | `'sina'` | — |

输出到 JSON 的派生字段（s7/s8 条目内）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `ff_main_yi` | float（2 位） | 主力净流入（亿），**保留正负号**，例 `-0.24` / `+1.04` |
| `ff_xl_yi` | float（2 位） | 特大单净流入（亿） |
| `ff_pct` | float（1 位） | 主力净占比 %，例 `15.9` / `-34.8` |
| `ff_bonus` | int | 本次加的分（0 / 3 / 6 / 10 或 0 / 5 / 15），**审计与回测剥离用** |
| `ff_status` | str | `ok` / `missing`（逐票缺失原因） |

类型契约（lessons #56）：`ff_*` 一律**数字**或**键不存在**；`ff_status` 一律字符串；
**禁止**把缺失写成 `0`、`"-"`、`""`（0 是有业务含义的值：净流入为零）。

成交额来源（用于算 `main_pct`，不重复请求）：
- s7：`push2ex` 行的 `amount`（元，原始精度）——不要用输出里的 `amt`（已 round 到 0.01 亿）
- s8：`fetch_realtime()['vol_yi'] * 1e8`（亿→元，已验证 `f[37]` 是成交额万元）

---

## 3. 评分规格

### 3.1 统一规则

1. **顺序 = 先门槛、后加分**：现有硬门槛与 `score < 门槛` 判断**一行不改**，加分只插在 `continue` 之后。
   → 保证「不砍现有票、也不新增票」，票数完全不变（12-16 实测验证方式见 §6）。
2. **只加分不扣分**：`main_pct ≤ 0` → `ff_bonus = 0`（不惩罚）。理由：用户明确要求不做硬门槛；且现有 s7/s8 大量票当日主力为负（见 §3.3），扣分会把当日多数票压到榜外，等于隐性砍票。
3. **分数上限沿用 100**：`score = min(base + ff_bonus, 100)`（s7:333、s8:472 现有 `min(score,100)` 不动）。
   不加宽上限，因为 `backtest.py:441-475` 按 `score` 分桶（0-50 / 50-70 / 70+），改上限会让回测样本跨桶漂移。
4. **排序键不动**：s7 `(-score, gap)`、s8 `(-score, pct)`（`run_all.py:335`、`run_all.py:474`）。
   加分已并入 `score`，所以排序自动生效，**不需要**改 sort 表达式 → 前端 `calcCharge` 的 `b.score-a.score || a.gap-b.gap` 语义仍一致。
5. **reasons 追加 1 条**，放在首位（`reasons[:2]` / `[:3]` 会截断尾部）：
   `f'主力{main_net_yi:+.2f}亿/{main_pct:+.1f}%'`，例 `主力+1.04亿/+15.9%`。
   缺失时不追加（不能写「主力0.00亿」，那是造假）。

### 3.2 加分档位（建议值，需业务确认）

s7（上限 **+15**；现有单维度加分幅度 15~30，15 = 与「换手 5~15%」同级，不足以单挑硬门槛）：

| 条件 | 加分 |
|---|---|
| `main_pct ≥ 8` | +15 |
| `3 ≤ main_pct < 8` | +10 |
| `0 < main_pct < 3` | +5 |
| `main_pct ≤ 0` 或缺失 | 0 |

s8（上限 **+10**；s8 形态分跨度 40~50，10 = 不足半个形态差，不会让 B 形态顶掉 A 形态）：

| 条件 | 加分 |
|---|---|
| `main_pct ≥ 5` | +10 |
| `0 < main_pct < 5` | +5 |
| `main_pct ≤ 0` 或缺失 | 0 |

> 阈值差异理由：s7 是「即将封板」的动量票，主力净占比 8% 才算强承接；s8 是「缩量回调/堆量」的埋伏票，回调日主力还能净流入 5% 已属逆势吸筹，门槛应更低。

### 3.3 对 top5 / top8 截断的影响（12-16 实测）

**s7：今日 0 只，无法观察票数影响。**
漏斗实测：`QSPool 97 → 主板非ST 70 → 7≤zdp<9.5 仅 1 → 未封板 1 → 市值≤100亿 0 → score≥55 0`。
唯一 in-range 的 `003013 地铁设计`（+7.16%，换手 4.7%，成交 4.94 亿，量比 1.56）市值 **108.7 亿**被 `MAX_MV` 砍掉 → 加分不参与，**s7 票数前后都是 0**。
→ s7 的加分效果只能靠 fixture 单测 + 下一个有票的交易日验证（§6.3）。

**s8：15 只候选截断到 8 只，加分后票数仍 8 只，但成员变化（可复现）。**

基线 top8（`score`, `pct`, 主力净额, 主力净占比）：

| # | code | name | flag | score | pct | 主力(亿) | 主力% | 加分后 score |
|---|---|---|---|---|---|---|---|---|
| 1 | 600658 | 电子城 | A | 100 | −5.28 | −0.24 | −6.4 | 100（封顶） |
| 2 | 600712 | 南宁百货 | A | 80 | −9.96 | −0.15 | −6.8 | 80 |
| 3 | 600467 | 好当家 | D | 80 | −9.92 | −2.54 | −34.8 | 80 |
| 4 | 002786 | 银宝山新 | D | 80 | −5.69 | −0.00 | −0.1 | 80 |
| 5 | 000812 | 陕西金叶 | D | 80 | −3.75 | −0.43 | −14.6 | 80 |
| 6 | 002248 | 华东数控 | D | 80 | −2.71 | −0.41 | −12.5 | 80 |
| 7 | 001259 | 利仁科技 | A | 70 | −7.28 | −0.43 | −18.4 | 70 → **出局** |
| 8 | 600854 | 春兰股份 | A | 70 | −6.15 | −0.16 | −7.5 | 70 → **出局** |

加分后进入 top8（原第 9~11 名，已在脚本里按 `(-score, pct)` 复算，非手推）：

| code | name | flag | base | 主力(亿) | 主力% | +分 | new | 结果 |
|---|---|---|---|---|---|---|---|---|
| 000572 | 海马汽车 | A | 70 | +0.12 | +1.6 | +5 | **75** | 第 7 名，**进入** |
| 003039 | 顺控发展 | D | 65 | +0.16 | +5.1 | +10 | **75** | 第 8 名，**进入** |
| 001212 | 中旗新材 | C | 65 | +1.04 | +15.9 | +10 | 75 | 第 9 名，出局 |

→ **票数 8→8，成员替换 2 只：`001259 利仁科技`、`600854 春兰股份` 出；`000572 海马汽车`、`003039 顺控发展` 入。**

⚠️ **必须写进验收预期的副作用**：`001212 中旗新材`（主力 +1.04 亿 / +15.9%，全表最强流入）加分后 75 分，与另外两只同为 75 分，但 s8 的次排序键是 `pct` **升序**（越跌越前），它当日 +4.01% 是唯一上涨的 → 排第 9，**仍被截断掉**。
这是既有排序键决定的，不是加分逻辑的 bug。若业务希望「同样 75 分时资金流强者优先」，需要把 `run_all.py:474` 改为
`out.sort(key=lambda x: (-x['score'], -x.get('ff_bonus', 0), x['pct']))`（次键改为加分降序）。
**两种都可接受，但必须先定一个并写进用例**：选「不改 sort」→ 本表为准；选「改 sort」→ 001212 进、003039 出，验收数字随之变。本规格**默认不改 sort**（改动更小、可回滚）。

风险：加分会让 `600467 好当家`（主力 −34.8%）继续留榜（只加分不扣分），需业务确认是否接受；若不可接受，建议下一版再评估「大幅净流出扣分」而不是本次顺手加。

### 3.4 明确不做

- 不做硬门槛（`main_pct < X` 直接剔除）→ 会砍 s8 当日 13/15 只票。
- 不改 `RULES['参数']`、`MAX_MV`、情绪闸门、`score>=55/45` 门槛值。
- 不改 s7/s8 的候选池来源与排序键之外的任何筛选条件。

---

## 4. 缺失降级（不得放宽、不得静默）

### 4.1 三级状态（模块级 `FUND_FLOW_STATE`）

| status | 判定 | 行为 |
|---|---|---|
| `ok` | 覆盖率 ≥ 80% 且无请求异常 | 正常加分 |
| `partial` | 覆盖率 1~79% | 有值的票加分，缺失票 `ff_status='missing'` 不加分；控制台 1 条 warning |
| `unavailable` | 0 覆盖 / 全部请求失败 / JSON 解析失败 / 返回 `null` | **全票不加分，票数与门槛完全不变**；控制台 error 级 warning；JSON `fund_flow.status='unavailable'` |

`FUND_FLOW_STATE` 结构（写入 `run_all_result.json` 顶层）：

```json
"fund_flow": {
  "status": "ok|partial|unavailable",
  "source": "sina_MoneyFlow.ssi_ssfx_flzjtj",
  "covered": 15, "total": 15,
  "missing_codes": ["600797"],
  "reason": "http_none|json_error|no_data|null_payload|...",
  "at": "2026-12-16 16:20:31"
}
```

### 4.2 日志（禁止 `except: pass`）

- 单票失败：`log.warning(f'  ⚠️ 资金流缺失 {code}: {reason}')`，最多打前 5 条，其余聚合。
- 策略级失败：`log.warning(f'  ⚠️ 资金流不可用 ({state.reason}) → s7/s8 不加资金流分, 门槛不变, 票数不受影响')`。
- 一律走 `run_all.log`（已配置 `logging.basicConfig`，`run_all.py:14`），不新建 logger。

### 4.3 展示面

- `data_freshness.sources` 追加一条：`{'name':'资金流(主力净额)','source':'新浪 MoneyFlow', 'count': covered/total, 'pct': '🟢/🟡/🔴', 'field_coverage': '主力=r0+r1 净额; 缺失不加分'}`（位置见 §5 第 7 项）。
- `server.py` 的 `/api/datasources` **不新增现场探测**（会给健康检查加一次新浪依赖），只读 `run_all_result.json.fund_flow` 转述；若字段缺失按 `unavailable` 展示。

---

## 5. 改动清单（文件 / 函数 / 行号）

行号基于当前 HEAD（`run_all.py` 2175 行、`backtest.py` 673 行、`backtest_history.py` 1608 行、`server.py` 554 行、`pages/index.html` 402 行、`start.sh` 167 行、`strategy_manifest.json` 187 行）。
括号内为 lessons #55 的 12 环编号。

### 5.1 数据层（新增，2 个函数）

| # | 位置 | 改动 |
|---|---|---|
| 1 | `run_all.py` **新函数，插在 `fetch_realtime()` 结束后（535 行 `return res` 与 538 行 s10 注释块之间）** | `fetch_fund_flow(codes, timeout=10) -> (map, state)`：单码串行请求新浪，`main_net/xl_net` 归一为元，返回 `(dict, FUND_FLOW_STATE)`；复用 `http_get()`（已含 retry+日志），不允许新写 urllib |
| 2 | 紧随其后 | `apply_fund_flow_bonus(items, ff_map, amounts, tiers, cap) -> None`：就地写 `ff_main_yi/ff_xl_yi/ff_pct/ff_bonus/ff_status`、插 reasons 首条、`score = min(score+bonus,100)`；`amounts` 为 `{code: 成交额元}` |
| 3 | 文件头部（`log = ...` 之后，15 行附近） | `FUND_FLOW_STATE = {...}` 模块级默认 `{'status':'unavailable','reason':'not_run',...}`，供 JSON 与自检读取 |

### 5.2 s7 `scan_charge_watch()`（`run_all.py:290-336`）

| 项 | 位置 | 改动 |
|---|---|---|
| 循环内不动 | 303-334 | 硬门槛、`score` 计算、`if score < 55: continue`（**327**）**一行不改** |
| 加分插入点 | **334 之后、335 `out.sort` 之前** | `ff_map, state = fetch_fund_flow([r['code'] for r in out], ...)` → `apply_fund_flow_bonus(out, ff_map, amounts, TIERS_S7, 15)`；`amounts` 需在 328-334 的 `out.append` 里多存一个内部键（见下一行） |
| 输出字段 | **328-334** `out.append({...})` | 增加内部键 `'_amt': amt`（元，原始精度，加分算 `main_pct` 用）；加分完成后 `for r in out: r.pop('_amt', None)` 再 sort，**不得写进 JSON** |
| 截断 | 336 `return out[:5]` | 不变（加分已并入 score，排序语义不变） |

### 5.3 s8 `scan_prev_day_setup(d0=None)`（`run_all.py:343-475`）

| 项 | 位置 | 改动 |
|---|---|---|
| **历史模式保护（必须）** | 353 `today = d0 or ...` 之后 | `ff_enabled = (d0 == time.strftime('%Y%m%d'))`；`backtest_history` replay 传 `d0=历史日` 时 **跳过资金流**，置 `FUND_FLOW_STATE={'status':'unavailable','reason':'replay_mode_skip'}`。理由见 §7 R1 |
| 门槛不动 | 470 `if not flag or score < 45: continue` | 一行不改 |
| 加分插入点 | **473 之后、474 `out.sort` 之前** | `fetch_fund_flow` + `apply_fund_flow_bonus(..., TIERS_S8, 10)`，`amounts = {code: q['vol_yi']*1e8}`（需在 424-431 附近把 `vol_yi` 带进 `out.append`，用内部键 `'_amt'`，输出前 pop） |
| 截断 | 475 `return out[:8]` | 不变 |

### 5.4 注册与展示链（12 环 checklist，逐环确认）

| 环 | 文件 / 位置 | 是否必须改 | 说明 |
|---|---|---|---|
| RULES | `run_all.py:41-81`（`RULES['策略']` 由 manifest 派生） | **否** | 不加策略，`assert_rules_ready()`（135-148）不受影响 |
| scan 函数 | 见 §5.2 / §5.3 | 是 | |
| run() 调用 | `run_all.py:1744-1745` | **否** | 签名不变（仍无参/`d0`），不加新策略 |
| print_strategy 列（1） | `strategy_manifest.json:127`（s7 `console.cols`）、`:145`（s8） | **是** | s7 追加 `["ff_pct","主力%","7"]`；s8 追加 `["ff_pct","主力%","7"]`（放在 `reasons` 之前）。`print_strategy()` 本身（`run_all.py:1443-1456`）**不用改**——列定义已 manifest 化，`check_registry` 第 5 项（`run_all.py:2072-2086`）会校验一致性 |
| print_strategy 列（2） | 同上 | 注意 | `print_strategy` 对 float 走 `f"{val:.1f}"`；缺失时 `r.get('ff_pct')` 返回 `'?'`（1452 行默认值）→ 会打印 `主力%?`，可接受；如需更干净，把 `ff_pct` 缺失写成 `'-'` 字符串**违反类型契约**，不推荐 |
| print_summary | `run_all.py:1458-1489` | **否** | counts 与 labels 不受影响 |
| 冰点降到提示 | `run_all.py:1796-1803`（打印循环） | 可选（建议） | 在 s7/s8 段后追加一行 `⚠️ 资金流降级: ...`（读 `FUND_FLOW_STATE.status != 'ok'`），这是「不静默」的最后一个出口 |
| JSON out | `run_all.py:1831-1851` | **是** | 1848 之后加 `out['fund_flow'] = FUND_FLOW_STATE`（与 `strategy_weights_used` 同层，1851 前后）；策略数组元素已含 `ff_*` 字段（由 §5.2/5.3 写入） |
| data_freshness | `run_all.py:1594-1621`（`sources` 列表）+ `1629-1638`（health/notes） | **是** | 追加一条资金流 source（见 §4.3）；`notes` 建议加一句「腾讯 f[38]换手/f[49]量比 已实测可用，但 s7 仍用 QSPool hs/lb」 |
| backtest STRATEGY_KEYS | `backtest.py:29-36`（manifest 派生） | **否** | 不加策略 |
| backtest 归档字段 | `backtest.py:244-257`（`slim` 白名单：只存 code/name/score/lb/zb/seal_min） | **是（关键）** | 必须补 `'ff_bonus': r.get('ff_bonus')`、`'ff_pct': r.get('ff_pct')`，否则「资金流加成是否提升胜率」永远无法统计。旧归档无该键 → 统计侧一律 `.get(..., None)`，**不得补 0** |
| start.sh 摘要 | `start.sh:53-95` | **否** | keys/labels 由 `strategy_manifest.json` 派生（54-74），自动跟随；90 行 `top.get('score')` 逻辑不变。若想把主力额也打出来需改 90-91 行 → 建议本次不做（摘要已够长） |
| strategy_manifest.json | `:114-131`（s7）、`:132-149`（s8） | **是** | `console.cols` 见上；`desc`（121/139）建议追加「+主力资金加分」；`front.tip`（129/147）追加「主力净流入/净占比 加分」。**不要动** `order/key/short/hold/push`（`check_registry` 第 0/13 项会红） |
| 页面（1）s8 | `pages/index.html:79`（STRATS tip）、`128-152`（`renderRow` 的 `meta` 拼装） | **是** | 在 136 行后加 `if(it.ff_pct!==undefined) meta.push(`主力${it.ff_pct>=0?'+':''}${it.ff_pct}%`)`；s8 无 live 覆盖，改完真实可见 |
| 页面（2）s7 | `pages/index.html:81`（tip）、267-295 的 `calcCharge`、297-319 `fetchLive7`、397-398 启动 | **需业务决策** | 见 §7 R2：s7 卡片线上恒显示浏览器 JS 直连东财的结果（`live7` 是数组，truthy，覆盖快照），后端字段**永远看不到**。二选一：①只改后端 + 推送，前端 s7 不加列（本次推荐，零风险）；②加 `server.py` 代理 `/api/fundflow`（仅 localhost 可用，线上静态站仍失效 → 价值低，不推荐） |
| server.py | `173-221` `check_data_sources()` | 建议（轻量） | 追加 `fund_flow` 一项，**只读 `run_all_result.json`** 的 `fund_flow.status`，不现场发请求 |
| tests | 新增 `tests/test_fund_flow.py` + `tests/fixtures/fund_flow_600658.json`、`fund_flow_missing.json` | **是** | 现有 `grep s7|s8` 在 `tests/` 下**零命中**，s7/s8 目前没有单测；四类回归见 §6 |

---

## 6. 验收

### 6.1 闸门（改动后必须全绿）

```bash
cd /workspace/banban-system-awkcr4t4
python3 run_all.py --check-registry        # 必须 13/13 一致（当前基线：13/13, exit 0）
pytest -q                                  # 现有用例不得回归
bash start.sh                              # exit 0；run_all_result.json.date == 今天
python3 backtest.py --all                  # archive/backfill/stats/weight 四连
bash start_flask.sh && curl -s localhost:5055/api/dashboard | python3 -m json.tool | grep -E 'phase|fund_flow'
```

### 6.2 12-16 当日前后对比（本次已取基线）

| 指标 | 基线（本次实测） | 加分后预期 | 判定 |
|---|---|---|---|
| s7 票数 | 0 | 0 | 票数不变（唯一候选被市值门槛砍，加分不参与） |
| s8 票数 | 8（候选 15） | 8 | **必须仍是 8** |
| s8 成员 | 见 §3.3 前表 | 001259/600854 出，000572/003039 入（001212 因 pct 升序次键仍出局） | 允许变化，但必须与 §3.3 一致 |
| s7 漏斗 | 97/70/1/1/0/0 | 完全一致 | 硬门槛未动 |
| 请求数 | — | ≤15 次/次运行（s8）+ 0~10（s7），串行约 ≤2.5s | 不得让 `run_all.py` 变慢 5s 以上 |
| `fund_flow.status` | — | `ok`（coverage 15/15） | |

实现完成后请把「实测」列填成新结果贴到 PR 描述，作为票数不变的证据。

### 6.3 fixture 用例（`tests/test_fund_flow.py`）

1. **归一**：喂 `tests/fixtures/fund_flow_600658.json`（真实响应 `r0_in=…`），断言 `main_net = (r0_in−r0_out)+(r1_in−r1_out)`、`main_pct = main_net/amount*100` 与手工值一致（±0.01）。
2. **`netamount` 陷阱**：断言 `main_net != netamount`（用小单净流入明显的样本，如 sh600000：netamount 4168 万 vs 主力 714 万）。
3. **加分与排序**：构造 3 条 s8 条目（70/70/65 分，主力 +9%、−5%、+0%），断言加分后顺序替换、`ff_bonus` 正确、`reasons[0]` 是主力文案。
4. **门槛不改**：构造 base=54 的 s7 条目 + 主力 +15%，断言**仍被 `score<55` 剔除**（防「加分成变相放宽门槛」）。
5. **缺失不静默**：mock `http_get` 返回 `None` / `'null'` / 非 JSON，断言 `status='unavailable'`、条目不出现 `ff_pct`、`score` 与基线一致、`log` 有 warning。
6. **类型契约**：断言所有 `ff_*` 值为 `int/float` 或键不存在；`ff_status` 必为 `str`。
7. **replay 不联网**：`mock.patch` 记录 `http_get` 调用，断言 `scan_prev_day_setup(d0='20261215')` **零**新浪请求（§7 R1）。

### 6.4 断网/失败演练（手工，上线前跑一次）

```bash
# 模拟新浪不可达：把 http_get 指向黑洞 (不改代码, 用 env 覆盖最简)
http_proxy=http://127.0.0.1:9 https_proxy=http://127.0.0.1:9 python3 run_all.py 2>&1 | tail -30
# 预期: 全部数据源失败 + 资金流 unavailable, s7/s8 票数不因资金流变化, exit 仍 0 (现有降级语义)
```

注意：上一次演练会同时打挂 push2ex，s7/s8 本身会 0 票 —— 这不是资金流的锅，需要看 `fund_flow.reason` 区分。

---

## 7. 风险与回滚

| # | 风险 | 影响 | 缓解 |
|---|---|---|---|
| R1 | **`backtest_history.py` replay 拿到今日资金流冒充历史**：`make_cached_http`（`backtest_history.py:955-984`）对非池请求走 `return real_http(...)`（983 行），新浪 URL 不在缓存白名单 → **真联网** | 历史回测的 s8 分数含「今天」的资金流 → 回测结论失真，且回测不可复现 | §5.3 的 `d0 != today` 短路；单测 7 号用例守护。若将来要做「历史资金流」，单独接 `ssl_qsfx_zjlrqs` 按 `opendate` 取值，不放本次 |
| R2 | **s7 前端看不到资金流**：`pages/index.html:397` 每次加载都 `fetchLive7()`，`renderAll`（181 行）`live7 ? STATE.live7 : d[key]`，数组恒 truthy → 线上 s7 卡片永远走浏览器 JS（`calcCharge` 267-295 是后端逻辑的第二份实现） | 后端加字段白干；前端/后端两套评分继续漂移 | 本次只做后端 + 推送 + s8 前端列；s7 前端不动。若必须上线可见，需先解决「浏览器不能跨域调新浪」→ 加 `/api/fundflow` 代理（仅 localhost），属新增接口，**超出本次范围** |
| R3 | 排序成员变化让用户「昨天看到的票今天不在」 | 认知成本 | 只在 `run_all_result.json` 与推送里体现（`ff_bonus` 可追溯）；控制台在 s7/s8 段后打印一行 `资金流加分: 000572 +5 / 003039 +10 (替换 001259,600854)`，把替换说清楚 |
| R4 | 新浪批量返回**顺序与请求顺序不一致**（实测 6 码返回顺序被重排，且响应内**没有股票代码字段**，只有 `name`） | 张冠李戴（最坏：把 A 票的资金流打到 B 票上） | **只用单码请求**（`daima=<一个 code>`，返回 object 直接对应）；批量仅作性能备选，且必须靠 `name` 精确匹配（`万 科Ａ` 含全角空格，风险高），**本次不实现批量** |
| R5 | 盘中 09:15~09:25 集合竞价阶段新浪可能返回上一交易日累计值或空 | 早盘 s7 加分错误 | `trade` 价与 `volume` 为 0、或 `r0/r1` 全 0 → 判 `missing`，不加分；首次上线观察 3 个交易日日志 |
| R6 | 每次运行多 15 次外部请求 | 新浪限流/变慢 | 串行 + `http_get` retry=2；总预算 ≤20 次/次运行；超过 3s 记 `partial` 按已有结果加分 |
| R7 | 加分把主力大幅流出的强势票留在榜（如 600467 −34.8%） | 选股质量 | 只加分不扣分的前提下无法解决；留到 v2 评估「净流出 >20% 扣分」，本次记录数据 |

### 回滚

分 3 个独立提交，任一可单独 `git revert`：

1. `feat(data): 新浪资金流归一 + FUND_FLOW_STATE`（§5.1，不动策略）→ revert 后代码回到今天状态，无副作用。
2. `feat(s7/s8): 资金流加分 + 字段 + reasons`（§5.2/5.3/5.4 的 run_all + manifest）→ 单独 revert 即恢复原评分。
3. `feat(backtest/page): 归档字段 + s8 前端列 + 单测`（§5.4 的 backtest/index.html/tests）→ 归档新增字段对旧档向后兼容，revert 不破坏历史文件。

**不引入环境变量开关**（`BANBAN_FUNDFLOW=off`）：`status=unavailable` 的降级路径已经是天然开关，加 flag 只会多一条永不测试的分支。

---

## 8. 过期文档同步清单（本次改动会新增/触碰的都列在这里）

| 文件:行 | 现状 | 应改为 |
|---|---|---|
| `INDEX.md:79` | s7 门槛「7~9.5%未封板、换手≥4%、成交≥1亿、打分≥55」 | 追加「+ 主力净占比加分(≤15)，非门槛」 |
| `INDEX.md:80` | s8「3形态：A/B/C」（实际代码有 **4 形态 A~D**，`run_all.py:350-351` docstring 与 460-468 的 D 形态） | 改成 4 形态，再追加资金流加分说明 |
| `INDEX.md:95-97` | 数据源表只有 push2ex/push2/ifzq/qt.gtimg | 追加新浪 `MoneyFlow.ssi_ssfx_flzjtj`（主力= r0+r1，`netamount` 不等于主力）与 `ssl_qsfx_zjlrqs`（历史） |
| `INDEX.md:97` | 「qt.gtimg.cn … **返回无换手/量比字段**（#49）」 | **与实测矛盾**：`f[38]`=换手率（与东财 hs 一致）、`f[49]`=量比。应改为「有 f[38]换手/f[49]量比，但量比定义与东财 lb 不同；`fetch_realtime` 目前只解析到 f[44]」 |
| `INDEX.md:157` | 教训 #49 标注为「腾讯无换手/量比」 | **映射错误**：#49 实际标题是「振幅 amp 代理缩量误判 38%」。要么改文案，要么指向正确条目 |
| `INDEX.md:176` | 「`start.sh` 目前只跑 archive/backfill/stats，**没有 `--weight`**」 | **已过期**：`start.sh:37-39` 已跑 `--weight`（`tests/test_release_checklist.py` 也在断言它） |
| `INDEX.md:52/54/55/56/57` | 行数 2090 / 651 / 1107 / 512 / 97 | 实测 2175 / 673 / 1608 / 554 / 167（改动后还会再变，建议用 `wc -l` 重刷） |
| `INDEX.md:60/149` | lessons「#52 条（#1–#57）」 | 实测 `^## #` 开头 **53 段**（编号 1–9 + 15–57，含 #52 拆 A/B；#24 作废），与「52 条」不符；本次新增 #58 后要再刷一次 |
| `run_all.py:485` | docstring「⚠️ 返回字段不含换手率/量比 (lessons #49)」 | 与实测矛盾（见上）；建议改为「解析到 f[44] 为止；换手=f[38]、量比=f[49] 可用但本函数未取」 |
| `run_all.py:1633` | data_freshness notes「腾讯实时无换手/量比 (lessons #49)」 | 同上 |
| `memory/lessons.md` | 无资金流相关条目 | 新增 **#58**：① push2 在沙箱 TLS 被断（3 种绕过都失败）② 新浪 `netamount` ≠ 主力（浦发 4168 万 vs 714 万）③ 新浪批量返回无序且无 code 字段（只能单码）④ 腾讯 `ff_` 已下线但 f[38]/f[49] 可用 ⑤ replay 必须跳过实时资金流（`make_cached_http` 983 行回落真 http） |
| `strategy_manifest.json:121/139`（desc）、`:129/147`（front.tip） | 未提资金流 | 追加「+主力资金加分」 |
| `agents/PROMPT.md` | 需 grep `⑦`/`⑧`/`数据源` 段落 | 若其中列了 s7/s8 评分细则或数据源清单，同步本轮改动（本次未展开读全文，实施时由开发同事按 grep 结果补） |

---

## 9. 顺带发现的既有缺陷（本次不改，仅登记）

1. **s7 的 `lb` 字段双重语义**：`run_all.py:319` 用 `p.get('lb')` 当**量比**参与打分，`:331` 输出 `'lb': p.get('lbc', 1)`——QSPool **没有 `lbc` 字段**（`INDEX.md:96` 也写明），所以 JSON 里 `lb` 恒为 1，前端 `lbTag(it.lb)`（`index.html:114,144`）永远不显示「N板」。前端同 bug：`index.html:290` `lb:p.lbc||1`。修它会改变页面显示（s7 可能出现 N板 标签），需要业务确认，**不要**在资金流改造里顺手改。
2. **s7 前后端双实现**：`scan_charge_watch`（290-336）与 `calcCharge`（267-295）是同一套逻辑的两份代码，评分、`score<55`、`[:5]` 都重复。任何 s7 调参都要改两处（这也是 R2 的根因）。
3. **`backtest.py:244-257` 归档白名单只有 6 个字段**，s7/s8 的 `reasons/vol_ratio/flag/pct/mv` 全丢 → 现在回测无法解释「为什么这票入选」。资金流改造必须先补字段，否则新维度无法验证（已列进 §5.4）。
4. **`server.py:194-198` 把 push2 写死 `down`**：与本次实测一致，可作为「生产机是否恢复 push2」的探针位；若将来生产能通，改这里就能让 `/api/datasources` 反映真实状态。

---

## 10. 不做清单（守住「存量改造」边界）

- 不新增策略、不改 `strategy_manifest.json` 的策略数（`check_registry` 第 0 项写死 10）。
- 不引入 `requests/numpy/pandas`（唯一依赖仍是 Flask；数据层只用 `http_get`+`json`）。
- 不改 `start.sh` 的 `cd /workspace/banban-system`、站点 ID、部署 CLI 路径。
- 不加数据库/缓存/定时任务；不把资金流写进 `history/` 之外的新文件。
- 不动情绪闸门、`MAX_MV`、`score>=55/45`、主板过滤、`reasons` 类型契约。
- 不为 push2 写「将来可能用得上」的分支代码（本沙箱不可测 = 死代码）。
