# HANDOFF — banban-system 接手说明

> **事实基准**：`main` @ `513a7fc`（2026-12-21 15:06，「feat(select): add no_fill precheck flag for limit-up proximity」合并后；本轮已在其上重跑测试基线，见 §10.1）。
> **口径（2026-12-17 起）**：合法 T+1（D+1 开盘买、D+2 收盘卖，双边 0.3% 已扣）；旧当日回转（D+1 买 D+1 卖）数字全部作废。
> **为什么不是更早的提交**：写文档期间 main 连续前进：`4540ec2` → `aa01ac6`（PR #12）→ `1c16e32`（PR #13 `--intraday`）→ `0c8d9b7`（PR #14 本文初版）→ `ddfa6dc`（PR #15 防幻觉工具）→ `e91f94b`（PR #16 本文修订）→ `bf77823` → `513a7fc`（2026-12-21）。本文所有结论、行号、pytest 数字最初以 `e91f94b` 重算，2026-12-21 已将事实基准与测试基线同步到 `513a7fc`，旧数字不再适用；`1c16e32` 等早期提交在本沙箱浅克隆里不可见，状态以 PR 记录为准。
> **行号算法**：在 `513a7fc` 的干净工作区用 `grep -n` / `wc -l` 现算，不抄 `INDEX.md`（它自己就有过期数字，见 §12）。文件一改行号就漂，接手后请重新 `grep -n`。
> **未验证**：标「未验证」的条目表示本次没有可复现证据，不要当结论继续推导。
> **事实优先级**：代码 > `docs/口径-gap与胜率归因.md`（gap/胜率专题）> `INDEX.md` > `agents/PROMPT.md` > `memory/lessons.md` 旧条目（同题取编号大的；#24 作废；#42 的数字不作依据）。

---

## 0. 怎么用这份文档

1. 先读 §1、§2、§3，确认边界与「哪些改了、哪些没改」。
2. 动手前读 §4（代码地图）与 §14（纪律 + 五个坑）。
3. 改策略/字段时按 §11.3 的 12 环 checklist 逐项 grep。
4. 引用胜率/情绪数字前读 §6、§7，并回 `docs/口径-gap与胜率归因.md` 核对 n 与数据源。

---

## 1. 这是什么

**一句话**：A 股主板「打板」短线选股工具 —— Python 脚本抓东财/腾讯/新浪行情与涨停池，经 11 个策略和 5 档情绪闸门筛候选，写 `run_all_result.json`，由单文件看板展示，并做每日归档与 T+1 回测。

**边界（明确不做）**：

| 不做 | 依据 |
|---|---|
| 创业板 300/301、科创板 688/689、北交所 8xx/4xx/920、B 股、可转债/基金 | `run_all.py:200-207` `is_mainboard()` 白名单 |
| 实盘下单、资金托管、券商接口 | 仓库无交易执行代码；s11 只出挂单计划不执行（`run_all.py:757-787`） |
| 数据库、消息队列、容器、前端框架、新 CI 框架 | 约定；运行期唯一第三方依赖是 Flask（`start_flask.sh:11-14` 缺依赖自动 pip 安装） |
| 通用 Web 产品化 | 前端只有 `pages/index.html`（1467 行），JSON 驱动、无构建 |
| 放宽主板/市值硬门槛来“补漏票” | 漏票先复核原始字段；硬过滤见 `run_all.py:200-207`、`run_all.py:291-293` |

**线上与部署**：

- 线上站点：`https://37nnich32djjngil31j.traesite.cn/`（默认 `SITE_ID`，`start.sh:184`）。
- 部署方式：`bash start.sh` 生成 JSON → `cp run_all_result.json pages/` → 组装 `/tmp/banban-deploy/public/`（`start.sh:142-146`）→ 调 traesite CLI 以 `static-web` 发布（`start.sh:208`）。
- 本次观测（2026-12-17 约 12:30）：站点 `/` 返回 200；本地根 JSON 为 `date=20261217 time=2026-12-17 12:23:34 phase=分歧期`（`aa01ac6` 合并后产物）。
- **部署不是自动的**：Flask 的 `full_refresh()` 只更新内存，不复制 `pages/`、不调部署 CLI（`server.py:341-372`）。

---

## 2. 刚合并 / 进行中（以 `main` 为准）

用户提到的四项改动全部落地，另加 PR #15 防幻觉工具；截至 `513a7fc` **没有已知未合并改动**。合并顺序与影响：

| 项 | 状态 | 证据 | 影响 |
|---|---|---|---|
| 妖股榜去掉「强势榜」 | 已合并（PR #12 → `aa01ac6`） | JSON 输出只剩 `bull_start_top5`（`run_all.py:1798`，meta 在 `:1583-1601`），前端只渲染一张表（`pages/index.html:439-471`） | `tests/test_hot_boards.py:247` 等显式断言 `strong_yaogu_top6` 不存在；INDEX 已写“Top6 已于 2026-12-17 下线”（`INDEX.md:117`） |
| 妖股榜剔除「已封板」 | 已升级 v2（PR #19） | `run_all.py:1468-1491`：涨停三判（`p_gte_ztp` / 腾讯 `sealed` / `in_ztpool`）任一命中即剔除，记入 `meta.zt_excluded_codes` 与 `zt_excluded_detail` | 榜单只留“盘中还能买”的票；剔除数看 `meta.zt_excluded_codes` / `zt_excluded_detail`，不单独进 `funnel` |
| 「刷新快照」按钮改为静态重取 | 已合并（PR #12） | 按钮 `pages/index.html:96` → `refreshSnapshot()`（`697-706`）→ `loadStatic(true)`；localhost 仍先试 `/api/dashboard`（`634-646`），失败再取静态 JSON（`655`） | 手动刷新不再等 5 分钟定时器；只重取 dashboard/静态 JSON，**不触发服务端重跑 `run_all.py`**，也不清 s7 的 `live7` 缓存 |
| `start.sh --intraday` 盘中发布 | 已合并（PR #13 → `1c16e32`） | `start.sh:15-27` 解析模式；`66-95` 的归档/回填/统计/权重整段只在 `full` 执行；full/--intraday 部署失败统一 `exit 1`（`237-249`），未知参数 `exit 2`（`24`）；新增 `tests/test_start_modes.py` | 盘中只跑「引擎 → 闸门 → 部署」，`history/` 主档不被覆盖；**它是位置参数，不是子命令**；PR #13 的 lessons #57→#63 修复与 PR #12 重复，已由 #12 先落地 |
| 防幻觉机制四段 | 已合并（PR #15 → `ddfa6dc`） | 新增 `tools/validate_result.py`（258 行，JSON 契约闸门）、`check_doc_numbers.py`（163 行，文档数字比对）、`review_stats.py`（172 行，评审统计）；`start.sh:177-181` 部署前结构闸门；CI 增加 `python3 tools/check_doc_numbers.py` | 新测试 `test_validate_result.py` / `test_doc_numbers.py`，pytest 188→**192 passed**；文档行数/lessons 条数/策略数开始有 CI 守护；`run_all_result.json` 的 KB 数仍未被校验 |

> 交接判断：`bash start.sh` 是收盘完整链路；交易日盘中发布用 `bash start.sh --intraday`。两者都会覆盖线上静态 JSON；盘中模式故意跳过 `backtest.py`，因此不会产生当日 `_reN` 归档。

## 3. 三分钟上手

### 3.1 环境前提（逐条可验证）

| 前提 | 怎么验 | 当前沙箱事实 |
|---|---|---|
| 系统日期 = 当天 | `date +%Y%m%d` | `20261217` |
| 检出目录可写 | `git rev-parse --show-toplevel` | `/workspace/banban-system-uti842wc` |
| Python 3 | `python3 --version` | `3.13.5`（CI 固定 3.11，见 `.github/workflows/tests.yml`） |
| Flask（仅后端需要） | `python3 -c "import flask"` | `3.1.3` 已装 |
| 网络可达东财 push2ex / 腾讯 | 见 §5 探测表 | 两者可达；`push2.eastmoney.com`、`push2his` 不可达 |
| 新鲜度闸门要求 JSON `date` 是今天 | `python3 -c "import json;print(json.load(open('run_all_result.json'))['date'])"` | `20261217` |

`start.sh:11` 是 `cd "$(dirname "$0")"`，**不是**写死 `/workspace/banban-system`；`start.sh` 已无写死检出路径（完成回显用 `$(pwd)`，`start.sh:252-266`），仍写死该路径的只有 `run_all.py:289-290` 启动 banner。

### 3.2 跑一次要多久（本沙箱实测，2026-12-17 盘中）

