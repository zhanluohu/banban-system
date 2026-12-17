# SPEC：妖股榜 v2 —— 全市场主板 · 多头刚启动（单榜）

> **状态**：2026-12-17 上线，取代 `docs/SPEC-今日榜单-妖股Top5-Top6.md` 的「小市值妖股 Top5」口径。
> 小市值榜与强势榜已合并为这一张表；强势榜 2026-12-17 已下线，小市值榜的池与门槛在本轮整体替换。
> 定位不变：**纯展示榜单**，不新增策略、不进 `counts`、不进仓位、不进推送、不进权重、不进回测归档。
> **2026-12-17 M5 起：入选阈值（B3–B6）、启动分（B7）与排序以 [`docs/SPEC-妖股榜合一-多头启动-v1.md`](SPEC-妖股榜合一-多头启动-v1.md) 为准**；本文的数据源/漏斗/JSON 契约/降级/性能部分继续有效。

- 产出：`run_all_result.json` 顶层 `hot_boards`，表体字段 `bull_start_top5`
- 相关代码：`run_all.py` 的 `fetch_sina_market_list()` / `_hot_closes()` / `_hot_ma_block()` /
  `_hot_zt_count()` / `scan_hot_boards()`；前端 `pages/index.html` 的 `renderBoards()`
- 常量前缀 `HOT_`，漏斗键顺序见 `run_all.HOT_FUNNEL_KEYS`

---

## 0. 结论先行

| 项 | 规则 |
|---|---|
| 池 | **全市场主板**（新浪 `hs_a` 快照，55xx 只 → 主板 31xx 只） |
| 硬过滤 | 60/00 开头主板；排除 300/301/688/8xx/4xx（含 920）与 ST/退/整理 |
| 涨停剔除 | **三判任一命中即剔除**：① `p >= ztp`（池内价≥池内涨停价，或现价≥腾讯 `f[47]`）② 腾讯 `sealed` ③ `code ∈ ZTPool`；剔除数与逐判计数写 `meta` |
| 基础门槛 | 涨幅 0~9.5%、换手 ≥3%、成交额 ≥1.5 亿、总市值 15~100 亿 |
| 量比 | ≥1.5（M5/B5；腾讯 `f[49]`；**QSPool 的 `lb` 不是量比**） |
| 多头刚启动 | MA5>MA10>MA20，MA5 上穿 MA10 发生在 3 日内，站上 MA20 1~5 日，MA20 近 3 日上行，且拐头前 MA20 的 3 日斜率 ≤0.2%（B3） |
| 防追高 | 距 MA20 ≤20%，且近 5 日涨幅 ≤15%，且近 20 日涨幅 ≤25%（三条同时生效，B6） |
| 首次启动 | 近 5 日无涨停（`zt5=0`），硬条件 |
| 上限 | 5 只；不足 5 只如实少，不凑数、不放宽任何阈值 |
| 排序 | **启动分**（新鲜度30+量能25+涨幅20+换手15+成交额10，B7）+ 全序键：启动分↓ → 5 日主力净额↓（null 最后）→ 成交额↓ → 代码↑ |

---

## 1. 目标与非目标

### 1.1 目标
1. 用**全市场**扫描替代「东财涨停池/强势池」建池，避免池子只有几十只导致漏票。
2. 输出「刚启动、还能买」的名单：既要多头排列，又要排除已经涨停（买不进）和已经涨过头（追高）的票。
3. 每行给出：代码/名称/现价/涨幅/量比/总市值/换手/成交额、特大单与大单 1/2/3/5/10 日净额、区间净额、连续净流入、MA 状态、启动分。
4. 接口失败、样本不足、字段缺失一律**显式降级**，不补 0、不猜、不读旧 JSON。

### 1.2 非目标
- 不改 11 个策略的 counts / 仓位 / 推送 / 权重；不写 `history/` 归档。
- 不引入数据库、消息队列、容器、前端框架；第三方依赖仍只有 Flask。
- 不改主板边界（创业板/科创板/北交所仍全部硬过滤）。
- 不做实盘下单。

---

## 2. 数据源（2026-12-17 实测，字段名/单位/编码/时间格式）

