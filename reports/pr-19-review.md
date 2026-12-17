# PR #19 迭代检查报告 — feat(妖股榜): 全市场主板 · 多头刚启动 单榜

- 仓库：`zhanluohu/banban-system`（默认分支 `main`）
- PR：<https://github.com/zhanluohu/banban-system/pull/19>
- 评审时间：2026-12-17 14:0x（Asia/Shanghai）
- 评审范围：只读评审 + 回归/闸门实跑，**未合并、未推送、未改动 PR 分支**
- 检出目录：`/workspace/banban-system-pfmikrwq`（HEAD `001d744`）

---

## 0. 结论摘要

| 项 | 结论 |
|---|---|
| 总判定 | **通过（无阻断项）**；已合入 main，本次为合入后复核 |
| 改动性质 | 纯展示榜单（`hot_boards.bull_start_top5`）升级，**不触及 11 个策略、情绪闸门、仓位、权重、回测归档** |
| 回归 | PR 侧 `200 passed / 5 skipped / 4 subtests`；基线 `194 passed / 5 skipped / 4 subtests` → **+6 用例、0 回归、0 失败** |
| 闸门 | `run_all.py --check-registry` 14/14、`start.sh`（full / `--intraday`）exit 0、`date=20261217`、页面双自检 + JSON 结构闸门全过 |
| 必须修复 | 2 项 P1（盘前重复补根、全市场列表阶段无预算）+ 1 项文档必修（`tests/README.md` 基线数字）；均建议跟进修复 PR，**不构成阻断** |
| 禁区 | 未动：site id `37q43okmd7zywz20dm3`、`BANBAN_DEPLOY_CLI` 路径、主板边界白名单、依赖（仍只有 Flask）、无数据库/MQ/容器/前端框架 |

---

## 1. 事实校正（与任务描述不一致的两点）

1. **PR #19 已是 MERGED，不是 opened。**
   `gh pr view 19` 返回 `"state":"MERGED"`，`mergedAt=2026-12-17T05:47:59Z`，merge commit `001d744`，head sha `a2f4813`。
   本地 `git diff pr19-head HEAD` 为空 → main 当前内容 = 该 PR 内容，无后续改动。
   因此「是否可合并」的判定已无实际意义，本报告按「合入后复核」口径给出结论；发现的问题需以修复 PR 处理。
2. **本检出是无历史的快照仓库**（`git rev-list --count origin/main` = 1，`001d744` 为根提交）。
   所以「在 main 上跑基线」无法用 `git checkout 001d744^`，本次用 **`gh pr diff 19` 反打补丁**重建基线：`cp -a` 工作区 → `git apply -R /tmp/pr19.diff`（14 文件，+2089/−1164 反向应用成功），并以「基线里存在 `small_cap_yaogu_top5`、无 `bull_start_top5`」验证重建正确。

> 建议：若该 `pr.opened` 事件来自历史回放，请校正事件源；后续同类任务请以 `state` 字段先判断，避免对已合并 PR 走合并审批流程。

---

## 2. 改动范围（14 文件，+2089 / −1164）

| 文件 | 变更 | 是否触及任务列举的敏感面 |
|---|---|---|
| `run_all.py` | +321 / −250：重写妖股榜段（常量、`fetch_sina_market_list`、`_hot_closes`、`_hot_ma_block`、`_hot_zt_count`、`scan_hot_boards`），并在 `fetch_realtime()` 增加 `vol_ratio`（腾讯 `f[49]`） | **数据源：是**；策略规则：否（11 策略未动）；情绪阈值：否 |
| `pages/index.html` | +52 / −35：`renderBoards()` 改单榜、加「量比」「MA状态」列，表头 20→22 列 | **前端：是** |
| `tests/test_hot_boards.py` | +362 / −281：重写为新口径用例（三判剔除、MA 四条件、防追高、zt5、量比缺失、排序、字段契约） | **测试：是** |
| `tests/test_start_modes.py` | 1 行：fixture 的 `small_cap_yaogu_top5` → `bull_start_top5` | 测试：是（随契约改名） |
| `docs/SPEC-全市场主板-多头刚启动榜.md` | 新增 251 行规格 | 文档 |
| `docs/SPEC-今日榜单-妖股Top5-Top6.md` | +5：顶部标「已被取代」 | 文档 |
| `docs/文档漂移台账.md` | +3 / −2：新增漂移条目 #25（HANDOFF 仍旧口径） | 文档 |
| `INDEX.md` / `INDEX_MAP_V2.md` / `agents/PROMPT.md` / `HANDOFF.md` / `memory/lessons.md` | 同步榜单口径、函数位置、行数、lessons #65 | 文档 |
| `run_all_result.json` / `history/2026-12-17.json` | 数据产物（今日快照与当日归档） | 运行产物 |