| 步骤 | 命令 | 实测耗时 | 说明 |
|---|---|---|---|
| 策略引擎 | `python3 run_all.py` | **13s** | 妖股榜总预算 20s（`HOT_TOTAL_BUDGET_MS`）；候选少时更快 |
| 归档 | `python3 backtest.py --archive` | 6s | 读根 JSON 写 `history/2026-12-17.json`，同日重跑转 `_reN` |
| 回填 | `python3 backtest.py --backfill` | 4s | 持有期 <5 天会整体跳过 |
| 信号健康度 | `python3 backtest.py --stats` | 6s | 只读本地归档 |
| 权重 | `python3 backtest.py --weight` | 9s | 无合格回填样本时不覆盖 `strategy_weights.json`（`backtest.py:615-676`） |
| 完整 `bash start.sh` | — | **36s**（PR #13 实测，含部署）；本沙箱分步 13+6+4+6+9≈38s | 部署 CLI 存在时会真的发布线上 |
| 盘中发布 `bash start.sh --intraday` | — | **35s**（PR #13 实测） | 只跑引擎+闸门+部署，不碰 `history/` |
| 回归 `pytest -q` | — | 约 **9s** | 主套件离线；`tests/test_start_modes.py` 用桩跑 `start.sh` 模式分支，不触发真实部署 |

一次 `run_all.py` 当前会打印：`今日主板≤100亿涨停 23 只 → 情绪 分歧期/炸板70.0%/最高板4 → 妖股榜 并集123→市值10→已封板剔除8→妖股基因2→小市值2只`。数字每天变，只作“链路通”的证据。

### 3.3 命令清单

```bash
# 只要结果、不部署
python3 run_all.py                  # 写 ./run_all_result.json
python3 run_all.py 20261216         # 指定日期（参数 1 = YYYYMMDD，run_all.py:2657）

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

# 历史回测（独立脚本，60 日胜率唯一来源）
python3 backtest_history.py --probe-range
python3 backtest_history.py --days 20
python3 backtest_history.py --start 20260915 --end 20261216 --source ths
python3 backtest_history.py --days 20 --report-only
python3 backtest_history.py --days 20 --strict-qdate
python3 backtest_history.py --days 60 --source tushare   # 需 TUSHARE_TOKEN

# 注册表自检（不联网）
python3 run_all.py --check-registry        # 当前 14/14 一致，exit 0

# 回归
python3 -m pytest -q
```

盘中模式：`bash start.sh --intraday`（已合并，见 §2）。它只把最新 JSON 发到静态站，不归档；若只想本地看结果，用 `python3 run_all.py`，或起 Flask 让 `light_refresh` 每 5 分钟更新池/行情（`server.py:305-339`）。

---

## 4. 代码地图

### 4.1 文件职责与体量（`wc -l` 现算）

| 文件 | 行数 | 职责 | 关键入口 |
|---|---|---|---|
| `run_all.py` | 5965 行 | 规则、数据源、11 策略、情绪、仓位、妖股榜（全市场主板 · 多头刚启动）、T+1 风险闸门、首板追高门槛（20 日涨幅 ≤15%）+ 60 日涨幅 / 20 日涨幅风险标记、可成交性预判（`attach_no_fill_precheck`：D 收盘距涨停价 <0.5% 标「次日高风险买不进」，只标记不删票）、s3 尾盘时间窗、每策略输出上限 5 只、候选盘口原始值补字段（`attach_rt_fields`）、下行风险快照（`risk_metrics.attach_downside_risk`：候选 `downside` / 顶层 `downside_risk`）、JSON 输出、注册表自检 | 见 §4.2 函数锚点（2026-12-19 补字段后整体后移，以 `grep -n "def "` 现查为准） |
| `weak_turn.py` | 184 行 | s9 弱转强（独立模块，import `run_all` 工具函数；2026-12-19 补 D0 盘口 + D-1 炸板/封板字段） | `scan_weak_turn()` `weak_turn.py:16` |
| `backtest.py` | 792 行 | 归档、D+1/D+3/D+5 回填、信号健康度、规则差异、三层记忆权重 | `main()` `backtest.py:678` |
| `backtest_history.py` | 2343 行 | 250 日历史 replay（ZT/ZB/QS/龙虎榜 + K 线 + 7 策略；默认合法 T+1 出场） | `main()` `backtest_history.py:1807`；`run()` `:1309` |
| `server.py` | 588 行 | Flask 5055 聚合 API + 定时刷新 | `refresh_loop()` `server.py:374`；`/api/dashboard` `:521` |
| `start.sh` | 267 行 | 一键运行（full/intraday 两模式，`--no-deploy` 可叠加跳过部署）+ 四道闸门 + 部署 | 顺序见 §9.2 |
| `start_flask.sh` | 34 行 | Flask 启动/重启/健康检查 | `:11` 依赖检查 |
| `pages/index.html` | 1467 行 | 唯一前端产物（**顶部常驻「🧪 观察期」横幅** + **「🌡️ 今日环境」一行式区块（读 JSON `env`）** + manifest 驱动的策略卡片与速查图例 + T+1 闸门 + 20 日涨幅列/60 日+20 日涨幅风险标记 + 可成交性预判徽标「🚫 次日高风险买不进」（`no_fill=true` 才渲染） + 板块退潮提示 + s3 双段 + **候选盘口原始值（振幅/开盘涨幅/封住/触板/D-1 炸板封板，空值不渲染）** + 「已截取前 5」标注 + **底部「📉 历史结论（250 日）」可折叠区块**；s7 只展示后端名单，前端 JSONP 自算已删（P0-3）） | `loadStatic()` `:1377`；`renderAll()` `:687`；`renderBoards()` `:1069`；`renderT1Risk()` `:1109`；`renderS3Preview()` `:1133`；`renderEnv()` `:1183`；`renderSector()` `:1265`；`renderRow()` `:545` |
| `strategy_manifest.json` | — | 11 策略单一来源：key/tag/hold/front.order/console 列/push/shadow | `run_all.py:24-38` 读取；`--check-registry` 比对 |
| `memory/lessons.md` | 1834 行 | 85 条有效教训（编号 #1–#90；#24 作废；#52 拆 A/B） | 改前 `grep -n` |
| `INDEX.md` | 577 行 | 事实上的 README（含过期数字，见 §12） | — |
| `INDEX_MAP_V2.md` | 287 行 | 速查索引（入口/代码/数据源/策略/测试） | — |
| `agents/PROMPT.md` | 158 行 | Agent 行为手册（铁律/情绪/11 策略） | — |
| `docs/` | 25 文件（24 md + 评审记录.jsonl） | gap 与胜率归因、漂移台账、s11 五档 spec、**妖股榜 M5 合并 spec（新，口径）** + 妖股榜 v2 spec（数据源/漏斗）+ 旧妖股榜 spec（已被取代）、T+1 风险闸门方案、口径统一记录、风险口径与现状、口径/验证/裁决/任务单等专题文档、评审记录.jsonl | 见 §11 |
| `tools/` | 15 脚本（13 py + 2 ps1） | `validate_result.py`（JSON 契约闸门，258 行）、`check_doc_numbers.py`（文档数字比对，163 行）、`review_stats.py`（评审统计，172 行）、`backtest_synth.py`（258 行）、`cross_check.py`（495 行）、`equity_stats.py`（198 行）、`equity_from_history.py`（181 行）、`account_guard.py`（113 行）、`t1_danger_stats.py`（374 行）、`first_board_gain_5y.py`（545 行）、`push_picks.py`（112 行）、`remind.py`（240 行）、`holdings_risk.py`（395 行）、`dispatch_daily.ps1`（56 行）、`remind_local.ps1`（91 行） | 见 §10 |

### 4.2 `run_all.py` 函数锚点