### 2.1 全市场列表（新增，唯一池来源）
```
GET https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/
    Market_Center.getHQNodeData?page={N}&num=100&sort=symbol&asc=1&node=hs_a
```
| 项 | 实测值 |
|---|---|
| 分页 | `num` 服务端封顶 100；56 页共 5581 只；主板 3193 只、非 ST 3053 只 |
| 耗时 | 串行 3.7~7.6s（随网络波动）；**并发翻页不做**，避免被限流 |
| 编码 | GBK（JSON 内是 `\u` 转义，按 gbk 解码不报错） |
| 时间格式 | `ticktime="HH:MM:SS"`（快照时间，**无日期**） |
| 关键字段 | `code`(6 位) / `name` / `trade`=现价(元) / `changepercent`=涨跌幅(%) / `amount`=成交额(**元**) / `turnoverratio`=换手(%) / `mktcap`=总市值(**万元**) / `nmc`=流通市值(万元) |
| 单位归一 | 成交额 元→亿元、市值 万元→亿元，都在 `fetch_sina_market_list()` 入口完成 |
| 分页终止 | 先取 `Market_Center.getHQNodeStockCount?node=hs_a`（实测 `"5581"`）算应收页数（56）；**空 `[]` 不是末页**——应收页内出现空页重试一次，仍空则整份作废（末页与中途抽风同形，见 lessons #67） |
| 失败策略 | 任一页请求/解析失败 → 整份列表作废（返回 `{}`）→ 空榜 + `meta.reason=universe_unavailable`，不拿半份数据出榜；总数接口不可用才退回「满 100 条才翻下一页」并打 WARNING |

> 为什么不用东财 `push2 clist`：本沙箱 TLS `unexpected eof`（lessons #58）。为什么不用 `ZTPool ∪ QSPool`：
> 两池合计只有几十~一百多只，且 QSPool 漏 19/32 涨停（lessons #62），撑不起全市场扫描。

### 2.2 行情与量比（腾讯）
```
GET https://qt.gtimg.cn/q=sh600000,sz000001,...   (80 只/批, 6 批并发)
```
- 编码 **GBK**；`f[3]`=现价、`f[4]`=昨收、`f[32]`=涨跌幅(%)、`f[45]`=**总市值(亿元)**、`f[47]`=涨停价、
  **`f[49]`=量比**（实测 2026-12-17 12:58：茅台 0.65 / 平安银行 1.36 / 工商银行 1.46）。
- `f[44]` 是流通市值，**禁止**当总市值（lessons #60/#62）。
- 实测 39 批 W6 共 1.4s，3053 只全部解析成功。

### 2.3 日 K（新浪，60 根不复权）
```
GET https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/
    CN_MarketData.getKLineData?symbol=sh600000&scale=240&ma=no&datalen=60
```
- 字段：`day`(**YYYY-MM-DD**) / `open` / `high` / `low` / `close` / `volume`，不复权。
- **盘中不含今日 K**（2026-12-17 12:58 实测末根仍是 12-16）→ 用实时价补今日一根，见 §3.2。
- 缓存：复用 `.cache/kline/_kline_{code}.json`（1 小时 TTL，`fetch_sina_kline()` 原实现）。
- 腾讯 `ifzq` 已 WAF 501，不可用（lessons #40）。

### 2.4 资金流（东财 emdatah5）
`GET https://emdatah5.eastmoney.com/dc/ZJLX/getDBHistoryData?...fields2=f51..f63&ut=...`
- `f51` 日期 / `f52` 主力 / `f53` 小单 / `f54` 中单 / `f55` 大单 / `f56` 特大单 / 占比×5 / `f62` 收盘 / `f63` 涨跌幅。
- 单位元 → 入口归一为亿元；`f52=f55+f56` 必须校验，差 >1 元标 `inconsistent` 且不参与排序加分。
- 日频：`session=preview` 时整块截至上一交易日，当日未定格值只进 `flow.today_partial`。

### 2.5 涨停池（东财 push2ex ZTPool）
仅用于**涨停剔除第三判**（`code ∈ ZTPool`）与 `p >= ztp` 的池内价。取不到 → `partial=true` + `degraded_reasons=['ztpool_unavailable']`，榜单照出但标不完整。