**未触及**：`start.sh`、`start_flask.sh`、`server.py`、`backtest.py`、`backtest_history.py`、`weak_turn.py`、`strategy_manifest.json`、`strategy_weights.json`、`.github/workflows/tests.yml`。

**逐项敏感面确认**

| 敏感面 | 是否触及 | 依据 |
|---|---|---|
| 情绪阈值（5 档闸门） | 否 | diff 无 `sentiment`/`phase`/`blow_up` 相关改动 |
| 策略规则（s1~s11） | 否 | diff 仅 `fetch_realtime()` 追加 `vol_ratio` 字段（纯新增 key）与妖股榜段 |
| 数据源 | **是** | 新增新浪全市场列表（`node=hs_a`）；ZTPool 从「建池」改为「剔除第三判」；QSPool 不再参与妖股榜；腾讯 `f[38]/f[47]/f[49]` 口径启用 |
| 部署脚本 | 否 | `start.sh` / `start_flask.sh` 不在 diff |
| 前端 | **是** | `pages/index.html` `renderBoards()` / `hbTable()` / `hbDegradeNotes()` |
| 测试 | **是** | `test_hot_boards.py` 重写、`test_start_modes.py` 1 行 |

---

## 3. 回归与闸门结果（PR 侧 vs 基线）

基线 = 反打 `pr19.diff` 后的同目录副本（`/tmp/baseline`）；PR 侧 = 当前 HEAD 副本（`/tmp/postpr`，与工作区一致）。两棵树跑同一组命令。

| # | 检查项 | 命令 | PR 侧结果 | 基线结果 | 判定 |
|---|---|---|---|---|---|
| 1 | 全量回归 | `python3 -m pytest -q` | **200 passed, 5 skipped, 4 subtests passed**（167.60s），exit 0 | 194 passed, 5 skipped, 4 subtests（190.54s），exit 0 | ✅ 通过（+6 用例，0 失败） |
| 2 | 策略注册表自检 | `python3 run_all.py --check-registry` | 14/14 项一致，exit 0 | 14/14，exit 0 | ✅ 通过 |
| 3 | 文档数字闸门 | `python3 tools/check_doc_numbers.py` | 66 处一致（行数 30 / lessons 8 / 策略数 28），exit 0 | 65 处一致，exit 0 | ✅ 通过 |
| 4 | 评审统计闸门（CI 同款） | `python3 tools/review_stats.py` + `--markdown` | exit 0 / exit 0 | 未跑（无改动） | ✅ 通过 |
| 5 | 完整链路 | `bash start.sh` | **exit 0**；引擎 22s；`date=20261217`=今天 | exit 0；引擎 15s | ✅ 通过（引擎 +7s，其中妖股榜 7.3s） |
| 6 | 数据新鲜度闸门 | start.sh 内 | `✅ 20261217` | `✅ 20261217` | ✅ 通过 |
| 7 | 页面硬编码股票闸门 | start.sh 内 `grep -qE '"cd">[0-9]{6}<'` | 通过（手工复核 0 处；`small_cap_yaogu` 残留 0 处） | 通过 | ✅ 通过 |
| 8 | STRATS ↔ manifest | start.sh 内 | 一致（11 个 key，顺序相同） | 一致 | ✅ 通过 |
| 9 | JSON 结构闸门 | `python3 tools/validate_result.py` | `11 策略 / 53 条候选 / hot_boards 存在`，exit 0 | 同 | ✅ 通过 |
| 10 | 盘中模式 | `bash start.sh --intraday` | **exit 0**；引擎 23s；`history/2026-12-17.json` md5 未变（不写归档，符合设计） | 未跑 | ✅ 通过 |
| 11 | 线上部署 | start.sh 部署段 | **未真实部署**：`BANBAN_DEPLOY_CLI` 用本地 stub/不可用替身走通分支，两种模式均不误报成功 | — | ⚠️ 有意跳过（见 §10） |
| 12 | 前端浏览器实看 | — | **未执行**（评审沙箱无可用 Chrome 会话，chrome-devtools MCP 超时）。替代证据：`node --check` 内联脚本通过；逐字段契约校验通过 | — | ⚠️ 见 §10 |