| 区间 | 函数 | 作用 |
|---|---|---|
| 43-83 | `RULES` | 铁律、阈值、情绪仓位、shadow、单日新开上限 |
| 95-98 | 口径常量 | `RATE_FLOOR_DEGRADED=72.0`、`PHASE_VERSION='v2-fullmarket'`、`RATE_CALIBER='full_market'` |
| 102-135 | `print_rules_banner()` | 启动打印（133-134 写死 `/workspace/banban-system`，教训号停在 #60） |
| 137-150 | `assert_rules_ready()` | 规则完整性硬断言（阈值必须 72/67/61/7；策略 ≥11） |
| 155-182 | `http_get_bytes()` / `http_get()` | 统一 HTTP 入口：`max_retries=2`、指数退避、失败 warning（lessons #51） |
| 184-235 | `seal_to_min()` / `is_mainboard()` / `is_st_or_delist()` / `limit_up_price()` / `tc()` | 字段与代码工具 |
| 241-282 | `fetch_push2ex_pool(kind, date, sort, pagesize=500, max_pages=6)` | ZT/ZB/QS 统一入口，按 `data.tc` 翻页 + 按 code 去重 |
| 284-310 | `scan_today_limit_up()` | ZT → 主板 + 流通市值 ≤100 亿 |
| 314-364 | `scan_charge_watch()` | s7 后端版（P0-3 起前端只展示该名单，无 JSONP 自算） |
| 367-501 | `scan_prev_day_setup()` | s8 四形态 |
| 572-575 | `fetch_realtime()` | 腾讯 GBK 批量行情（3 次重试，`gap_up/amp/sealed/touched_high/float_mv`=f44、`total_mv`=f45） |
| 578-683 | `scan_dragon_tiger()` | s10 龙虎榜（16 点前自动回退 D-1） |
| 701-719 | s11 常量 | `S11_LEVELS` 五档、每档 1.2%、gap 分派、止损/止盈 |
| 721-771 | `s11_price()` / `s11_buy_levels()` / `s11_stop_price()` / `s11_build_plan()` | D+1 五档计划（ROUND_HALF_UP） |
| 772-912 | `scan_pre_ambush()` / `_scan_pre_ambush()` | s11 筛选 + 让位 + 计划 |
| 914-1557 | 妖股榜常量、`fetch_sina_market_list()`、`_hot_ma_block()`、`scan_hot_boards()` / `_scan_hot_boards()` | 一张「全市场主板 · 多头刚启动」Top5（全市场池、涨停三判剔除、MA/防追高/首次启动、量比、资金流、排序） |
| 1562-1655 | `load_strategy_weights()` + 情绪常量 | 读 `strategy_weights.json`；`_POOL_PHASE_RANK` |
| 1658-1889 | 情绪计算 | `classify_phase()` 1658、`analyze_sentiment()` 1706、`resolve_sentiment()` 1827 |
| 1892-2042 | `scan_sector_board()` | push2 板块 + hybk 归因；push2 挂了自动降级 |
| 2096-2371 | 六个策略函数 | s1/s3/s5/s2/s4/s6 |
| 2523-2660 | 打印 + 仓位 | `print_header/print_sent/print_strategy/print_summary`、`_calc_position()` |
| 2662-2745 | `build_data_freshness()` | `data_freshness` 报告 |
| 3102-3365 | `run()` | 总编排（步骤见 4.4） |
| 5557-5627 | `push_notify()` | 企业微信/飞书 Webhook（未设 `BANBAN_WEBHOOK` 静默跳过；`PUSH_KEYS=[]` 时观察模式直接跳过不推送；有 push 策略时按 `t1_danger` 剔除高危） |
| 3515-3690 | `check_registry()` | manifest 与 14 个注册点比对 |

### 4.3 其他文件关键锚点

- `weak_turn.py`：`scan_weak_turn()` 15-174；硬门槛 115-129；加分 131-160；输出 162-175。
- `backtest.py`：注册表 33-40；归档契约 `ARCHIVE_REQUIRED_SENTIMENT` 115-117、`_archive_missing_fields()` 124-147；`load_valid_archives()` 151；`archive_daily()` 227；`backfill_results()` 346；`print_signal_health()` 465；`rule_diff()` 549；`export_weights()` 604；CLI 667-700。
- `backtest_history.py`：`SUPPORTED` 67（s1/s3/s5/s6/s8/s9/s10）；`EXCLUDED` 68（s2/s4/s7）；`ENTRY_KIND` 80；`DataStore` 619；`run_day_strategies()` 1026；`replay_one()` 1077；`stats_for()` 1116；`write_markdown()` 1408；`write_selfcheck()` 1501；CLI 1598-1636。
- `server.py`：`preload_result()` 282；`light_refresh()` 333；`full_refresh()` 369；`refresh_loop()` 402；路由 434-569；`__main__` 574-588。
- `pages/index.html`：`STRATS` 121-133；`renderLadder()` 174；`renderRow()` 190；`renderAll()` 236；`hbDegradeNotes()` 402；`renderBoards()` 439；`renderSector()` 474；`renderStatusBar()` 586；`IS_LOCAL` 619；`loadStatic()` 626；`refreshSnapshot()` 697；定时器 711-713。（P0-3 起 s7 前端自算 `calcCharge()`/`fetchLive7()` 已整段删除，s7 名单只读后端 JSON `s7_charge_alert`；行号以 `grep -n` 现查为准。）

### 4.4 调用链（脚本 → JSON → 页面 / Flask）

```text
start.sh:38  python3 run_all.py
  run() 2590
    ├─ assert_rules_ready 137 + print_rules_banner 102
    ├─ scan_today_limit_up 284            # ZT → 主板 + ltsz≤100亿
    ├─ D-1 涨停池回溯 2604-2614          # 策略 2/4/6 的候选池
    ├─ fetch_zt_pool 2619 → resolve_sentiment 2622   # 情绪（全市场口径）
    ├─ s1 2627 → 竞价 gap 2~7 二次过滤 2629-2638
    ├─ s3 2640 / s5 2641
    ├─ fetch_realtime 2645 + 盘中炸板跳水 2649-2675 → 重算情绪 2679
    ├─ scan_sector_board 2687
    ├─ s2/s4/s6 2690-2692、s7 2693、s8 2694、s9 2695-2700、s10 2703、s11 2707
    ├─ scan_hot_boards 2711                # 纯展示，不进 counts/权重/归档
    ├─ 三层记忆权重截断/熔断 2722-2743
    ├─ 冰点期全策略清空 5274-5278
    ├─ 控制台打印 2752-2762（顺序 = manifest console_order）→ 汇总 2766
    ├─ _calc_position 2765
    ├─ build_data_freshness 2778
    ├─ 写 run_all_result.json 2790-2816
    └─ push_notify 2825
start.sh:48/52/57/63  backtest.py --archive/--backfill/--stats/--weight（仅 full）
  archive → history/YYYY-MM-DD.json；weight → strategy_weights.json
start.sh:52-62 新鲜度闸门；148-151 页面硬编码自检；153-176 STRATS 顺序自检；177-181 JSON 结构闸门；208 部署（/tmp/banban-deploy/public）；--intraday 跳过 64-95

浏览器
  loadStatic() 626
    ├─ localhost：fetch /api/dashboard（3s 超时）636
    └─ 其他/失败：fetch ./run_all_result.json 655
  renderAll() 236 → 情绪横幅 / 板块 / 妖股榜 / 11 卡 / 状态条
  （s7 名单只随快照刷新：P0-3 已删前端 JSONP 自算 fetchLive7/calcCharge）
  loadStatic 每 300s 一次 1125
  renderStatusBar 每 30s 一次 1126
  refreshSnapshot() 697 → 手动「刷新快照」：loadStatic(true) 重取快照（不清 live7）

Flask server.py
  __main__ 545 → preload_result 290 → refresh_loop 374
    ├─ full_refresh 341（subprocess 跑 run_all.py，180s 超时）→ _MEM.result
    ├─ light_refresh 305（盘中每 5min，仅池/行情/健康）
    └─ 15:05 后当天首次 tick → full_refresh（_FULL_TIME 251）
  /api/dashboard 492 读 _MEM，不落盘、不部署
```

### 4.5 JSON 契约（`run_all_result.json`）

| 顶层 key | 类型 | 说明 |
|---|---|---|
| `date` / `time` | str | `YYYYMMDD` / `YYYY-MM-DD HH:MM:SS`；`date` 被 start.sh 新鲜度闸门使用（`start.sh:52-62`） |
| `sentiment` | dict | 情绪唯一真值：`phase`、`blow_up_true_rate`、`blow_up_rate`、`zb_pool_count`、`zb_new_count`、`zbd_count`、`blow_up_basis`、`degraded`、`max_lianban`、`zb_qdate`、`zb_qdate_source`、`rate_caliber`、`phase_version`（`run_all.py:1857-1869`） |
| `blow_up_detail` | dict | 情绪明细副本（`run_all.py:2853-2868`） |
| `sector` | dict | `concept_top` / `industry_top` / `leaders` / `hybk_stats` / `observation_only` |
| `data_freshness` | dict | 5 类数据源健康 + `data_health`（`run_all.py:2575-2648`） |
| `hot_boards` | dict | 只剩 `bull_start_top5` + `meta` + `session` + `asof` + `unit` + `caliber`（`run_all.py:1612-1798`，meta `:1583-1601`） |
| 11 个策略 key | list | 顺序 = manifest order；key 见 §6 |
| `strategy_weights_used` | dict/null | 本轮实际加载的权重（`run_all.py:2874`） |
| `t1_risk` | dict | T+1 闸门：`by_strategy` / `circuit`（恒空）/ `circuit_status`(=disabled) / `danger_stats`（区间、n=196/236、买入价、D+5 中位 -7.23%、D+1 跌停率 8.5%）/ `stocks` / `thresholds` / `disabled_thresholds`（`run_all.py:5240` 产出、`:5354` 写入；`push_notify` `:5587-5590` 按 `t1_danger` 跳过） |

