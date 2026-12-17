# banban-system 回归基线（tests/）

最小、可重复的验收基线：用例基于标准库 `unittest` 编写，由 pytest 统一执行（`pytest.ini` 限定 `testpaths = tests`；CI 见 `.github/workflows/tests.yml`）；不新增业务依赖、不改业务代码。
所有命令都在仓库根目录执行。

## 怎么跑

```bash
# 全量（与 CI 同口径，约 3~4 分钟；集成用例自动跳过）
python3 -m pytest -q

# 只跑某一类
python3 -m pytest tests/test_start_gates.py -q
python3 -m pytest tests/test_backtest_stats.py -q
python3 -m pytest tests/test_lessons_regressions.py -q
python3 -m pytest tests/test_doc_index.py -q
python3 -m pytest tests/test_release_checklist.py -q
```

当前基线有 10 个已知失败（见「失败项与转绿条件」），退出码为 1；
10 项全部落地后应恢复 `OK (skipped=3)`。

### 手动跑 /api/dashboard 集成用例（默认跳过）

```bash
# 1) Flask 不在仓库依赖里，先装（示例用临时 venv，避免污染系统环境）
python3 -m venv /tmp/banban-venv
/tmp/banban-venv/bin/pip install flask

# 2) 备份会被 run_all.py 重写的结果文件
cp run_all_result.json /tmp/run_all_result.json.bak

# 3) 跑集成用例（起 server.py，等 full_refresh + light_refresh 完成）
BANBAN_RUN_INTEGRATION=1 /tmp/banban-venv/bin/python -m pytest tests/test_dashboard_api.py -q

# 4) 还原结果文件（集成用例会触发 run_all.py，改动 run_all_result.json）
cp /tmp/run_all_result.json.bak run_all_result.json
```

可选环境变量：`BANBAN_INTEGRATION_TIMEOUT=300`（等待服务就绪，默认 240 秒）。

## 覆盖内容（首版 7 个文件；当前套件 20 个 `test_*.py` / 197 项）

> 下表用例数是首版数字（合计 43），仅作历史追溯；当前规模以 `pytest` 实跑为准（见「当前基线」）。

| 文件 | 验收线 | 用例数 |
| --- | --- | --- |
| `test_start_gates.py` | start.sh 两道硬闸门：`run_all_result.json.date` 是系统当天；`pages/index.html` 无 `"cd">6位代码<` 硬编码行（正则与 `start.sh:128` 一致） | 4 |
| `test_backtest_stats.py` | `backtest.py --stats` 退出码、无异常栈、表头九列（策略/score/phase/样本/已回填/胜率/均盈%/均亏%/盈亏比）、数据行可解析、合计行 | 4 |
| `test_lessons_regressions.py` | #36 D-1 候选池（功能 + run() 接线 + 产物涨幅区间）、#43 gap 字段契约、#56 reasons 一律 list + 前端 `Array.isArray` 防御 | 14 |
| `test_dashboard_api.py` | `/api/dashboard` 顶层 `phase` 与 `run_all_result.json` 的 `sentiment.phase` 一致；嵌套 `result.sentiment.phase` 一致 | 3（默认跳过） |
| `test_doc_index.py` | lessons `## #N` / `## #N-A` 编号唯一（`#52-A`/`#52-B` 不算重复）；标题或前 5 行标「已作废」的条目不参与重复/条数；INDEX/lessons 头部 `N 条` 与非作废条目数一致；PROMPT 与 INDEX 版本一致；INDEX 的 skills 清单（数量/名称/版本）与 `skills/` 目录及 `.metadata.json` 吻合 | 4 |
| `test_release_checklist.py` | start.sh 是否执行 `backtest.py --weight`（或 `--all`）；`flask.pid` 是否已脱离 git 跟踪；`flask.pid` 是否被 `.gitignore` 命中 | 3 |
| `test_position_rules.py` | 目标仓位规格（按规格先写，允许失败）：RULES「情绪仓位」五档；单日新开 min(总仓,18)；单票 min(总仓/3,6)；max_stocks 3；`_calc_position` 按 phase 查表；banner/summary/start.sh/JSON 同用 `blow_up_true_rate`；归档 sentiment 三个新字段。第 6 项 `/api/dashboard` phase 一致性由 `test_dashboard_api.py` 覆盖 | 11 |

离线保证：lessons 用例把 `run_all.fetch_realtime` 替换为「一调用就失败」的桩；
`backtest.py --stats` 只做本地归档统计，不发网络请求；文档/清单用例只读文件与本地 git 索引。

## 当前基线（2026-12-17 现跑）

```text
$ python3 -m pytest -q
192 passed, 5 skipped, 4 subtests passed in 216.18s
```

- 合计 **197 项**（192 passed + 5 skipped，0 failed）；跳过的是 `/api/dashboard` 集成用例等需要 Flask/网络的项。
- 首版列的 10 条仓位规格用例已全部转绿（`test_position_rules.py` 11 项），下表保留作转绿条件追溯。
- 集成用例手动跑法见上；本次未跑。

## lessons 编号与条数口径

