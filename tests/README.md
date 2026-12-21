# banban-system 回归基线（tests/）

最小、可重复的验收基线：用例基于标准库 `unittest` 编写，由 pytest 统一执行（`pytest.ini` 限定 `testpaths = tests`；CI 见 `.github/workflows/tests.yml`）；不新增业务依赖、不改业务代码。
所有命令都在仓库根目录执行。

## 怎么跑

```bash
# 全量（离线；本机实测约 10 秒，集成/数据用例自动跳过）
python3 -m pytest -q

# 只跑某一类
python3 -m pytest tests/test_start_gates.py -q
python3 -m pytest tests/test_backtest_stats.py -q
python3 -m pytest tests/test_lessons_regressions.py -q
python3 -m pytest tests/test_doc_index.py -q
python3 -m pytest tests/test_release_checklist.py -q
```

### 手动跑 /api/dashboard 集成用例（默认跳过）

```bash
# 1) 先按 requirements-dev.txt 装依赖（pytest + flask）
pip3 install -r requirements-dev.txt

# 2) 备份会被 run_all.py 重写的结果文件
cp run_all_result.json /tmp/run_all_result.json.bak

# 3) 跑集成用例（起 server.py，等 full_refresh + light_refresh 完成）
BANBAN_RUN_INTEGRATION=1 python3 -m pytest tests/test_dashboard_api.py -q

# 4) 还原结果文件（集成用例会触发 run_all.py，改动 run_all_result.json）
cp /tmp/run_all_result.json.bak run_all_result.json
```

可选环境变量：`BANBAN_INTEGRATION_TIMEOUT=300`（等待服务就绪，默认 240 秒）。

## 覆盖内容（58 个 `test_*.py` / 691 项）