字段类型纪律：`reasons` 一律 list（`run_all.py:2201-2205`；前端 `pages/index.html:202` 有 `Array.isArray` 防御，lessons #56）；后端改类型必须同步前端。

---

## 5. 数据源地图

### 5.1 逐个接口

| 接口 | 用途 | 关键字段 / 单位 | 可用性 | 已知坑 |
|---|---|---|---|---|
| `push2ex.eastmoney.com/getTopicZTPool` | 涨停池、情绪分母 C、妖股榜并集、s1/s3/s5 候选 | `c/n/zdp/p/ztp/ltsz/tshare/amount/hs/zbc/lbc/fbt/hybk/fund`；`p/ztp` 为**厘**（÷1000 得元），`ltsz/tshare/amount` 为**元**，`hs` 为 %，`fbt` 为 `HHmmss` 字符串 | ✅ 本沙箱 200，`qdate=20261217`、`tc=37` | 只能回溯约 15 个交易日；盘前 `qdate` 可能滞后；同日重复行按 code 去重；`fbt` 是整数串（lessons #47） |
| `push2ex.eastmoney.com/getTopicZBPool` | 炸板池、情绪分子 B | 同上 | ✅（同一入口） | `qdate` 滞后必须拒绝当日口径，归档写 `zb_qdate=null` + 来源（`run_all.py:1903-1909`） |
| `push2ex.eastmoney.com/getTopicQSPool` | 强势池：s7/s9/s11 候选、妖股榜并集 | 同 ZT + `lb`（真实量比）、`zttj{days,ct}`；`p/ztp` 厘 | ✅ | **不是涨停池超集**（12-16 实测 ZT 32 只里 19 只不在 QS）；`zttj` 缺失不能猜（s11 直接剔除）；`lbc` 不是量比 |
| `qt.gtimg.cn/q=` | s1 gap、s2/s4/s6/s8/s9/s10/s11 实时状态、妖股榜总市值 | `f[3]` 现价、`f[4]` 昨收、`f[5]` 今开、`f[33]` 高、`f[34]` 低、`f[37]` 成交额（万）、`f[44]` **流通市值（亿）**、`f[45]` **总市值（亿）**、`f[47]` 涨停价 | ✅ | GBK；无换手/量比（#49）；f44/f45 不可混用（#60）；批量 ≤80 稳；`gap_up` 缺 key 会按 0 → s1 全剔（#43） |
| `hq.sinajs.cn/list=` | 大盘指数、个股实时（push2 不通时唯一指数源） | `[0]` 名称、`[1]` 开、`[2]` 昨收、`[3]` 现价、`[4]` 高、`[5]` 低、`[8]` 量、`[9]` 额 | ✅ `http_get_bytes` + `Referer` 实测 200；裸 curl 偶发 403 | 缺 `Referer: https://finance.sina.com.cn/` 直接 403；GBK；server 探测 0 重试/3s（`server.py:178-183`） |
| `money.finance.sina.com.cn` 日 K | `--backfill` 回填 D+1/D+3/D+5；妖股榜形态/zt10；历史回测 K 线 | `day/open/high/low/close/volume`，不复权 | ✅ | 只做回填/形态，不参与当日选股；缓存 `.cache/kline`（`backtest.py:57-102`） |
| `datacenter-web.eastmoney.com` 龙虎榜 | s10、`/api/datasources` 健康 | `SECURITY_CODE`（纯 code）、`BILLBOARD_BUY_AMT/SELL_AMT/NET_AMT`、`EXPLAIN` | ✅ | 今日榜约 15:30 才出（16 点前回退 D-1，`run_all.py:592-601`）；`pageSize=80` 只取第一页；字段名不是 `BUY_AMT`（#53） |
| `emdatah5.eastmoney.com/dc/ZJLX/getDBHistoryData` | 妖股榜资金流（1/2/3/5/10 日、连续净流入、区间净额） | `f51..f63`：日期/主力/小单/中单/大单/特大单/占比/收盘/涨跌幅；单位元 | ✅ | 需 `ut`；`f52=f55+f56` 必须校验；日频，盘中只到上一交易日（`session=preview`） |
| `vip.stock.finance.sina.com.cn` 资金流 | 备选/交叉核验 | — | 代码未接入 | 与东财**口径不同，不可混用**（大单方向一致率仅 45%，#58） |
| `push2.eastmoney.com/api/qt/clist` | 板块/行业涨幅榜、`f62` 主力净流入 | `f3` 涨幅、`f12/f14` 代码/名称、`f62` 净流入（元） | ❌ 本沙箱 `RemoteDisconnected` | 自动降级 `hybk_stats`（`run_all.py:2005`）；不要当必达依赖 |
| `push2his.eastmoney.com` fflow | 多日资金流（旧方案） | — | ❌ 本沙箱 `RemoteDisconnected` | 改用 `emdatah5`；不要再写新依赖 |
| `ifzq.gtimg.cn/appstock/app/fqkline/get` | 腾讯 K 线（旧方案） | — | ⚠️ 本沙箱 2026-12-17 实测 200，但 lessons #40 记录 501/WAF，代码已不依赖 | 不要因一次 200 就恢复依赖；长期可用性**未验证** |
| `data.10jqka.com.cn` limit_up_pool | `backtest_history.py --source ths` 的 ZT 池（60 日） | 分页 `page/limit`，`order_field`；`open_num` 等 | ✅ 本沙箱 200 | 单请求上限 200，必须分页；`open_num` 全 null 的日必须 degraded（#57）；60 日全量**未验证** |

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
- 价格：东财池 `p/ztp` 是厘，腾讯是元；s11 基准 P0 取池数据日收盘（`run_all.py:884`）。
- 时间：D0=今天、D-1=上一交易日；s1 实盘 gap 是 **D0** 竞价，回测是 **D+1** 竞价，两者不等价（`docs/口径-gap与胜率归因.md` §1）。

---

> **2026-12-21 P1 字段统一**：上表「输出」列已同步：11 策略市值统一流通市值（`mv_basis:"float"`）；`lb` 仅连板数；s7/s11 量比 `vol_ratio`；s8/s9 成交额比 `amount_ratio`；s9/s11 换手 `to`（s1/s3/s5/s7/s9/s11 来源东财池 `hs`，s2/s4/s6 输出行不含 `to`，T+1 闸门/打分兜底读腾讯 f38，s10 无换手；前端与 `apply_t1_risk` 保留 legacy `hs` fallback）；前端 `score=null` 显示 `—`、`undefined` 不渲染 score 块；运行异常写 JSON `runtime_issues`。

## 6. 策略清单（s1~s11）

**注册表**：`strategy_manifest.json`（version `v3.3`）。`order` = 1..11；`front.order` = 看板展示顺序；`console_order` = 控制台打印顺序（`s1,s3,s5,s2,s4,s6,s7,s8,s9,s10,s11`）。

**停推·观察（2026-12-17 业务批准；全部 11 策略）**：manifest 全部 11 策略 `push:false` + `push_status:"observe"` + `positioning:"观察 · 不占仓位"`，`PUSH_KEYS=[]`（`run_all.py:40`），看板仍照常出票；未设置 `BANBAN_WEBHOOK` 静默跳过，观察模式下即使设置也不推送（`run_all.py:42`、`:5565-5566`）。依据 250 日合法 T+1 回测（`backtest_out/hb_20251208_20261218.md`，20251208~20261218，D+1 开盘买、D+2 收盘卖、扣 0.3%，`fill_check=PASS`，合成同日同票去重 n=8099 / -0.72% / 40.8% / 7/7 净负）；此前「s1/s5/s7/s9/s10 停推、s3/s8 仍推」的说法已被全覆盖。策略逻辑、门槛、归档全部不动，卡片标「观察 · 不占仓位」。回归 `tests/test_push_policy.py`。

