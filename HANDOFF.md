# HANDOFF — banban-system 接手说明

> **事实基准**：`main`（2026-12-21，含 `513a7fc` 文档基线 + P1 口径 + 风控口径 + recalc-250-new-gate + feat/strategy-retrofit-gates 合并；行号与测试基线按当前代码复核，见 §10.1）。
> **口径（2026-12-17 起）**：合法 T+1（D+1 开盘买、D+2 收盘卖，双边 0.3% 已扣）；旧当日回转（D+1 买 D+1 卖）数字全部作废。
> **为什么不是更早的提交**：写文档期间 main 连续前进：`4540ec2` → `aa01ac6`（PR #12）→ `1c16e32`（PR #13 `--intraday`）→ `0c8d9b7`（PR #14 本文初版）→ `ddfa6dc`（PR #15 防幻觉工具）→ `e91f94b`（PR #16 本文修订）→ `bf77823` → `513a7fc`（2026-12-21）。本文所有结论、行号、pytest 数字最初以 `e91f94b` 重算，2026-12-21 已将事实基准与测试基线同步到 `513a7fc`，旧数字不再适用；`1c16e32` 等早期提交在本沙箱浅克隆里不可见，状态以 PR 记录为准。2026-12-21 继续合入 P1 口径、风控口径、`feature/recalc-250-new-gate` 与 `feat/strategy-retrofit-gates` 后，全文锚点、文件行数与测试基线已按合并后代码再次复核。
> **行号算法**：在 `513a7fc` 的干净工作区用 `grep -n` / `wc -l` 现算，不抄 `INDEX.md`（它自己就有过期数字，见 §12）。文件一改行号就漂，接手后请重新 `grep -n`。
> **未验证**：标「未验证」的条目表示本次没有可复现证据，不要当结论继续推导。
> **事实优先级**：代码 > 现行回测报告 `backtest_out/hb_20251208_20261218.md` > `docs/口径-gap与胜率归因.md`（gap/胜率专题，§2.2 的 12-17 旧数字不作引用）> `INDEX.md` > `agents/PROMPT.md` > `memory/lessons.md` 旧条目（同题取编号大的；#24 作废；#42 的数字不作依据）。

---

## 0. 怎么用这份文档

1. 先读 §1、§2、§3，确认边界与「哪些改了、哪些没改」。
2. 动手前读 §4（代码地图）与 §14（纪律 + 五个坑）。
3. 改策略/字段时按 §11.3 的 12 环 checklist 逐项 grep。
4. 引用胜率/情绪数字前读 §6、§7，并回 `backtest_out/hb_20251208_20261218.md` 核对 n 与数据源；`docs/口径-gap与胜率归因.md` §2.2 为 2026-12-17 旧报告数字，只作历史对照。

---

## 1. 这是什么

**一句话**：A 股主板「打板」短线选股工具 —— Python 脚本抓东财/腾讯/新浪行情与涨停池，经 11 个策略和 5 档情绪闸门筛候选，写 `run_all_result.json`，由单文件看板展示，并做每日归档与 T+1 回测。

**边界（明确不做）**：

| 不做 | 依据 |
|---|---|
| 创业板 300/301、科创板 688/689、北交所 8xx/4xx/920、B 股、可转债/基金 | `run_all.py:391-397` `is_mainboard()` 白名单；ST/退市另见 `:399-401` |
| 实盘下单、资金托管、券商接口 | 仓库无交易执行代码；s11 只出挂单计划不执行（`run_all.py:1050-1077`） |
| 数据库、消息队列、容器、前端框架、新 CI 框架 | 约定；运行期唯一第三方依赖是 Flask（`start_flask.sh:11-14` 缺依赖自动 pip 安装） |
| 通用 Web 产品化 | 前端只有 `pages/index.html`（1467 行），JSON 驱动、无构建 |
| 放宽主板/市值硬门槛来“补漏票” | 漏票先复核原始字段；硬过滤见 `run_all.py:391-401`（主板/ST）、`:512`（流通市值≤100亿） |

**线上与部署**：

- 线上站点：`https://37sihyg4rk70doe18cu.traesite.cn/`（默认 `SITE_ID`，`start.sh:184`）。
- 部署方式：`bash start.sh` 生成 JSON → `cp run_all_result.json pages/` → 组装 `/tmp/banban-deploy/public/`（`start.sh:142-146`）→ 调 traesite CLI 以 `static-web` 发布（`start.sh:208`）。
- 本次观测（2026-12-17 约 12:30）：站点 `/` 返回 200；本地根 JSON 为 `date=20261217 time=2026-12-17 12:23:34 phase=分歧期`（`aa01ac6` 合并后产物）。
- **部署不是自动的**：Flask 的 `full_refresh()` 只更新内存，不复制 `pages/`、不调部署 CLI（`server.py:369-400`）。

---

## 2. 刚合并 / 进行中（以 `main` 为准）

用户提到的四项改动全部落地，另加 PR #15 防幻觉工具；截至 `feat/strategy-retrofit-gates` 合并（2026-12-21）**没有已知未合并改动**。合并顺序与影响：

| 项 | 状态 | 证据 | 影响 |
|---|---|---|---|
| 妖股榜去掉「强势榜」 | 已合并（PR #12 → `aa01ac6`） | JSON 输出只剩 `bull_start_top5`（`run_all.py:1925-1932`，meta 在 `:1896-1914`），前端只渲染一张表（`pages/index.html:1069-1104`） | `tests/test_hot_boards.py:465`、`:532` 等显式断言 `strong_yaogu_top6` 不存在；INDEX 已写“2026-12-17 升级：旧字段 `small_cap_yaogu_top5` / `strong_yaogu_top6` 都不再输出”（`INDEX.md:156`） |
| 妖股榜剔除「已封板」 | 已升级 v2（PR #19） | `run_all.py:1780-1803`：涨停三判（`p_gte_ztp` / 腾讯 `sealed` / `in_ztpool`）任一命中即剔除，记入 `meta.zt_excluded_codes` 与 `zt_excluded_detail` | 榜单只留“盘中还能买”的票；剔除数看 `meta.zt_excluded_codes` / `zt_excluded_detail`，不单独进 `funnel` |
| 「刷新快照」按钮改为静态重取 | 已合并（PR #12） | 按钮 `pages/index.html:228-229` → `refreshSnapshot()`（`1448-1457`）→ `loadStatic(true)`；localhost 仍先试 `/api/dashboard`（`1377-1400`，fetch 在 `1387`），失败再取静态 JSON（`1406`） | 手动刷新不再等 5 分钟定时器；只重取 dashboard/静态 JSON，**不触发服务端重跑 `run_all.py`**，也不清 s7 的 `live7` 缓存 |
| `start.sh --intraday` 盘中发布 | 已合并（PR #13 → `1c16e32`） | `start.sh:13-27` 解析模式；`64-95` 的归档/回填/统计/权重整段只在 `full` 执行；full/--intraday 部署失败统一 `exit 1`（`239-249`），未知参数 `exit 2`（`24`）；新增 `tests/test_start_modes.py` | 盘中只跑「引擎 → 闸门 → 部署」，`history/` 主档不被覆盖；**它是位置参数，不是子命令**；PR #13 的 lessons #57→#63 修复与 PR #12 重复，已由 #12 先落地 |
| 防幻觉机制四段 | 已合并（PR #15 → `ddfa6dc`） | 新增 `tools/validate_result.py`（258 行，JSON 契约闸门）、`check_doc_numbers.py`（163 行，文档数字比对）、`review_stats.py`（172 行，评审统计）；`start.sh:177-181` 部署前结构闸门；CI 增加 `python3 tools/check_doc_numbers.py` | 新测试 `test_validate_result.py` / `test_doc_numbers.py`；当时 pytest 188→192 passed；2026-12-21 现行基线见 §10.1：58 个 `test_*.py` / 695 项（690 passed + 5 skipped）；文档行数/lessons 条数/策略数开始有 CI 守护；`run_all_result.json` 的 KB 数仍未被校验 |
| 策略改造闸门（`feat/strategy-retrofit-gates`） | 已合并（2026-12-21） | `backtest_history.py`：`GAP_GUARD_STRATEGIES` 扩到 s3/s5/s8/s9/s10，高开 >7% 闸门默认开启（`:84`、`:1039`、`:1134`；`--no-gap-guard` 可关）；`_ths_hhmmss` 固定 UTC+8（`:595`、`:598`）。`run_all.py`：`_horizon_plan` 目标/持有期自洽、止损 clamp(1.5×ATR,4,7)、`risk_parity_pos_pct` 单票硬截断 6%、新增 `position_limits`（`:4636-4639`、`:4799`、`:5060`、`:5091-5094`）。新增 3 份文档（策略改造方案/附录/借鉴与风控清单）+ lessons #92 | 回测默认口径变为「高开 >7% 剔除 s3/s5/s8/s9/s10」；日清单计划止损不再 >7%、单票仓位不再 >6%；观察模式 0 仓不变 |

> 交接判断：`bash start.sh` 是收盘完整链路；交易日盘中发布用 `bash start.sh --intraday`。两者都会覆盖线上静态 JSON；盘中模式故意跳过 `backtest.py`，因此不会产生当日 `_reN` 归档。

## 3. 三分钟上手

### 3.1 环境前提（逐条可验证）

| 前提 | 怎么验 | 当前沙箱事实（2026-12-21 复核） |
|---|---|---|
| 系统日期 = 当天 | `date +%Y%m%d` | `20261221` |
| 检出目录可写 | `git rev-parse --show-toplevel` | `/data/shared/banban-system`（2026-12-21 合并队列所在 `main`） |
| Python 3 | `python3 --version` | 系统 `3.12.16`（venv `/data/shared/banban-healthcheck-20261221/venv/bin/python`；CI 固定 3.11，见 `.github/workflows/tests.yml`） |
| Flask（仅后端需要） | `python3 -c "import flask"` | `3.1.3` 已装 |
| 网络可达东财 push2ex / 腾讯 | 见 §5 探测表 | 2026-12-17 实测两者可达；`push2.eastmoney.com`、`push2his` 不可达 |
| 新鲜度闸门要求 JSON `date` 是今天 | `python3 -c "import json;print(json.load(open('run_all_result.json'))['date'])"` | `20261221` |

`start.sh:11` 是 `cd "$(dirname "$0")"`，**不是**写死 `/workspace/banban-system`；`start.sh` 已无写死检出路径（完成回显用 `$(pwd)`，`start.sh:252-267`），仍写死该路径的只有 `run_all.py:302-303` 启动 banner。

### 3.2 跑一次要多久（本沙箱实测，2026-12-17 盘中）

| 步骤 | 命令 | 实测耗时 | 说明 |
|---|---|---|---|
| 策略引擎 | `python3 run_all.py` | **13s** | 妖股榜总预算 20s（`HOT_TOTAL_BUDGET_MS`）；候选少时更快 |
| 归档 | `python3 backtest.py --archive` | 6s | 读根 JSON 写 `history/2026-12-17.json`，同日重跑转 `_reN` |
| 回填 | `python3 backtest.py --backfill` | 4s | 持有期 <5 天会整体跳过 |
| 信号健康度 | `python3 backtest.py --stats` | 6s | 只读本地归档 |
| 权重 | `python3 backtest.py --weight` | 9s | 无归档时跳过（`backtest.py:701-703`）；无合格回填样本不覆盖 `strategy_weights.json`（`backtest.py:743-746`；`export_weights` 整体 `694-752`） |
| 完整 `bash start.sh` | — | **36s**（PR #13 实测，含部署）；本沙箱分步 13+6+4+6+9≈38s | 部署 CLI 存在时会真的发布线上 |
| 盘中发布 `bash start.sh --intraday` | — | **35s**（PR #13 实测） | 只跑引擎+闸门+部署，不碰 `history/` |
| 回归 `pytest -q` | — | 约 **9s** | 主套件离线；`tests/test_start_modes.py` 用桩跑 `start.sh` 模式分支，不触发真实部署 |

一次 `run_all.py` 当前会打印（v2 妖股榜漏斗，数字每天变，只作“链路通”的证据）：`🔥 妖股榜(全市场主板·多头刚启动): 全市场N → 主板N 非STN 涨停剔除N(p≥ztpN/sealedN/∈ZTN) 涨0~9.5%N 换手N 成交N 市值N 量比N → 多头N 防追高N 首次启动N → 出N只`。

### 3.3 命令清单