**实跑数据（PR 侧，2026-12-17 盘中）**

```
📡 全市场列表: 5581 只 (新浪 hs_a 快照, 3.9s)
🔥 妖股榜: 5581 → 主板3193 非ST3053 涨停剔除40(p≥ztp40/sealed40/∈ZT40)
   涨0~9.5% 1689 → 换手269 → 成交209 → 市值135 → 量比72
   → 多头11 → 防追高7 → 首次启动6 → 出5只 | 7.3s
meta: partial=false, degraded=false, insufficient_bars=0, kline_failed=0, flow_failed=0
```

基线上同一时段出 3 只（`并集135 → 主板91 → … → 小市值3只`），说明新榜确实扩大了池并收紧了门槛，方向与 PR 描述一致。

---

## 4. 团队规范评审

### 4.1 口径是否单一来源

- 榜单只有一处实现：`run_all.py` 的 `scan_hot_boards()` → `_scan_hot_boards()`（`run_all.py:1341-1557`），前端只渲染不重算；`run_all_result.json` 顶层 `hot_boards` 是唯一出口。
- 漏斗键由 `HOT_FUNNEL_KEYS`（`run_all.py:1308-1309`）单点定义，前端按同序回显；有测试断言 `set(meta['funnel']) == set(HOT_FUNNEL_KEYS)`（`tests/test_hot_boards.py:381-384` 附近）。✅
- 前端已按 lessons #56 做 `Array.isArray()` 防御（`pages/index.html:455-457`），旧字段删除是破坏性契约变更，前端同步改名且测试断言旧字段不复存在（`tests/test_hot_boards.py:450-451`）。✅
- 遗留不单一之处：`_hot_score` 复用 `HOT_MIN_TURNOVER` / `HOT_MIN_AMOUNT_YI` 作归一化基准（`run_all.py:1259`、`1262`），这两个常量本轮从 5.0/2.0 改为 3.0/1.5，导致「妖股分」分布与 v1 不可比，而 SPEC 写「沿用 v1 `_hot_score`」（`docs/SPEC-全市场主板-多头刚启动榜.md:152`）。属口径说明缺口，非实现缺陷。

### 4.2 是否对照 `memory/lessons.md` 红线

| lesson | 红线 | 本 PR 表现 |
|---|---|---|
| #56 | `reasons`/`tags` 一律 list；后端改类型前端加防御 | `tags` 为 list，前端 `Array.isArray` ✅ |
| #62 | QSPool 的 `lb` 不是量比，量比只认腾讯 `f[49]` | 量比取 `f[49]`，注释与 SPEC 均写明 ✅ |
| #63/#64 | 冰点期清空全部 11 策略（含 s11） | 榜单在策略之后生成、不进 counts/权重，与冰点逻辑不冲突 ✅ |
| #51 | HTTP 一律走 `http_get` 封装 | 新增列表/日 K 走 `http_get_bytes`/`http_get`，非裸 urllib ✅ |
| #15/#47 | 接新源先打字段名/单位/编码/时间格式 | `fetch_sina_market_list()` docstring 与 SPEC §2.3 均记录 GBK、元/万元归一、`ticktime` 无日期 ✅ |
| #40 | 腾讯 ifzq 已 WAF 501，禁止依赖 | 未使用 ✅ |
| #58 | 东财与新浪资金流不可混用 | 资金流仍只用 emdatah5 ✅ |
| #36 | 候选池自问「今日涨停池能过门槛吗」 | 展示榜专设三判剔除涨停票，口径自洽 ✅ |

### 4.3 lessons #55 的 12 环 checklist

妖股榜不是策略，12 环中「RULES → scan → run 调用 → counts → STRATEGY_KEYS → weights」不适用；适用环节逐项核对：