| 文件 | 验收线 | 用例数 |
| --- | --- | --- |
| `test_account_guard.py` | 账户回撤硬规则：文件缺失/非法值 → `unknown`（不生效也不按 0 猜）、峰值回撤 ≥10% → 归零观察 5 个交易日（`breached`）、< 阈值 `ok`；`account_guard --current` 只抬高峰值、同日一行、`--reset` 才降 | 15 |
| `test_announcements.py` | 公告利空扫描：标题关键词分类（减持/解禁/业绩预警/监管问询/立案调查）不误伤普通公告、接口失败 `unknown` 不当「没利空」、`attach` 只打标记不删票 | 11 |
| `test_archive_reasons.py` | 归档补 `reasons`：每日每票 `reasons` 一律 list（非 list 归一为 `[]`）、回填只改 `d*_gain` 不冲掉理由 | 4 |
| `test_backtest_ab_low.py` | `backtest_ab_low`：纪律卖出路径、B 类限流、行业链路、报告生成（离线，不读通达信/不联网） | 22 |
| `test_backtest_fill_gate.py` | 成交可行性闸门：open 入场一字板 / 差一分可成交、close 入场封板、关闭闸门旧口径、缺前一日 bar 不丢样本 | 7 |
| `test_backtest_history_fixes.py` | 历史回测：长假不截断日历、成交额补齐与剔除计数、pf 与胜率自洽、s1 gap 过滤必须落在 D+1 入场日 | 17 |
| `test_backtest_stats.py` | `backtest.py --stats` 退出码、无异常栈、表头九列（策略/score/phase/样本/已回填/胜率/均盈%/均亏%/盈亏比）、数据行可解析、合计行（无归档时相关断言 skip）；盘中 preview 拒绝归档且不改当日主档 | 18 |
| `test_cross_check.py` | `tools/cross_check.py` 旁路自检：audit 退出码（0/1/2）、`reasons`/`suggest_pos_pct`/`r20·r60` 字段类型与口径对账、池核对/公式、`--write` 契约、`start.sh` 接线（`|| true` 不拦部署）、页面绿红标 | 26 |
| `test_d1_historical_pool.py` | 历史涨停池回查：当日池 `qdate` 滞后仍判 stale、历史日 `allow_historical=True` 非空即用、周末/空池 `no_data`、`run()` D-1 回查接线 | 6 |
| `test_daily_picks.py` | 每日买入清单 `build_daily_picks`：合并去重 ≤5 只且同行业 ≤2、六维理由、ATR 目标/止损/持有、A/B 两档买入窗口、ST/退市不进清单、run 接线（含页面烟测） | 20 |
| `test_dashboard_api.py` | `/api/dashboard` 顶层 `phase` 与 `run_all_result.json` 的 `sentiment.phase` 一致；嵌套 `result.sentiment.phase` 一致；炸板率用真实口径 | 4（默认跳过） |
| `test_data_freshness_gate.py` | 数据新鲜度硬闸门：滞后池/空池/非交易日/请求失败 fail-closed（`run()` exit 2 且 `status=no_data`）、`start.sh` 不部署/不归档 | 16 |
| `test_discipline_exit.py` | 卖出纪律路径：同日双触止损优先、跳空、time exit、pending；replay `disc` 与 `legal` 并存、高开闸门 A/B、情绪阶段叠加、报告章节、`backtest_synth --exit-key` | 26 |
| `test_doc_index.py` | lessons `## #N` / `## #N-A` 编号唯一；INDEX/lessons 头部 `N 条` 与非作废条目数一致；PROMPT 与 INDEX 版本一致；INDEX 的 skills 清单与 `skills/` 目录吻合 | 4 |
| `test_doc_numbers.py` | `tools/check_doc_numbers.py`：文档里的文件行数、lessons 条数、策略数必须与磁盘一致 | 1 |
| `test_env_heat.py` | 今日环境 / 涨停家数热度：60 日中位比值阈值（≥1.2 偏热 / ≤0.8 偏冷）、历史不足不猜、炸板三分量、页面只读 JSON `env` 渲染（含 node 冒烟） | 22 |
| `test_equity_from_history.py` | `equity_from_history`：归档 `d1_gain` → 组合净值/MDD/夏普，同日同票去重、扣双边 0.3%、忽略 shadow 与备份、样本不足不写报告 | 5 |
| `test_equity_stats.py` | `equity_stats`：日等权复利净值、最大回撤（峰值→谷底）、夏普、最长连亏、空/坏值返回 None | 14 |
| `test_fusion.py` | 融合榜 `build_fusion`：策略内归一化、共识加分、权重缺省 0.5、排除 s11/s7、不改入参、rank 连续、页面接入（node 缺失 skip） | 12 |
| `test_holdings_risk.py` | 持仓下行风险 `tools/holdings_risk.py`：口径与 `run_all.RULES`/`disposal_dashboard` 同源、文档三只真实持仓盈亏/止损/状态、七只持仓总仓与单票超限、状态分级边界、涨跌停幅度、流动性占比与单日新开、缺/坏文件 `unknown` 不崩、CLI 退出码 0、示例配置不含真实持仓 | 9 |
| `test_hot_boards.py` | 今日妖股榜（纯展示）：市值区间、剔除当日封板、资金流/形态降级链、区间字段契约 | 51 |
| `test_lessons_regressions.py` | #36 D-1 候选池（功能 + run() 接线 + 产物涨幅区间）、#43 gap 字段契约、#56 reasons 一律 list + 前端 `Array.isArray` 防御 | 14 |
| `test_mainboard_filter.py` | `is_mainboard` 只放行沪深主板：300/301/688/8xx/4xx/920/900/200 全部拦下 | 7 |
| `test_minute_kline.py` | 分钟 K 线：代码→symbol 映射、脏 bar 丢弃不按 0 补、缓存 TTL 600s 与截断、量比样本不足 None、`scale` 校验 | 10 |
| `test_no_fill_precheck.py` | 选股阶段可成交性预判（台账 #30 选股侧 / 任务单 T5）：阈值 0.5% 单源与严格 `<` 边界、缺价 unknown 不猜、11 策略候选字段齐全且不删票、控制台/页面/JSON 汇总、s3 14:45 预判版、`validate_result` 字段契约 | 22 |
| `test_per_stock_atr.py` | 千股千面 ATR14：ATR 算法/数据不足返回 None、高波动短持宽止损、夹 4~10% / 1~5 日、不同票不同参数、`_enrich_candidate` 接入与降级 | 12 |
| `test_phase_v2.py` | 情绪闸门 v2（全市场口径 + 72/67/61/7）五档判定与 59 日回放摘要 | 6 |
| `test_pool_pagination.py` | 东财池按 `data.tc` 翻页取满；新浪全市场按 `getHQNodeStockCount` 算应收页数，中途空 `[]` 不得当末页（重试/整份作废） | 7 |
| `test_position_rules.py` | 仓位规格：RULES「情绪仓位」五档、单日新开 `min(总仓,18)`、单票 `min(总仓/3,6)`、按 phase 查表、banner/summary/start.sh/JSON 同用 `blow_up_true_rate`、归档 sentiment 新字段 | 17 |
| `test_price_plan.py` | `price_plan`：参考价/目标价/止损价/持有天数换算、无价返回 None 不猜、不把换手当价、`run()` 传 `px_map` | 10 |
| `test_push_picks.py` | 明日清单推送 `tools/push_picks.py`：七要素（名称/代码/参考价/持有/目标/止损/仓位 + A/B 买点）、六维理由、空清单不买、缺字段不炸 | 4 |
| `test_push_policy.py` | 停推·观察：全部 11 策略 `push:false` + `push_status:observe` + `positioning:"观察 · 不占仓位"`、`PUSH_KEYS=[]`、看板仍出票、观察模式不推送 webhook；依据 250 日合法 T+1 回测（20251208~20261218，`fill_check=PASS`，合成 n=8099 / -0.72% / 40.8% / 7/7 净负） | 7 |
| `test_release_checklist.py` | start.sh 执行 `backtest.py --weight`（或 `--all`）；`flask.pid` 未被 git 跟踪且被 `.gitignore` 命中 | 3 |
| `test_remind.py` | 盘中提醒 `tools/remind.py`：窗口 A/B 判定（高开>5%/低开>2% 放弃、破 MA20/等回踩）、统计按状态、飞书/企微/Server酱报文 | 13 |
| `test_return_gates.py` | 首板追高 20 日涨幅 ≤15%（仅 s1 首板 / s2 接力首板 / s7）、60 日涨幅 >80% 与 20 日涨幅 ≥80% 风险标记/仓位折半（只折一次）、退潮只展示不改门槛、缺日K 不按 0 猜 | 23 |
| `test_review_stats.py` | `tools/review_stats.py` 可 `py_compile`，且文本 / `--markdown` 两种输出实跑 exit 0（锁 3.11 可执行） | 2 |
| `test_risk_metrics.py` | 下行风险口径快照 `risk_metrics`：最新报告选择（结束日优先）、真实 250 日报告 §3 与合成段解析、未覆盖策略 `downside=None`、无报告 `unavailable` 不崩、`run_all` 接入 `attach_downside_risk` | 8 |
| `test_risk_scan.py` | 排雷 `risk_scan`：硬雷（ST/退市/立案/处罚/虚假记载/资金占用等）/软雷分类、`撤销退市风险警示`/`解除质押` 不算雷、取数失败 `unknown`、高危踢出 `daily_picks` 进 `blocked` | 15 |
| `test_s10_lhb_fields.py` | s10 龙虎榜字段：东财真实字段是 `BILLBOARD_*` / `SUM_*`，净买与买占比加分按实际字段计算 | 7 |
| `test_s11_shadow.py` | s11 影子策略：只出名单，不占仓、不推送、不进权重，同票让位 s8/s9；量比取腾讯 `f[49]`（不用池 `lb`，跨日记 None） | 31 |
| `test_s3_window.py` | s3 尾盘时间窗：14:35~15:05 预判版（实时价+挂单区间）、15:05 继承预判并与确认版算差异、冰点不出预判、预判字段不进归档 | 11 |
| `test_s5_zbc_gate.py` | s5 炸板门槛：原下限炸≥1 保留、2026-12-18 补上限炸≤2、炸 3/4/6 拦截、不泄漏 s1 | 5 |
| `test_s7_charge.py` | s7 冲板预警：量比只认腾讯 `f[49]`（QSPool `lb` 不当量比）、缺量比不加分、池内票批量取行情 | 4 |
| `test_s7_single_source.py` | s7 单一来源：页面只展示后端名单，`calcCharge`/`fetchLive7`/`STATE.live7`/60s 轮询已删，`STRATS`/`live` 声明与 manifest 一致 | 5 |
| `test_sentiment_zb_pool.py` | 炸板率口径 `(A+B)/(C+D)`：12-16 原始池基准 + 降级路径（离线） | 35 |
| `test_server_hist_probe.py` | `server` GitHub 历史归档探测：不写死日期、跳周末、缓存、假期回溯（flask 缺失时 skip） | 4 |
| `test_start_gates.py` | start.sh 闸门：`run_all_result.json.date` 是系统当天；`pages/index.html` 无 `"cd">6位代码<` 硬编码行（正则与 `start.sh:148` 一致） | 4 |
| `test_start_modes.py` | start.sh 两种模式：`full` 跑 archive/backfill/stats/weight；`--intraday` 跳过回测闭环并保留闸门 | 10 |
| `test_stock_detail.py` | 个股分析前端闸门：`price_plan` 以「元」渲染、`_renderStockDetail` 五项明细、node 冒烟 | 4 |
| `test_strategy_cap.py` | 每策略输出上限 5 只：`cap_strategy_output()` 截断语义 + 前端「已截取前 5」标注 + 不污染 counts/推送 | 8 |
| `test_synth_tool.py` | `tools/backtest_synth.py`：同日同票去重、成本、报告段渲染、幂等、拒绝非 `legal_t1`、CLI `--write` | 7 |
| `test_t1_danger_stats.py` | 个股级复算纯函数：严格 >15%/MA20 先 round、去重口径中位、候选行跌停率、缺失持有期不当 0 | 4 |
| `test_t1_risk_gate.py` | T+1 风险闸门：个股 15%/15% 三判、n<30 一律 unknown、策略级熔断停用（评级保留不拦）、s3 入场 D+1 开盘、个股级复算 -7.23%/8.5% | 25 |
| `test_ths_source.py` | 同花顺涨停池适配器：按 total 翻页、`high_days` 解析、unix→HHMMSS、截断判 degraded | 3 |
| `test_tomorrow_plan.py` | 明日作战计划 `build_tomorrow_plan`：竞价池/触发价/冲二板/低波动/情景三档、run 接线、s1 收盘不用当日 gap 砍候选、s5 漏斗用真实 r60、node 冒烟 | 13 |
| `test_tushare_source.py` | tushare `limit_list_d`：字段映射、分页、区间切日、token 缺失回退（全部 mock，不联网） | 10 |
| `test_validate_result.py` | `tools/validate_result.py` 三例：正常 / 缺字段 / 类型错；锁 exit code、「路径: … 期望: … 实际: …」文案且只报第一处 | 3 |
| `test_weight_shrinkage.py` | 三层记忆权重样本收缩：`0.5 + (wr² - 0.5) × min(1, n/30)`、n≥30 才用样本值、熔断仅 n≥30、导出 `weight_source` | 8 |