```bash
# 只要结果、不部署
python3 run_all.py                  # 写 ./run_all_result.json
python3 run_all.py 20261216         # 指定日期（参数 1 = YYYYMMDD，run_all.py:5107）

# 一键：引擎 + 归档 + 回填 + 统计 + 权重 + 两道闸门 + 部署
bash start.sh                       # 收盘完整链路；退出码 0 = 全过；部署 CLI 缺失/失败一律 exit 1（--no-deploy 跳过）
bash start.sh --intraday            # 盘中发布：引擎+闸门+部署，跳过归档/回填/统计/权重；部署失败 exit 1

# Flask 后端（本地 5055）
bash start_flask.sh
curl -s localhost:5055/api/dashboard | python3 -m json.tool | head
curl -s localhost:5055/api/result
curl -s "localhost:5055/api/realtime?codes=600572&indexes=sh000001"

# 回测闭环
python3 backtest.py --archive
python3 backtest.py --backfill
python3 backtest.py --stats
python3 backtest.py --rule-diff
python3 backtest.py --weight
python3 backtest.py --all           # archive + backfill + stats + weight（不含 rule-diff）

# 历史回测（独立脚本；当前 250 日报告来自 --days 250 --limit 400 --source ths）
python3 backtest_history.py --probe-range
python3 backtest_history.py --days 250 --limit 400 --source ths
python3 backtest_history.py --days 20 --report-only
python3 backtest_history.py --days 20 --strict-qdate
python3 backtest_history.py --days 60 --source tushare   # 需 TUSHARE_TOKEN

# 注册表自检（不联网）
python3 run_all.py --check-registry        # 当前 14/14 一致，exit 0

# 回归
python3 -m pytest -q
```

盘中模式：`bash start.sh --intraday`（已合并，见 §2）。它只把最新 JSON 发到静态站，不归档；若只想本地看结果，用 `python3 run_all.py`，或起 Flask 让 `light_refresh` 每 5 分钟更新池/行情（`server.py:333-367`）。

---

## 4. 代码地图

### 4.1 文件职责与体量（`wc -l` 现算）

| 文件 | 行数 | 职责 | 关键入口 |
|---|---|---|---|
| `run_all.py` | 6002 行 | 规则、数据源、11 策略、情绪、仓位、妖股榜（全市场主板 · 多头刚启动）、T+1 风险闸门、首板追高门槛（20 日涨幅 ≤15%）+ 60 日涨幅 / 20 日涨幅风险标记、可成交性预判（`attach_no_fill_precheck`：D 收盘距涨停价 <0.5% 标「次日高风险买不进」，只标记不删票）、s3 尾盘时间窗、每策略输出上限 5 只、候选盘口原始值补字段（`attach_rt_fields`）、下行风险快照（`risk_metrics.attach_downside_risk`：候选 `downside` / 顶层 `downside_risk`）、日清单 ATR 目标/止损与仓位上限（`_horizon_plan` 目标 clamp(0.9×ATR×√hold_days,5,40)、止损 clamp(1.5×ATR,4,7)，`position_limits` 单票 ≤6%/总仓 ≤30%）、JSON 输出、注册表自检 | 见 §4.2 函数锚点（2026-12-21 日清单/策略改造合并后整体后移，以 `grep -n "def "` 现查为准） |
| `weak_turn.py` | 184 行 | s9 弱转强（独立模块，import `run_all` 工具函数；2026-12-19 补 D0 盘口 + D-1 炸板/封板字段） | `scan_weak_turn()` `weak_turn.py:15` |
| `backtest.py` | 792 行 | 归档、D+1/D+3/D+5 回填、信号健康度、规则差异、三层记忆权重 | `main()` `backtest.py:758` |
| `backtest_history.py` | 2354 行 | 250 日历史 replay（ZT/ZB/QS/龙虎榜 + K 线 + 7 策略；默认合法 T+1 出场；高开 >7% 闸门默认开启、s3/s5/s8/s9/s10 适用，`--no-gap-guard` 可关；`_ths_hhmmss` 固定 UTC+8） | `main()` `backtest_history.py:2307`；`run()` `:1607` |
| `server.py` | 588 行 | Flask 5055 聚合 API + 定时刷新 | `refresh_loop()` `server.py:402`；`/api/dashboard` `:521`（def `:523`） |
| `start.sh` | 267 行 | 一键运行（full/intraday 两模式，`--no-deploy` 可叠加跳过部署）+ 四道闸门 + 部署 | 顺序见 §9.2 |
| `start_flask.sh` | 34 行 | Flask 启动/重启/健康检查 | `:11` 依赖检查 |
| `pages/index.html` | 1467 行 | 唯一前端产物（**顶部常驻「🧪 观察期」横幅** + **「🌡️ 今日环境」一行式区块（读 JSON `env`）** + manifest 驱动的策略卡片与速查图例 + T+1 闸门 + 20 日涨幅列/60 日+20 日涨幅风险标记 + 可成交性预判徽标「🚫 次日高风险买不进」（`no_fill=true` 才渲染） + 板块退潮提示 + s3 双段 + **候选盘口原始值（振幅/开盘涨幅/封住/触板/D-1 炸板封板，空值不渲染）** + 「已截取前 5」标注 + **底部「📉 历史结论（250 日）」可折叠区块**；s7 只展示后端名单，前端 JSONP 自算已删（P0-3）） | `loadStatic()` `:1377`；`renderAll()` `:687`；`renderBoards()` `:1069`；`renderT1Risk()` `:1109`；`renderS3Preview()` `:1133`；`renderEnv()` `:1183`；`renderSector()` `:1265`；`renderRow()` `:545` |
| `strategy_manifest.json` | — | 11 策略单一来源：key/tag/hold/front.order/console 列/push/shadow | `run_all.py:26-51` 读取；`--check-registry` 比对 |
| `memory/lessons.md` | 1907 行 | 89 条有效教训（编号 #1–#94；#24 作废；#52 拆 A/B） | 改前 `grep -n` |
| `INDEX.md` | 567 行 | 事实上的 README（含过期数字，见 §12） | — |
| `INDEX_MAP_V2.md` | 287 行 | 速查索引（入口/代码/数据源/策略/测试） | — |
| `agents/PROMPT.md` | 158 行 | Agent 行为手册（铁律/情绪/11 策略） | — |
| `docs/` | 35 文件（34 md + 评审记录.jsonl） | gap 与胜率归因、漂移台账、s11 五档 spec、**妖股榜 M5 合并 spec（新，口径）** + 妖股榜 v2 spec（数据源/漏斗）+ 旧妖股榜 spec（已被取代）、T+1 风险闸门方案、口径统一记录、风险口径与现状、策略改造方案 + 附录 + 借鉴与风控清单 + 优点融合方案（含 P2-11 与 §6.3 数据可达性复算清单）、策略设计与回测、口径/验证/裁决/任务单等专题文档、评审记录.jsonl | 见 §11 |
| `tools/` | 27 脚本（25 py + 2 ps1） | `validate_result.py`（JSON 契约闸门，258 行）、`check_doc_numbers.py`（文档数字比对，163 行）、`review_stats.py`（评审统计，172 行）、`backtest_synth.py`（258 行）、`cross_check.py`（495 行）、`equity_stats.py`（198 行）、`equity_from_history.py`（181 行）、`account_guard.py`（113 行）、`t1_danger_stats.py`（374 行）、`first_board_gain_5y.py`（545 行）、`push_picks.py`（112 行）、`remind.py`（240 行）、`holdings_risk.py`（395 行）、`dispatch_daily.ps1`（56 行）、`remind_local.ps1`（91 行） | 见 §10 |

### 4.2 `run_all.py` 函数锚点

| 区间 | 函数 / 常量 | 作用 |
|---|---|---|
| 26-51 | manifest 派生 | 读 `strategy_manifest.json` → `STRATS`/`BY_SHORT`/`CANON_SHORTS`/`STRATEGY_HOLD`/`SUMMARY_LABELS`/`CONSOLE_ORDER`/`STRATEGY_JSON_KEYS`/`PUSH_KEYS` |
| 53-65 | 观察模式常量 | `OBSERVE_STATUS='observe_only'`、`OBSERVE_REASON`（当前 250 日合法 T+1 依据） |
| 69-195 | `RULES` | 铁律、参数（91）、情绪仓位（98-104）、情绪仓位影子（105-108）、T1风险（111-135）、首板追高（144-149）、高涨幅风险（154-158）、涨停家数热度（161-165）、账户回撤（169-174）、可成交性预判（179-185）、情绪闸门（186-192）、策略（193） |
| 240 / 244 / 258-259 | 口径与权重常量 | `RATE_FLOOR_DEGRADED=72.0`、`WEIGHT_MIN_SAMPLES=30`、`PHASE_VERSION='v2-fullmarket'`、`RATE_CALIBER='full_market'` |
| 263-304 | `print_rules_banner()` | 启动打印（302-303 写死 `/workspace/banban-system`，教训号停在 #77） |
| 306-339 | `assert_rules_ready()` | 规则完整性硬断言（阈值 72/67/61/7、策略 ≥11、T1 15/15、s1/s2/s7 首板门槛、可成交 0.5% 等） |
| 344-373 | `http_get_bytes()` / `http_get()` | 统一 HTTP 入口：`max_retries=2`、指数退避、失败 warning（lessons #51） |
| 375-428 | `seal_to_min()` / `is_mainboard()` / `is_st_or_delist()` / `limit_up_price()` / `tc()` | 字段与代码工具 |
| 433-476 | `fetch_push2ex_pool(kind, date, sort, pagesize=500, max_pages=6)` | ZT/ZB/QS 统一入口，按 `data.tc` 翻页 + 按 code 去重 |
| 478-529 | `scan_today_limit_up()` | ZT → 主板 + 流通市值 ≤100 亿 |
| 534-601 | `scan_charge_watch()` | s7 后端版（score<55 剔除 588，top5 601；P0-3 起前端只展示该名单，无 JSONP 自算） |
| 608-752 | `scan_prev_day_setup()` | s8 四形态（score<45 剔除 737，top8 752） |
| 757-841 | `fetch_realtime()` | 腾讯 GBK 批量行情（3 次重试，`gap_up/amp/sealed/touched_high/float_mv`=f44、`total_mv`=f45，策略统一流通市值） |
| 869-996 | `fetch_lhb_detail()` / `fetch_lhb_net_map()` / `scan_dragon_tiger()` | s10 龙虎榜（16 点前自动回退 D-1 881-882；`pageSize=80` 886；扫描 928-996；流通市值过滤 950） |
| 1016-1077 | s11 常量与函数 | 五档常量 1016-1028，`s11_price/s11_buy_levels/s11_stop_price/s11_build_plan` 1033-1077（`p0_date` 1075） |
| 1080-1226 | `scan_pre_ambush()` / `_scan_pre_ambush()` | s11 筛选 + 让位 + 计划（流通市值 1168，P0 1175-1176，plan 1206-1207） |
| 1228-1932 | 妖股榜常量与实现 | 注释 1228-1245、HOT 常量 1246-1280、新浪 K/资金流/市值辅助 1322-1713、`scan_hot_boards` 1714-1722、`_scan_hot_boards` 1725-1932（涨停三判 1780-1803；禁 nmc/流通 1818-1819；返回 1925-1932） |
| 1938-2034 | `load_strategy_weights()` + 情绪工具 | 读 `strategy_weights.json`；口径/归档炸板辅助函数 |
| 2036-2261 | 情绪计算 | `classify_phase()` 2036-2050、`fetch_zt_pool()` 2068、`fetch_zb_pool()` 2073-2082、`analyze_sentiment()` 2084-2179、`resolve_sentiment()` 2201-2261（stale qdate 拒绝 2216-2223） |
| 2266-2459 | `scan_sector_board()` / `print_sector()` | push2 板块 + hybk 归因；push2 挂了自动降级 `hybk_stats`（2321-2323） |
| 2515-2634 | s1/s3/s5 | `strategy1` 2515-2567（score<50 2556）、`strategy3` 2572-2599（封板 2577-2578、score<50 2589）、`strategy5` 2604-2634（炸 2609-2610、换手 2611、10:30 2613） |
| 2651-2824 | s2/s4/s6 | `strategy2` 2651-2719（hit6<4 2689）、`strategy4` 2724-2781（sealed/touched_high 排除 2744、hit<5 2757）、`strategy6` 2786-2824（pct>0 2799、amp>12 2801） |
| 2828-2904 | 打印函数 | `print_header` 2828、`print_sent` 2836、`print_strategy` 2844、`print_summary` 2864；连亏熔断常量 2903-2904 |
| 2907-3006 | 熔断与仓位 | `_recent_filled_gains()` 2907-2939、`_calc_position()` 2942-3006（phase 展示 2962-2963/3000；熔断 fused/fused_basis 2969-2986；观察模式输出 2989-3006） |
| 3021-3087 | `account_drawdown_guard()` | 账户回撤 ≥10% 归零观察 5 个交易日（读 `state/account.json`） |
| 3096-3249 | 环境与数据健康 | 涨停热度常量/构建 3096-3153、`build_env_zb()` 3154、`build_data_freshness()` 3175-3249 |
| 3259-3506 | T+1 风险 | `t1_stock_flags` 3259、归档统计 3306、`compute_strategy_t1_risk` 3362、`apply_t1_risk` 3412-3506 |
| 3514-3592 | ATR / 个股计划 | `_ret_kline` 3514、`atr_pct_from_bars` 3537、`per_stock_plan` 3575 |
| 3602-3851 | 涨幅门槛 / 可成交性 / 建议仓位 | `attach_price_returns` 3602-3722、`no_fill_dist_pct` 3731、`_no_fill_row` 3747、`attach_no_fill_precheck` 3775-3824、`attach_suggest_pos` 3827-3851 |
| 3863-4009 | s3 预判 / 输出上限 | `_s3_now_minutes` 3863、`build_s3_preview` 3946、`cap_strategy_output` 3994-4009 |
| 4033-4093 | `build_fusion()` | 融合榜 |
| 4140-4399 | `_enrich_candidate()` | 候选补字段（`stop_loss_pct` 4344-4348）；`reasons` 字符串转 list 4175 |
| 4402-4625 | `build_tomorrow_plan()` | 明日作战计划 |
| 4631-4639 | 每日清单常量 | `DAILY_PICKS_TOP=5`、`SECTOR_MAX=2`、`TARGET_MIN/MAX=5/40`、`HOLD_MAX=15`、`STOP_MIN/MAX=4/7`、`POS_MAX=6.0`、`TOTAL_POS_MAX=30.0` |
| 4799-4831 | `_horizon_plan()` | 日清单目标/止损/持有期（目标 = clamp(0.9×ATR×√hold_days,5,40)；止损 = clamp(1.5×ATR,4,7)） |
| 4833-5099 | `build_daily_picks()` | 每日买入清单（`risk_parity_pos_pct` 5060、`position_limits` 5091-5094） |
| 5101-5639 | `run()` | 总编排（步骤见 §4.4；`risk_metrics.attach_downside_risk` 5491） |
| 5641-5707 | `push_notify()` | 企业微信/飞书 Webhook（未设 `BANBAN_WEBHOOK` 静默跳过；`PUSH_KEYS=[]` 时观察模式直接跳过不推送；有 push 策略时按 `t1_danger` 剔除高危） |
| 5799-5972 | `check_registry()` | manifest 与 14 个注册点比对 |
| 5999-6002 | `__main__` | CLI 入口（`--check-registry` 等） |