| # | short / JSON key | 名称 | 硬门槛（代码锚点） | 输出 | hold | shadow / push |
|---|---|---|---|---|---|---|
| ① | `s1` / `s1_chase_next_day` | 竞价追板 | 主板；炸≤2；连板≤3；封板 10:00~14:40；换手≥5%；成交≥1亿；非「炸0+首板+换手<8」；双红旗剔除；`score≥50`（`run_all.py:2158-2209`）；另在 `run()` 用腾讯 gap 2~7 二次过滤（`2629-2638`） | `code/name/seal_min/zb/lb/to/mv/mv_basis(float)/amt/score/reasons` | 1 | 观察 · 不占仓位（不 push；T+1 负期望） |
| ② | `s2` / `s2_intraday_predict` | 盘中 0~5% 预判 | 主板；今日 pct 0~5；弱 6 信号命中 ≥4（`2150-2204`） | `pct/buy_power/gap_up/vol_yi/mv/mv_basis(float)/hit6/weak/score/reasons` | 1 | 观察 · 不占仓位（不 push） |
| ③ | `s3` / `s3_eod_buy` | 尾盘选票·次日开盘买 | 主板；封板 <14:00 且 ≥9:55；流通 mv≤100 亿；`score≥50`；换手 6~20% **仅加分**（`2081-2110`）；**无换手硬门槛** | `code/name/seal_min/zb/lb/to/mv/mv_basis(float)/amt/score/reasons` | 3 | 观察 · 不占仓位（不 push） |
| ④ | `s4` / `s4_eod_predict_next` | 尾盘 0~5% 预判 | 主板；pct 0~5；未封过（`sealed`/`touched_high` 均 False）；弱 8 信号命中 ≥5（`2211-2259`） | `pct/vol_yi/mv/mv_basis(float)/hit/weak/score/reasons` | 3 | 观察 · 不占仓位（不 push） |
| ⑤ | `s5` / `s5_two_board_relay` | 2 板接力 | 主板；连板=2；炸≥1；换手≥8%；封板≤10:30；流通 mv≤100 亿（`2113-2131`）；**无 score** | `code/name/seal_min/zb/lb/to/mv/mv_basis(float)/amt` | 1 | 观察 · 不占仓位（不 push；T+1 负期望） |
| ⑥ | `s6` / `s6_dragon_pullback` | 龙回头 | D-1 涨停池；今日 pct≤0；振幅≤12%；函数内无缩量/市值门槛（输入池已 ltsz≤100 亿）（`2266-2297`）；score 仅展示 | `pct/vol_yi/lb/mv/mv_basis(float)/score/reasons` | 5 | 观察 · 不占仓位（不 push） |
| ⑦ | `s7` / `s7_charge_alert` | 冲板预警 | QSPool；主板非 ST；7%≤涨幅<9.5%；未封板；流通 mv≤100 亿；换手≥4%；成交≥1 亿；`score≥55`；top5（`374-421`） | `pct/to/gap/vol_ratio(量比 f49)/mv/mv_basis(float)/amt/score/reasons` | 1 | 观察 · 不占仓位（不 push；归档不存预警价/涨幅/换手/成交额，无法回测）；前端只展示后端名单（P0-3） |
| ⑧ | `s8` / `s8_prev_day_setup` | T-1 埋伏 | 四形态 A/B/C/D 至少 1 个；`score≥45`；mv≤100 亿；剔除今日已涨≥9%；top8（`367-499`） | `pct/mv/mv_basis(float)/flag/score/reasons/amount_ratio` | 3 | 观察 · 不占仓位（不 push） |
| ⑨ | `s9` / `s_weak_turn` | 弱转强精选 | (D-1 涨停 ∪ D-1 涨≥3%) ∩ 今日 QSPool -5~+5%；主板；今日未封过；换手≥3%；ltsz≤100 亿；top5（`weak_turn.py:15-174`） | `pct/d1_pct/to/mv/mv_basis(float)/score/reasons/hybk/amount_ratio` | 3 | 观察 · 不占仓位（不 push；T+1 负期望） |
| ⑩ | `s10` / `s10_dragon_tiger` | 龙虎榜异动 | 上榜；主板；腾讯流通市值≤100 亿（`float_mv`=f44）；不强制 ∩ ZT/QS；净买/买占比≥60%/触板放量仅加分；无 score 门槛；top5（`571-675`） | `code/name/score/pct/mv/mv_basis(float)/reasons/lhb*/lhb_net_buy` | 3 | 观察 · 不占仓位（不 push；T+1 负期望） |
| ⑪ | `s11` / `s11_pre_ambush` | 提前埋伏（影子） | QSPool；主板非 ST；1%≤pct≤9.5%；未封板；换手≥5%；成交≥1 亿；板块热榜共振；`zttj.ct=0`（缺失剔除）；让位 s8/s9；腾讯流通市值≤100 亿（`float_mv`=f44）；top6（`775-904`） | 上述(`to/vol_ratio/mv_basis(float)`) + `plan{p,levels,stops,tp_pct,skipped,p0_date}` | 3 | **shadow ✅ / 不 push**（观察 · 不占仓位） |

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
| s10 `39.7%` | 同日回转（D+1 买 D+1 卖）旧快照；合法 T+1 为 46.3%/-0.51%/n=1239 | 同上 |
| 所有「D+1 开盘买 → D+1 收盘卖」数字（s1 44.2%、s5 41.3%、s8 46.3%、s10 41.4%、s9 51.5%、合成 41.7%/−0.41%） | 当天回转，A 股 T+1 不可执行；2026-12-17 起作废，只保留 `--legacy-d1-exit` 内部调试 | `docs/口径-gap与胜率归因.md` §2.3、`docs/文档漂移台账.md` #38 |
| `strategy_weights.json` 的 `win_rate` | 旧档遗留、samples 1~5，权重已按样本量收缩（`weight_source:"shrunk"`） | `backtest.py:679-691` |
| lessons #24「QSPool 不含绿盘深跌票」 | 被 #48 实测推翻：QS 已覆盖 -10.01%~+20.06% | `memory/lessons.md:336`、`:602` |
| lessons #42 的胜率排名/分数 | 定性排序，明确“不给任何胜率/评分数字”，不作设计依据 | `memory/lessons.md:526-542` |
| `tests/README.md`「10 个已知失败 / Ran 43 tests」 | 与当前套件规模不符（现 674 项：669 passed + 5 skipped，0 failed） | `tests/README.md` 当前基线；§10 实测 |
| INDEX「s9 冰点截断 top2」「s11 冰点不截断」 | `4540ec2` 起冰点期**所有策略（含影子）清空**；旧版 INDEX 三处说法已修（2026-12-17），此处只留作历史 | `INDEX.md:104`、`:106`、`:112`（现已改为清空） vs `run_all.py:5274-5278` |
| 强势妖股 Top6 相关结论/字段 | 2026-12-17 下线（几乎全是当日涨停票、买不到） | `INDEX.md:117`；`tests/test_hot_boards.py:247` |

---

## 7. 情绪与仓位

### 7.1 v2 全市场口径（当前唯一口径）

```text
rate = (A + B) / (C + B) × 100
A = 涨停池内 zbc > 0 的只数        （zbc_count）
B = 炸板池与涨停池按 code 去重后的新增只数（zb_new_count）
C = 涨停池只数                      （total）
```

- 分子分母**都不做主板/ST 过滤**（全市场）；最高连板只取主板非 ST（`run_all.py:1828-1832`）。
- 代码：`analyze_sentiment()` `run_all.py:1768-1869`（公式在 `1762-1763`）；`classify_phase()` `run_all.py:1720-1734`。
- 口径常量：`PHASE_VERSION='v2-fullmarket'`、`RATE_CALIBER='full_market'`（`run_all.py:97-98`）。
- 降级兜底下限 `RATE_FLOOR_DEGRADED=72.0`（`run_all.py:95`）：炸板率取不到时不得低于 72%，与上次值取 max。

### 7.2 五档阈值与仓位

| 阶段 | 判定（`classify_phase`） | 总仓目标（phase 展示值） | 策略输出（方案 C，2026-12-21） |
|---|---|---|---|
| ❄️ 冰点/退潮 | rate≥72 **或** 最高板≤1（字段缺失不触发后者） | **0%** | **清空全部 11 策略（0 只）**（`run_all.py:5274-5278`） |
| ⚡ 分歧期 | 67 ≤ rate < 72 | **15%** | 仅展示 · 策略全出（待验证） |
| 📊 震荡期 | 61 ≤ rate < 67 | **20%** | 仅展示 · 策略全出（待验证） |
| 🌱 回暖期 | rate<61 且 最高板<7 | **20%**（shadow 25） | 仅展示 · 策略全出（待验证） |
| 🔥 主升期 | rate<61 且 最高板≥7 | **20%**（shadow 30） | 仅展示 · 策略全出（待验证） |

> **方案 C（2026-12-21）**：不改运行逻辑、不实现 phase→策略 allowlist；除冰点清空外策略全出，`RULES['情绪闸门']`/`advice` 文案统一为「仅展示 · 策略全出（待验证）」。以后启用 phase 差异化需先回测验证。

- 规则源：`RULES['情绪仓位']` / `RULES['情绪仓位影子']` / `RULES['情绪闸门']`（`run_all.py:55-77`）；启动断言强制 20/20 与 shadow 25/30（`run_all.py:146-151`）。
- 阈值重标原因：东财池只能回溯约 15 日，无法做 60 日标定；只换口径不改阈值会让约 93% 交易日被判冰点（lessons #57）。