| 环节 | 状态 |
|---|---|
| JSON 输出 | ✅ 顶层 `hot_boards.bull_start_top5`，`tools/validate_result.py:128` 仍校验 `hot_boards` 存在 |
| `start.sh` summary | ✅ 按 `strategy_manifest.json` 派生，不涉及榜单 key，无需改 |
| `INDEX.md` | ✅ 已同步（§榜单口径、数据源表、教训条数 60） |
| `agents/PROMPT.md` | ✅ 第 60 行改 v2 口径 |
| `pages/index.html` STRATS | ✅ 未改 STRATS，`start.sh` 闸门确认 11 个 key 顺序一致 |
| `server.py` 数据源健康 | ✅ 榜单不在数据源健康清单内，`result` 自动透传，无需改（INDEX_MAP 已注明） |
| 测试守护 | ✅ 新增 6 条（涨停三判/MA 条件/防追高/zt5/量比缺失/排序稳定） |

### 4.4 是否同步 INDEX / PROMPT / lessons / docs

- ✅ `INDEX.md`、`INDEX_MAP_V2.md`、`agents/PROMPT.md`、`memory/lessons.md`（新增 #65）、`docs/SPEC-*` + 漂移台账均已改。
- ✅ 旧 SPEC 顶部标「⛔ 已被取代」，正文保留作历史追溯，符合「不推倒重来」。
- ❌ `tests/README.md` 未同步（仍写 194 passed / 199 项），见 §9。
- ⚠️ `HANDOFF.md` 仍为 v1 口径，但已在漂移台账 #25 显式记账并标「否（不阻断）」，符合仓库约定。

### 4.5 禁区检查

| 禁区 | 结果 |
|---|---|
| site id `37q43okmd7zywz20dm3` | 未改（`start.sh:175` 未动） |
| `BANBAN_DEPLOY_CLI` 路径 | 未改（`start.sh:163-173` 未动） |
| 主板边界 `300/301/688/8xx/4xx` 硬过滤 | 未放宽；`is_mainboard()` 白名单（`run_all.py:199-205`）未改，且 920 也在拒绝注释中；实测 5581→主板 3193，北交所 920xxx 未进入 |
| 第三方依赖只有 Flask | 未新增：`run_all.py` 顶层 import 仍为 stdlib（`sys/os/json/time/re/...`、`concurrent.futures`、`decimal`）；diff 无新增 import |
| 数据库 / MQ / 容器 / 前端框架 | 未引入；新增的只是复用既有 `.cache/kline` 磁盘缓存（1h TTL，已 gitignore） |

### 4.6 业务边界与 T+1 纪律

- 榜单定位「纯展示」保持：不进 `counts`、仓位、推送、权重、`history/` 归档（`tests/test_hot_boards.py:418-420` 断言 `hot_boards` 不在 `STRATEGY_JSON_KEYS`/`PUSH_KEYS`）。✅
- 因此不适用 T+1 胜率结论要求；PR 也未对榜单宣称胜率。✅
- 但门槛集合本身是新的业务规则（涨幅 0~9.5%、换手 ≥3%、成交 ≥1.5 亿、市值 15~100 亿、量比 ≥1.2、MA 四条件、防追高、近 5 日无涨停），PR 描述称「用户已批准方向」。**本次评审只确认实现与 SPEC 一致，不等同于业务口径确认**；若用户侧口径有变更，需另开修复 PR 同步 `SPEC` 与常量。

---

## 5. 风险与缺陷（按优先级）

### P1-1 盘前/非交易日会重复补今日根 → MA / r5 / zt5 偏移

- 位置：`run_all.py:1171-1185`（`_hot_closes`），调用点 `run_all.py:1485`
- 现象：函数无条件「丢掉 `day >= today` 的根 + 追加实时价一根」。在 09:30 前、或周末/节假日、或行情快照仍是上一交易日收盘时，`price` == 最后一根 K 的 `close`，等于**把 D-1 收盘算了两遍**（`closes[-1] == closes[-2]`）。
- 影响：MA5/MA10/MA20、`dist_ma20`、`r5`、`zt5` 的窗口整体错位一天，边界票的入榜/出榜可能翻转；`session` 仍标 `preview`，页面看不出异常。
- 证据：`tests/test_hot_boards.py:78-86` 只覆盖「今日根存在 → 替换」与「空 bars → 追加」，没有覆盖「价格等于上一交易日收盘」的场景。
- 建议修法：给 `_hot_closes` 传入 `now`/`session`，仅当「今日已开盘（≥09:30）且新浪无今日根」或「`bars[-1].day == today`」时才纳入今日；盘前不补根并按 `insufficient_bars` 处理（不猜），或直接沿用上一交易日口径并标 `session=preopen`。补 1 条单测：`_hot_closes(bars, price=bar[-1].close, today=<next trading day>, now='2026-12-18 09:00')` 不应出现重复值。
- 定性：非阻断（正常流程是收盘后或盘中 09:30 之后跑），但属正确性缺陷。