### 4.3 其他文件关键锚点

- `weak_turn.py`：`scan_weak_turn()` 15-184；硬门槛 116-131；加分 133-162；输出 164-181；排序 183-184。
- `backtest.py`：注册表 34-41；归档契约 `ARCHIVE_REQUIRED_SENTIMENT` 118-119、`ARCHIVE_QDATE_SOURCE_FIELD` 122、`ARCHIVE_B_FIELD` 124、`_archive_missing_fields()` 127-151；`load_valid_archives()` 154-190；`archive_daily()` 230-371；`backfill_results()` 385-511；`print_signal_health()` 517-628；`rule_diff()` 634-672；`shrunk_weight()` 679-691；`export_weights()` 694-752；`main()` 758-791。
- `backtest_history.py`：`GAP_GUARD_STRATEGIES` 84（s3/s5/s8/s9/s10）；`SUPPORTED` 97（s1/s3/s5/s6/s8/s9/s10）；`EXCLUDED` 98（s2/s4/s7）；`ENTRY_KIND` 112；`_CN_TZ` 595、`_ths_hhmmss()` 598；`DataStore` 691-809；`filter_gap_guard()` 1039；`run_day_strategies()` 1134-1193；`replay_one()` 1301-1407；`stats_for()` 1422；`run()` 1607-1891；`write_markdown()` 1943-2198；`write_selfcheck()` 2200-2305；`main()` 2307-2354。
- `server.py`：`preload_result()` 282-316；`light_refresh()` 333-367；`full_refresh()` 369-400；`refresh_loop()` 402-428；路由 434-569（`/api/dashboard` 521-569）；`__main__` 574-588。
- `pages/index.html`：`STRATS` 292-304；`renderLadder()` 424-438；`renderRow()` 545-641；`renderAll()` 687-810；`hbDegradeNotes()` 889-926；`renderBoards()` 1069-1104；`renderT1Risk()` 1109-1129；`renderS3Preview()` 1133-1176；`renderEnv()` 1183-1235；`renderSector()` 1265-1323；`renderStatusBar()` 1337-1365；`IS_LOCAL` 1370；`loadStatic()` 1377-1446；`refreshSnapshot()` 1448-1457；定时器 1463-1464。（P0-3 起 s7 前端自算 `calcCharge()`/`fetchLive7()` 已整段删除，s7 名单只读后端 JSON `s7_charge_alert`；行号以 `grep -n` 现查为准。）

### 4.4 调用链（脚本 → JSON → 页面 / Flask）

```text
start.sh:43  python3 run_all.py
  run() 5101
    ├─ assert_rules_ready 5104 + print_rules_banner 5105；argv 日期 5107
    ├─ scan_today_limit_up 5112            # ZT → 主板 + ltsz≤100亿
    ├─ D-1 涨停池回溯 5123-5137            # 策略 2/4/6 的候选池
    ├─ fetch_zt_pool 5139 → resolve_sentiment 5142   # 情绪（全市场口径）
    ├─ s1 5147 → 盘中竞价 gap 2~7 二次过滤 5155-5167（收盘只出结构候选）
    ├─ s3 5169 / s5 5170
    ├─ fetch_realtime 5174 + rt_d1 5176 → attach_rt_fields 5181
    ├─ 盘中炸板跳水 QSPool 5184-5211 → 必要时重算情绪 5213-5214 → print_sent 5219
    ├─ scan_sector_board 5223
    ├─ s2/s4/s6 5226-5228、s7 5229、s8 5230、s9 5231-5237、s10 5240、s11 5244
    ├─ scan_hot_boards 5248                # 纯展示，不进 counts/权重/归档
    ├─ strategy_vars 5253-5256 → attach_price_returns 5262
    ├─ 三层记忆权重截断/熔断 5264-5287（shadow 跳过 5268；熔断 5277-5279）
    ├─ 冰点期全策略清空 5288-5293 → cap_strategy_output 5297
    ├─ attach_no_fill_precheck 5302 → apply_t1_risk 5306-5307
    ├─ 控制台打印 5309-5315（顺序 = manifest console_order）
    ├─ _calc_position 5318 → 观察模式字段写回 sentiment 5320-5324
    ├─ attach_suggest_pos 5326 → counts 5327 → print_summary 5328
    ├─ 数据健康 QSPool 5330-5338 → build_data_freshness 5339-5345
    ├─ s3_preview 5361 → account_dd 5374
    ├─ 组装 out 5381-5435（sentiment/env/blow_up_detail/sector/hot_boards/t1_risk/s3_preview/no_fill_precheck 等）
    ├─ enrich/ATR 5436-5487 → 下行风险快照 attach_downside_risk 5491-5492
    ├─ 写策略 key 5516-5517 → truncation/counts 5519-5521
    ├─ strategy_weights_used 5522 → fusion 5524-5525 → tomorrow_plan 5558-5564 → daily_picks 5612-5616
    ├─ 写 run_all_result.json 5629-5630
    └─ push_notify 5639
start.sh:70/74/79/85  backtest.py --archive/--backfill/--stats/--weight（仅 full，if 块 66-95）
  archive → history/YYYY-MM-DD.json；weight → strategy_weights.json
start.sh:52-62 新鲜度闸门；148-151 页面硬编码自检；154-176 STRATS 顺序自检；177-181 JSON 结构闸门；208 部署（/tmp/banban-deploy/public）；--intraday 跳过 64-95

浏览器
  loadStatic() 1377
    ├─ localhost：fetch /api/dashboard（3s 超时）1387
    └─ 其他/失败：fetch ./run_all_result.json 1406
  renderAll() 687 → 情绪横幅 / 环境 / 板块 / 妖股榜 / 融合 / 11 卡 / 状态条
  （s7 名单只随快照刷新：P0-3 已删前端 JSONP 自算 fetchLive7/calcCharge）
  loadStatic 每 300s 一次 1463
  renderStatusBar 每 30s 一次 1464
  refreshSnapshot() 1448 → 手动「刷新快照」：loadStatic(true) 重取快照（不清 live7）

Flask server.py
  __main__ 574 → preload_result 282/318 → refresh_loop 402
    ├─ full_refresh 369（subprocess 跑 run_all.py，180s 超时）→ _MEM.result
    ├─ light_refresh 333（盘中每 5min，仅池/行情/健康）
    └─ 15:05 后当天首次 tick → full_refresh（_FULL_TIME 279）
  /api/dashboard 523 读 _MEM，不落盘、不部署
```

### 4.5 JSON 契约（`run_all_result.json`）

| 顶层 key | 类型 | 说明 |
|---|---|---|
| `date` / `time` | str | `YYYYMMDD` / `YYYY-MM-DD HH:MM:SS`；`date` 被 start.sh 新鲜度闸门使用（`start.sh:52-62`） |
| `sentiment` | dict | 情绪唯一真值：`phase`、`advice`、`strategies_on`、`limit_up_count`、`limit_up_mainboard_count`、`blow_up_count`、`blow_up_rate`、`blow_up_true_rate`、`blow_up_rate_old`、`zbd_count`、`zb_pool_count`、`zb_new_count`、`blow_up_basis`、`caliber`、`zb_qdate`、`zb_qdate_source`、`degraded`、`degraded_reason`、`max_lianban`、`lianban_count`、`lianban3_count`、`max_board`、`max_board_ok`、`rate_caliber`、`phase_version`（`run_all.py:2166-2179`）；`run()` 另回写 `trading_status`、`trading_status_note`、`executable`、`position_pct`、`position_phase_target`（`run_all.py:5320-5324`） |
| `blow_up_detail` | dict | 情绪明细副本（`run_all.py:5396-5411`） |
| `sector` | dict | `concept_top` / `industry_top` / `leaders` / `hybk_stats` / `observation_only` |
| `data_freshness` | dict | 5 类数据源健康 + `data_health`（`build_data_freshness` `run_all.py:3175-3249`；调用 `:5339-5345`、写入 `:5412`） |
| `hot_boards` | dict | 只剩 `bull_start_top5` + `meta` + `session` + `asof` + `unit` + `caliber`（`_scan_hot_boards` `run_all.py:1725-1932`；meta `:1896-1914`、return `:1925-1932`） |
| 11 个策略 key | list | 顺序 = manifest order；key 见 §6 |
| `strategy_weights_used` | dict/null | 本轮实际加载的权重（`run_all.py:5522`） |
| `t1_risk` | dict | T+1 闸门：`by_strategy` / `circuit`（恒空）/ `circuit_status`(=disabled) / `danger_stats`（区间 20260915-20261216、n_unique=196 / n_rows=236、买入价、D+5 中位 -7.23%、D+1 跌停率 8.5%）/ `stocks` / `thresholds` / `disabled_thresholds`（`apply_t1_risk` `run_all.py:3412-3506`，调用 `:5306-5307`、写入 `:5416`；`push_notify` `:5674` 按 `t1_danger` 跳过） |

字段类型纪律：`reasons` 一律 list（`run_all.py:4175` 归一；前端 `pages/index.html:573` 有 `Array.isArray` 防御，lessons #56）；后端改类型必须同步前端。

---

## 5. 数据源地图

### 5.1 逐个接口