---

## 3. 漏斗（顺序固定，逐步计数写 `meta.funnel`）

| # | 键 | 条件 |
|---|---|---|
| 1 | `universe` | 新浪全市场快照条数（≈5581） |
| 2 | `mainboard` | `is_mainboard()`：600/601/603/605/000/001/002/003 |
| 3 | `non_st` | 名称不含 ST / *ST / 退 / 整理 |
| 4 | `not_limit_up` | 通过涨停三判（见 §3.1） |
| 5 | `pct` | 0 ≤ 涨幅 ≤ 9.5 |
| 6 | `turnover` | 换手 ≥ 3% |
| 7 | `amount` | 成交额 ≥ 1.5 亿 |
| 8 | `mv` | 15 亿 ≤ 总市值 ≤ 100 亿（缺失 → `meta.mv_unknown_codes`，不上榜） |
| 9 | `vol_ratio` | 量比 ≥ 1.5（缺失 → `meta.vol_ratio_unknown_codes`，不上榜） |
| 10 | `ma_bull` | §3.3 多头刚启动 |
| 11 | `no_chase` | §3.4 防追高 |
| 12 | `zt5_zero` | §3.5 首次启动（近 5 日无涨停） |

> 4~9 步都只用「全市场快照 + 腾讯批量行情」，**不拉日 K**；只有第 9 步剩下的票才并发拉日 K 与资金流
> （实测 2026-12-17 13:05 剩 75 只，日 K+资金流 8 并发约 2s）。

### 3.1 涨停剔除三判
任一命中即剔除，代码写 `meta.zt_excluded_codes`，逐判计数写 `meta.zt_excluded_detail`：
1. **`p >= ztp`**：池内价 ≥ 池内涨停价（池内单位**厘**）；不在池内的票用「现价 ≥ 腾讯 `f[47]` 涨停价」等价判断。
2. **腾讯 `sealed`**：现价 ≥ 涨停价 × 0.995（`fetch_realtime` 原口径）。
3. **`code ∈ ZTPool`**：今日涨停池成员。

三判允许重叠（一只票可同时命中 2~3 项），`zt_excluded_codes` 按代码去重。

### 3.2 收盘序列归一
`_hot_closes(bars, price, today)`：丢掉 `day >= today` 的根（当日未完成或重复），再追加当日实时价一根。
保证「今日只算一次」，且盘中（新浪没有今日 K）与收盘后（新浪有今日 K）口径一致。K 数 < `HOT_MIN_BARS=26` → 不上榜（`meta.insufficient_bars_codes`）。

### 3.3 多头刚启动（`_hot_ma_block`）
设 `closes` 末位为今日：
- `MA5 > MA10 > MA20`（简单平均，不复权）
- **MA5 上穿 MA10 在 3 日内**：存在 `d ∈ {0,1,2}`，`MA5[t-d] > MA10[t-d]` 且 `MA5[t-d-1] <= MA10[t-d-1]`（`cross_days=d`）
- **站上 MA20 1~5 日**：从今日往前连续 `close > MA20` 的天数 ∈ [1, 5]；下界是**最早可算 MA20 的下标 19**（`i >= 19`），漏掉 i=19 会少算 1 天（lessons #67）
- **MA20 近 3 日上行**：`MA20[t] > MA20[t-3]`
- **拐头前 MA20 走平（B3）**：`prev_slope = MA20[t-3] / MA20[t-6] - 1 ≤ 0.2%`（前期已经在涨的不算刚启动）

任一条不满足即淘汰；`ma.status='insufficient'` 表示 K 数不足（不是「没有启动」）。

### 3.4 防追高
- `dist_ma20 = (现价 / MA20 - 1) × 100 ≤ 20`
- `r5 = (现价 / 5 日前收盘 - 1) × 100 ≤ 15`
- `r20 = (现价 / 20 日前收盘 - 1) × 100 ≤ 25`（M5/B6，与上面两条同时生效）

被剔除的代码写 `meta.no_chase_rejected_codes`。