### P1-2 全市场列表阶段没有时间预算，`HOT_TOTAL_BUDGET_MS` 只覆盖最后一段

- 位置：`run_all.py:1084-1116`（56~80 页顺序请求）、`run_all.py:956`（`HOT_TOTAL_BUDGET_MS=25000`）、`run_all.py:1462-1473`（预算只作用于日 K/资金流 futures）
- 现象：列表 ≤ `HOT_LIST_PAGES=80` 页，每页 `HOT_HTTP_TIMEOUT=8s` 且 `http_get` 自带 2 次重试；腾讯行情 39 批虽并发 6，也没有总预算。两段都在 25s 预算之外。
- 影响：新浪限流/抖动时，`run_all.py` 可被拖到数分钟，且 `hot_boards` 会以「超时部分结果」或空榜落地，`meta.elapsed_ms` 却只统计到结束时刻，无法区分「接口慢」与「候选少」。
- 证据：实测列表 3.9s、行情 1.4s（正常），但代码路径无上界。
- 建议修法：在 `fetch_sina_market_list()` 循环内加 `if time.time() - t0 > HOT_LIST_BUDGET_S: return {}`（例如 15s，宁可空榜也不拖跨主流程），并把 `list_elapsed_ms` / `quote_elapsed_ms` 拆进 `meta`。

### P2-1 腾讯批量行情整体失败时，空榜不会被标成「数据源失败」

- 位置：`run_all.py:1443-1448`（`vol_ratio is None → vol_unknown`）、`run_all.py:1534-1535`（`partial` / `degraded`）
- 现象：`degraded = degraded_reasons or failed_kline`，量比缺失不计入；行情整批失败时榜单为空，`partial=false`、`degraded=false`，只有前端提示「量比缺失 N 只」。
- 建议：量比缺失率 >50% 时置 `degraded_reasons += ['quote_unavailable']` + `partial=true`，与日 K 失败同语义。

### P2-2 同一代码同时进 `kline_failed_codes` 与 `insufficient_bars_codes`，前端重复提示

- 位置：`run_all.py:1483-1498`（`failed_kline` / `insufficient` 两处 append）；前端 `pages/index.html:419-430`
- 现象：日 K 拿不到的票先入 `failed_kline`，再因 `len(closes) < 26` 入 `insufficient`，页面同时出现「日K不可用（N 只）」与「日K不足 26 根（N 只）」，N 重复计数。
- 建议：`insufficient` 只收「有 bars 但 <26 根」的票，`kline_failed` 收「bars 为空」的票，二者互斥。

### P2-3 单票异常会清空整榜

- 位置：`run_all.py:1341-1348`（`scan_hot_boards` 的宽 `except Exception`）与 `run_all.py:1485-1520`（候选循环内只有 float 转换的局部保护）
- 现象：`dist_ma20`/`r5` 计算若遇到 0 价（`closes[today-5] == 0`）会抛 `ZeroDivisionError`，被外层捕获 → 整榜 `reason=scan_failed`、空表。
- 建议：候选循环内包一层 `try/except (ValueError, TypeError, ZeroDivisionError)` 记 `dropped_codes`，保持「单票坏不毁整榜」。

### P2-4 `data_date` 语义退化

- 位置：`run_all.py:1354-1356`、`run_all.py:1536`
- 现象：v1 用池内 `qdate` 作 `data_date`（可反映「盘前拉到上一交易日池」），v2 直接写 `today`。ZTPool 盘前滞后时，`in_ztpool` 剔的是上一交易日涨停票，但 `meta.data_date` 与 SPEC §3.1「今日涨停池成员」都指向今天。
- 建议：保留 `fetch_push2ex_pool` 返回的 `qdate`，写入 `meta.pool_qdate`，SPEC 补一句「盘前 ZTPool 可能滞后」。

### P3-1 `_hot_score` 的归一化基准随阈值漂移（文档说「沿用 v1」）