| 接口 | 用途 | 关键字段 / 单位 | 可用性 | 已知坑 |
|---|---|---|---|---|
| `push2ex.eastmoney.com/getTopicZTPool` | 涨停池、情绪分母 C、妖股榜并集、s1/s3/s5 候选 | `c/n/zdp/p/ztp/ltsz/tshare/amount/hs/zbc/lbc/fbt/hybk/fund`；`p/ztp` 为**厘**（÷1000 得元），`ltsz/tshare/amount` 为**元**，`hs` 为 %，`fbt` 为 `HHmmss` 字符串 | ✅ 本沙箱 200；`qdate=20261221`（本次 14:39 根 JSON：全市场 83 / 主板 72 / 策略池 52） | 只能回溯约 15 个交易日；盘前 `qdate` 可能滞后；同日重复行按 code 去重；`fbt` 是整数串（lessons #47） |
| `push2ex.eastmoney.com/getTopicZBPool` | 炸板池、情绪分子 B | 同上 | ✅（同一入口） | `qdate` 滞后必须拒绝当日口径，归档写 `zb_qdate=null` + 来源（`run_all.py:2216-2222`） |
| `push2ex.eastmoney.com/getTopicQSPool` | 强势池：s7/s9/s11 候选、妖股榜并集 | 同 ZT + `zttj{days,ct}`；`p/ztp` 厘 | ✅ | **不是涨停池超集**（12-16 实测 ZT 32 只里 19 只不在 QS）；`zttj` 缺失不能猜（s11 直接剔除）；`lb`/`lbc` 都不是量比，量比只认腾讯 `f[49]`（#62/#65） |
| `qt.gtimg.cn/q=` | s1 gap、s2/s4/s6/s8/s9/s10/s11 实时状态、妖股榜总市值 | `f[3]` 现价、`f[4]` 昨收、`f[5]` 今开、`f[33]` 高、`f[34]` 低、`f[37]` 成交额（万）、`f[38]` 换手、`f[44]` **流通市值（亿）**、`f[45]` **总市值（亿）**、`f[47]` 涨停价、`f[49]` **量比** | ✅ | GBK；`f[38]` 换手、`f[49]` 量比（#49 的“无换手/量比”已被 #65 修正）；f44/f45 不可混用（#60）；批量 ≤80 稳；`gap_up` 缺 key 会按 0 → s1 全剔（#43） |
| `hq.sinajs.cn/list=` | 大盘指数、个股实时（push2 不通时唯一指数源） | `[0]` 名称、`[1]` 开、`[2]` 昨收、`[3]` 现价、`[4]` 高、`[5]` 低、`[8]` 量、`[9]` 额 | ✅ `http_get_bytes` + `Referer` 实测 200；裸 curl 偶发 403 | 缺 `Referer: https://finance.sina.com.cn/` 直接 403；GBK；server 探测 0 重试/3s（`server.py:204-206`） |
| `money.finance.sina.com.cn` 日 K | `--backfill` 回填 D+1/D+3/D+5；妖股榜形态/zt10；历史回测 K 线 | `day/open/high/low/close/volume`，不复权 | ✅ | 只做回填/形态，不参与当日选股；缓存 `.cache/kline`（`backtest.py:58-103`） |
| `datacenter-web.eastmoney.com` 龙虎榜 | s10、`/api/datasources` 健康 | `SECURITY_CODE`（纯 code）、`BILLBOARD_BUY_AMT/SELL_AMT/NET_AMT`、`EXPLAIN` | ✅ | 今日榜约 15:30 才出（16 点前回退 D-1，`run_all.py:881-882`）；`pageSize=80` 只取第一页（`run_all.py:886`）；字段名不是 `BUY_AMT`（#53） |
| `emdatah5.eastmoney.com/dc/ZJLX/getDBHistoryData` | 妖股榜资金流（1/2/3/5/10 日、连续净流入、区间净额） | `f51..f63`：日期/主力/小单/中单/大单/特大单/占比/收盘/涨跌幅；单位元 | ✅ | 需 `ut`；`f52=f55+f56` 必须校验；日频，盘中只到上一交易日（`session=preview`） |
| `vip.stock.finance.sina.com.cn` 资金流 | 备选/交叉核验 | — | 代码未接入 | 与东财**口径不同，不可混用**（大单方向一致率仅 45%，#58） |
| `push2.eastmoney.com/api/qt/clist` | 板块/行业涨幅榜、`f62` 主力净流入 | `f3` 涨幅、`f12/f14` 代码/名称、`f62` 净流入（元） | ❌ 本沙箱 `RemoteDisconnected` | 自动降级 `hybk_stats`（`run_all.py:2321-2323`）；不要当必达依赖 |
| `push2his.eastmoney.com` fflow | 多日资金流（旧方案） | — | ❌ 本沙箱 `RemoteDisconnected` | 改用 `emdatah5`；不要再写新依赖 |
| `ifzq.gtimg.cn/appstock/app/fqkline/get` | 腾讯 K 线（旧方案） | — | ⚠️ 本沙箱 2026-12-17 实测 200，但 lessons #40 记录 501/WAF，代码已不依赖 | 不要因一次 200 就恢复依赖；长期可用性**未验证** |
| `data.10jqka.com.cn` limit_up_pool | `backtest_history.py --source ths` 的 ZT 池（最长 250 日） | 分页 `page/limit`，`order_field`；`open_num` 等 | ✅ 本沙箱 200 | 单请求上限 200，必须分页；`open_num` 全 null 的日必须 degraded（#57）；250 日全窗口已跑通（`backtest_out/hb_20251208_20261218.md` `fill_check=PASS`，no_fill 336） |

### 5.2 本沙箱不可达 / 可达（2026-12-17 实测）

```text
✅ push2ex（ZT/ZB/QS）、qt.gtimg.cn、hq.sinajs.cn、money.finance.sina.com.cn、
   datacenter-web、emdatah5、data.10jqka.com.cn、ifzq（实测 200，但按教训仍禁用）
❌ push2.eastmoney.com（RemoteDisconnected）→ 板块降级 hybk_stats
❌ push2his.eastmoney.com（RemoteDisconnected）→ 资金流改用 emdatah5
```

### 5.3 单位与口径纪律

- 入口统一归一：市值 → 亿（`ltsz/1e8`、`tshare/1e8`、腾讯 f44/f45 已是亿）；成交额 → 亿（东财 `amount/1e8`、腾讯 `f37/1e4`）。
- **流通市值 vs 总市值**：**2026-12-21 P1 起 11 策略统一流通市值**（东财池 `ltsz` 或腾讯 `float_mv=f[44]`，输出 `mv` + `mv_basis:"float"`；`fetch_realtime` 同时保留 `total_mv=f[45]`）；回放 `make_quotes` 同样 `float_mv`（`ltsz`）。**唯一例外=妖股榜**：保留总市值（新浪 `mktcap`/`f[45]`，明令禁止 `ltsz`/`f[44]`），JSON `caliber.mv_basis:"total"`。详见 `docs/口径-P1统一-20261221.md`。
- 价格：东财池 `p/ztp` 是厘，腾讯是元；s11 基准 P0 取池数据日收盘（P0 `run_all.py:1175-1176`、`p0_date` `:1075`、plan 组装 `:1206-1207`）。
- 时间：D0=今天、D-1=上一交易日；s1 实盘 gap 是 **D0** 竞价，回测是 **D+1** 竞价，两者不等价（`docs/口径-gap与胜率归因.md` §1）；代码现状：gap 仅当日 09:25–15:00 盘中过滤，收盘只出结构候选、JSON 不写 gap（`run_all.py:5155-5167`、lessons #85）。

---

> **2026-12-21 P1 字段统一**：上表「输出」列已同步：11 策略市值统一流通市值（`mv_basis:"float"`）；`lb` 仅连板数；s7/s11 量比 `vol_ratio`；s8/s9 成交额比 `amount_ratio`；s9/s11 换手 `to`（s1/s3/s5/s7/s9/s11 来源东财池 `hs`，s2/s4/s6 输出行不含 `to`，T+1 闸门/打分兜底读腾讯 f38，s10 无换手；前端与 `apply_t1_risk` 保留 legacy `hs` fallback）；前端 `score=null` 显示 `—`、`undefined` 不渲染 score 块；运行异常写 JSON `runtime_issues`。

## 6. 策略清单（s1~s11）

**注册表**：`strategy_manifest.json`（version `v3.3`）。`order` = 1..11；`front.order` = 看板展示顺序；`console_order` = 控制台打印顺序（`s1,s3,s5,s2,s4,s6,s7,s8,s9,s10,s11`）。

**停推·观察（2026-12-17 业务批准；全部 11 策略）**：manifest 全部 11 策略 `push:false` + `push_status:"observe"` + `positioning:"观察 · 不占仓位"`，`PUSH_KEYS=[]`（`run_all.py:51`），看板仍照常出票；未设置 `BANBAN_WEBHOOK` 静默跳过（`run_all.py:5645`），观察模式下即使设置也不推送（`run_all.py:59-64`、`:5649-5651`）。依据 250 日合法 T+1 回测（`backtest_out/hb_20251208_20261218.md`，20251208~20261218，D+1 开盘买、D+2 收盘卖、扣 0.3%，`fill_check=PASS`，合成同日同票去重 n=8099 / -0.72% / 40.8% / 7/7 净负）；此前「s1/s5/s7/s9/s10 停推、s3/s8 仍推」的说法已被全覆盖。策略逻辑、门槛、归档全部不动，卡片标「观察 · 不占仓位」。回归 `tests/test_push_policy.py`。

| # | short / JSON key | 名称 | 硬门槛（代码锚点） | 输出 | hold | shadow / push |
|---|---|---|---|---|---|---|
| ① | `s1` / `s1_chase_next_day` | 竞价追板 | 主板；炸≤2；连板≤3；封板 10:00~14:40；换手≥5%；成交≥1亿；非「炸0+首板+换手<8」；双红旗≥2 剔除；`score≥50`（`score<50` 拦在 `run_all.py:2556`，函数 `2515-2567`）；另在 `run()` 用腾讯 gap 2~7 二次过滤（仅当日 09:25–15:00 盘中，`run_all.py:5155-5167`） | `code/name/seal_min/zb/lb/to/mv/mv_basis(float)/amt/score/reasons` | 1 | 观察 · 不占仓位（不 push；T+1 负期望） |
| ② | `s2` / `s2_intraday_predict` | 盘中 0~5% 预判 | 主板；今日 pct 0~5；弱 6 信号命中 ≥4（hit6<4 拦在 `run_all.py:2689`，函数 `2651-2719`） | `pct/buy_power/gap_up/vol_yi/mv/mv_basis(float)/hit6/weak/score/reasons` | 1 | 观察 · 不占仓位（不 push） |
| ③ | `s3` / `s3_eod_buy` | 尾盘选票·次日开盘买 | 主板；封板 <14:00 且 ≥9:55（`run_all.py:2577-2578`）；流通 mv≤100 亿；`score≥50`（`:2589`）；换手 6~20% **仅加分**（函数 `2572-2599`）；**无换手硬门槛** | `code/name/seal_min/zb/lb/to/mv/mv_basis(float)/amt/score/reasons` | 3 | 观察 · 不占仓位（不 push） |
| ④ | `s4` / `s4_eod_predict_next` | 尾盘 0~5% 预判 | 主板；pct 0~5；未封过（`sealed`/`touched_high` 均排除 `run_all.py:2744`）；弱 8 信号命中 ≥5（hit<5 拦在 `:2757`，函数 `2724-2781`） | `pct/vol_yi/mv/mv_basis(float)/hit/weak/score/reasons` | 3 | 观察 · 不占仓位（不 push） |
| ⑤ | `s5` / `s5_two_board_relay` | 2 板接力 | 主板；连板=2；炸 1~2 次；换手≥8%；封板≤10:30（`run_all.py:2609-2613`）；流通 mv≤100 亿（函数 `2604-2634`）；**无 score** | `code/name/seal_min/zb/lb/to/mv/mv_basis(float)/amt` | 1 | 观察 · 不占仓位（不 push；T+1 负期望） |
| ⑥ | `s6` / `s6_dragon_pullback` | 龙回头 | D-1 涨停池；今日 pct≤0（`run_all.py:2799`）；振幅≤12%（`:2801`）；函数内无缩量/市值门槛（输入池已 ltsz≤100 亿）（函数 `2786-2824`）；score 仅展示 | `pct/vol_yi/lb/mv/mv_basis(float)/score/reasons` | 5 | 观察 · 不占仓位（不 push） |
| ⑦ | `s7` / `s7_charge_alert` | 冲板预警 | QSPool；主板非 ST；7%≤涨幅<9.5%；未封板；流通 mv≤100 亿；换手≥4%；成交≥1 亿；`score≥55`（`run_all.py:588`）；top5（`:601`，函数 `534-601`） | `pct/to/gap/vol_ratio(量比 f49)/mv/mv_basis(float)/amt/score/reasons` | 1 | 观察 · 不占仓位（不 push；归档不存预警价/涨幅/换手/成交额，无法回测）；前端只展示后端名单（P0-3） |
| ⑧ | `s8` / `s8_prev_day_setup` | T-1 埋伏 | 四形态 A/B/C/D 至少 1 个；`score≥45`（`run_all.py:737`）；mv≤100 亿；剔除今日已涨≥9%；top8（`:752`，函数 `608-752`） | `pct/mv/mv_basis(float)/flag/score/reasons/amount_ratio` | 3 | 观察 · 不占仓位（不 push） |
| ⑨ | `s9` / `s_weak_turn` | 弱转强精选 | (D-1 涨停 ∪ D-1 涨≥3%) ∩ 今日 QSPool -5~+5%；主板；今日未封过；换手≥3%；ltsz≤100 亿；top5（`weak_turn.py:15-184`） | `pct/d1_pct/to/mv/mv_basis(float)/score/reasons/hybk/amount_ratio` | 3 | 观察 · 不占仓位（不 push；T+1 负期望） |
| ⑩ | `s10` / `s10_dragon_tiger` | 龙虎榜异动 | 上榜；主板；腾讯流通市值≤100 亿（`float_mv`=f44，`run_all.py:950`）；不强制 ∩ ZT/QS；净买/买占比≥60%/触板放量仅加分；无 score 门槛；top5（函数 `928-996`） | `code/name/score/pct/mv/mv_basis(float)/reasons/lhb*/lhb_net_buy` | 3 | 观察 · 不占仓位（不 push；T+1 负期望） |
| ⑪ | `s11` / `s11_pre_ambush` | 提前埋伏（影子） | QSPool；主板非 ST；1%≤pct≤9.5%；未封板；换手≥5%；成交≥1 亿；板块热榜共振；`zttj.ct=0`（缺失剔除）；让位 s8/s9；腾讯流通市值≤100 亿（`float_mv`=f44，`:1168`）；top6（函数 `1080-1226`；P0 `1175-1176`、plan 组装 `1206-1207`） | 上述(`to/vol_ratio/mv_basis(float)`) + `plan{p,p0_date,ladder_version,levels,size_pct,stops,tp_pct,skipped}` | 3 | **shadow ✅ / 不 push**（观察 · 不占仓位） |