### 7.3 仓位计算（`_calc_position()` `run_all.py:2500-2567`）

| 项 | 规则 | 代码 |
|---|---|---|
| 总仓 | `POS_BY_PHASE[phase]`（0/15/20/20/20） | `run_all.py:2511` |
| 单日新开 | `min(总仓, 18%)` | `run_all.py:2542` |
| 单票 | `min(总仓/3, 6%)`（铁律 3） | `run_all.py:2562` |
| 最多只数 | `min(候选总数, 3)` | `run_all.py:2561` |
| 连亏熔断 | `history/` 最近 2 天所有已回填的 s1/s3/s5 `d1_gain` 全负 → 总仓 0 | `run_all.py:2514-2537` |
| 参与策略 | 只有 s1/s3/s5；s11 影子不占仓位、不占单日新开预算 | `run_all.py:2555-2558` |

输出字段：`total_pos_pct`、`max_new_pos_pct`（同义 `daily_new_pos_pct`）、`per_stock_pct`、`max_stocks`、`active_strategies`、`fused`、`pos_shadow`、`pos_target_shadow`（`run_all.py:2540-2551`）。

### 7.4 三层记忆权重与冰点铁律

- 权重来源：`strategy_weights.json`（`backtest.py --weight` 产出，结构 `{short: {phase: {hold: {win_rate, weight, samples}}}}`）。
- 权重收缩/截断/熔断（`WEIGHT_MIN_SAMPLES=30`，`run_all.py:243`）：`backtest.py:679-691` 产出收缩权重 `0.5+(胜率²−0.5)×min(1,n/30)`（`weight_source:"shrunk"`）；某持有期样本 ≥30 且胜率 0% → 该策略清零（`run_all.py:5262-5265`）；`w=0` → top1、`w<0.3` → top2（`run_all.py:5266-5271`）；shadow 跳过（`run_all.py:5253`）。
- 冰点清空（`run_all.py:5274-5278`）：`strategies_on is False` 时对 mapping 中**全部 11 个策略** `lst.clear()`，包括 s11；注释与打印已按代码改为「11 个短码，含影子」（lessons #64）。
- 前端再兜一层：`pages/index.html:288`。

---

## 8. 前端（`pages/index.html`，单文件 1467 行）

### 8.1 结构

| 区块 | 行 | 说明 |
|---|---|---|
| `<head>` 缓存三标签 | 6-8 | `Cache-Control/Pragma/Expires`；静态站防 CDN/浏览器缓存（lessons #55） |
| 头部 + 刷新按钮 | 89-97 | 按钮 96 → `refreshSnapshot()`；`refresh_msg` 94 |
| 情绪横幅 | 99-104 | `renderAll()` 填 `bPhase/bAdvice/bStats` |
| 冰点提示 | 105 | `cold_note`，只在冰点且有票时显示（`renderAll` 306-307） |
| 板块 | 107、474-572 | `renderSector()`，`observation_only` 时标 ❄️ 观察 |
| 妖股榜（一张表） | 109、439-471 | `renderBoards()`，小市值 Top5 |
| 11 策略卡 | 111-114、284-303 | `STRATS.map` → `renderRow` |
| 脚本 | 120-714 | 全部逻辑内联，无框架、无构建 |

### 8.2 JSON 驱动与刷新语义（最容易误解）

| 触发 | 频率 | 刷什么 | 行 |
|---|---|---|---|
| `loadStatic()` | **300s** | 整个 dashboard：`/api/dashboard`（仅 localhost）或静态 `run_all_result.json`，含情绪/板块/妖股榜/11 卡（**含 s7 后端名单**） | 1125、1039-1108 |
| `renderStatusBar()` | 30s | 只重写状态条（数据源徽章 + 轻量/完整刷新时间） | 1126、999-1031 |
| 「刷新快照」按钮 | 手动 | `refreshSnapshot()` → `loadStatic(true)`：重新 fetch dashboard/静态 JSON 并重渲染；状态条显示“已重新读取静态快照/后端取数” | 96、1110-1119 |

结论：**页面没有 60 秒级的策略自算刷新**（P0-3 已删 s7 的 `fetchLive7`/`calcCharge` JSONP 自算）；11 个策略名单全部跟随 `loadStatic()` 快照，靠重跑 `run_all.py` / `start.sh` 或 Flask `full_refresh` 才变。

### 8.3 local 与 static 两种模式

| 模式 | 判定 | 数据来源 | 差异 |
|---|---|---|---|
| local | `location.hostname` 是 `localhost`/`127.0.0.1`（619） | `fetch('/api/dashboard')`，3s `AbortController` 超时（634-636） | 有 `datasources` 徽章、大盘指数条、轻量/完整刷新时间 |
| static | 其它域名（线上 traesite） | `fetch('./run_all_result.json')`（655） | **没有指数条**（`sinaIdx` 为空）；数据源徽章退回 `data_freshness`（599-604）；刷新时间不显示 |

本地后端挂掉会自动回退静态 JSON（648-676）。线上访问不到 `localhost:5055`，永远走静态分支。

### 8.4 妖股榜渲染（`renderBoards()` 439-471）

- 只剩一张小市值 Top5：总市值 15~100 亿、已封板剔除、`zt10≥1` 或连板≥2。
- 20 列表头、横向滚动；`null` 显示 `—`（`hbNum` 338-343），不当 0。
- 降级不静默：`hbDegradeNotes()` 402-437 汇总「资金流缺失 / 形态源缺失 / 形态降级 / 总市值缺失 / zt10 未知 / QSPool 不可用 / 扫描失败」，逐行也有标签。
- `meta.zt_excluded_codes` 是“因涨停/封板被剔除”的代码清单（后端 `run_all.py:1468-1491`、`:1587`）；不渲染成行，只在诊断时看。
- 老快照没有 `hot_boards.session` 且表空 → 整块隐藏（443）。

### 8.5 已有防御写法（改前端时别删）

- `Array.isArray(it.reasons)` + 字符串兼容（202）。
- `asNum()` 只接受有限数字（234）。
- `renderBoards` / `renderStatusBar` 先判空节点再赋值（440、588）。
- `renderRow` 对 s7/s11 不套「N 板」标签，因为 `lb` 是量比不是连板数（213）。
- `cstNow/cstDateStr/cstIsTrading` 用 UTC+8 手工换算（136-150），不依赖本机时区。
- 冰点期前端二次清空（288）。

---

## 9. 服务端与部署

### 9.1 `server.py` 定时刷新的实际作用范围

| 函数 | 触发 | 更新什么 | 不做什么 |
|---|---|---|---|
| `full_refresh()` 369-400 | 启动一次；每天 15:05 后首次；`POST /api/run` | `subprocess` 跑 `run_all.py`（180s 超时）→ 读根 JSON → `_MEM['result']` | **不归档、不复制 `pages/`、不部署** |
| `light_refresh()` 333-367 | 启动一次；交易时段每 5 分钟；`POST /api/refresh-light` | ZT/QS 池、腾讯前 20 只、新浪指数、数据源健康、时间戳 | **不重算 `phase`/炸板率/最高板**（情绪唯一来源是 full_refresh） |
| `refresh_loop()` 402-428 | 后台 daemon 线程 | 每 30s 检查：盘中 5min 轻量；跨日 15:05 完整 | 周末 `_is_trading_now()` 返回 False |

- `/api/dashboard` 521-569：聚合 `result + realtime + datasources + counts + phase + 时间戳`；超过 60s 未轻量刷新会在后台线程补一次（529-534）；非交易时段阈值 600s。
- 冷启动 `preload_result()` 282-318：读根 JSON 进内存，置 `preloaded=true`；`full_refresh` 成功后置 false。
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
| 184 | `SITE_ID="${BANBAN_SITE_ID:-37nnich32djjngil31j}"` | — |
| 186-250 | `--no-deploy` 跳过部署（186-188）；部署 CLI 三级解析：`CLI_BUILTIN`（189）、`CLI_SHARED`（190）、env/builtin/shared（191-200）；写 `/tmp/exec_cfg.json`（203，必须是文件，不能进程替换）；调用 CLI 并校验 `"ok":true`（207-216） | 都无 → `CLI=""`；失败进入 240-249 |
| 237-239 | 部署成功 → 打印 `✅ 部署成功` | — |
| 240-249 | full/--intraday 部署失败 → 打印 `❌ 部署失败：<原因>` + 日志尾部并 `exit 1` | 硬失败（不再吞错） |
| 252-266 | 回显模式/线上地址/结果/手册/教训（路径用 `$(pwd)`，已无写死） | — |

### 9.3 站点 ID、环境变量、部署 CLI