### 3.5 首次启动
- `zt5 = 近 5 个交易日单日涨幅 ≥9.8% 的天数`，必须 `= 0`。今日由 §3.2 归一后的实时价参与计算，但已被 §3 第 5 步（涨幅 ≤9.5%）挡住，不会自相矛盾。
- `zt5` 算不出（K 数不足）不按 0 猜 → 不上榜。被剔除代码写 `meta.zt5_rejected_codes`。

---

## 4. 评分与排序（M5 启动分）

`_hot_score`（0~100）= 新鲜度 30（金叉天数 15 + 站上 MA20 天数 15）+ 量能 25（量比分档）+ 涨幅 20 + 换手 15 + 成交额 10。
**资金流不进启动分**（只做同分次级键）；`zt10`(15) / `bottom_start`(5) / `bull_align`(5) 三个空转项已摘掉。
缺字段按 0 分，不扣分。权重与依据等级见 [`SPEC-妖股榜合一-多头启动-v1.md`](SPEC-妖股榜合一-多头启动-v1.md) §2（**工程实现、待归档验证**）。

排序键 `_hot_sort_key`：`-score → -主力5日净额(null 最后) → -成交额 → code 升序`，保证全序、不依赖 dict 迭代序。

---

## 5. JSON 契约

```json
"hot_boards": {
  "asof": "2026-12-17 13:05:01",
  "session": "preview | final",
  "unit": {"price": "元", "pct": "%", "total_mv": "亿元", "amount": "亿元", "flow": "亿元", "vol_ratio": "倍"},
  "caliber": {"pool": "sina_hs_a_full_market",
              "flow": "eastmoney_emdatah5_getDBHistoryData",
              "kline": "sina_daily_unadjusted"},
  "bull_start_top5": [
    {"rank": 1, "code": "603319", "name": "美湖股份", "price": 20.05, "pct": 7.43,
     "total_mv": 73.45, "turnover": 5.9, "amount": 4.07, "vol_ratio": 2.4,
     "ma": {"status": "ok", "ma5": 19.88, "ma10": 19.137, "ma20": 18.778,
            "cross_days": 2, "days_above_ma20": 5, "ma20_up": true,
            "prev_slope": -2.595, "dist_ma20": 14.76, "r5": 14.63, "r20": 14.17},
     "shape": {"bull_align": true, "bottom_start": false, "src": "sina", "degraded": false},
     "zt5": 0, "zt10": 0, "flow": {}, "score": 72.5, "tags": ["MA5金叉2日"]}
  ],
  "meta": {
    "universe": 5581, "pool_zt": 38,
    "funnel": {"universe": 5581, "mainboard": 3193, "non_st": 3053, "not_limit_up": 3020,
               "pct": 1652, "turnover": 213, "amount": 160, "mv": 106,
               "vol_ratio": 75, "ma_bull": 13, "no_chase": 10, "zt5_zero": 8},
    "shortfall": 0,
    "zt_excluded_codes": ["..."], "zt_excluded_detail": {"p_gte_ztp": 0, "sealed": 33, "in_ztpool": 32},
    "mv_unknown_codes": [], "vol_ratio_unknown_codes": [], "dropped_codes": [],
    "flow_failed_codes": [], "kline_failed_codes": [], "insufficient_bars_codes": [],
    "no_chase_rejected_codes": ["603400"], "zt5_rejected_codes": ["603200"],
    "zt10_unknown": 0, "flow_degraded": false, "partial": false, "degraded": false,
    "degraded_reasons": [], "session": "preview", "data_date": "2026-12-17", "elapsed_ms": 11045
  }
}
```

- `reasons`/`tags` 一律数组（lessons #56）；`null` 表示数据缺失，**不等于 0**。
- `shortfall` 为整数（缺几只），不再是 v1 的 `{small_cap: n}`。
- 旧字段 `small_cap_yaogu_top5`、`strong_yaogu_top6` **不再输出**；前端已同步改名。

---

## 6. 降级与空榜（不静默）

