# SPEC：今日榜单两张 —— 小市值强势妖股 Top5 / 强势妖股 Top6

> **⛔ 已被取代（2026-12-17）：本规格的「小市值妖股 Top5」口径已整体升级为
> [docs/SPEC-全市场主板-多头刚启动榜.md](SPEC-全市场主板-多头刚启动榜.md)。**
> 新榜把池从「东财 `ZTPool ∪ QSPool`」换成新浪全市场主板快照，门槛换成涨停三判剔除 + 基础门槛 + 多头刚启动 + 防追高 + 首次启动，
> JSON 字段 `small_cap_yaogu_top5` 改名为 `bull_start_top5`。本文仅作历史追溯，**不要再按本文实现**。

> **⚠️ 变更（2026-12-17）：强势妖股 Top6 已下线。**
> 原因：该榜几乎全是**当日涨停票，买入不了**，展示价值低于预期。
> 后端 `run_all.py` 不再计算、`run_all_result.json` 不再输出 `strong_yaogu_top6`，前端只渲染「小市值妖股 Top5」一张表；对应常量 `HOT_TOP_STRONG` / `HOT_MV_MAX_YI` 已删除。
> 本文正文保留作历史追溯，凡涉及强势榜的段落均按「已下线」理解；**小市值榜仍是现行口径**，并新增「已封板剔除」规则（见 §4.1 第 8 步）。