**评分口径**：s5 不输出 score；s2/s4/s6 的 score 仅展示；s1/s3/s7/s8 的 score 参与硬门槛；s9/s10/s11 无 score 门槛但参与排序与 top N（各函数注释与 §6 表一致）。

### 6.1 250 日回测胜率（唯一可引用口径：合法 T+1）

> **口径（2026-12-17 起）**：合法 T+1（D+1 开盘买、D+2 收盘卖，双边 0.3% 已扣）；旧当日回转数字作废。

来源：`docs/口径-gap与胜率归因.md` §2.2；历史快照产物 `backtest_out/hb_20251205_20261217.md`；命令 `python3 backtest_history.py --start 20251205 --end 20261217 --source ths`。

> **已被 P0-1 取代（2026-12-20）**：对外数字一律以 `backtest_out/hb_20251208_20261218.md` 为准
> （250 日 20251208~20261218、`fill_check=PASS`、合成同日同票去重 n=8099 / −0.72% / 40.8% / 7-of-7 净负；报告同名 JSON 被 `.gitignore` 忽略、不入库，复算前先按同名命令重跑生成）；
> 下表是 12-17 旧报告的历史快照，只作对照，不得再引用为当前口径。

| 策略 | 样本区间 | 入场 → 出场 | 信号数 | n | 胜率 | 均值 | 盈亏比 | 备注 |
|---|---|---|---|---|---|---|---|---|
| s1 | 20251205~20261217 | D+1 开盘 → D+2 收盘 | 161 | 156 | **37.2%** | -1.01% | 0.70 | 回测 gap 按 D+1 入场日算；实盘 s1 仍用 D0 gap |
| s3 | 同上 | D+1 开盘 → D+2 收盘 | 2939 | 2926 | **42.2%** | -0.62% | 0.79 | 旧入场=D 收盘=封板涨停价（56.5%/1.79）已作废 |
| s5 | 同上 | D+1 开盘 → D+2 收盘 | 460 | 460 | **48.3%** | +0.08% | 1.02 | 中位 -0.55%、P10 -10.41%，左尾重，不构成 edge；无 score 门槛 |
| s6 | 同上 | **D 收盘** → D+1 收盘 | 3660 | 3651 | **39.0%** | -0.78% | 0.64 | 入场是 D 收盘，D+1 收盘即最早可卖 |
| s8 | 同上（QS 形态仅近 15 日） | D+1 开盘 → D+2 收盘 | 1726 | 1710 | **42.6%** | -0.35% | 0.89 | 形态分依赖派生字段，跨源会漂 |
| s9 | **20261127~20261217（15 个交易日）** | D+1 开盘 → D+2 收盘 | 70 | 62 | **33.9%** | -1.84% | 0.52 | QS 池只回溯约 15 日；旧同日回转 51.5% 作废 |
| s10 | 20251205~20261217 | D+1 开盘 → D+2 收盘 | 1250 | 1239 | **46.3%** | -0.51% | 0.87 | 2026-12-21 P1 起线上/回放均已统一流通市值（此前回测流通 vs 线上总市值不可比，已消除） |
| s2 / s4 / s7 | — | — | — | — | **未回测** | — | — | 盘中/实时策略无收盘快照，`backtest_history.py` `EXCLUDED` |
| s11 | — | — | — | — | **影子观察** | — | — | 不参与权重与仓位；无回测样本 |

> 合成组合（7 策略、同日同票去重、等权、扣 0.3%）：n=10,204、胜率 41.8%、均值 -0.60%、中位 -1.13%、P10 -8.36%、跌破 -7% 13.8%、跌停 4.6%。日度等权满仓模拟（未叠加情绪闸门）：日均 -0.644%、日胜率 36.0%、MDD 81.5%。
> 共性限制：replay **未叠加情绪闸门**、**未叠加三层记忆权重截断**；`n<10` 只给胜率不给均盈/均亏/盈亏比。当前合格归档 5 份（含降级口径 2026-12-19 1 份）、已回填 85/123 条候选（2026-12-21 归档 38 只尚未回填），`strategy_weights.json` 仅 1~5 样本的收缩权重，win_rate 不可引用。

### 6.2 已作废 / 不可引用的结论

| 结论 | 作废原因 | 证据 |
|---|---|---|
| s1 `43.3% / 0.53 / n=30` | 修复前错用 D 日 gap；现为 D+1 入场日 gap | `docs/口径-gap与胜率归因.md` §2.3 |
| s10 `39.7%` | 同日回转（D+1 买 D+1 卖）旧快照；合法 T+1 为 43.9%/-0.78%/n=1043 | `backtest_out/hb_20251208_20261218.md` §3；`docs/口径-gap与胜率归因.md` §2.3 |
| 所有「D+1 开盘买 → D+1 收盘卖」数字（s1 44.2%、s5 41.3%、s8 46.3%、s10 41.4%、s9 51.5%、合成 41.7%/−0.41%） | 当天回转，A 股 T+1 不可执行；2026-12-17 起作废，只保留 `--legacy-d1-exit` 内部调试 | `docs/口径-gap与胜率归因.md` §2.3、`docs/文档漂移台账.md` #38 |
| `strategy_weights.json` 的 `win_rate` | 旧档遗留、samples 1~5，权重已按样本量收缩（`weight_source:"shrunk"`） | `backtest.py:679-691` |
| lessons #24「QSPool 不含绿盘深跌票」 | 被 #48 实测推翻：QS 已覆盖 -10.01%~+20.06% | `memory/lessons.md:336`、`:602` |
| lessons #42 的胜率排名/分数 | 定性排序，明确“不给任何胜率/评分数字”，不作设计依据 | `memory/lessons.md:526-542` |
| `tests/README.md`「10 个已知失败 / Ran 43 tests」 | 与当前套件规模不符（现 695 项：690 passed + 5 skipped，0 failed） | `tests/README.md` 当前基线；§10 实测 |
| INDEX「s9 冰点截断 top2」「s11 冰点不截断」 | `4540ec2` 起冰点期**所有策略（含影子）清空**；旧版 INDEX 三处说法已修（2026-12-17），此处只留作历史（现 11 个策略行统一「冰点清空；其余仅展示·策略全出（待验证）」，s11 行含「影子不占仓位」，`INDEX.md:139` 明示冰点一致清空） | `INDEX.md:110-120`、`:139`、`:210` vs `run_all.py:5288-5293` |
| 强势妖股 Top6 相关结论/字段 | 2026-12-17 下线（几乎全是当日涨停票、买不到） | `INDEX.md:156`；`tests/test_hot_boards.py:464-465`、`:532-533` |

---

## 7. 情绪与仓位

### 7.1 v2 全市场口径（当前唯一口径）

```text
rate = (A + B) / (C + B) × 100
A = 涨停池内 zbc > 0 的只数        （zbc_count）
B = 炸板池与涨停池按 code 去重后的新增只数（zb_new_count）
C = 涨停池只数                      （total）
```

- 分子分母**都不做主板/ST 过滤**（全市场）；最高连板只取主板非 ST（`run_all.py:2144-2151`）。
- 代码：`analyze_sentiment()` `run_all.py:2084-2179`（公式在 `2140-2141`）；`classify_phase()` `run_all.py:2036-2050`。
- 口径常量：`PHASE_VERSION='v2-fullmarket'`、`RATE_CALIBER='full_market'`（`run_all.py:258-259`）。
- 降级兜底下限 `RATE_FLOOR_DEGRADED=72.0`（`run_all.py:240`）：炸板率取不到时不得低于 72%，与上次值取 max。

### 7.2 五档阈值与仓位

| 阶段 | 判定（`classify_phase`） | 总仓目标（phase 展示值） | 策略输出（方案 C，2026-12-21） |
|---|---|---|---|
| ❄️ 冰点/退潮 | rate≥72 **或** 最高板≤1（字段缺失不触发后者） | **0%** | **清空全部 11 策略（0 只）**（`run_all.py:5288-5293`） |
| ⚡ 分歧期 | 67 ≤ rate < 72 | **15%** | 仅展示 · 策略全出（待验证） |
| 📊 震荡期 | 61 ≤ rate < 67 | **20%** | 仅展示 · 策略全出（待验证） |
| 🌱 回暖期 | rate<61 且 最高板<7 | **20%**（shadow 25） | 仅展示 · 策略全出（待验证） |
| 🔥 主升期 | rate<61 且 最高板≥7 | **20%**（shadow 30） | 仅展示 · 策略全出（待验证） |

> **方案 C（2026-12-21）**：不改运行逻辑、不实现 phase→策略 allowlist；除冰点清空外策略全出，`RULES['情绪闸门']`/`advice` 文案统一为「仅展示 · 策略全出（待验证）」。以后启用 phase 差异化需先回测验证。

- 规则源：`RULES['情绪仓位']` / `RULES['情绪仓位影子']` / `RULES['情绪闸门']`（`run_all.py:98-104`、`:105-108`、`:186-192`）；启动断言 `assert_rules_ready()` 强制 20/20 与 shadow 25/30（`run_all.py:306-339`，断言在 `316-318`）。
- **观察模式（2026-12-17 起）**：本表仓位仅为 phase 展示值（`pos_phase_target`），实际不可执行：`executable=false`、`total_pos_pct=0`（见 §7.3）。
- 阈值重标原因：东财池只能回溯约 15 日，无法做 60 日标定；只换口径不改阈值会让约 93% 交易日被判冰点（lessons #57）。

### 7.3 仓位计算（`_calc_position()` `run_all.py:2942-3006`，观察模式）

> 2026-12-17 起全部策略 `push:false` + `observe`：`_calc_position()` 仍按 phase 计算展示目标（`pos_phase_target` / `pos_target_shadow`），但固定输出 `trading_status=observe_only`（`OBSERVE_STATUS` `run_all.py:59`）、`executable=false`、`observe_reason`（`:60`）、`total_pos_pct=0`、`max_new_pos_pct=0`、`per_stock_pct=0`、`max_stocks=0`、`active_strategies=[]`（`run_all.py:2989-3006`）。

| 项 | 规则 | 代码 |
|---|---|---|
| 展示目标 | `POS_BY_PHASE[phase]`（0/15/20/20/20）与 `POS_SHADOW`（20/25/30）只进 `pos_phase_target` / `pos_shadow` / `pos_target_shadow` | `run_all.py:98-108`、`:2962-2964` |
| 可执行输出 | 恒 0：`total_pos_pct`/`max_new_pos_pct`/`per_stock_pct`/`max_stocks`=0，`active_strategies=[]`，`executable=false`，`trading_status=observe_only` | `run_all.py:2989-3006` |
| 口径常量 | 单票≤6% / 总仓≤30% / 单日新开≤18% 仍保留于注释与常量（`POS_BY_PHASE`/`POS_SHADOW`/`MAX_NEW_POS_PCT`） | `run_all.py:71`、`:202-204` |
| 熔断计算 | 连亏熔断（`history/` 最近 2 天已回填 s1/s3/s5 `d1_gain` 全负 → 目标 0）仍在函数内计算，但结果只影响展示 | `run_all.py:2907-2939`、`:2969-2986` |
| 回写 | `run()` 把返回的 `trading_status`/`trading_status_note`/`executable`/`position_pct`/`position_phase_target` 写进 `sentiment`（`run_all.py:5320-5324`），并调用 `attach_suggest_pos`（`:5326`） | `run_all.py:5320-5326` |

输出字段：`total_pos_pct`、`max_new_pos_pct`（同义 `daily_new_pos_pct`）、`per_stock_pct`、`max_stocks`、`active_strategies`、`fused`、`fused_basis`、`pos_phase_target`、`pos_shadow`、`pos_target_shadow`（`run_all.py:2989-3006`）。

### 7.4 三层记忆权重与冰点铁律

- 权重来源：`strategy_weights.json`（`backtest.py --weight` 产出，结构 `{short: {phase: {hold: {win_rate, weight, samples}}}}`）。
- 权重收缩/截断/熔断（`WEIGHT_MIN_SAMPLES=30`，`run_all.py:244`）：`backtest.py:679-691` 产出收缩权重 `0.5+(胜率²−0.5)×min(1,n/30)`（`weight_source:"shrunk"`）；某持有期样本 ≥30 且胜率 0% → 该策略清零（`run_all.py:5277-5279`）；`w=0` → top1、`w<0.3` → top2（`run_all.py:5281-5286`）；shadow 跳过（`run_all.py:5268`）。
- 冰点清空（`run_all.py:5288-5293`）：`strategies_on is False` 时对 mapping 中**全部 11 个策略** `lst.clear()`，包括 s11；注释与打印已按代码改为「11 个短码，含影子」（lessons #64）。
- 前端再兜一层：`pages/index.html:759-761`。

---

## 8. 前端（`pages/index.html`，单文件 1467 行）

