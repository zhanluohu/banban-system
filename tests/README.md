# banban-system 回归基线（tests/）

最小、可重复的验收基线：用例基于标准库 `unittest` 编写，由 pytest 统一执行（`pytest.ini` 限定 `testpaths = tests`；CI 见 `.github/workflows/tests.yml`）；不新增业务依赖、不改业务代码。
所有命令都在仓库根目录执行。

## 怎么跑

```bash
# 全量（离线；本机 Python 3.13 实测约 2~3 分钟，集成/数据用例自动跳过）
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

## 覆盖内容（27 个 `test_*.py` / 279 项）

| 文件 | 验收线 | 用例数 |
| --- | --- | --- |
| `test_backtest_history_fixes.py` | 历史回测：长假不截断日历、成交额补齐与剔除计数、pf 与胜率自洽、s1 gap 过滤必须落在 D+1 入场日 | 8 |
| `test_backtest_stats.py` | `backtest.py --stats` 退出码、无异常栈、表头九列（策略/score/phase/样本/已回填/胜率/均盈%/均亏%/盈亏比）、数据行可解析、合计行（无归档时相关断言 skip）；盘中 preview 拒绝归档且不改当日主档 | 10 |
| `test_dashboard_api.py` | `/api/dashboard` 顶层 `phase` 与 `run_all_result.json` 的 `sentiment.phase` 一致；嵌套 `result.sentiment.phase` 一致；炸板率用真实口径 | 4（默认跳过） |
| `test_doc_index.py` | lessons `## #N` / `## #N-A` 编号唯一；INDEX/lessons 头部 `N 条` 与非作废条目数一致；PROMPT 与 INDEX 版本一致；INDEX 的 skills 清单与 `skills/` 目录吻合 | 4 |
| `test_doc_numbers.py` | `tools/check_doc_numbers.py`：文档里的文件行数、lessons 条数、策略数必须与磁盘一致 | 1 |
| `test_hot_boards.py` | 今日妖股榜（纯展示）：市值区间、剔除当日封板、资金流/形态降级链、区间字段契约 | 50 |
| `test_lessons_regressions.py` | #36 D-1 候选池（功能 + run() 接线 + 产物涨幅区间）、#43 gap 字段契约、#56 reasons 一律 list + 前端 `Array.isArray` 防御 | 14 |
| `test_mainboard_filter.py` | `is_mainboard` 只放行沪深主板：300/301/688/8xx/4xx/920/900/200 全部拦下 | 7 |
| `test_phase_v2.py` | 情绪闸门 v2（全市场口径 + 72/67/61/7）五档判定与 59 日回放摘要 | 6 |
| `test_pool_pagination.py` | 东财池按 `data.tc` 翻页取满；新浪全市场按 `getHQNodeStockCount` 算应收页数，中途空 `[]` 不得当末页（重试/整份作废） | 7 |
| `test_position_rules.py` | 仓位规格：RULES「情绪仓位」五档、单日新开 `min(总仓,18)`、单票 `min(总仓/3,6)`、按 phase 查表、banner/summary/start.sh/JSON 同用 `blow_up_true_rate`、归档 sentiment 新字段 | 11 |
| `test_push_policy.py` | 停推·观察：s1/s5/s7/s9/s10 `push:false` + `push_status:observe`、`PUSH_KEYS` 只剩 s3/s8、看板仍出票、推送文案同步 | 7 |
| `test_release_checklist.py` | start.sh 执行 `backtest.py --weight`（或 `--all`）；`flask.pid` 未被 git 跟踪且被 `.gitignore` 命中 | 3 |
| `test_review_stats.py` | `tools/review_stats.py` 可 `py_compile`，且文本 / `--markdown` 两种输出实跑 exit 0（锁 3.11 可执行） | 2 |
| `test_s7_charge.py` | s7 冲板预警：量比只认腾讯 `f[49]`（QSPool `lb` 不当量比）、缺量比不加分、池内票批量取行情 | 4 |
| `test_s3_window.py` | s3 尾盘时间窗：14:35~15:05 预判版（实时价+挂单区间）、15:05 继承预判并与确认版算差异、冰点不出预判、预判字段不进归档 | 8 |
| `test_t1_risk_gate.py` | T+1 风险闸门：个股 15%/15% 三判、n<30 一律 unknown、策略级熔断停用（评级保留不拦）、s3 入场 D+1 开盘、个股级复算 -7.23%/8.5% | 23 |
| `test_strategy_cap.py` | 每策略输出上限 5 只：`cap_strategy_output()` 截断语义 + 前端「已截取前 5」标注 + 不污染 counts/推送 | 8 |
| `test_t1_danger_stats.py` | 个股级复算纯函数：严格 >15%/MA20 先 round、去重口径中位、候选行跌停率、缺失持有期不当 0 | 4 |
| `test_s10_lhb_fields.py` | s10 龙虎榜字段：东财真实字段是 `BILLBOARD_*` / `SUM_*`，净买与买占比加分按实际字段计算 | 7 |
| `test_s11_shadow.py` | s11 影子策略：只出名单，不占仓、不推送、不进权重，同票让位 s8/s9；量比取腾讯 `f[49]`（不用池 `lb`，跨日记 None） | 31 |
| `test_sentiment_zb_pool.py` | 炸板率口径 `(A+B)/(C+D)`：12-16 原始池基准 + 降级路径（离线） | 34 |
| `test_start_gates.py` | start.sh 闸门：`run_all_result.json.date` 是系统当天；`pages/index.html` 无 `"cd">6位代码<` 硬编码行（正则与 `start.sh:156` 一致） | 4 |
| `test_start_modes.py` | start.sh 两模式 + 部署退出码三态：`full` 跑 archive/backfill/stats/weight；`--intraday` 跳过回测闭环并保留闸门且不改 `history/` 主档；`--no-deploy`/`BANBAN_SKIP_DEPLOY=1`/找不到 CLI → 主动跳过 exit 0 且不调 CLI；CLI 非 0 或退出 0 但缺 `"ok":true` → 两种模式都 exit 非 0，打印退出码/error 对象/日志路径，失败分支不出现「部署成功」；未知参数 exit 2 | 13 |
| `test_ths_source.py` | 同花顺涨停池适配器：按 total 翻页、`high_days` 解析、unix→HHMMSS、截断判 degraded | 3 |
| `test_tushare_source.py` | tushare `limit_list_d`：字段映射、分页、区间切日、token 缺失回退（全部 mock，不联网） | 10 |
| `test_validate_result.py` | `tools/validate_result.py` 三例：正常 / 缺字段 / 类型错；锁 exit code、「路径: … 期望: … 实际: …」文案且只报第一处 | 3 |