- `run_all.py:1259`（`(turnover - HOT_MIN_TURNOVER)/25`）、`1262`（`(amount - HOT_MIN_AMOUNT_YI)/18`）；`docs/SPEC-全市场主板-多头刚启动榜.md:152`
- 建议：SPEC §4 写明「基准随 `HOT_MIN_TURNOVER/HOT_MIN_AMOUNT_YI` 常量变化，与 v1 分数不可直接比较」，或把基准拆成独立常量。

### P3-2 `run()` 重复拉一次 ZTPool

- `run_all.py:2711` 调用 `scan_hot_boards(date_str)` 未传已有 `zt`（上一行 `run_all.py:2707` 仍在用 `zt_list=zt`），`_scan_hot_boards` 内 `run_all.py:1369-1370` 又拉一次。
- 建议：`scan_hot_boards(date_str, zt_pool=zt)`，省 1 次请求并保证榜单与策略用同一份池。

### P3-3 `shape` 字段是合成值

- `run_all.py:1508-1511`：`shape.bull_align=True`、`bottom_start=False` 为常量注入（只为 `_hot_score` 的 +5）。SPEC §5 示例已列出该字段，但容易让下游误读为「实测形态」。
- 建议：要么删除 `shape`（改为评分内部参数），要么在 SPEC 注明「v2 中 `shape` 由入榜条件反推，不代表独立形态判定」。

### P3-4 数据产物含盘中归档

- `history/2026-12-17.json` 的 `timestamp=2026-12-17 13:41:28`（盘中归档）。基线同文件也是盘中时间戳（13:59），**属既有做法，非本 PR 引入**；但归档样本用于 T+1 回测，盘中快照会污染 D+1 对照。
- 建议：后续把「15:00 前写 `history/`」纳入闸门（`backtest.py --archive` 或 `start.sh`），本次只记账不改流程。

### P3-5 `fetch_realtime` 备注过期 + 两处「量比」口径不同

- `run_all.py:451`（`scan_prev_day_setup`，s8）仍写「手动算量比 = 今日成交额 vs D-1 成交额 (fetch_realtime 无 vol_ratio!)」，但本 PR 已在 `run_all.py:548` 给 `fetch_realtime` 加了 `vol_ratio`（腾讯 `f[49]`）。注释已与代码不符。
- 同一文件里存在两种「量比」：s8 用「今日成交额 / D-1 成交额」，妖股榜用腾讯 `f[49]`（按分钟均量口径）。两者不可互换，但都叫 `vol_ratio`。
- 建议：改注释为「s8 用成交额比，非腾讯 f49 量比」；并在 SPEC 量比一节注明「榜用量比 = 腾讯 f[49]，与 s8 的成交额比不同」。

---

## 6. 结论

**通过（无阻断项，可合并口径成立）。**

理由：
1. 改动边界清晰：只动展示榜 + 一处共享函数的新增字段，11 个策略、情绪闸门、仓位、权重、回测、部署脚本均未动；禁区零触碰。
2. 闸门全绿且与基线对比无回归：pytest 200 passed（基线 194）、registry 14/14、doc numbers 66 处、start.sh 两种模式 exit 0、`date` 为当天、页面双自检与 JSON 结构闸门通过。
3. 文档与代码同步度达到仓库现有水准：新 SPEC、旧 SPEC 标记、INDEX / INDEX_MAP / PROMPT / lessons #65 / 漂移台账均已更新。
4. 遗留问题均为边界场景与健壮性（盘前补根、列表预算、降级标注、单票隔离、文档措辞），不影响当日正常流程的正确性。

**代价（需知悉）**：`run_all.py` 单次运行从 15s 增到 22s（妖股榜 7.3s，盘中另一次实测 15.3s，均在 25s 榜单预算内）。

---

## 7. 必须修复项（跟进 PR，附回滚方式）