### 8.1 结构

| 区块 | 行 | 说明 |
|---|---|---|
| `<head>` 缓存三标签 | 6-8 | `Cache-Control/Pragma/Expires`；静态站防 CDN/浏览器缓存（lessons #55） |
| 头部 + 刷新按钮 | 221-230 | 按钮 228-229 → `refreshSnapshot()`；`refresh_msg` 226 |
| legend 图例 | 232 | `renderLegend()` 340 |
| 观察期横幅 | 235-238 | 静态 HTML 常驻（`observe_banner`） |
| 情绪横幅 | 240-244 | `renderAll()` 687-810 填 `bPhase/bAdvice/bStats` |
| 大盘指数条 | 247 | `renderEnv()` 1183-1235（仅 localhost 有数据） |
| 交叉校验条 | 250 | `renderCrossCheck()` 1240-1263 |
| 冷启动/预加载提示 | 252 | `cold_note`；显示逻辑 785 |
| 板块 | 254 | `renderSector()` 1265-1323，`observation_only` 时标 ❄️ 观察 |
| 妖股榜（一张表） | 256 | `renderBoards()` 1069-1104，全市场主板多头刚启动 Top5 |
| T+1 闸门横幅 | 258 | `renderT1Risk()` 1109-1129 |
| 融合/合成仓 | 260 | `renderFusion()` 929-960（观察模式下仅展示） |
| 今日可买清单 | 262 | `renderPicks()` 964-1020 |
| 明日作战计划 | 264 | `renderTomorrow()` 1022-1067 |
| 11 策略卡 | 266 | `STRATS` 292-304 → `STRATS.map` 758-780 → `renderRow()` 545-641 |
| 回测结论 | 269-279 | 固定 250 日文字说明 |
| 脚本 | 287-1465 | 全部逻辑内联，无框架、无构建 |

### 8.2 JSON 驱动与刷新语义（最容易误解）

| 触发 | 频率 | 刷什么 | 行 |
|---|---|---|---|
| `loadStatic()` | **300s** | 整个 dashboard：`/api/dashboard`（仅 localhost）或静态 `run_all_result.json`，含情绪/板块/妖股榜/11 卡（**含 s7 后端名单**） | 1463（interval）、1377-1446（函数） |
| `renderStatusBar()` | 30s | 只重写状态条（数据源徽章 + 轻量/完整刷新时间） | 1464（interval）、1337-1365（函数） |
| 「刷新快照」按钮 | 手动 | `refreshSnapshot()` → `loadStatic(true)`：重新 fetch dashboard/静态 JSON 并重渲染；状态条显示“已重新读取静态快照/后端取数” | 228-229、1438-1444、1448-1457 |

结论：**页面没有 60 秒级的策略自算刷新**（P0-3 已删 s7 的 `fetchLive7`/`calcCharge` JSONP 自算）；11 个策略名单全部跟随 `loadStatic()` 快照，靠重跑 `run_all.py` / `start.sh` 或 Flask `full_refresh` 才变。

### 8.3 local 与 static 两种模式

| 模式 | 判定 | 数据来源 | 差异 |
|---|---|---|---|
| local | `location.hostname` 是 `localhost`/`127.0.0.1`（`IS_LOCAL` 1370） | `fetch('/api/dashboard')`（1387），3s `AbortController` 超时（1385-1388） | 有 `datasources` 徽章、大盘指数条、轻量/完整刷新时间 |
| static | 其它域名（线上 traesite） | `fetch('./run_all_result.json')`（1406） | **没有指数条**（`sinaIdx` 为空）；数据源徽章退回 `data_freshness`（1350-1358）；刷新时间不显示 |

本地后端挂掉会自动回退静态 JSON（1377-1416：catch 1400，改 fetch 静态 1406，再失败 1410-1415 显示错误）；线上访问不到 `localhost:5055`，永远走静态分支。

### 8.4 妖股榜渲染（`renderBoards()` 1069-1104）

- 只剩一张表：`bull_start_top5`（全市场主板 · 多头刚启动 Top5）；漏斗为涨停三判剔除 → 涨幅 0~9.5% → 换手≥3% → 成交≥1.5 亿 → 总市值 15~100 亿 → 量比≥1.5 → 多头刚启动 → 防追高 → 首次启动（详见 `docs/SPEC-全市场主板-多头刚启动榜.md`）。
- 22 列表头（`hbTable` 836-887，注释 837）、横向滚动；`null` 显示 `—`（`hbNum` 816-821），不当 0。
- 降级不静默：`hbDegradeNotes()` 889-926 汇总「资金流缺失 / flow_degraded>50% / 日K不可用 / 日K不足26根 / 总市值缺失 / 量比缺失 / universe_unavailable / scan_failed」，逐行也有标签（858-861：资金流缺失、日K不足）。
- `meta.zt_excluded_codes` 是“因涨停/封板被剔除”的代码清单（后端三判 `run_all.py:1780-1803`：`p_gte_ztp`（池内 `p>=ztp` 或腾讯 `price>=limit_up`）、`sealed`、`in_ztpool`，命中后 join 写 `zt_excluded`；meta `:1896-1914`）；前端 1088-1090 显示剔除数，不渲染成行，只在诊断时看。
- 老快照没有 `hot_boards.session` 且表空 → 整块隐藏（1073-1077）。

### 8.5 已有防御写法（改前端时别删）

- `Array.isArray(it.reasons)` + 字符串兼容（573）。
- `asNum()` 只接受有限数字（649）。
- `renderBoards` / `renderStatusBar` 先判空节点再赋值（1071、1339）。
- `renderRow` 对 s7/s11 不套「N 板」标签，因为 `lb` 是量比不是连板数（583-586）。
- `cstNow/cstDateStr/cstIsTrading` 用 UTC+8 手工换算（391-400），不依赖本机时区。
- 冰点期前端二次清空（759-761）。

---

## 9. 服务端与部署

### 9.1 `server.py` 定时刷新的实际作用范围

| 函数 | 触发 | 更新什么 | 不做什么 |
|---|---|---|---|
| `full_refresh()` 369-400 | 启动一次；每天 15:05 后首次；`POST /api/run` | `subprocess` 跑 `run_all.py`（180s 超时）→ 读根 JSON → `_MEM['result']` | **不归档、不复制 `pages/`、不部署** |
| `light_refresh()` 333-367 | 启动一次；交易时段每 5 分钟；`POST /api/refresh-light` | ZT/QS 池、腾讯前 20 只、新浪指数、数据源健康、时间戳 | **不重算 `phase`/炸板率/最高板**（情绪唯一来源是 full_refresh） |
| `refresh_loop()` 402-428 | 后台 daemon 线程 | 每 30s 检查：盘中 5min 轻量；跨日 15:05 完整 | 周末 `_is_trading_now()` 返回 False |

- `/api/dashboard`（`server.py:521-569`，def 523）：聚合 `result` / `realtime` / `datasources` / `ztpool_count` / `qspool_count` / `phase` / `blow_up_rate` / `blow_up_rate_pool` / `rate_caliber` / `max_lb` / `degraded` / `degraded_reason` / `light_refreshed_at` / `full_refreshed_at` / `preloaded*` / `served_at`；超过 60s 未轻量刷新会在后台线程补一次（529-535）；非交易时段阈值 600s。
- 冷启动 `preload_result()` 282-318（调用 318）：读根 JSON 进内存，置 `preloaded=true`；`full_refresh` 成功后置 false。
- `check_data_sources()` 200-250：新浪探测 0 重试/3s（204-206）、`probe_github_history()`（211）。
- `light_refresh()` 333-367：新浪探测 0 重试/4s（341）。
- `/api/ztpool` 485-495：491 只请求一次 `fetch_eastmoney_pool()`，`count`/`data` 复用同一份 row（重复请求已修）。
- `_MEM` + `_LOCK`（268、277，`RLock`）：`refresh_loop/api_run` 持锁时还会调内部再取锁的函数，普通 Lock 会自死锁。
- 端口：`BANBAN_PORT`，默认 5055（575）。
- 静态文件：`app = Flask(..., static_folder=pages, static_url_path='/static')`（22），`/` 和 `/<path>` 都从 `pages/` 发（434-441）。

### 9.2 `start.sh` 逐步（267 行）

| 行 | 步骤 | 失败行为 |
|---|---|---|
| 3-7 | 用法注释：`bash start.sh` / `--intraday` / `--no-deploy` | — |
| 9-11 | `set -e`；`cd "$(dirname "$0")"` | `cd` 失败即退出 |
| 13-27 | `MODE="full"`/`NO_DEPLOY=0`；只认位置参数 `--intraday`/`--no-deploy`；未知参数打印用法后 `exit 2`（24） | 未知参数硬失败 |
| 29-37 | 按模式打印横幅 | — |
| 40-45 | `python3 run_all.py`（43） | 非 0 → 退出 |
| 47-50 | `python3 tools/cross_check.py audit --write`（`\|\| true` 旁路自检，只报不拦） | 不阻断 |
| 52-62 | 新鲜度闸门：JSON `date` != 今天 / `status`、`data_freshness` 非 ok → `exit 1` | 硬失败 |
| 64-95 | **仅 full**：`--archive`（70）、`--backfill`（74）、`--stats`（79）、`--weight`（85）、`equity_from_history.py`（92，只报不拦） | 任一步非 0 → 退出 |
| 96-117 | 从 manifest 派生摘要（解析失败 114-115 `exit 1`） | manifest 缺失/解析失败 → `exit 1` |
| 118-138 | 打印情绪/各策略条数 | — |
| 141-146 | `cp run_all_result.json pages/`（142）、`cp strategy_manifest.json pages/`（144）、组装 `/tmp/banban-deploy/public/`（145-146） | `pages/` 副本 gitignore |
| 148-151 | 页面自检 1：无 `"cd">6位数字<` 硬编码股票行 | 命中 → `exit 1` |
| 153-176 | 页面自检 2：`STRATS` 顺序 == manifest `front.order` | 不一致 → `exit 1` |
| 177-181 | 页面自检 3：`python3 tools/validate_result.py`（JSON 契约） | 第一处错误 → `exit 1` |
| 184 | `SITE_ID="${BANBAN_SITE_ID:-37sihyg4rk70doe18cu}"` | — |
| 186-250 | `--no-deploy` 跳过部署（186-188）；部署 CLI 三级解析：`CLI_BUILTIN`（189）、`CLI_SHARED`（190）、env/builtin/shared（191-200）；写 `/tmp/exec_cfg.json`（203，必须是文件，不能进程替换）；调用 CLI 并校验 `"ok":true`（207-216） | 都无 → `CLI=""`；失败进入 240-249 |
| 237-239 | 部署成功 → 打印 `✅ 部署成功` | — |
| 240-249 | full/--intraday 部署失败 → 打印 `❌ 部署失败：<原因>` + 日志尾部并 `exit 1` | 硬失败（不再吞错） |
| 252-267 | 回显模式/线上地址/结果/手册/教训（路径用 `$(pwd)`，已无写死） | — |

### 9.3 站点 ID、环境变量、部署 CLI

| 项 | 值 / 解析顺序 | 锚点 |
|---|---|---|
| Site ID | 默认 `37sihyg4rk70doe18cu`；`BANBAN_SITE_ID` 覆盖 | `start.sh:184` |
| 部署 CLI | ① `BANBAN_DEPLOY_CLI` ② builtin `/data/user/plugins/trae-remote-official/deployment/0.0.58/skills/deployment/scripts/trae-deploy` ③ shared `/trae/shared/agv2_76509a2ee9a212b8fcd11224db7cff728708c19c/consolidate/deploy-plugin/0.0.58/skills/deployment/scripts/trae-deploy` | `start.sh:189-200` |
| 本沙箱实际 | builtin **不存在**；shared **存在** → 部署来源会是 `shared`（本次未运行部署） | `ls` 实测 |
| Flask 端口 | `BANBAN_PORT`，默认 5055 | `server.py:575` |
| Webhook | `BANBAN_WEBHOOK` 或 `WEBHOOK_URL`；未设静默跳过 | `run_all.py:5645` |
| 执行配置 | 必须先写 `/tmp/exec_cfg.json` | `start.sh:203`、`INDEX.md:554` |

---

## 10. 验证与 CI

### 10.1 pytest 基线（本次现跑，2026-12-21，合并队列后）

```text
$ BANBAN_SKIP_FRESHNESS=1 python3 -m pytest -q
690 passed, 5 skipped, 4 subtests passed in 9.43s
```

**main 当前是绿的**，GitHub Actions 在 `513a7fc` 上的运行结论为 `success`（run 50830876345）；`3509891` 的文档基线更新已合入 main。当前套件 58 个 `test_*.py`、共 **695 项**（690 passed + 5 skipped，0 failed）+ 4 个 subtests，整套约 9 秒：主套件离线，`tests/test_start_modes.py` 用桩跑 `start.sh` 模式分支。CI 在 pytest 之前还会跑 `python3 tools/check_doc_numbers.py`（失败即红）。