离线保证：lessons 用例把 `run_all.fetch_realtime` 替换为「一调用就失败」的桩；
`backtest.py --stats` 只做本地归档统计，不发网络请求；文档/清单用例只读文件与本地 git 索引。

## 当前基线（2026-12-17 现跑）

```text
$ python3 -m pytest -q
273 passed, 6 skipped, 4 subtests passed in 305.60s (0:05:05)
```

- 27 个 `test_*.py`，共 **279 项**（273 passed + 6 skipped，0 failed），另有 4 个 subtests。
- 6 条跳过：4 条 `/api/dashboard` 集成用例（`BANBAN_RUN_INTEGRATION=1` 才跑）+ 1 条
  `backtest.py --stats` 合计行断言（当前无已回填样本）+ 1 条新鲜度断言（`BANBAN_SKIP_FRESHNESS=1` 时跳过）。
- `python3 -m pytest -q` 退出码 0 即基线通过；CI 用 Python 3.11 跑同一套（见
  `.github/workflows/tests.yml`：文档数字闸门 → 评审统计实跑 → pytest）。

## lessons 编号与条数口径

- 标题格式支持 `## #52` 和 `## #52-A` / `## #52-B`；完整编号（数字 + 后缀）不同即视为不同条目，**不算重复**。
- 标题或条目前 5 行出现「已作废」的条目 `obsolete=True`，**不参与**重复检测和条数统计。
- 条数口径 = 非作废标题数；`#52-A` / `#52-B` 各算 1 条；唯一基础编号只用于失败诊断，不作为条数声明口径。
- 真重复仍报错：两个 `#7`、两个 `#52-A` 等完整编号重复会失败。

## 首版失败项与转绿条件（已全部转绿，保留作追溯）

首版列的 10 条仓位规格用例已随规格落地转绿（`test_position_rules.py` 11 项）：
`RULES['情绪仓位']` 五档、单日新开 `min(总仓,18)`、单票 `min(总仓/3,6)`、
`_calc_position` 按 phase 查表且不再读旧字段、[banner](../pages/index.html#L170) 改用
`blow_up_true_rate`、`print_summary` / [start.sh](../start.sh) 摘要同用真实炸板率、
JSON sentiment 补 `blow_up_basis`、归档补 `blow_up_true_rate` / `zbd_count` / `blow_up_basis`。
断言未放宽。

## 已知环境限制 / 残余差异（不通过放宽断言规避）

1. **日期闸门依赖当天数据**：`run_all_result.json` 的 `date` 必须是系统当天；
   隔天未跑 `bash start.sh` 时相关用例会失败，这是闸门本意，不能改断言。
   CI 检出的是历史快照，因此 workflow 设 `BANBAN_SKIP_FRESHNESS=1` 只关掉本地新鲜度语义。
2. **start.sh 按脚本目录定位**：`start.sh:15` 是 `cd "$(dirname "$0")"`，任意检出目录都能跑；
   写死路径只剩 `run_all.py:134-135` 与部署 CLI 内置路径（`start.sh:193`，可用 `BANBAN_DEPLOY_CLI` 覆盖）；
   部署三态（PR #29）：主动跳过（`--no-deploy` / `BANBAN_SKIP_DEPLOY=1` / 找不到 CLI）`exit 0` 并打印原因，
   真实失败（CLI 非 0 或输出缺 `"ok":true`）两种模式都 `exit 1`；`--no-deploy` 显式跳过部署调用（CI 用）。
3. **依赖**：`requirements-dev.txt` 提供 pytest 与 Flask；未装 Flask 时 `/api/dashboard` 集成用例跳过。
4. **网络与 refresh-light 抖动**：默认套件零网络。集成用例需要东财/腾讯/新浪，且
   server 启动会跑 `run_all.py`；12~18 秒的 refresh-light 抖动为已知波动项。
   网络失败时用例会 `SkipTest`（等待超时）而不是伪装通过。
5. **/api/dashboard 的 phase 来源**：`server.py:523-527` 直接透传
   `run_all_result.json['sentiment']`（`phase` / `blow_up_true_rate`），不再本地算 `_calc_phase`；
   集成断言比对的是同源值，不再是两套公式。
6. **backtest --stats 依赖 history/**：若无归档文件，脚本走「无统计数据」分支，
   相关结构用例会 `skip` 并注明环境原因；有归档时才对表头/数据行做硬断言。
7. **不提交**：本目录只放测试与说明；测试不改 `run_all.py / backtest.py / server.py / start.sh / pages/*`。
   跑集成用例后请按上面的步骤还原 `run_all_result.json`。