| # | 文件:行号 | 问题 | 改法 | 回滚 | 验收 |
|---|---|---|---|---|---|
| M1 | `run_all.py:1171-1185`（调用点 `1485`） | 盘前/非交易日重复补今日根，MA/r5/zt5 偏移一天 | 传入 `now`，仅「已开盘」或「已有今日 K」时纳入今日；盘前按不足处理 | 还原 `_hot_closes` 为当前实现并删除新单测 | `python3 -m pytest -q tests/test_hot_boards.py` + 新增盘前用例；`bash start.sh` exit 0 |
| M2 | `run_all.py:1084-1116`（`HOT_LIST_PAGES` @954、预算 @956） | 列表阶段无预算，最坏远超 25s | 循环内加总耗时上限（建议 15s），超时返回 `{}` 走 `universe_unavailable`；`meta` 拆 `list_elapsed_ms`/`quote_elapsed_ms` | 删掉两行预算判断 | `bash start.sh` exit 0，`date`=当天；人为把 `HOT_LIST_PAGES` 调大后确认仍在预算内退出 |
| M3 | `tests/README.md:38`、`:71`、`:74` | 仍写 `194 passed` / `199 项`，与实测 200 passed / 205 项不符（`INDEX_MAP_V2.md:20/:209` 已写 200，文档互相矛盾） | 改为 200 passed / 205 项并注明日期 | 还原三行 | `python3 -m pytest -q` 实跑数字与 README 一致 |

> M1/M2 为代码修复，M3 为文档修复；三项都可独立小 PR 提交，互不依赖。

**建议同期处理（P2/P3）**：P2-1 行情失败降级标注、P2-2 失败清单互斥、P2-3 单票隔离、P2-4 `pool_qdate`、P3-1 评分基准说明、P3-2 复用 zt 池、P3-3 `shape` 语义、P3-4 归档时点闸门、P3-5 过期注释与量比双口径说明。

---

## 8. 复验命令

```bash
# 0) 环境前提（日期必须是当天，否则新鲜度闸门拒绝）
date +%Y%m%d && python3 -V && python3 -c "import flask, pytest"

# 1) 全量回归（PR 侧应 200 passed / 5 skipped / 4 subtests）
python3 -m pytest -q

# 2) 策略注册表（应 14/14，exit 0）
python3 run_all.py --check-registry

# 3) 文档数字 + 评审统计（CI 同款）
python3 tools/check_doc_numbers.py
python3 tools/review_stats.py && python3 tools/review_stats.py --markdown

# 4) 完整链路（应 exit 0；不会主动部署，除非 BANBAN_DEPLOY_CLI 可执行）
bash start.sh
echo "start.sh exit=$?"

# 5) 闸门逐项复核
TODAY=$(date +%Y%m%d)
JDATE=$(python3 -c "import json;print(json.load(open('run_all_result.json'))['date'])")
[ "$JDATE" = "$TODAY" ] && echo "date OK $JDATE"
grep -cE '"cd">[0-9]{6}<' pages/index.html        # 应为 0
grep -c "small_cap_yaogu" pages/index.html          # 应为 0
python3 tools/validate_result.py                    # 应 exit 0

# 6) 榜单本身（应 partial=false / degraded=false，漏斗 12 步齐全）
python3 -c "
import json;hb=json.load(open('run_all_result.json'))['hot_boards']
m=hb['meta'];print(m['funnel']);print('partial',m['partial'],'degraded',m['degraded'],'n',len(hb['bull_start_top5']))"

# 7) 盘中模式（需可用的部署 CLI；无 CLI 时按设计会 exit 1，属环境限制）
# bash start.sh --intraday

# 8) 前端语法与契约（无浏览器时的替代）
node --check <(python3 -c "
import re;s=open('pages/index.html',encoding='utf-8').read()
print('\n'.join(re.findall(r'<script>(.*?)</script>',s,re.S)))")
```

**回滚（任一修复 PR 出问题）**：`git revert <commit>` 后重跑 1~6；榜单为纯展示，回滚不影响策略输出与归档。

---

## 9. 过期文档同步清单