- 状态：小市值榜已上线（强势榜已下线）
- 产出：`run_all_result.json` 新增顶层 `hot_boards`，前端在策略卡片上方渲染榜单
- 定位：**纯展示榜单**，不新增策略、不进 `counts`、不进仓位、不进权重、不进回测归档
- 直接相关代码：[run_all.py](file:///workspace/banban-system-ods4w1qm/run_all.py#L237-L307)、[server.py](file:///workspace/banban-system-ods4w1qm/server.py#L492-L535)、[pages/index.html](file:///workspace/banban-system-ods4w1qm/pages/index.html#L101-L112)、[lessons.md](file:///workspace/banban-system-ods4w1qm/memory/lessons.md#L852-L878)

---

## 0. 结论先行

| 项目 | 强势妖股 Top6（**已下线**） | 小市值强势妖股 Top5（现行） |
|---|---|---|
| 行数上限 | 6 | 5 |
| 候选池 | 东财 `ZTPool ∪ QSPool`，按代码去重 | 同左 |
| 市场 | 沪深主板（600/601/603/605/000/001/002/003），非 ST/退 | 同左 |
| 今日涨幅 | ≥ 5.0% | ≥ 5.0% |
| 换手率 | ≥ 5.0% | ≥ 5.0% |
| 成交额 | ≥ 2.0 亿元 | ≥ 2.0 亿元 |
| 总市值 | 15 ~ 200 亿元 | **15 ~ 100 亿元** |
| 已封板 | —（该榜已下线；原因：全是涨停票、买入不了） | **剔除**：`p >= ztp` 或腾讯 `sealed`，剔除数回显「已封板 N 只已剔除」 |
| 妖股基因 | 近 10 日涨停次数 ≥ 1 **或** 连板数 ≥ 2 | 同左 |
| 排序 | 妖股分降序 → 5 日主力净额降序 → 成交额降序 → 代码升序 | 同左 |
| 资金流 | 东财 `emdatah5` 日序列，合成 1/2/3/5/10 日 | 同左 |
| 日 K | 新浪日 K（60 根，不复权），降级用 emdatah5 收盘序列 | 同左 |

> **三个必须写进实现的结论**
> 1. **不能只用 QSPool 建池**：2026-12-16 实测涨停池 32 只，其中 **19 只不在 QSPool**（59%）。只用 QSPool 会漏掉一半以上涨停妖股，必须 `ZTPool ∪ QSPool`。
> 2. **总市值不能用腾讯 `f[44]`**：`f[44]` 是流通市值，`f[45]` 才是总市值。现有 `fetch_realtime` 把 `f[44]` 命名为 `total_mv`，本榜单必须用 QSPool `tshare/1e8`（或腾讯 `f[45]`），否则「小市值」口径整体偏小。
> 3. **资金流盘中不可得**：`emdatah5` 是日频序列；2/3/5/10 日与连续净流入天数在盘中无法定稿。盘中榜单的资金流整块按「截至上一交易日」计算，当日盘中值单独放在 `today_partial`，不参与排序。

---

## 1. 目标与非目标

### 1.1 目标
1. ~~每天固定输出两张可复盘的榜单：小市值强势妖股 Top5、强势妖股 Top6。~~（强势榜 2026-12-17 下线，现只输出小市值 Top5）
2. 每行给出：代码/名称/现价/涨幅/总市值/换手/成交额、特大单与大单在 1/2/3/5/10 日的净额、区间净额、连续净流入天数。
3. 给出「多头向上」「底部刚启动」两个形态标记，用于区分「趋势中继」和「底部启动」。
4. 明确盘中/收盘两个版本的字段口径，避免把未定稿的资金流当成结论。
5. 所有阈值给具体数值，接口失败/样本不足有空值策略，不补位、不用旧数据。

### 1.2 非目标
- 不新增策略，不改 11 个策略的 counts、仓位、推送、权重。
- 不写入 `history/` 归档，不进 `backtest.py --stats/--weight`。
- 不引入数据库、缓存服务、前端框架。
- 不改主板边界，不覆盖创业板/科创板/北交所。
- 不做实盘下单，不接券商。

---

## 2. 榜单定义（现只保留小市值一张）

| 榜单 | JSON key | 上限 | 状态 |
|---|---|---|---|
| 小市值妖股 Top5 | `small_cap_yaogu_top5` | 5 | **现行**：原「强势妖股池 + 总市值 ≤ 100 亿」，再加「已封板剔除」 |
| 强势妖股 Top6 | `strong_yaogu_top6` | 6 | **已下线（2026-12-17）**：后端不计算、JSON 不输出；原因：全是涨停票、买入不了 |

- 原设计里两张表可以重叠（小市值是全量强势池的子集）；强势榜下线后只剩小市值表，不再有重叠问题。
- 小市值表仍不是「另建一个池」：候选池与漏斗前半段不变，只是总市值收到 15~100 亿，并剔除今日已封板的票。
- 不足 5 只时返回实际数量，不补位、不重复、不用昨日数据，**不放宽涨幅/换手/成交额门槛凑数**。

---

## 3. 候选池：ZTPool ∪ QSPool

### 3.1 为什么必须并集

2026-12-16 实测：

| 池 | 条数 | 说明 |
|---|---|---|
| `getTopicZTPool` | 32 | 今日涨停 |
| `getTopicQSPool` | 97 | 强势股池，覆盖约 -10%~+20% |
| 并集（按 `c` 去重） | 116 | — |
| 仅在 ZTPool、不在 QSPool | **19** | 例：`000068/000546/600103/601777/603399` 等 |

结论：QSPool 不是涨停池的超集。只查 QSPool 会漏掉 19/32 的涨停票，因此**必须并集**。

### 3.2 合并规则

1. 先拉 ZTPool，再拉 QSPool，按 `c` 去重。
2. 同一代码同时存在时：
   - `c/n/p/zdp/amount/ltsz/tshare/hs/hybk/zttj` 取 QSPool（字段更全，含 `lb/ztp`）；
   - `lbc/zbc/fbt/lbt/fund` 取 ZTPool；
   - 若 QSPool 缺 `tshare`，用 ZTPool 的 `tshare` 补。
3. `lbc` 只在「今日在 ZTPool」时有意义；不在 ZTPool 的票 `lbc = 0`，**不得默认成 1**。
4. 池接口失败：
   - QSPool 失败 → 榜单返回空，`meta.reason="qspool_unavailable"`；
   - ZTPool 失败、QSPool 成功 → 继续出榜，`meta.partial=true`、`meta.degraded_reasons+=["ztpool_unavailable"]`，并提示「涨停池缺失，榜单可能不完整」。
5. 东财池只能回溯约 15 个交易日，本榜单**只算今日**，不做历史补算。

---

## 4. 硬门槛与漏斗

### 4.1 门槛顺序（必须按此顺序统计漏斗）

| 步骤 | 条件 | 2026-12-16 实测剩余 |
|---|---|---|
| 1 | 并集去重 | 116 |
| 2 | 主板 `is_mainboard` | 88 |
| 3 | 非 ST / 非退（名称含 `ST/*ST/退/整理` 剔除） | 88 |
| 4 | 今日涨幅 ≥ 5.0% | 34 |
| 5 | 换手率 ≥ 5.0% | 19 |
| 6 | 成交额 ≥ 2.0 亿元 | 17 |
| 7 | 总市值 ∈ [15, 100] 亿元（原 15~200 亿是给强势榜用的，强势榜下线后收紧到小市值上限） | 14 |
| 8 | **已封板剔除**：`p >= ztp`（池内价格单位厘）或腾讯实时 `sealed=true` → 剔除，名单写 `meta.sealed_excluded_codes` | ——  |
| 9 | 妖股基因：近 10 日涨停 ≥ 1 或 连板 ≥ 2 | 13 |
| 10 | 取前 5 只 → 小市值妖股 Top5（~~强势妖股 Top6~~ 已下线） | 5 |

> 漏斗数字写入 `meta.funnel`，每天对照。若某天第 4 步后为 0，说明池数据异常，不要静默出空表。
> 第 8 步是 2026-12-17 用户口径：**只留还没涨停、盘中能买的票**。剔除数必须回显，前端在榜单标题徽章位置显示「已封板 N 只已剔除」，不允许静默少几只；筛完不足 5 只就如实少于 5 只。
> 2026-12-16 基线是「已封板剔除」上线前的数字（当日榜几乎全是涨停票），第 8 步之后的基线需要按新口径重跑后再补。

### 4.2 门槛定义

- **涨幅**：QSPool `zdp`（百分数）；缺失时用腾讯实时 `pct`。
- **换手率**：QSPool `hs`（百分数）。腾讯无换手（lessons #49），不要用成交额/流通市值反推。
- **成交额**：QSPool `amount`（元）÷ 1e8，保留 2 位。
- **总市值**：QSPool `tshare`（元）÷ 1e8，保留 2 位；缺失时用腾讯 `f[45]`。**禁止用 `ltsz` 或腾讯 `f[44]` 冒充总市值**。
- **近 10 日涨停次数 `zt10`**：新浪日 K 最近 10 个交易日中，`close[i]/close[i-1]-1 ≥ 9.8%` 的天数；不足 11 根 K 时，降级用池里的 `zttj.ct`（仅当 `zttj.days ≤ 10`），否则 `null`。
- **连板数 `lbc`**：ZTPool `lbc`；不在 ZTPool 记 0。
- **妖股基因**：`zt10 ≥ 1` 或 `lbc ≥ 2`；`zt10=null` 且 `lbc<2` 时按不通过处理，并计入 `meta.zt10_unknown`。

### 4.3 为什么小市值阈值是 100 亿，不是 50 亿

- 100 亿与系统现有 `MAX_MV=100亿`（[run_all.py](file:///workspace/banban-system-ods4w1qm/run_all.py#L55)）保持同一数量级，用户容易理解。
- 2026-12-16 实测：若用 50 亿，通过前 7 步的票只有 0 只（最小的是宜宾纸业 26.7 亿但成交额仅 2.40 亿、航锦 74.8 亿超限），小市值表会长期空表，样本不足。
- 100 亿口径当天出 5 只，可验证、可复盘。
- 若用户坚持 50 亿，只需改一个参数 `SMALL_MV_MAX_YI=50`，但必须接受「多数交易日为空」；这是参数选择，不是代码问题。

---

## 5. 字段字典（含频度与空值）

| 列 | JSON key | 类型 | 单位 | 来源 | 频度 | 盘中可得性 | 空值 |
|---|---|---|---|---|---|---|---|
| 代码 | `code` | string | — | 池 `c` | 日频 | 可用 | 不出现 |
| 名称 | `name` | string | — | 池 `n` | 日频 | 可用 | 不出现 |
| 现价 | `price` | float | 元 | 腾讯 `f[3]`，回退 QSPool `p/1000` | 实时 | 可用 | 剔除该行 |
| 涨幅 | `pct` | float | % | QSPool `zdp`，回退腾讯 `pct` | 实时 | 可用 | 剔除该行 |
| 总市值 | `total_mv` | float | 亿元 | QSPool `tshare/1e8`，回退腾讯 `f[45]` | 实时 | 可用（随价格变） | `null`，该行不参与小市值表 |
| 换手 | `turnover` | float | % | QSPool `hs` | 盘中累计 / 收盘定格 | 仅累计值 | `null`，不参与排序加分 |
| 成交额 | `amount` | float | 亿元 | QSPool `amount/1e8` | 盘中累计 / 收盘定格 | 仅累计值 | 该行剔除（门槛） |
| 特大单 1/2/3/5/10 日 | `flow.xl.d1..d10` | float | 亿元 | emdatah5 `f56` 日序列求和 | **日频** | **2/3/5/10 盘中不可得**；1 日盘中未定格 | `null` |
| 大单 1/2/3/5/10 日 | `flow.lg.d1..d10` | float | 亿元 | emdatah5 `f55` 日序列求和 | **日频** | 同上 | `null` |
| 主力 1/2/3/5/10 日 | `flow.main.d1..d10` | float | 亿元 | `f55+f56`（与 `f52` 校验） | **日频** | 同上 | `null` |
| 区间净额 | `flow.range10_main` | float | 亿元 | `flow.main.d10` | **日频** | 盘中不可得 | `null` |
| 连续净流入（主力） | `flow.streak_main` | int | 日 | emdatah5 `f52` 日序列 | **日频** | 盘中不可得（截至上一交易日） | `null` |
| 连续净流入（大单） | `flow.streak_lg` | int | 日 | `f55` | **日频** | 同上 | `null` |
| 连续净流入（特大单） | `flow.streak_xl` | int | 日 | `f56` | **日频** | 同上 | `null` |
| 多头向上 | `shape.bull_align` | bool/null | — | 新浪日 K | **日频** | 盘中不可得（今日 K 未完成） | `null` |
| 底部刚启动 | `shape.bottom_start` | bool/null | — | 新浪日 K | **日频** | 盘中不可得 | `null` |
| 近 10 日涨停次数 | `zt10` | int/null | 次 | 新浪日 K；回退 `zttj.ct` | **日频** | 盘中不可得 | `null` |
| 连板数 | `lbc` | int | 板 | ZTPool | 实时 | 可用 | 0 |
| 妖股分 | `score` | float | 0~100 | 本规格 §10 | 混合 | 预览值 | 不出现 |
| 标签 | `tags` | list[str] | — | 本规格 §10.4 | 混合 | 可用 | `[]` |

### 5.1 明确的「日频、盘中不可得」清单

以下字段在 `session="preview"`（15:05 前）时**不能用当日未完成数据计算**：

1. `flow.xl/lg/main` 的 2/3/5/10 日窗口；
2. `flow.range10_main`；
3. `flow.streak_main/lg/xl`；
4. `shape.bull_align` / `shape.bottom_start`（需要当日收盘 K）；
5. `zt10`（今日是否涨停要在收盘后确认）。

处理方式：盘中整块按「截至上一交易日」计算，`flow.asof` 写上一交易日；当日盘中的单日值单独放 `flow.today_partial`，只展示、不参与排序、不参与连续天数。15:05 后 `session="final"`，全部字段纳入当日。

---

## 6. 数据源与接口

### 6.1 东财 push2ex：ZTPool / QSPool

```text
GET https://push2ex.eastmoney.com/getTopicZTPool?ut=7eea3edcaed734bea9cbfc24409ed989
    &dpt=wz.ztzt&Pageindex={n}&pagesize=500&sort=fbt%3Aasc&date={YYYYMMDD}&_={ms}

GET https://push2ex.eastmoney.com/getTopicQSPool?ut=7eea3edcaed734bea9cbfc24409ed989
    &dpt=wz.ztzt&Pageindex={n}&pagesize=500&sort=zdp%3Adesc&date={YYYYMMDD}&_={ms}
```

字段：

| 字段 | 含义 | 单位/坑 |
|---|---|---|
| `c` | 代码 | 纯 6 位 |
| `n` | 名称 | 可能含 `ST/*ST/退` |
| `p` | 最新价 | **厘**，÷1000 得元 |
| `ztp` | 涨停价 | **厘**，÷1000 |
| `zdp` | 涨跌幅 | % |
| `amount` | 成交额 | 元 |
| `ltsz` | 流通市值 | 元 |
| `tshare` | **总市值** | 元（已用腾讯 `f[45]` 交叉验证） |
| `hs` | 换手率 | % |
| `lb` | 量比 | 仅 QSPool |
| `zttj.days/ct` | 涨停统计「N 天 M 板」 | `days` 是跨度，不是固定 10 日窗口 |
| `hybk` | 行业板块 | 文本 |
| `lbc` | 连板数 | **仅 ZTPool**；QSPool 没有 |
| `zbc/fbt/lbt/fund` | 炸板次数/首封/最后封/封单 | **仅 ZTPool** |

翻页：按 `data.tc` 判断总数，`Pageindex` 递增，按 `c` 去重；翻页期间 `qdate` 变化则整池作废。

### 6.2 腾讯实时：价格与总市值

```text
GET https://qt.gtimg.cn/q=sh600519,sz000001
```

- GBK 解码；批次 ≤80 稳妥。
- `f[3]` 现价；`f[45]` **总市值（亿元）**；`f[44]` **流通市值（亿元）**；`f[47]` 涨停价。
- **口径警告**：现有 `fetch_realtime()` 把 `f[44]` 命名成 `total_mv`（[run_all.py](file:///workspace/banban-system-ods4w1qm/run_all.py#L540-L552)）。本榜单不得复用它做总市值；必须用 `f[45]`，并优先用 QSPool `tshare`。

### 6.3 东财 emdatah5：多日资金流（唯一可用接口）

```text
GET https://emdatah5.eastmoney.com/dc/ZJLX/getDBHistoryData
    ?secid={1|0}.{code}
    &fields1=f1,f2,f3
    &fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63
    &ut=b2884a393a59ad64002292a3e90d46a5
Headers:
  Referer: https://emdatah5.eastmoney.com/dc/zjlx/history
  User-Agent: Mozilla/5.0
```

实测（2026-12-16）：

- `rc=0`，`data.klines` 共 **120 行**，覆盖 `2026-06-24 ~ 2026-12-16`。
- `secid` 前缀：沪市 `1.`（60/68），深市 `0.`（00/30）；本榜单只涉及 `1.6xxxxx` / `0.0xxxxx`。
- 只有 `getDBHistoryData` 可用；`getZJLXData` 返回 `rc=102, data=null`，`getHistoryData` 返回 404。不要尝试其他 emdatah5 路径。
- 必须带 `ut`，缺省返回 `rc=102`。

字段映射（按 `fields2` 顺序）：

| 字段 | 含义 | 单位 |
|---|---|---|
| `f51` | 日期 `YYYY-MM-DD` | — |
| `f52` | 主力净流入 | 元 |
| `f53` | 小单净流入 | 元 |
| `f54` | 中单净流入 | 元 |
| `f55` | **大单净流入** | 元 |
| `f56` | **特大单净流入** | 元 |
| `f57` | 主力净占比 | % |
| `f58` | 小单净占比 | % |
| `f59` | 中单净占比 | % |
| `f60` | 大单净占比 | % |
| `f61` | 特大单净占比 | % |
| `f62` | 收盘价 | 元 |
| `f63` | 涨跌幅 | % |

恒等式（必须校验）：

- `f52 = f55 + f56`（实测精确到元）；
- `f57 ≈ f60 + f61`（百分比，允许 ±0.1 的舍入差）。

若某只票 `|f52 - (f55+f56)| > 1 元`，该票资金流标记 `flow.inconsistent=true`，**不参与排序加分**，但仍展示原始值。

### 6.4 新浪日 K：形态计算与 zt10

```text
GET https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/
    CN_MarketData.getKLineData?symbol={sh|sz}{code}&scale=240&ma=no&datalen=60
```

- 返回 JSON 数组，可能带 `var _...=` 前缀，需正则剥掉。
- 每行：`day/open/high/low/close/volume`，`volume` 单位为股。
- **不复权**：60 日窗口内有分红送转会失真；这是已知局限，妖股窗口短，接受。
- `datalen=60` 只够算 MA20 与 60 日分位；若后续要 MA60，改 90。
- 现有实现：[backtest.py](file:///workspace/banban-system-ods4w1qm/backtest.py#L59-L97) 的 `fetch_sina_kline()`，已验证可用。
- **不要在 `run_all.py` 里 `import backtest`**：`backtest.rule_diff()` 内部 `import run_all`，会形成循环依赖。做法二选一：
  1. 在 `run_all.py` 复制一个约 30 行的 `fetch_sina_kline()`（同 URL、同 1 小时缓存）；
  2. 抽出 `kline_util.py` 供两边共用（不新增依赖）。
  本规格推荐第 1 种，改动面最小。

### 6.5 2 日怎么用日历史合成

`emdatah5` 只有日序列，没有「2 日」官方接口；`push2.eastmoney.com/api/qt/clist` 在本沙箱 `unexpected eof`，不可用。因此 1/2/3/5/10 日全部由日序列求和：

```python
# rows 为 data.klines，已按日期升序
def window_sum(rows, field_idx, n):
    if len(rows) < n:
        return None
    return sum(float(r[field_idx]) for r in rows[-n:]) / 1e8   # 元 → 亿元

# 字段索引：f52=1, f55=2, f56=3（当 fields2 按上表顺序传入）
main_d2 = window_sum(rows, 1, 2)   # 主力 2 日 = 最后两行 f52 之和
lg_d2   = window_sum(rows, 2, 2)   # 大单 2 日 = 最后两行 f55 之和
xl_d2   = window_sum(rows, 3, 2)   # 特大单 2 日 = 最后两行 f56 之和
```

规则：

1. 窗口按**交易日**切，不按自然日；API 不返回周末/节假日，不需要补日历。
2. `n` 行不足 → 返回 `null`，**不补 0、不缩短窗口、不用前复权**。
3. 1 日 = 最后 1 行；2 日 = 最后 2 行；3/5/10 同理。
4. 所有窗口使用同一份 `rows` 与同一 `asof`，禁止混用「今日盘中」和「昨日收盘」两个基准。
5. 单位在入口统一：元 ÷ 1e8 → 亿元，保留 2 位小数（0.01 亿 = 100 万元）。
6. 连续天数用**原始元值**判断正负，不受展示舍入影响。

### 6.6 口径禁令

1. **东财资金流与新浪资金流不可混用、不可相加**（lessons #58：大单方向一致率仅约 45%）。本榜单只用东财 `emdatah5`。
2. **不得用量比/成交额代理净流入**（lessons #59）。
3. 不得用 `push2.eastmoney.com` 的 `f62` 单日快照补齐多日窗口（沙箱不可达）。
4. 不得用 `push2his.eastmoney.com`（TLS 断）。
5. 不得用腾讯 `ifzq.gtimg.cn` K 线（WAF 501）。

---

## 7. 连续净流入判定

### 7.1 定义

分别计算三条序列：`main`（`f52`）、`lg`（`f55`）、`xl`（`f56`）。

```
streak(series) =
  count = 0
  for value in reversed(series):     # 从最新交易日往前
      if value > 0: count += 1
      else: break
  return count
```

- **断一天算断**：遇到 `value ≤ 0` 立即停止，不做「允许中断 1 天」的宽容。
- `= 0` 也算断（净流入必须严格大于 0）。
- 最新交易日必须 `> 0`，否则 `streak = 0`。
- 三条序列独立计算，不互相替代。
- 数据不足 1 行 → `null`，不是 0。

### 7.2 展示与使用

- 表格展示：`连续净流入` 列显示 `主力天数`，括号内显示 `特大/大`，例如 `3（特3/大0）`。
- 标签：`streak_main ≥ 3` 时加标签 `连续N日主力净流入`。
- 排序：**不使用** streak 作为主排序键，避免过度拟合；只作为标签展示。
- 盘中：`session="preview"` 时按「截至上一交易日」计算，`flow.streak_asof` 写上一交易日，不把当日盘中值计入。

### 7.3 为什么大单和特大单要分开

2026-12-16 二六三（`002467`）实测：

- 大单 5 日净额 `-4.13 亿`；
- 特大单 5 日净额 `+9.56 亿`；
- 主力 5 日净额 `+5.43 亿`。

只看「主力」会把「大单在出、特大单在进」的结构完全抹平。因此：

- 展示层必须同时给 `lg` 与 `xl`；
- 当 `lg.d5` 与 `xl.d5` 符号相反且绝对差 ≥ 1 亿时，`flow.divergence=true`，标签加 `大单/特大单背离`；
- 排序仍用主力 5 日，但背离标记提醒用户不要只看一个数。

---

## 8. 形态算法

### 8.1 多头向上（`bull_align`）

数据要求：≥23 根日 K（MA20 + 3 日斜率）。全部满足才为 `true`：

1. `MA5 > MA10 > MA20`；
2. `close > MA5`；
3. `MA20(今日) > MA20(3 个交易日前)`（20 日均线向上）；
4. 均线用**收盘价简单平均**，不复权。

```
MA_n = mean(close[-n:])
bull_align = (MA5 > MA10 > MA20) and (close > MA5) and (MA20 > MA20_3d_ago)
```

不足 23 根 → `null`，不是 `false`。

### 8.2 底部刚启动（`bottom_start`）

数据要求：≥60 根日 K（含成交量）。全部满足才为 `true`：

1. `pos60 ≤ 35`：
   ```
   pos60 = (close - min(close_60)) / (max(close_60) - min(close_60)) × 100
   ```
   用收盘价分位，不用最高/最低价，避免长下影把位置压低。
2. `r5 ≥ 8%`：`close / close[-6] - 1`。
3. `close > MA20` 且 `MA5 > MA10`（趋势刚拐头）。
4. `vol_ratio5 ≥ 1.5`：`volume[-1] / mean(volume[-6:-1])`（今日量 / 前 5 日均量）。
5. `days_since_low ≤ 10`：60 日最低收盘出现在最近 10 根 K 之内（`argmin(close_60) ≥ 49`，0-based）。

不足 60 根或没有 volume → `null`。

### 8.3 两者关系

- 可以同时为 `false`；也可以同时为 `true`（60 日区间很窄时），不做互斥。
- 标签：`bull_align=true` → `多头向上`；`bottom_start=true` → `底部刚启动`。
- 2026-12-16 实测：Top6 中 5 只 `bull_align=true`（青山纸业 `false`），`bottom_start` 全部 `false`。底部启动是稀有标签，**0 只不是 bug**。

### 8.4 降级口径（run_all 当前没有日 K）

`run_all.py` 现在不取日 K（s8 用实时字段，不用 K 线），因此必须按以下三级降级：

| 级别 | 数据 | `bull_align` | `bottom_start` | 标记 |
|---|---|---|---|---|
| L1 | 新浪日 K 60 根（OHLCV） | 按 §8.1 全条件 | 按 §8.2 全条件 | `shape.src="sina"`, `degraded=false` |
| L2 | emdatah5 收盘序列（120 根，无 volume） | `MA5>MA10>MA20` 且 `close>MA5` 且 `MA20>MA20_3d_ago` | `pos60≤35` 且 `r5≥8%` 且 `close>MA20` 且 `MA5>MA10`（**去掉量能条件**） | `shape.src="emdatah5_close"`, `degraded=true` |
| L3 | 两者都失败 | `null` | `null` | `shape.src="none"`, `degraded=true` |

- L2 不需要额外 HTTP：资金流请求的 `f62` 就是收盘价，可直接复用同一份 `rows`。
- L3 时形态分为 0，不影响该票进入榜单，但排序时排在有形态数据的票之后（见 §10.3）。
- 降级不静默：`meta.shape_degraded_codes` 列出代码，前端标注「形态降级」。

---

## 9. 资金流字段的完整定义

### 9.1 三个口径

| 口径 | 字段 | 含义 | 用途 |
|---|---|---|---|
| 特大单 | `flow.xl` | `f56` 日序列 | 展示、背离判断、正档标签 |
| 大单 | `flow.lg` | `f55` 日序列 | 展示、背离判断 |
| 主力 | `flow.main` | `f52` = `f55+f56` | 排序、区间净额、连续天数 |

### 9.2 区间净额

- 定义：`flow.range10_main = flow.main.d10`，即最近 10 个交易日主力净额合计。
- 单位：亿元，2 位小数。
- 恒等式：`range10_main == flow.lg.d10 + flow.xl.d10`（允许 ±0.02 亿的舍入差）。
- 该列是「汇总口径」，不是另一个窗口；如果用户要「近 3 日区间」，把参数 `RANGE_DAYS=10` 改成 3 即可，不需要改表结构。

### 9.3 单位与符号

- 所有金额：元 → 亿元，÷1e8，保留 2 位。
- 正数 = 净流入，负数 = 净流出；**不取绝对值**。
- 表格颜色：正红负绿（A 股习惯）。
- `0.00` 表示「净额绝对值 < 50 万」，不是缺失；缺失一律 `null` 显示 `—`。

---

## 10. 评分、排序、并列

### 10.1 妖股分（0~100）

| 分项 | 上限 | 公式 |
|---|---|---|
| 强度 | 30 | `min(pct, 10) / 10 × 30` |
| 换手 | 15 | `min(max(turnover - 5, 0) / 25, 1) × 15` |
| 成交额 | 10 | `min(max(amount - 2, 0) / 18, 1) × 10` |
| 涨停基因 | 15 | `min(zt10, 4) / 4 × 15`（`zt10=null` 时按 0） |
| 资金流 | 30 | `main.d5`（亿元）：`≥3 → 30`；`≥1.5 → 24`；`≥0.5 → 18`；`>0 → 10`；`≤0 → 0`；`null → 0` |
| 形态 | 10 | `bull_align=true → +5`；`bottom_start=true → +5` |
| 合计 | 100 | `min(总分, 100)`，保留 1 位 |

- 权重是业务选择，不是拟合结果；后续可用 `backtest` 的样本验证，但本期不做权重导出。
- 资金流缺失按 0 计，**不扣分**，避免「接口失败」被误判为「资金流出」。

### 10.2 排序键

```
sort key = (
  -score,
  -main.d5        (null 视为 -inf),
  -amount,
  code            (升序)
)
```

### 10.3 并列处理

1. 先比 `score`，降序；
2. 同分比 `main.d5`，降序，`null` 排最后；
3. 再同比 `amount`，降序；
4. 再同比 `code`，升序（字典序）。
5. 该链条保证**全序**，不出现并列名次；`rank` 直接取 `index+1`。
6. 若所有键完全相同（理论上只有同一代码），按 `code` 升序兜底；不允许依赖 `dict`/`set` 迭代序（lessons #43 同类）。

### 10.4 标签

| 条件 | 标签 |
|---|---|
| `bull_align=true` | `多头向上` |
| `bottom_start=true` | `底部刚启动` |
| `streak_main ≥ 3` | `连续N日主力净流入` |
| `main.d5 ≥ 3` | `5日主力+3亿以上` |
| `divergence=true` | `大单/特大单背离` |
| `flow.provisional=true` | `资金流未定格` |

标签最多展示 4 个，按上表顺序截断；`reasons` 类字段一律 `list`（lessons #56）。

---

## 11. 空值与失败策略

| 场景 | 行为 | `meta` 标记 |
|---|---|---|
| QSPool 请求失败/空池 | 两张表返回 `[]`，不读旧 JSON、不用昨日数据 | `reason="qspool_unavailable"` |
| ZTPool 失败、QSPool 正常 | 继续出榜，但标注「涨停池缺失，可能漏票」 | `partial=true`, `degraded_reasons+=["ztpool_unavailable"]` |
| 某票 emdatah5 失败 | `flow=null`，资金流分 0，仍可上榜 | `flow_failed_codes` |
| emdatah5 失败率 > 50% | 整榜保留，`flow_degraded=true`，前端显示「资金流暂不可用」 | `flow_degraded=true` |
| 日 K 失败 | `shape.bull_align=null`、`bottom_start=null`，形态分 0 | `kline_failed_codes` |
| 日 K 与 emdatah5 都失败 | 同上，`shape.src="none"` | `shape_degraded_codes` |
| 窗口行数不足 | 该窗口 `null`，不补 0、不缩短 | — |
| 某票总市值缺失 | `total_mv=null`，不进小市值表；强势表可留但排序排后 | `mv_unknown_codes` |
| 价格/涨幅异常（`price≤0`、`pct` 非数） | 剔除该行 | `dropped_codes` |
| 合格数 < 5/6 | 返回实际数量，不补位 | `shortfall={"small_cap":n,"strong":m}` |
| 今日资金流未收盘 | `session="preview"`，`flow.asof=上一交易日`，`today_partial` 单独展示 | `session="preview"` |
| 接口整体超时 | 返回已完成部分，`partial=true`，不阻塞 `run_all` | `elapsed_ms`, `partial=true` |

**统一原则**：缺失一律 `null`，不写 0、不写空字符串、不用 `-` 参与计算；前端 `null` 显示 `—`。禁止 `except: pass`，失败必须 `logging.warning` 并写入 `meta`。

---

## 12. JSON 契约与前端渲染

### 12.1 顶层结构

```json
{
  "date": "20261216",
  "sentiment": { "...": "..." },
  "hot_boards": {
    "asof": "2026-12-16 15:05:12",
    "session": "final",
    "unit": {"price": "元", "pct": "%", "total_mv": "亿元", "amount": "亿元", "flow": "亿元"},
    "caliber": {
      "pool": "eastmoney_push2ex_ZT_union_QS",
      "flow": "eastmoney_emdatah5_getDBHistoryData",
      "kline": "sina_daily_unadjusted"
    },
    "small_cap_yaogu_top5": [],
    "meta": {
      "pool_zt": 32, "pool_qs": 97, "pool_union": 116,
      "funnel": {"mainboard": 88, "non_st": 88, "pct": 34, "turnover": 19,
                 "amount": 17, "mv": 14, "zt_gene": 13},
      "shortfall": {"small_cap": 0},
      "flow_failed_codes": [], "kline_failed_codes": [],
      "shape_degraded_codes": [], "dropped_codes": [],
      "sealed_excluded_codes": [],
      "partial": false, "degraded": false, "degraded_reasons": [],
      "elapsed_ms": 4210
    }
  }
}
```

### 12.2 行结构（以 2026-12-16 二六三为例）

```json
{
  "rank": 1,
  "code": "002467",
  "name": "二六三",
  "price": 6.77,
  "pct": 10.08,
  "total_mv": 93.8,
  "turnover": 36.1,
  "amount": 30.34,
  "flow": {
    "xl":   {"d1": 0.67, "d2": 5.39, "d3": 8.76, "d5": 9.56, "d10": 12.09},
    "lg":   {"d1": -1.63, "d2": -3.83, "d3": -4.05, "d5": -4.13, "d10": -4.49},
    "main": {"d1": -0.95, "d2": 1.56, "d3": 4.71, "d5": 5.43, "d10": 7.60},
    "range10_main": 7.60,
    "streak_main": 0,
    "streak_lg": 0,
    "streak_xl": 3,
    "streak_asof": "2026-12-16",
    "asof": "2026-12-16",
    "provisional": false,
    "inconsistent": false,
    "divergence": true,
    "today_partial": null
  },
  "shape": {
    "bull_align": true,
    "bottom_start": false,
    "src": "sina",
    "degraded": false,
    "pos60": 100.0,
    "r5": 33.5,
    "vol_ratio5": 1.69
  },
  "zt10": 5,
  "lbc": 1,
  "score": 100.0,
  "tags": ["多头向上", "5日主力+5.43亿", "特大单连续3日净流入", "大单/特大单背离"]
}
```

字段说明：
- `flow.main` 是 `f52` 口径，`range10_main` 与 `main.d10` 相同，保留两者是为了自检与前端直接取用。
- `divergence=true`：`lg.d5=-4.13` 与 `xl.d5=+9.56` 符号相反且差 ≥1 亿。
- `today_partial` 仅在 `session="preview"` 时有值，结构 `{"xl":x,"lg":x,"main":x,"asof":"2026-12-16 10:30"}`；`final` 时为 `null`。

### 12.3 前端渲染

1. 位置：`pages/index.html` 的 `#strategies` **之前**新增 `<section id="hot_boards">`，现只渲染一张小市值表（原两张表上下排列，强势榜已下线）。
2. 入口：`renderAll()` 内调用 `renderBoards(d.hot_boards || {})`，与 `renderSector` 同级。
3. **不要**把榜单塞进 `STRATS`：`check_registry()` 用正则解析 `STRATS` 模板，新增非策略项会让自检失配（lessons #59）。
4. 表头分两组：
   - 第一行：代码/名称/现价/涨幅/总市值/换手/成交额/特大单净额(1/2/3/5/10)/大单净额(1/2/3/5/10)/区间净额/连续净流入；
   - 第二行：`特大单` 与 `大单` 各跨 5 列。
5. 数值：
   - `null` → `—`，不显示 `0`；
   - 金额 2 位小数，涨跌幅/换手 1~2 位；
   - 正数红色、负数绿色；`divergence=true` 在连续净流入列加 `⚠️` 与 tooltip。
6. 顶部徽标：
   - `session="preview"` → `盘中预览 · 资金流截至 {flow.asof}`；
   - `session="final"` → `收盘定稿 · {asof}`；
   - `flow_degraded=true` → `资金流暂不可用`；
   - `partial=true` → `涨停池缺失，榜单可能不完整`；
   - `meta.sealed_excluded_codes` 非空 → `已封板 N 只已剔除`（N = 列表长度，不静默省略）。
7. 空表：`今日无符合条件的标的（阈值未放宽）`，不展示昨日数据。
8. 表格列多，窄屏允许横向滚动；不做折叠，避免隐藏风险字段。

### 12.4 后端与归档

- `server.py` **不需要改**：`/api/dashboard` 返回的 `result` 就是 `run_all_result.json` 全量，`hot_boards` 自动透传。
- 不写入 `history/`：`archive_daily()` 只遍历 `STRATEGY_KEYS`，`hot_boards` 不在其中，天然不进归档。
- 不进入 `backtest.py --stats/--weight`：没有对应策略 key，不需要额外排除。
- `start.sh` 的 summary 不变：s11/s1~s10 计数与 summary label 不动。

---

## 13. 性能、缓存、失败隔离

| 项目 | 规格 |
|---|---|
| 并发 | `ThreadPoolExecutor(max_workers=6)` |
| 单请求超时 | 8 秒，复用 `http_get` 的 2 次重试与日志 |
| 日 K 缓存 | `.cache/kline/_kline_{code}.json`，1 小时有效（与 `backtest.py` 一致） |
| 资金流缓存 | 不缓存（日频，每天重拉） |
| 总预算 | 20 秒；超时返回已完成部分，`partial=true` |
| 失败隔离 | 整个榜单调用包在 `try/except Exception` 内，失败只 warning，不阻塞 `run_all`，不改变 exit code |
| 请求量 | 并集约 116 → 门槛后约 13~20 只 → 资金流 + 日 K 共约 30~40 请求，正常 4~6 秒 |
| 盘中刷新 | 跟随 `run_all` 的调用频率；不做额外定时器 |

实现位置建议：`run_all.py` 新增 `scan_hot_boards()`，在 `run()` 里 s11 之后调用，结果直接放进 `out['hot_boards']`。不要在 `scan_hot_boards()` 内改全局状态。

---

## 14. 验收

### 14.1 2026-12-16 基线（强势榜下线、已封板剔除上线前的历史记录，仅作追溯）

> ⚠️ 该基线在 2026-12-17 两条变更（强势榜下线 / 小市值榜剔除已封板）之前采集：
> 当日榜几乎全是涨停票，按新口径会被「已封板剔除」整批移出，因此**不能再用它验收当前代码**，需按新口径重跑后补基线。

漏斗：`ZT 32 + QS 97 = 并集 116 → 主板 88 → 非ST 88 → 涨幅≥5% 34 → 换手≥5% 19 → 成交≥2亿 17 → 总市值15~200亿 14 → 妖股基因 13`。

强势妖股 Top6（**该榜已下线，仅存档**）：

| # | 代码 | 名称 | 涨幅 | 换手 | 成交额(亿) | 总市值(亿) | 主力5日(亿) | 大单5日(亿) | 特大5日(亿) | 连续(主/特) | 分 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 002467 | 二六三 | 10.08 | 36.1 | 30.34 | 93.8 | 5.43 | -4.13 | 9.56 | 0/3 | 100.0 |
| 2 | 002979 | 雷赛智能 | 10.00 | 13.3 | 16.88 | 183.3 | 3.37 | 0.43 | 2.94 | 4/3 | 82.0 |
| 3 | 600103 | 青山纸业 | 10.06 | 16.4 | 12.33 | 77.4 | 4.64 | -0.02 | 4.66 | 1/1 | 76.3 |
| 4 | 000818 | 航锦科技 | 10.00 | 8.3 | 5.87 | 74.8 | 2.47 | -0.03 | 2.50 | 1/1 | 74.4 |
| 5 | 002009 | 天奇股份 | 9.97 | 16.5 | 9.69 | 70.1 | 2.00 | 0.40 | 1.61 | 4/2 | 73.9 |
| 6 | 600592 | 龙溪股份 | 9.97 | 10.7 | 6.96 | 67.4 | 1.90 | 0.52 | 1.39 | 3/2 | 72.6 |

小市值强势妖股 Top5：`002467 / 600103 / 000818 / 002009 / 600592`（剔除 `002979`，总市值 183.3 亿 > 100 亿）。
> 以上 5 只当日全部涨停（涨幅 9.97~10.08%），按 2026-12-17 的「已封板剔除」口径会被整批移出 —— 这正是强势榜下线、小市值榜改口径的原因。

其他基线：
- `000700 模塑科技` 通过前 7 步，但 `zt10=0` 且 `lbc=1`，被妖股基因门槛剔除。
- `bull_align=true`：6 只中 5 只（青山纸业为 `false`）。
- `bottom_start=true`：0 只。这是正常结果，不是数据缺失。

### 14.2 功能验收

1. 榜单（及历史存档的强势榜）都不含 `300/301/688/8xx/4xx/920` 与 ST/退；JSON 里**不再有** `strong_yaogu_top6`。
2. `total_mv` 来自 `tshare/1e8`（或腾讯 `f[45]`），不是 `ltsz`/`f[44]`；且 ≤ 100 亿。
3. 任取一只票，`flow.main.d2 == flow.main.d1(倒数第1行) + main.d1(倒数第2行)` 的原始元值之和；`lg/xl` 同理。
4. `flow.range10_main == flow.main.d10 == flow.lg.d10 + flow.xl.d10`（±0.02 亿）。
5. `streak_*` 用原始元值重算一致；断一天即为 0 后续不计。
6. 同一份输入连跑两次，榜单顺序完全一致（无 `dict`/`set` 迭代序依赖）。
7. 接口失败模拟：资金流全失败时榜单仍输出，`flow=null`，`flow_degraded=true`，排序不因缺失而负分。
8. `session="preview"` 时 `flow.asof` 是上一交易日，`today_partial` 有值且不参与排序。
9. **已封板剔除**：`p >= ztp` 或 `rt.sealed=true` 的票不进榜，代码写进 `meta.sealed_excluded_codes`，页面显示「已封板 N 只已剔除」；筛后不足 5 只就少于 5 只。
10. 前端控制台无报错；`null` 渲染为 `—`；窄屏可横向滚动。
11. `/api/dashboard.result.hot_boards` 与 `run_all_result.json` 一致。

### 14.3 闸门命令

```bash
python3 -m pytest -q                 # 全绿，含 tests/test_hot_boards.py
bash start.sh                        # exit 0，run_all_result.json.date 为当天
curl -s localhost:5055/api/dashboard # result.hot_boards.small_cap_yaogu_top5 存在且无 strong_yaogu_top6
```

### 14.4 明确不可验收的部分

- 资金流的「未来 1 日」表现无法用本榜单验证；本榜单只做当日截面展示。
- 不做盘中资金流的秒级准确性验证：`emdatah5` 是日频，盘中只有未定格值。
- 不把榜单收益写进 `backtest.py`：没有历史归档，任何「榜单胜率」都是拍脑袋（lessons #12）。

---

## 15. 参数总表（开发直接抄）

| 常量 | 值 | 单位 | 说明 |
|---|---|---|---|
| `HOT_TOP_SMALL` | `5` | 只 | 小市值上限（~~`HOT_TOP_STRONG=6`~~ 已随强势榜下线删除） |
| `HOT_MIN_PCT` | `5.0` | % | 今日涨幅下限 |
| `HOT_MIN_TURNOVER` | `5.0` | % | 换手下限 |
| `HOT_MIN_AMOUNT_YI` | `2.0` | 亿元 | 成交额下限 |
| `HOT_MV_MIN_YI` | `15.0` | 亿元 | 总市值下限（剔除迷你壳） |
| `HOT_SMALL_MV_MAX_YI` | `100.0` | 亿元 | 小市值表总市值上限（原强势表 200 亿上限 `HOT_MV_MAX_YI` 已删除） |
| `HOT_ZT10_MIN` | `1` | 次 | 近 10 日涨停次数下限 |
| `HOT_LBC_MIN` | `2` | 板 | 连板数下限（与 zt10 二选一） |
| `HOT_FLOW_WINDOWS` | `[1,2,3,5,10]` | 交易日 | 资金流窗口 |
| `HOT_RANGE_DAYS` | `10` | 交易日 | 区间净额窗口 |
| `HOT_STREAK_TAG_MIN` | `3` | 日 | 连续净流入标签阈值 |
| `HOT_BOTTOM_POS60_MAX` | `35` | % | 底部位置上限 |
| `HOT_BOTTOM_R5_MIN` | `8.0` | % | 底部启动 5 日涨幅下限 |
| `HOT_BOTTOM_VOL_X` | `1.5` | 倍 | 底部启动量比下限 |
| `HOT_BOTTOM_DAYS_SINCE_LOW` | `10` | 交易日 | 距 60 日最低点上限 |
| `HOT_BULL_SLOPE_DAYS` | `3` | 交易日 | MA20 斜率观察期 |
| `HOT_KLINE_BARS` | `60` | 根 | 新浪日 K 长度 |
| `HOT_FLOW_WORKERS` | `6` | 并发 | 资金流/日 K 并发 |
| `HOT_HTTP_TIMEOUT` | `8` | 秒 | 单请求超时 |
| `HOT_TOTAL_BUDGET_MS` | `20000` | 毫秒 | 榜单总预算 |
| `HOT_SESSION_FINAL` | `"15:05"` | 时:分 | 收盘定稿时点 |
| `HOT_PRICE_DECIMALS` | `2` | 位 | 价格/金额展示 |
| `HOT_SCORE_CAP` | `100` | 分 | 妖股分上限 |

---

## 16. 改动清单

| 文件 | 改动 | 是否必须 |
|---|---|---|
| `run_all.py` | 新增 `scan_hot_boards()`、`fetch_em_flow_history()`、`fetch_sina_kline()`（或共用模块）、`_hot_*` 纯函数；`run()` 内调用并写 `out['hot_boards']` | 必须 |
| `pages/index.html` | 新增 `renderBoards()` 与两组表头样式；`renderAll()` 调用；不动 `STRATS` | 必须 |
| `tests/test_hot_boards.py` | 新增纯函数单元测试（门槛、窗口求和、连续天数、形态、排序、空值） | 必须 |
| `INDEX.md` | 增加榜单说明与数据源口径 | 必须 |
| `agents/PROMPT.md` | 增加榜单入口与「日频/盘中」口径 | 必须 |
| `memory/lessons.md` | 新增一条：腾讯 `f44` 是流通市值、QSPool 漏 19/32 涨停、emdatah5 字段映射 | 必须 |
| `server.py` | 不改（`/api/dashboard` 自动透传 `result`） | 不需要 |
| `backtest.py` | 不改（榜单不进归档/统计/权重） | 不需要 |
| `strategy_manifest.json` | 不改（不新增策略卡） | 不需要 |
| `start.sh` | 不改（summary 计数不变） | 不需要 |

---

## 17. 已知口径问题与待办

1. **腾讯 `f[44]` 命名错误（P1，待架构师排期）**
   - `fetch_realtime()` 把 `f[44]` 命名成 `total_mv`，实测 `f[44]=流通市值`，`f[45]=总市值`。
   - s11 的「总市值 ≤ 100 亿」实际用的是流通市值，门槛偏宽。本榜单不复用该字段，但 s11 的漂移需要单独修；修之前不要改 s11 的阈值，否则会同时改变候选数。
   - 修复建议：`fetch_realtime` 增加 `circ_mv=f[44]`、`total_mv=f[45]` 两个字段；s11 改用 `total_mv`；同步更新 `INDEX.md` 与 `lessons.md`。

2. **QSPool 不是涨停池超集**
   - 2026-12-16：ZT 32 只中 19 只不在 QSPool。任何「只用 QSPool 找涨停」的实现都会漏票。
   - 本榜单已用并集；后续若有人改回单池，必须在 `lessons.md` 记录回归。

3. **东财与新浪资金流不可混用**
   - 大单方向一致率约 45%（lessons #58）。本榜单只用东财 `emdatah5`，新浪资金流只允许做人工交叉核验，不得拼接、不得相加。

4. **新浪日 K 不复权**
   - 60 日窗口内有分红送转会失真；`MA`/`pos60`/`r5` 均受影响。妖股窗口短，接受；若后续要做长周期，改用前复权源并单独评审。

5. **东财池只能回溯约 15 个交易日**
   - 本榜单只算今日；不要试图用池子补历史榜单。

6. **`zttj` 不是固定 10 日窗口**
   - `zttj.days` 是「N 天 M 板」的跨度。`zt10` 优先用日 K 统计；只有 `zttj.days ≤ 10` 时才允许用 `zttj.ct` 降级，否则 `null`。

7. **榜单不进回测**
   - 没有历史归档，任何「榜单胜率/收益」都不可信。若未来要验证，另立规格，把榜单快照归档到独立目录，不要污染 `history/`。

---

## 18. 被否方案与理由

| 被否方案 | 否决理由 |
|---|---|
| 只用 QSPool 建池 | 漏 19/32 涨停，强势妖股表直接失真 |
| 用 `ltsz` 或腾讯 `f[44]` 当总市值 | 是流通市值，小市值门槛整体偏小，名单会变 |
| 小市值阈值 50 亿 | 2026-12-16 合格 0 只，长期空表，无法验收 |
| 用 `push2` clist 的 `f62` 单日快照做多日 | 沙箱 TLS `unexpected eof`，不可用 |
| 用 `push2his` 多日资金流 | 沙箱不可达，旧方案已废弃 |
| 用新浪资金流替代东财 | 口径不同，方向一致率约 45%，禁止混用 |
| 连续净流入允许断 1 天 | 失去「连续」语义，且无法解释 |
| 不足 5/6 只用昨日补位 | 陈旧数据误导，违反「不造数据」 |
| 把两张表塞进 `STRATS` | 破坏 `check_registry()` 正则自检（lessons #59） |
| 把榜单写入 `history/` 并进 `--stats` | 未验证的展示数据污染回测样本与权重 |
| 资金流缺失时扣分 | 把「接口失败」误判成「资金流出」，排序反向 |
| 盘中把 2/3/5/10 日与今日半日数据混算 | 窗口基准不一致，数值不可解释 |