离线保证：lessons 用例把 `run_all.fetch_realtime` 替换为「一调用就失败」的桩；
`backtest.py --stats` 只做本地归档统计，不发网络请求；文档/清单用例只读文件与本地 git 索引。

## 当前基线（2026-12-21 现跑，P1 + 风控口径合并后）

```text
$ BANBAN_SKIP_FRESHNESS=1 python3 -m pytest -q
686 passed, 5 skipped, 4 subtests passed in 9.44s
```

- 58 个 `test_*.py`，共 **691 项**（686 passed + 5 skipped，0 failed），另有 4 个 subtests。
- 5 条跳过：4 条 `/api/dashboard` 集成用例（`BANBAN_RUN_INTEGRATION=1` 才跑）+ 1 条新鲜度断言（`BANBAN_SKIP_FRESHNESS=1` 时跳过）；旧快照缺 `daily_picks` / `tomorrow_plan` 字段的 2 条断言在 2026-12-21 刷新快照后转绿。
- `python3 -m pytest -q` 退出码 0 即基线通过；CI 用 Python 3.11 跑同一套（见
  `.github/workflows/tests.yml`：文档数字闸门 → 评审统计实跑 → pytest）。

## lessons 编号与条数口径

- 标题格式支持 `## #52` 和 `## #52-A` / `## #52-B`；完整编号（数字 + 后缀）不同即视为不同条目，**不算重复**。
- 标题或条目前 5 行出现「已作废」的条目 `obsolete=True`，**不参与**重复检测和条数统计。
- 条数口径 = 非作废标题数；`#52-A` / `#52-B` 各算 1 条；唯一基础编号只用于失败诊断，不作为条数声明口径。
- 真重复仍报错：两个 `#7`、两个 `#52-A` 等完整编号重复会失败。