CI 配置：`.github/workflows/tests.yml` 在 push/PR 上跑：Python 3.11（17 行）、`BANBAN_SKIP_FRESHNESS=1`（12 行）、`python3 tools/check_doc_numbers.py`（20-21 行）、`tools/review_stats.py`（22-25 行）、`python3 -m pytest -q`（26-27 行）。本地不设该变量，所以 `test_result_json_date_is_today` 会真实检查根 JSON 的日期。

### 10.2 闸门清单

| 闸门 | 命令 | 通过标准 |
|---|---|---|
| 策略引擎 | `python3 run_all.py` | exit 0；打印 11 策略与情绪 |
| 一键 + 部署 | `bash start.sh` | exit 0（部署成功）；JSON `date`=今天；页面双自检过；部署失败/CLI 缺失 exit 1（`--no-deploy` 跳过） |
| 新鲜度 | `start.sh:52-62` | `date` == `date +%Y%m%d`（CI 用环境变量关闭） |
| 页面硬编码 | `start.sh:148-151` | 无 `"cd">6位数字<` |
| 页面顺序 | `start.sh:153-176` | `STRATS` key 顺序 == manifest `front.order` |
| 注册表 | `python3 run_all.py --check-registry` | **14/14 一致，exit 0**（本次实测） |
| 后端 | `bash start_flask.sh` + `curl -s localhost:5055/api/dashboard` | 返回含 `"phase"`；`phase` == JSON `sentiment.phase` |
| 前端 | 浏览器打开并看控制台 | 无 JS 报错；冰点/空表/降级提示正确 |
| 回归 | `BANBAN_SKIP_FRESHNESS=1 python3 -m pytest -q` | 690 passed / 5 skipped / 0 failed（约 9s）|
| JSON 契约 | `python3 tools/validate_result.py` | exit 0；部署前由 `start.sh:177-181` 自动执行 |
| 文档数字 | `python3 tools/check_doc_numbers.py` | exit 0；CI 在 pytest 前执行 |
| CI | GitHub Actions `tests.yml` | PR 上 `pytest -q` 绿 |

### 10.3 常见失败与处理

| 现象 | 根因 | 处理 |
|---|---|---|
| `❌ 数据日期是 X, 不是今天` | 系统日期/时区错，或跑的是旧 JSON | 校时；重跑 `run_all.py`；不要改断言或跳过闸门 |
| `❌ 部署失败：<原因>` | CLI 缺失或接口报错（如 deploy target not found） | 设 `BANBAN_DEPLOY_CLI` / 核对站点 ID；只想出 JSON 不上线用 `bash start.sh --no-deploy`（exit 0） |
| s1 全部被过滤（`1 → 0`） | 腾讯实时失败/缺 key → `gap_up` 缺省 0 | 查 `http_get` warning 与腾讯可达性；这是“拒绝出票”，不是 bug |
| 情绪为「未知」/`degraded` | ZT 池空、`zbc/lbc` 缺失、ZB qdate 滞后 | 看 `sentiment.degraded_reason`；宁可降级也不放宽 |
| 妖股榜空/不足 5 只 | 并集后逐层漏斗淘汰（封板/市值/成交/涨停基因） | 看控制台漏斗与 `meta.shortfall`、`meta.zt_excluded_codes`；不放宽门槛凑数 |
| `run_all_result.json 结构校验失败` | 顶层字段缺失、策略 key 与 manifest 不符、`code` 非 6 位、`reasons` 非 list、`plan` 价格非正数 | 按 `tools/validate_result.py` 报的第一处字段路径修数据/代码；这是部署硬闸门，不放宽 |
| `pytest` 文档用例红 | lessons 重复编号/条数、PROMPT 版本、skills 清单 | 按 diff 修文档，不放宽断言 |
| Flask 起不来 | 没装 Flask / 5055 占用 | `bash start_flask.sh` 会自动 pip；`cat flask.log` |
| `--weight` 不覆盖权重 | 无合格回填样本 | 等持有期满 5 日；先 `--backfill` |

---

## 11. 文档体系与事实源优先级

### 11.1 各文档作用

| 文档 | 行数 | 作用 | 什么时候必须改 |
|---|---|---|---|
| `INDEX.md` | 567 行 | 事实上的 README：闸门、策略表、数据源坑、部署、回测 | 策略数/字段/闸门/部署方式变化；但它有过期数字（§12），引用前现算 |
| `INDEX_MAP_V2.md` | 287 行 | 速查索引（入口/代码/数据源/策略/测试/lessons 主题） | 与 INDEX 同步；不复述细节 |
| `agents/PROMPT.md` | 158 行 | Agent 行为手册（铁律/情绪/11 策略） | 策略口径变化、启动语义变化（如部署不 exit 1） |
| `memory/lessons.md` | 1907 行 | 89 条有效教训（编号 #1–#94；#24 作废；#52 拆 A/B） | 每次踩坑追加；同题以编号大的为准 |
| `docs/口径-gap与胜率归因.md` | 243 行 | **gap/胜率专题唯一来源**：公式、等价性、逐策略 n/胜率、作废数字；§2.2 已按 2026-12-21 新报告 `hb_20251208_20261218.md` 更新 | 胜率或 gap 口径变化 |
| `docs/口径-P1统一-20261221.md` | 62 行 | **P1 口径统一记录**：流通市值统一、字段命名、换手来源、`runtime_issues`、`score=null`、情绪闸门方案 C | 改字段口径/文案前先读 |
| `docs/风险口径与现状-20261221.md` | 224 行 | **风险口径现状核对**：止损三套并存、下行收益口径、仓位上限冲突、真实持仓现状与落地边界（`risk_metrics.py` / `tools/holdings_risk.py`） | 改风控口径/止损/仓位前先读 |
| `docs/策略改造方案-20261221.md` | 478 行 | **策略改造方案（已合并）**：高开 >7% 闸门扩至 s3/s5/s8/s9/s10 且默认开启、`_horizon_plan` 目标/持有期自洽+止损 clamp(1.5×ATR,4,7)+单票 ≤6%、同花顺 `fbt` 固定 UTC+8；含 P0/P1/P2 清单（P1-8 影子台账、P2-2 题材共振、P2-10 左侧深跌缩量）与验收命令 | 改闸门/日清单/时区口径或排期前先读 |
| `docs/附录-钧哥思路评估-20261221.md` | 269 行 | **钧哥思路评估附录**：题材 Top5 均值 −0.488% 仍为负 → 题材共振列 P2-2；回踩 2% 档成交率 62.4% / 成交后 −0.308% → 影子台账 P1-8；§3.4 junge S1 证伪与「左侧深跌缩量」P2-10 小样未过验收 | 评估题材/回踩档位新思路前先读 |
| `docs/借鉴与风控清单-20261221.md` | 171 行 | **借鉴与风控清单**：B 项已有 3 / 部分 9 / 缺失 2，逐条对应代码锚点与落点 | 评估借鉴项/风控缺口时先读 |
| `docs/优点融合方案-20261221.md` | 683 行 | **优点融合方案（建议编号 P2-5~P2-11）**：四来源优点 × 风控红线六层框架、八维逐项评估、书稿全六章评估、junge S1 证伪与 P2-10 小样、P2-11「便宜」× 持有 10/20/60 交易日（价格代理仅诊断）与 §6.3 数据可达性复算清单、AI 量化落地配套 | 评估融合思路/书稿/AI 量化参考清单前先读 |
| `docs/策略设计与回测-20261221.md` | 637 行 | **策略设计与回测（独立交付版）**：s8 Q4 / 左侧深跌缩量 P2-10 / 回踩限价 P1-8 / 选股端 8 过滤 + 组合层 1/3/5 只 × 1~15 天与 horizon_plan 网格；全部未过验收，仅线索 | 评估 s8 Q4/左侧/回踩/组合层新线索前先读 |
| `docs/文档漂移台账.md` | 71 行 | 文档/代码不一致台账（51 行记录，阻断 0；编号 1–50，#26/#29/#34 重号、#31/#35 缺号） | 发现漂移先记账；修掉后追加「已修于 <commit>」不删行 |
| `docs/SPEC-s11-五档埋伏-v4.md` | 474 行 | s11 五档规格 | 改 s11 档位/止损/止盈/撤单 |
| `docs/SPEC-妖股榜合一-多头启动-v1.md` | 97 行 | **妖股榜 M5 口径唯一来源**：B3–B6 阈值 + 启动分权重 + 排序 + 每项「依据等级」（B3/排序=无依据，B4/B5/B6=部分依据） | 改榜单门槛/打分/排序前必读 |
| `docs/SPEC-全市场主板-多头刚启动榜.md` | 257 行 | 妖股榜 v2 数据源/漏斗/JSON/性能规格（M5 起门槛与打分以合一 v1 为准） | 改榜单池/字段/渲染前必读 |
| `docs/SPEC-今日榜单-妖股Top5-Top6.md` | 800 行 | 旧妖股榜规格（顶部已标「被 v2 取代」，仅历史追溯） | 不要再按本文实现 |
| `docs/SPEC-T1-risk-gate-v1.md` | 444 行 | **T+1 风险闸门规格（已落地）**：§1–§9 设计稿 + **§10 实施记录**（个股 15%/15%、极宽松熔断 25%/10%、18/5 与 8/2 不启用、runtime 统计口径、s3 时间窗）；与 #23 的停推观察同源 | 改阈值/字段/闸门前必读 |
| [SKILL.md](SKILL.md) | 10 行 | 入口占位，指向 `INDEX.md` | 不需维护内容 |

### 11.2 事实源优先级

1. **代码**（含 `strategy_manifest.json`；它是策略 key/顺序/hold/push/shadow 的单一来源，`run_all.py:26-51`、`backtest.py:34-41` 都从它派生）。
2. **现行回测报告** `backtest_out/hb_20251208_20261218.md`（对外回测数字以此为准）。
3. `docs/口径-gap与胜率归因.md`（gap/胜率主题高于 INDEX；§2.2 旧数字不作引用）。
4. `INDEX.md`。
5. `agents/PROMPT.md`。
6. `memory/lessons.md` 旧条目（同题取编号大的；#24 已作废；#42 的数字不作依据）。

### 11.3 新增/修改一条规则要改哪几处（12 环 checklist）

lessons #55 原文是“12 环”，实际清单有 13 个落点（最后一项 assert 守护最常被漏）：

1. `run_all.py` 的 `RULES`（`76-194`）
2. 对应 `scan_*` / `strategy*` 函数
3. `run()` 里的调用与变量绑定（`5101-5639`）
4. `print_strategy`（`2844`）
5. `counts`（`5327`）
6. `out` JSON 输出（`5381-5435`、`:5516-5517`）
7. `backtest.py` 的 `STRATEGY_KEYS` / `STRATEGY_FULL`（由 manifest 派生，`backtest.py:34-41`）
8. `start.sh` 摘要 keys/labels（`96-117`）
9. `INDEX.md`
10. `agents/PROMPT.md`
11. `pages/index.html` 的 `STRATS`（`292-307`）
12. `server.py` 数据源健康（`200-250`）
13. `assert_rules_ready()` 守护（`306-339`）

改完用 `python3 run_all.py --check-registry` 机器验证，不靠眼睛。

---

## 12. 已知技术债与漂移台账

台账正文：`docs/文档漂移台账.md`（71 行 / 51 行记录，阻断 0；编号 1–50，#26/#29/#34 重号、#31/#35 缺号）。下面按“最该先修”排序，并补上本次新发现、台账里还没有的项。