| 文件:行号 | 现状 | 应为 | 是否阻断 |
|---|---|---|---|
| `tests/README.md:38` | 「21 个 `test_*.py` / 199 项」 | 205 项（200 passed + 5 skipped） | 否（但文档自相矛盾，建议 M3 一并修） |
| `tests/README.md:71` | `194 passed, 5 skipped … 166.60s` | 200 passed, 5 skipped, 4 subtests | 否 |
| `tests/README.md:74` | 「共 **199 项**（194 passed + 5 skipped）」 | **205 项**（200 passed + 5 skipped） | 否 |
| `docs/SPEC-今日榜单-妖股Top5-Top6.md:66` | 小市值榜状态仍写「**现行**」 | 应写「已被 v2 取代，见 SPEC-全市场主板-多头刚启动榜」 | 否（顶部已有取代横幅，但 §2 表格会误导跳读者） |
| `docs/SPEC-全市场主板-多头刚启动榜.md:152` | 「沿用 v1 `_hot_score`」 | 补「归一化基准随 `HOT_MIN_TURNOVER`/`HOT_MIN_AMOUNT_YI` 变化，与 v1 分数不可比」 | 否 |
| `docs/SPEC-全市场主板-多头刚启动榜.md:126-127` | 未提盘前/非交易日补根风险 | 补 §3.2 边界说明（与 M1 同批） | 否 |
| `run_all.py:451` | 注释「fetch_realtime 无 vol_ratio!」已过期（`run_all.py:548` 已新增该字段） | 改为「s8 用成交额比，非腾讯 f49 量比」 | 否 |
| `HANDOFF.md`（多处，见 `docs/文档漂移台账.md:35` 条目 #25） | 仍为 v1 口径（`small_cap_yaogu_top5`、并集池、行号偏移） | 整体重写榜单章节 | 否（已在台账记账，优先级按「代码 > INDEX > HANDOFF」） |
| `docs/文档漂移台账.md` | 尚无本次 P1-1/P1-2/P2-* 条目 | 追加 2~4 行（位置 + 现状 + 应为 + 是否阻断 + 日期） | 否（建议 M1/M2 同 PR 记账） |
| PR #19 描述正文 | 写「198 passed」「新增 lessons #64」 | 实际 200 passed、实际是 lessons **#65** | 否（PR 已合并，正文仅存档；如需引用请以本报告为准） |

---

## 10. 未执行的检查与原因（环境说明）

| 项 | 原因 | 影响 |
|---|---|---|
| 真实线上部署 | 部署会把 `pages/` 发布到站点 `37q43okmd7zywz20dm3`，属对外副作用，不在「只评审」授权内 | 用 `BANBAN_DEPLOY_CLI=/bin/true`（full，模拟 CLI 不可用）与本地 stub 返回 `{"ok":true}`（intraday）分别走通部署分支：full 正常告警跳过、intraday 正常报成功，均 exit 0。**未验证真实部署产物** |
| `bash start.sh --intraday` 的真实部署成功 | 同上 | 该模式其余环节（引擎/闸门/不写 `history/`）已验证 |
| 浏览器实看（控制台无报错、22 列表头对齐、移动端） | 评审沙箱无可用 Chrome 调试会话（`chrome-devtools` MCP 调用超时），`localhost` 静态服务也未能起在可被浏览器访问的网络命名空间 | 替代证据：内联脚本 `node --check` 通过；`bull_start_top5` 行字段（`ma`/`vol_ratio`/`flow`）与 `meta` 字段契约逐项存在；`start.sh` 的 STRATS 与硬编码代码闸门通过。**建议合并后由开发同事补一次真机截图** |
| 200 只以上全市场日 K 的极端耗时（PR 称 5000 只最坏 ≈47s） | 需构造异常数据源，成本高于收益 | 未验证；实测正常路径 7.3s / 15.3s，未触及 25s 预算 |
| `/api/dashboard` 集成校验 | 4 条集成用例默认跳过（`BANBAN_RUN_INTEGRATION=1` 才跑）；`server.py` 本 PR 未改 | 未跑；榜单字段由 `result` 透传，`validate_result.py` 已覆盖结构 |

---

## 附：本次评审使用的关键命令与证据文件

| 用途 | 证据 |
|---|---|
| PR 元信息 | `gh pr view 19 --json state,mergedAt,headRefOid,files` → `MERGED` / `a2f4813` / 14 文件 |
| PR 补丁 | `gh pr diff 19` → `/tmp/pr19.diff`（4684 行） |
| 基线重建 | `cp -a` + `git apply -R /tmp/pr19.diff` → `/tmp/baseline`（14 文件反向应用成功） |
| 基线回归 | `/tmp/baseline`：`194 passed, 5 skipped, 4 subtests passed in 190.54s` |
| PR 回归 | `/tmp/postpr`：`200 passed, 5 skipped, 4 subtests passed in 167.60s` |
| 完整链路 | `/tmp/postpr_start.log`（exit 0，引擎 22s，榜 7.3s） |
| 盘中模式 | `/tmp/postpr_intraday.log`（exit 0，引擎 23s，`history/` md5 未变） |
| 基线链路 | `/tmp/baseline_start.log`（exit 0，引擎 15s，榜 3 只） |