## 首版失败项与转绿条件（已全部转绿，保留作追溯）

首版列的 10 条仓位规格用例已随规格落地转绿（`test_position_rules.py` 17 项）：
`RULES['情绪仓位']` 五档、单日新开 `min(总仓,18)`、单票 `min(总仓/3,6)`、
`_calc_position` 按 phase 查表且不再读旧字段、[banner](../pages/index.html#L170) 改用
`blow_up_true_rate`、`print_summary` / [start.sh](../start.sh) 摘要同用真实炸板率、
JSON sentiment 补 `blow_up_basis`、归档补 `blow_up_true_rate` / `zbd_count` / `blow_up_basis`。
断言未放宽。

## 已知环境限制 / 残余差异（不通过放宽断言规避）

1. **日期闸门依赖当天数据**：`run_all_result.json` 的 `date` 必须是系统当天；
   隔天未跑 `bash start.sh` 时相关用例会失败，这是闸门本意，不能改断言。
   CI 检出的是历史快照，因此 workflow 设 `BANBAN_SKIP_FRESHNESS=1` 只关掉本地新鲜度语义。
2. **start.sh 按脚本目录定位**：`start.sh:11` 是 `cd "$(dirname "$0")"`，任意检出目录都能跑；
   `start.sh` 已无写死检出路径（完成回显用 `$(pwd)`，`start.sh:252-267`）；部署 CLI 按 ① `BANBAN_DEPLOY_CLI` ② 内置路径 `start.sh:189` ③ shared 副本 `start.sh:190` 解析，
   CLI 缺失或部署失败在默认模式与 `--intraday` 均 `exit 1`（`start.sh:240-249`）；`--no-deploy` 显式跳过部署调用（CI 用，`start.sh:186`）。
3. **依赖**：`requirements-dev.txt` 提供 pytest 与 Flask；未装 Flask 时 `/api/dashboard` 集成用例跳过。
4. **网络与 refresh-light 抖动**：默认套件零网络。集成用例需要东财/腾讯/新浪，且
   server 启动会跑 `run_all.py`；12~18 秒的 refresh-light 抖动为已知波动项。
   网络失败时用例会 `SkipTest`（等待超时）而不是伪装通过。
5. **/api/dashboard 的 phase 来源**：`server.py:553-555` 直接透传
   `run_all_result.json['sentiment']`（`phase` / `blow_up_true_rate`），不再本地算 `_calc_phase`；
   集成断言比对的是同源值，不再是两套公式。
6. **backtest --stats 依赖 history/**：若无归档文件，脚本走「无统计数据」分支，
   相关结构用例会 `skip` 并注明环境原因；有归档时才对表头/数据行做硬断言。
7. **不提交**：本目录只放测试与说明；测试不改 `run_all.py / backtest.py / server.py / start.sh / pages/*`。
   跑集成用例后请按上面的步骤还原 `run_all_result.json`。