| P | 项 | 现状 / 应为 | 锚点 | 影响 |
|---|---|---|---|---|
| P1 | 冰点语义文档漂移 | 已修（2026-12-21 复核）：INDEX 11 个策略行均写「冰点清空；其余仅展示·策略全出（待验证）」（s11 行含「影子不占仓位」），`INDEX.md:139` 明示冰点一致清空并指向 `run_all.py:5288-5293`，`:210` 写「清空全部 11 策略（0 只）」；代码清空全部 11 个策略（含 s11） | `INDEX.md:110-120`、`:139`、`:210` vs `run_all.py:5288-5293` | 已消除；新 lessons #64 |
| P1 | 冰点代码注释/打印自相矛盾 | 已修（2026-12-17）：注释改为「清空范围 = 11 个短码，含影子 s11」，打印改为「11 策略全部清空」；`for short, lst in mapping` 确实清 11 个 | `run_all.py:5288-5293` | 已消除；影子跳过只在权重截断段 `:5268` |
| P2 | INDEX `run_all_result.json` 体积 | 已修（2026-12-17，2026-12-21 实测 242,729 字节 ≈ 237K）：改为 `stat -c %s` 现算值（随每日 JSON 变化）。行数/lessons 条数/策略数由 `tools/check_doc_numbers.py` 守护，KB 不在校验范围 | `INDEX.md:83` | 已消除 |
| P1 | `tests/README.md` 基线 | 已修（2026-12-17）：改为 192 passed / 5 skipped / 197 项、20 个 `test_*.py`；旧 43 用例表标注为历史；2026-12-21 再同步为 58 个 `test_*.py` / 695 项（690 passed + 5 skipped） | `tests/README.md:38-99`、`:104-114` | 已消除 |
| P1 | 漂移台账 #7 自身过期 | 已修（2026-12-17，行号复核于 2026-12-21）：台账第 7 行在 `:18`（旧写 `:17`）；该行保留当时基线，现行基线见 `tests/README.md:104-114` | `docs/文档漂移台账.md:18`（表格第 7 行） | 已消除 |
| P2 | 启动 banner 过期 | 教训号停在 `#77`（当前 lessons 已到 #92）；仍写死 `/workspace/banban-system` | `run_all.py:302-303` | 路径在换检出目录时仍会误导 |
| P2 | `start.sh` 回显路径 | 已消除：`start.sh` 已无写死路径（完成回显用 `$(pwd)`，`start.sh:252-267`）；仍写死的只剩 `run_all.py:302-303` 启动 banner | `start.sh:252-267`、`run_all.py:302-303` | 换检出目录不再提示错 |
| P2 | server 健康探测写死日期 | 已修：改为 `probe_github_history()` 从最近工作日回溯，不写死日期 | `server.py:211` | 已消除 |
| P2 | `/api/ztpool` 重复请求 | 已修（2026-12-21）：`fetch_eastmoney_pool()` 只请求一次，`row` 复用到 `count` 与 `data` | `server.py:485-495`（`:491`） | 已消除 |
| P2 | run() 重复拉 QSPool | 炸板跳水（`run_all.py:5190`）、数据健康（`:5334`）、s7（`:538`）各拉一次；s8（`:639-642`）、s11（`:1105`）也各拉一次 | `run_all.py:5190`、`:5334`、`:538` | 盘中多 2 次请求 |
| P2 | s7 前后端字段不一致 | 已消除（P0-3）：前端 `calcCharge()`/`fetchLive7()`/`STATE.live7` 与 60s 轮询已删，s7 只展示后端 `s7_charge_alert` 名单；`tests/test_s7_single_source.py` 守护 | `tests/test_s7_single_source.py` | 同一列不再有两套来源 |
| P2 | 妖股榜 docstring 过期 | 已修（2026-12-17，PR #19）：docstring 现为「全市场主板 · 多头刚启动单榜」 | `run_all.py:1726` | 已消除 |
| P2 | 快照 JSON 入库 | `run_all_result.json`、`history/*.json` 都被 git 跟踪 | `git ls-files` | 每跑一次就脏工作区，易误提交 |
| P1 | 2026-12-31 收盘归档 vs 2027-01-01 重跑副本 | 12-31 收盘归档 `history/2026-12-31.json` 是**原生样本**（11 策略共 35 只，`timestamp=2026-12-31 23:51:09`，已进 `--stats`）；2027-01-01 凌晨两次显式日期重跑（根目录 `time=2027-01-01 02:42:38`、`pages/` 副本 `time=2027-01-01 02:05:37`，`date` 都是 20261231）**不可复现**（盘中实时字段与板块榜取不到，s8 由 5 只变 0 只、s10 全换）、**未发布**、**不得用于回测**；两份副本都**保留在库**——根目录 `run_all_result.json` 是 16 个测试的 fixture，剥离实测 pytest 由 6 红变 21 红（`FileNotFoundError`），且它不在 Pages 发布路径上；`pages/` 副本是 `pages-seed.yml:35-44` 播种校验的硬依赖，剥离会让播种链直接红。故发布前不得手动 dispatch `pages-seed`（会把 02:05 那版发上线），等 2027-01-04 `daily-run`（先跑 `start.sh` 重生成本地产物再发 artifact）覆盖 | `history/2026-12-31.json`、`.github/workflows/pages-seed.yml:35-44`、`.github/workflows/daily-run.yml:80-127` | 既不让重跑版被当收盘快照发布，也不切断 Pages 发布链/测试链 |
| P3 | SPEC 旧路径 | `docs/SPEC-今日榜单-妖股Top5-Top6.md` 多处链接指向 `/workspace/banban-system-ods4w1qm/...` | 文件头、`:16`、`:138`、`:225`、`:283` | 点击打不开 |
| P3 | manifest 文案漂移 | s6/s10 `front.tip`、s10 `console.title`、s8 少 D 形态、s9 用“振幅”旧口径、s7 漏硬门槛 | 台账 #1-#5、#12-#19 | 前端提示与代码不符 |
| P3 | 回测样本不足 | 已缓解：合格归档 5 份（含降级口径 1 份）、已回填 85/123 条候选（2026-12-21 归档 38 只未回填）；`strategy_weights.json` 仅 1~5 样本收缩权重，win_rate 不可引用 | `history/`、`strategy_weights.json` | 三层记忆仍样本不足 |
| P3 | `backtest_history.py` 单体 2354 行 | 数据层 + replay + 报告耦合 | 全文 | 维护成本；改前先跑 `--probe-range` |

---

## 13. 待拍板事项（写清选项与影响）

| 事项 | 选项 | 影响 | 当前状态 |
|---|---|---|---|
| **s1 gap 口径 A/B** | A：实盘 s1 在 D0 收盘只出候选，D+1 9:25 后二次过滤，并把 `gap` 写入 JSON；B：回测改回 D0 gap 以匹配实盘 | A 让实盘/回测可比，但需要盘中二次执行与新增字段，`2~7%` 名单会变；B 让历史胜率基线失效（现行基线 37.8% / 0.71 / n=156 需重跑）；两方案互斥 | 文档已写明不等价，仍待拍板；代码现状：gap 仅当日 09:25–15:00 盘中过滤，收盘只出结构候选、JSON 不写 gap（`run_all.py:5155-5167`、lessons #85；`docs/口径-gap与胜率归因.md:73-76`） |
| **s6 影子变体** | (a) 新增 s6b 影子策略（补缩量/龙头/跌幅区间）；(b) 直接改 s6 硬门槛；(c) 保持现状只展示 score | (a) 策略数 11→12，`assert_rules_ready`、`--check-registry`、11 项断言、INDEX/PROMPT 全要改；(b) 改变 s6 的 39.0%/0.64/n=3646 基线与历史可比性；(c) 维持“s6 被高估”的现状（lessons #42） | 仓库内**没有** s6 影子变体的代码或 spec，需求来源与验收标准**未验证**，需业务先确认补哪类票、是否进仓位/权重 |
| **盘中发布频率 / 调度** | 模式已定：`--intraday` 只发布不归档。待定的是触发方式与频率：(a) 人工按需；(b) cron 每小时（PR #13 文档示例）；(c) 只在 9:35/11:00/14:55 等关键时点；(d) 外部调度平台 | 频率越高静态站越新，但部署日志/配额与“盘中部署失败 exit 1”的告警压力越大；模式本身不会写 `history/`，不会破坏归档；cron 不在仓库内，**当前是否有外部定时未验证** | `--intraday` 已合并（`1c16e32`）；调度方式待拍板 |
| **冰点期是否保留 s11 观察名单** | (a) 现状：冰点清空所有（含 s11）；(b) 恢复旧描述：s9 截断 top2、s11 不截断 | (a) 与“铁律 0 仓”一致，但丢掉观察样本；(b) 需改 `run_all.py:5288-5293` 并明确“影子不算仓位”，避免被误买 | 代码/注释/INDEX 已三方对齐为 (a)（2026-12-17，lessons #64）；是否改回 (b) 仍待业务拍板 |
| **妖股榜剔除口径是否加边界** | 现在：三判剔除——池内 `p>=ztp`（或腾讯 `price>=limit_up`）/ 腾讯 `sealed` / `∈ZTPool`；(可选) 只认腾讯、或加“触板未封”观察区 | 池价 `p>=ztp` 是近似封板，停牌/脏数据可能误剔；只认腾讯则在实时失败时漏剔 | 已合并（`run_all.py:1780-1803`），规则需业务确认 |

---

## 14. 交接须知

### 14.1 改动纪律

1. **先 grep lessons**：`grep -n "关键词" memory/lessons.md`；同题以编号大的为准（#48 推翻 #24；#42 的分数不作设计依据）。
2. **同一文件不并发**交给两个 Agent；多 Agent 按文件切分，合并后串行跑闸门。
3. **退出码严格**：`start.sh` 的引擎/归档/回填/统计/权重/部署任一步失败必须 `exit 1`；未知参数 `exit 2`；默认模式与 `--intraday` 部署失败均 `exit 1`；`--no-deploy` 显式跳过部署（exit 0）。不要用 `|| true` 吞掉。
4. **禁止 `except: pass`**；新增 HTTP 一律走 `http_get`/`http_get_bytes`；删 import 前全局 grep。
5. **单位在入口归一**（亿元/百分比/厘→元），不在策略函数里各自换算。
6. **`reasons` 一律 list**；后端改类型，前端同步加防御。
7. **不改写死项**：站点 ID、部署 CLI 路径、外部数据源域名与参数（除非明确要求）。
8. **改完必须跑**：`python3 run_all.py --check-registry`、`python3 -m pytest -q`、`bash start.sh`（或说明为何不能跑）。
9. **改前端必须浏览器实看**并查控制台；不能只看源码。
10. **文档同步**：改策略数/字段/lesson 号，按 §11.3 的 12 环改；发现不一致记入 `docs/文档漂移台账.md`，不单独开 PR。

### 14.2 最容易踩的 5 个坑

1. **系统日期不是当天** → 新鲜度闸门拒绝出结果，`start.sh` 直接 exit 1。先 `date`，再谈代码。
2. **把 QSPool 当涨停池超集** → 妖股榜/并集会漏票（12-16 实测 ZT 32 只里 19 只不在 QS）；`zttj` 缺失不能猜，s11 必须剔除。
3. **腾讯字段口径**：`f[44]` 流通市值、`f[45]` 总市值（亿元）、`f[47]` 涨停价、`f[38]` 换手、`f[49]` 量比（#49 的“无换手/量比”已被 #65 修正）；GBK；缺 key 时 `gap_up=0` 会把 s1 全剔（盘中全剔）——先看 `http_get` warning。
4. **东财池字段单位**：`p/ztp` 是厘、`ltsz/tshare/amount` 是元、`fbt` 是 `HHmmss`、`hs` 是 %；`qdate` 滞后时不能用当日口径。
5. **冰点期语义已变**：`4540ec2` 起冰点期**所有策略（含 s11）清空**，代码/注释/INDEX/lessons #64 已三方对齐（`run_all.py:5288-5293`）；旧“s9 top2 / s11 不截断 / 影子不清空”说法均作废。改这块先确认业务，再同步文档。

---

## 15. 写完后的自查（随机 5 个行号）

核对方法（2026-12-17 初版基线 `e91f94b`，2026-12-21 在 `docs/test-baseline-20261221` 按现行代码重算锚点并同步新报告数字）：在干净工作区执行 `sed -n "<行>p" <文件>`，逐条比对内容。

| # | 锚点 | 实际内容 | 结论 |
|---|---|---|---|
| 1 | `run_all.py:2515` | `def strategy1_竞价追板(zt_list):` | ✅ 存在且是 s1 入口 |
| 2 | `run_all.py:5142` | `    sent = resolve_sentiment(zt_sent_pool, date=date_str)` | ✅ 存在且是情绪入口（`:5214` 为盘中重算入口） |
| 3 | `run_all.py:1801` | `            zt_excluded.append(code)` | ✅ 存在且对应“涨停/封板剔除” |
| 4 | `pages/index.html:1463` | `setInterval(loadStatic, 300000);  // 每 5 分钟拉一次后端 dashboard（含 s7 名单+大盘+数据源健康）` | ✅ 存在；页面已无 60s 级 s7 自算定时器（P0-3 删除 fetchLive7） |
| 5 | `start.sh:184` | `SITE_ID="${BANBAN_SITE_ID:-37sihyg4rk70doe18cu}"` | ✅ 存在且是站点 ID 默认/覆盖 |

补充核对（非抽样，因直接影响结论）：`server.py:279` = `_FULL_TIME = (15, 5)`（15:05 完整刷新）；`run_all.py:5214` = 盘中重算 `resolve_sentiment`；`run_all.py:5288-5293` = 冰点期强制清空全部 11 策略（确认 §6.2/§7.4/§12 的漂移判断）。

> 以上为 2026-12-17 初版写完时的抽样记录；2026-12-21 在 `docs/test-baseline-20261221` 上刷新全文锚点（§0–§15 按现行代码重算）、回测数字同步 `backtest_out/hb_20251208_20261218.md`（§6.2/§13/PROMPT/INDEX_MAP），妖股榜 v2、冰点清空、观察模式语义已更新；`3509891` 已合入 main，并在 P1 + 风控口径 + recalc-250-new-gate + feat/strategy-retrofit-gates 合并后按当前 5977 行 `run_all.py` 复核锚点；测试基线 690 passed / 5 skipped / 0 failed、4 subtests（§10.1）；GitHub Actions 在 `513a7fc` 上为 success。