| 场景 | 表现 |
|---|---|
| 全市场列表失败 | 空榜 + `meta.reason="universe_unavailable"`；不读旧 JSON、不用昨日数据 |
| ZTPool 失败 | 照出榜，`partial=true` + `ztpool_unavailable`（涨停剔除第三判失效） |
| 日 K 失败/不足 26 根 | 该票不上榜，写 `kline_failed_codes` / `insufficient_bars_codes` |
| 资金流失败 | 该行 `flow=null`，资金类评分按 0；失败率 >50% → `flow_degraded=true` |
| 总市值/量比缺失 | 该票不上榜并记入对应 `*_unknown_codes`（不按 0 猜） |
| 整体异常 | `scan_hot_boards()` 捕获后返回空榜 `reason="scan_failed"`，其他策略不受影响 |

前端 `hbDegradeNotes()` 会把上述情况逐条列在表上方，并在行内打「资金流缺失 / 日K不足」标签。

---

## 7. 性能预算与缓存（实测 2026-12-17）

| 环节 | 实测 | 说明 |
|---|---|---|
| 全市场列表 56 页 | 3.7~7.6s | 串行翻页 |
| 腾讯 3053 只（39 批） | 1.4s | 6 批并发 |
| 日 K 3053 只（全量） | **41.9s** | W8，100 只 0.6s |
| 日 K 候选（预筛后 ~75~100 只） | 0.6~1.2s | 只对第 9 步存活票拉 |
| 资金流候选 100 只 | 2.1s | W6 |
| **单次全链路（预筛后）** | **≈8~11s** | 实测 `scan_hot_boards` 11.0s（列表 7.6s 占大头） |
| **5000 只全量一次（不预筛的最坏值）** | **≈47s** | 列表 3.7 + 腾讯 1.4 + 日 K 41.9，**< 60s** |

- 结论：全量一次未超 60s，因此**不引入新的缓存层**；日 K 复用现有 `.cache/kline`（1 小时 TTL）即可。
- 冷启动（缓存为空）：只对候选票拉日 K，`≈8~11s`；热缓存下日 K 直接命中，`≈7~9s`。
- 预算上限 `HOT_TOTAL_BUDGET_MS=25000`：超时返回已完成部分并置 `partial=true`。

---

## 8. 测试覆盖

`tests/test_hot_boards.py`：
- `ClosesTest`：当日根剔除 + 实时价补齐、脏字段整段作废
- `MaBlockTest`：多头成立 / K 数不足 / 无近期金叉 / MA20 走平 / 站上 MA20 上限参与 / **站上天数下界含 i=19** / 金叉窗口参与 / 排列错误
- `ZtCountTest`：涨停计数、K 数不足 → null、阈值 9.8%
- `ScanHotBoardsTest`：**涨停剔除三判各自独立生效**、池内 `p>=ztp`、基础门槛六项、量比门槛（1.49 vs 1.5）、量比缺失不按 0、**防追高三类**（r5 真实样本 + r20 阈值收紧 + dist 阈值收紧）、**首次启动**（近 5 日涨停剔除）、K 数不足、总市值回退/缺失、资金流失败 null、不足 5 只如实少、确定性排序、JSON 契约、session
- `NotAStrategyTest` / `FrontendContractTest`：不污染策略注册表、前端字段与列名契约

`tests/test_pool_pagination.py::SinaMarketPaginationTest`：按总数算应收页数、中途空页重试、应收页内持续空 → 整份作废、总数不可用退回短页判定。
`tests/test_backtest_stats.py::ArchiveIntradayGuardTest`：`hot_boards.session=preview` 时拒绝归档且不改当日主档。

---

## 9. 已知边界

- 新浪快照是**滚动快照**（逐页拉取，页间有几秒差异），涨跌幅/换手/成交额以快照为准，不做二次校准。
- 盘中当日 K 是实时价近似（`close=现价`），MA 会随盘中价格抖动；这是「刚启动」的实时语义，收盘后会自然定稿。
- `zt5` 用「单日涨幅 ≥9.8%」近似涨停（主板 10% 舍入容差），与 v1 `zt10` 同口径；`zt10` 自 M5 起只做诊断字段，不参与启动分。
- 资金流仍是日频，盘中无法定稿，`preview` 时整块截至上一交易日，只作排序加分，不参与门槛。