| 项 | 值 / 解析顺序 | 锚点 |
|---|---|---|
| Site ID | 默认 `37nnich32djjngil31j`；`BANBAN_SITE_ID` 覆盖 | `start.sh:184` |
| 部署 CLI | ① `BANBAN_DEPLOY_CLI` ② builtin `/data/user/plugins/trae-remote-official/deployment/0.0.58/skills/deployment/scripts/trae-deploy` ③ shared `/trae/shared/agv2_76509a2ee9a212b8fcd11224db7cff728708c19c/consolidate/deploy-plugin/0.0.58/skills/deployment/scripts/trae-deploy` | `start.sh:189-200` |
| 本沙箱实际 | builtin **不存在**；shared **存在** → 部署来源会是 `shared`（本次未运行部署） | `ls` 实测 |
| Flask 端口 | `BANBAN_PORT`，默认 5055 | `server.py:546` |
| Webhook | `BANBAN_WEBHOOK` 或 `WEBHOOK_URL`；未设静默跳过 | `run_all.py:5561` |
| 执行配置 | 必须先写 `/tmp/exec_cfg.json` | `start.sh:203`、`INDEX.md:547` |

---

## 10. 验证与 CI

### 10.1 pytest 基线（本次现跑，2026-12-21，P1 合并后）

```text
$ BANBAN_SKIP_FRESHNESS=1 python3 -m pytest -q
669 passed, 5 skipped, 4 subtests passed in 9.12s
```

**main 当前是绿的**，GitHub Actions 在 `513a7fc` 上的运行结论为 `success`（run 50830876345）。P1 合并后当前套件 56 个 `test_*.py`、共 **674 项**（669 passed + 5 skipped，0 failed）+ 4 个 subtests，整套约 9 秒：主套件离线，`tests/test_start_modes.py` 用桩跑 `start.sh` 模式分支。CI 在 pytest 之前还会跑 `python3 tools/check_doc_numbers.py`（失败即红）。

CI 配置：`.github/workflows/tests.yml` 在 push/PR 上跑 `pytest -q`，Python 3.11，`BANBAN_SKIP_FRESHNESS=1`（11-12 行）。本地不设该变量，所以 `test_result_json_date_is_today` 会真实检查根 JSON 的日期。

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
| 回归 | `BANBAN_SKIP_FRESHNESS=1 python3 -m pytest -q` | 669 passed / 5 skipped / 0 failed（约 9s）|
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
| `INDEX.md` | 577 行 | 事实上的 README：闸门、策略表、数据源坑、部署、回测 | 策略数/字段/闸门/部署方式变化；但它有过期数字（§12），引用前现算 |
| `INDEX_MAP_V2.md` | 287 行 | 速查索引（入口/代码/数据源/策略/测试/lessons 主题） | 与 INDEX 同步；不复述细节 |
| `agents/PROMPT.md` | 158 行 | Agent 行为手册（铁律/情绪/11 策略） | 策略口径变化、启动语义变化（如部署不 exit 1） |
| `memory/lessons.md` | 1834 行 | 85 条有效教训（编号 #1–#90；#24 作废；#52 拆 A/B） | 每次踩坑追加；同题以编号大的为准 |
| `docs/口径-gap与胜率归因.md` | 240 行 | **gap/胜率专题唯一来源**：公式、等价性、逐策略 n/胜率、作废数字 | 胜率或 gap 口径变化 |
| `docs/口径-P1统一-20261221.md` | 62 行 | **P1 口径统一记录**：流通市值统一、字段命名、换手来源、`runtime_issues`、`score=null`、情绪闸门方案 C | 改字段口径/文案前先读 |
| `docs/风险口径与现状-20261221.md` | 224 行 | **风险口径现状核对**：止损三套并存、下行收益口径、仓位上限冲突、真实持仓现状与落地边界（`risk_metrics.py` / `tools/holdings_risk.py`） | 改风控口径/止损/仓位前先读 |
| `docs/文档漂移台账.md` | 70 行 | 文档/代码不一致台账（50 行记录，阻断 0；编号 1–49，#26/#29/#34 重号、#31/#35 缺号） | 发现漂移先记账；修掉后追加「已修于 <commit>」不删行 |
| `docs/SPEC-s11-五档埋伏-v4.md` | 474 行 | s11 五档规格 | 改 s11 档位/止损/止盈/撤单 |
| `docs/SPEC-妖股榜合一-多头启动-v1.md` | 97 行 | **妖股榜 M5 口径唯一来源**：B3–B6 阈值 + 启动分权重 + 排序 + 每项「依据等级」（B3/排序=无依据，B4/B5/B6=部分依据） | 改榜单门槛/打分/排序前必读 |
| `docs/SPEC-全市场主板-多头刚启动榜.md` | 257 行 | 妖股榜 v2 数据源/漏斗/JSON/性能规格（M5 起门槛与打分以合一 v1 为准） | 改榜单池/字段/渲染前必读 |
| `docs/SPEC-今日榜单-妖股Top5-Top6.md` | 800 行 | 旧妖股榜规格（顶部已标「被 v2 取代」，仅历史追溯） | 不要再按本文实现 |
| `docs/SPEC-T1-risk-gate-v1.md` | 444 行 | **T+1 风险闸门规格（已落地）**：§1–§9 设计稿 + **§10 实施记录**（个股 15%/15%、极宽松熔断 25%/10%、18/5 与 8/2 不启用、runtime 统计口径、s3 时间窗）；与 #23 的停推观察同源 | 改阈值/字段/闸门前必读 |
| [SKILL.md](SKILL.md) | 10 行 | 入口占位，指向 `INDEX.md` | 不需维护内容 |

### 11.2 事实源优先级

1. **代码**（含 `strategy_manifest.json`；它是策略 key/顺序/hold/push/shadow 的单一来源，`run_all.py:24-38`、`backtest.py:33-40` 都从它派生）。
2. `docs/口径-gap与胜率归因.md`（gap/胜率主题高于 INDEX）。
3. `INDEX.md`。
4. `agents/PROMPT.md`。
5. `memory/lessons.md` 旧条目（同题取编号大的；#24 已作废；#42 的数字不作依据）。

### 11.3 新增/修改一条规则要改哪几处（12 环 checklist）

lessons #55 原文是“12 环”，实际清单有 13 个落点（最后一项 assert 守护最常被漏）：

1. `run_all.py` 的 `RULES`（`43-83`）
2. 对应 `scan_*` / `strategy*` 函数
3. `run()` 里的调用与变量绑定（`2616-2636`）
4. `print_strategy`（`2319`）
5. `counts`（`2695`）
6. `out` JSON 输出（`2719-2746`）
7. `backtest.py` 的 `STRATEGY_KEYS` / `STRATEGY_FULL`（由 manifest 派生，`backtest.py:33-40`）
8. `start.sh` 摘要 keys/labels（`56-97`）
9. `INDEX.md`
10. `agents/PROMPT.md`
11. `pages/index.html` 的 `STRATS`（`121-133`）
12. `server.py` 数据源健康（`174-222`）
13. `assert_rules_ready()` 守护（`137-150`）

改完用 `python3 run_all.py --check-registry` 机器验证，不靠眼睛。

---

## 12. 已知技术债与漂移台账

台账正文：`docs/文档漂移台账.md`（41 行记录，阻断 0；编号 #26/#29/#34 重号、#31/#35 缺号）。下面按“最该先修”排序，并补上本次新发现、台账里还没有的项。