- 标题格式支持 `## #52` 和 `## #52-A` / `## #52-B`；完整编号（数字 + 后缀）不同即视为不同条目，**不算重复**。
- 标题或条目前 5 行出现「已作废」的条目 `obsolete=True`，**不参与**重复检测和条数统计。
- 条数口径 = 非作废标题数；`#52-A` / `#52-B` 各算 1 条；唯一基础编号只用于失败诊断，不作为条数声明口径。
- 真重复仍报错：两个 `#7`、两个 `#52-A` 等完整编号重复会失败。

## 首版失败项与转绿条件（已全部转绿，保留作追溯）

| 用例 | 当前事实 | 转绿条件 |
| --- | --- | --- |
| `test_rules_has_emotion_position_table` | RULES 只有「情绪闸门」，仓位列是 `0%/≤15%/...` 字符串，无「情绪仓位」表 | 新增 `RULES['情绪仓位']`：冰点 0 / 分歧 15 / 震荡 20 / 回暖 25 / 主升 30 |
| `test_daily_new_cap_is_min_total_18` | `_calc_position` 返回无单日新开字段 | 输出 `daily_new_pct = min(total_pos_pct, 18)`（或约定的等价字段名） |
| `test_per_stock_uses_total_divided_by_three` | 1 只候选时 分歧期单票=6%（按候选数分母），冰点期仍给 6% | 改为 `per_stock = min(total_pos_pct/3, 6)`，冰点 0 |
| `test_calc_position_matches_phase_table` | 旧字段极端值下五档都返回 15%，phase 不参与决策 | 改为按 `sent['phase']` 查「情绪仓位」表 |
| `test_calc_position_no_longer_reads_legacy_fields` | 源码仍读取 `blow_up_rate` / `max_lianban`，未读 `phase` | 删除旧分支，只按 phase 决策 |
| `test_frontend_banner_uses_true_rate` | [index.html](file:///workspace/banban-system-4urdv0vb/pages/index.html#L170) 的 `#banner` 用 `s.blow_up_rate` | 改用 `s.blow_up_true_rate` |
| `test_print_summary_uses_true_rate` | `print_summary` 用 `sent['blow_up_rate']` | 改用 `sent['blow_up_true_rate']` |
| `test_start_sh_summary_uses_true_rate` | [start.sh](file:///workspace/banban-system-4urdv0vb/start.sh#L53) 摘要用 `s["blow_up_rate"]` | 改用 `s["blow_up_true_rate"]` |
| `test_run_all_result_exposes_true_rate_basis` | sentiment 有 true rate，但无 `blow_up_basis` | JSON sentiment 增加 `blow_up_basis`（非空） |
| `test_archive_sentiment_has_true_rate_zbd_basis` | 归档 sentiment 只保留 phase/blow_up_rate/strategies_on/max_lianban | 归档增加 `blow_up_true_rate` / `zbd_count` / `blow_up_basis` |

仓位规格落地约定（测试按此写，若后端采用不同命名可同步调整用例）：
`RULES['情绪仓位']` 为 phase→数字的 dict（也兼容 `(phase, ..., 仓位)` 行列表）；
`_calc_position` 单日新开字段优先读 `daily_new_pct`（兼容 `daily_new_pos_pct` / `new_pos_pct`）；
“banner”指 `pages/index.html` 的 `#banner` 区块。第 6 项 `/api/dashboard` phase 一致性沿用
`test_dashboard_api.py`，默认跳过，手动跑法见上。

## 已知环境限制 / 残余差异（不通过放宽断言规避）

1. **日期闸门依赖当天数据**：系统日期 `2026-12-17`，`run_all_result.json` 的
   `date=20261217`，通过。隔天未跑 `bash start.sh` 时会失败，这是闸门本意，不能改断言。
2. **start.sh 路径**：`start.sh:8` 是 `cd "$(dirname "$0")"`，可在任意检出目录执行；
   写死路径只剩完成回显（`start.sh:204-206`）与部署 CLI 内置路径（`start.sh:163`，可用 `BANBAN_DEPLOY_CLI` 覆盖）。
3. **Flask 可能未安装**：本机系统 Python 3.13 无 `flask`（`ModuleNotFoundError`），
   所以集成用例默认跳过；仓库也没有 requirements.txt。手动安装方式见上。
4. **网络与 refresh-light 抖动**：默认套件零网络。集成用例需要东财/腾讯/新浪，且
   server 启动会跑 `run_all.py`。本次东财、新浪均返回 HTTP 200（未复现新浪 403），
   启动到就绪共约 14 秒；12~18 秒的 refresh-light 抖动本次未复现，保留为已知波动项。
   网络失败时用例会 `SkipTest`（等待超时）而不是伪装通过。
5. **/api/dashboard 的 phase 来源**：`server.py:523-527` 直接透传
   `run_all_result.json['sentiment']`（`phase` / `blow_up_true_rate`），不再本地算 `_calc_phase`；
   集成断言比对的是同源值，不再是两套公式。
6. **backtest --stats 依赖 history/**：若无归档文件，脚本走「无统计数据」分支，
   相关 3 个结构用例会 `skip` 并注明环境原因；有归档时才对表头/数据行做硬断言。
7. **不提交**：本目录只新增测试与说明；测试不改 `run_all.py / backtest.py / server.py / start.sh / pages/*`。
   跑集成用例后请按上面的步骤还原 `run_all_result.json`。