| P | 项 | 现状 / 应为 | 锚点 | 影响 |
|---|---|---|---|---|
| P1 | 冰点语义文档漂移 | 已修（2026-12-17）：INDEX 三处改为「冰点清空（0 只）/ 同样清空 / 不保留观察名单」，并指向 `run_all.py:5274-5278`；代码清空全部 11 个策略（含 s11） | `INDEX.md:104`、`:106`、`:112` vs `run_all.py:5274-5278` | 已消除；新 lessons #64 |
| P1 | 冰点代码注释/打印自相矛盾 | 已修（2026-12-17）：注释改为「清空范围 = 11 个短码，含影子 s11」，打印改为「11 策略全部清空」；`for short, lst in mapping` 确实清 11 个 | `run_all.py:5274-5278` | 已消除；影子跳过只在权重截断段 `:5253` |
| P2 | INDEX `run_all_result.json` 体积 | 已修（2026-12-17）：改为 `stat -c %s` 现算值（当日 91,318 字节 ≈ 89K，随每日 JSON 变化）。行数/lessons 条数/策略数由 `tools/check_doc_numbers.py` 守护，KB 不在校验范围 | `INDEX.md:83` | 已消除 |
| P1 | `tests/README.md` 基线 | 已修（2026-12-17）：改为 192 passed / 5 skipped / 197 项、20 个 `test_*.py`；旧 43 用例表标注为历史；2026-12-21 再同步为 56 个 `test_*.py` / 674 项（669 passed + 5 skipped） | `tests/README.md:38-97`、`:102-112` | 已消除 |
| P1 | 漂移台账 #7 自身过期 | 已修（2026-12-17，行号复核于 2026-12-21）：台账第 7 行在 `:18`（旧写 `:17`）；该行保留当时基线，现行基线见 `tests/README.md:102-112` | `docs/文档漂移台账.md:18`（表格第 7 行） | 已消除 |
| P2 | 启动 banner 过期 | 教训号停在 `#77`（当前 lessons 已到 #89）；仍写死 `/workspace/banban-system` | `run_all.py:289-290` | 路径在换检出目录时仍会误导 |
| P2 | `start.sh` 回显路径 | 已消除：`start.sh` 已无写死路径（完成回显用 `$(pwd)`，`start.sh:252-266`）；仍写死的只剩 `run_all.py:289-290` 启动 banner | `start.sh:252-266`、`run_all.py:289-290` | 换检出目录不再提示错 |
| P2 | server 健康探测写死日期 | 已修：改为 `probe_github_history()` 从最近工作日回溯，不写死日期 | `server.py:211` | 已消除 |
| P2 | `/api/ztpool` 重复请求 | `fetch_eastmoney_pool()` 在 `count` 和 `data` 各调一次 | `server.py:465-466` | 双倍网络开销 |
| P2 | run() 重复拉 QSPool | 炸板跳水 2654-2658、数据健康 2778-2784、s7 318-320 各拉一次 | `run_all.py:2720`、`:2840`、`:315` | 盘中多 2 次请求 |
| P2 | s7 前后端字段不一致 | 已消除（P0-3）：前端 `calcCharge()`/`fetchLive7()`/`STATE.live7` 与 60s 轮询已删，s7 只展示后端 `s7_charge_alert` 名单；`tests/test_s7_single_source.py` 守护 | `tests/test_s7_single_source.py` | 同一列不再有两套来源 |
| P2 | 妖股榜 docstring 过期 | 已修（2026-12-17，PR #19）：docstring 现为「全市场主板 · 多头刚启动单榜」 | `run_all.py:1414` | 已消除 |
| P2 | 快照 JSON 入库 | `run_all_result.json`、`history/*.json` 都被 git 跟踪 | `git ls-files` | 每跑一次就脏工作区，易误提交 |
| P3 | SPEC 旧路径 | `docs/SPEC-今日榜单-妖股Top5-Top6.md` 多处链接指向 `/workspace/banban-system-ods4w1qm/...` | 文件头、`:133`、`:220` | 点击打不开 |
| P3 | manifest 文案漂移 | s6/s10 `front.tip`、s10 `console.title`、s8 少 D 形态、s9 用“振幅”旧口径、s7 漏硬门槛 | 台账 #1-#5、#12-#19 | 前端提示与代码不符 |
| P3 | 回测样本不足 | 已缓解：合格归档 5 份（含降级口径 1 份）、已回填 85/123 条候选（2026-12-21 归档 38 只未回填）；`strategy_weights.json` 仅 1~5 样本收缩权重，win_rate 不可引用 | `history/`、`strategy_weights.json` | 三层记忆仍样本不足 |
| P3 | `backtest_history.py` 单体 2344 行 | 数据层 + replay + 报告耦合 | 全文 | 维护成本；改前先跑 `--probe-range` |

---

## 13. 待拍板事项（写清选项与影响）

| 事项 | 选项 | 影响 | 当前状态 |
|---|---|---|---|
| **s1 gap 口径 A/B** | A：实盘 s1 在 D0 收盘只出候选，D+1 9:25 后二次过滤，并把 `gap` 写入 JSON；B：回测改回 D0 gap 以匹配实盘 | A 让实盘/回测可比，但需要盘中二次执行与新增字段，`2~7%` 名单会变；B 让历史胜率基线失效（37.2%/0.70/n=156 需重跑）；两方案互斥 | 文档已写明不等价，代码未改（`docs/口径-gap与胜率归因.md:73-76`） |
| **s6 影子变体** | (a) 新增 s6b 影子策略（补缩量/龙头/跌幅区间）；(b) 直接改 s6 硬门槛；(c) 保持现状只展示 score | (a) 策略数 11→12，`assert_rules_ready`、`--check-registry`、11 项断言、INDEX/PROMPT 全要改；(b) 改变 s6 的 39.0%/0.64/n=3651 基线与历史可比性；(c) 维持“s6 被高估”的现状（lessons #42） | 仓库内**没有** s6 影子变体的代码或 spec，需求来源与验收标准**未验证**，需业务先确认补哪类票、是否进仓位/权重 |
| **盘中发布频率 / 调度** | 模式已定：`--intraday` 只发布不归档。待定的是触发方式与频率：(a) 人工按需；(b) cron 每小时（PR #13 文档示例）；(c) 只在 9:35/11:00/14:55 等关键时点；(d) 外部调度平台 | 频率越高静态站越新，但部署日志/配额与“盘中部署失败 exit 1”的告警压力越大；模式本身不会写 `history/`，不会破坏归档；cron 不在仓库内，**当前是否有外部定时未验证** | `--intraday` 已合并（`1c16e32`）；调度方式待拍板 |
| **冰点期是否保留 s11 观察名单** | (a) 现状：冰点清空所有（含 s11）；(b) 恢复旧描述：s9 截断 top2、s11 不截断 | (a) 与“铁律 0 仓”一致，但丢掉观察样本；(b) 需改 `run_all.py:5274-5278` 并明确“影子不算仓位”，避免被误买 | 代码/注释/INDEX 已三方对齐为 (a)（2026-12-17，lessons #64）；是否改回 (b) 仍待业务拍板 |
| **妖股榜剔除口径是否加边界** | 现在：腾讯 `sealed` 或池内 `p>=ztp` 即剔除；(可选) 只认腾讯、或加“触板未封”观察区 | 池价 `p>=ztp` 是近似封板，停牌/脏数据可能误剔；只认腾讯则在实时失败时漏剔 | 已合并（`run_all.py:1468-1491`），规则需业务确认 |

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
3. **腾讯字段口径**：`f[44]` 流通市值、`f[45]` 总市值，单位亿元；没有换手/量比；GBK；缺 key 时 `gap_up=0` 会把 s1 全剔——先看 `http_get` warning。
4. **东财池字段单位**：`p/ztp` 是厘、`ltsz/tshare/amount` 是元、`fbt` 是 `HHmmss`、`hs` 是 %；`qdate` 滞后时不能用当日口径。
5. **冰点期语义已变**：`4540ec2` 起冰点期**所有策略（含 s11）清空**，代码/注释/INDEX/lessons #64 已三方对齐（`run_all.py:5274-5278`）；旧“s9 top2 / s11 不截断 / 影子不清空”说法均作废。改这块先确认业务，再同步文档。

---

## 15. 写完后的自查（随机 5 个行号）

核对方法（2026-12-17 初版基线 `e91f94b`，2026-12-21 同步到 `513a7fc`）：在干净工作区执行 `sed -n "<行>p" <文件>`，逐条比对内容。

| # | 锚点 | 实际内容 | 结论 |
|---|---|---|---|
| 1 | `run_all.py:2514` | `def strategy1_竞价追板(zt_list):` | ✅ 存在且是 s1 入口 |
| 2 | `run_all.py:5127` | `    sent = resolve_sentiment(zt_sent_pool, date=date_str)` | ✅ 存在且是情绪入口（`:5199` 为盘中重算入口） |
| 3 | `run_all.py:1800` | `            zt_excluded.append(code)` | ✅ 存在且对应“涨停/封板剔除” |
| 4 | `pages/index.html:1463` | `setInterval(loadStatic, 300000);  // 每 5 分钟拉一次后端 dashboard（含 s7 名单+大盘+数据源健康）` | ✅ 存在；页面已无 60s 级 s7 自算定时器（P0-3 删除 fetchLive7） |
| 5 | `start.sh:184` | `SITE_ID="${BANBAN_SITE_ID:-37nnich32djjngil31j}"` | ✅ 存在且是站点 ID 默认/覆盖 |

补充核对（非抽样，因直接影响结论）：`server.py:279` = `_FULL_TIME = (15, 5)`（15:05 完整刷新）；`run_all.py:5274-5278` = 冰点期强制清空全部 11 策略（确认 §6.2/§7.4/§12 的漂移判断）。

> 以上为 2026-12-17 初版写完时自查记录；2026-12-21 已按 `513a7fc` 同步事实基准，并在 P1 合并后复跑测试基线（§10.1：669 passed / 5 skipped / 0 failed，4 subtests；GitHub Actions 在 `513a7fc` 上为 success）。
