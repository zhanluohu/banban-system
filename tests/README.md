# banban-system 回归基线（tests/）

最小、可重复的验收基线：只用 Python 标准库 `unittest`，不新增第三方依赖、不接 CI、不改业务代码。
所有命令都在仓库根目录执行。

## 怎么跑

```bash
# 默认套件（离线，约 0.1 秒；集成用例自动跳过）
python3 -m unittest discover -s tests -v

# 只跑某一类
python3 -m unittest tests.test_start_gates -v
python3 -m unittest tests.test_backtest_stats -v
python3 -m unittest tests.test_lessons_regressions -v
```

预期退出码为 0；`OK (skipped=3)` 是默认跳过 `/api/dashboard` 集成用例的正常结果。

### 手动跑 /api/dashboard 集成用例（默认跳过）

```bash
# 1) Flask 不在仓库依赖里，先装（示例用临时 venv，避免污染系统环境）
python3 -m venv /tmp/banban-venv
/tmp/banban-venv/bin/pip install flask

# 2) 备份会被 run_all.py 重写的结果文件
cp run_all_result.json /tmp/run_all_result.json.bak

# 3) 跑集成用例（起 server.py，等 full_refresh + light_refresh 完成）
BANBAN_RUN_INTEGRATION=1 /tmp/banban-venv/bin/python -m unittest tests.test_dashboard_api -v

# 4) 还原结果文件（集成用例会触发 run_all.py，改动 run_all_result.json）
cp /tmp/run_all_result.json.bak run_all_result.json
```

可选环境变量：`BANBAN_INTEGRATION_TIMEOUT=300`（等待服务就绪，默认 240 秒）。

## 覆盖内容

| 文件 | 验收线 | 用例数 |
| --- | --- | --- |
| `test_start_gates.py` | start.sh 两道硬闸门：`run_all_result.json.date` 是系统当天；`pages/index.html` 无 `"cd">6位代码<` 硬编码行（正则与 start.sh 第 75 行一致） | 4 |
| `test_backtest_stats.py` | `backtest.py --stats` 退出码、无异常栈、表头九列（策略/score/phase/样本/已回填/胜率/均盈%/均亏%/盈亏比）、数据行可解析、合计行 | 4 |
| `test_lessons_regressions.py` | #36 D-1 候选池（功能 + run() 接线 + 产物涨幅区间）、#43 gap 字段契约、#56 reasons 一律 list + 前端 `Array.isArray` 防御 | 14 |
| `test_dashboard_api.py` | `/api/dashboard` 顶层 `phase` 与 `run_all_result.json` 的 `sentiment.phase` 一致；嵌套 `result.sentiment.phase` 一致 | 3（默认跳过） |

离线保证：lessons 用例把 `run_all.fetch_realtime` 替换为「一调用就失败」的桩；
`backtest.py --stats` 只做本地归档统计，不发网络请求。

## 当前基线（2026-12-16）

默认套件：

```text
Ran 25 tests in 0.120s
OK (skipped=3)
```

- 通过 22，跳过 3（集成用例），失败 0。
- 集成用例手动结果（Flask 3.1.3 临时 venv）：`Ran 3 tests in 14.079s / OK`。
  - 该次运行 `run_all_result.json` 被 run_all.py 重写为 `date=20261216,
    blow_up_rate=59.1, blow_up_true_rate=67.9, phase=冰点/退潮`，已还原为原快照。
  - 两个炸板率都 ≥50，所以顶层 phase 恰好一致；这是数据相关结果，不是稳定保证（见下）。

## 已知环境限制 / 残余差异（不通过放宽断言规避）

1. **日期闸门依赖当天数据**：本次系统日期 2026-12-16，`run_all_result.json` 的
   `date=20261216`，通过。隔天未跑 `bash start.sh` 时会失败，这是闸门本意，不能改断言。
2. **start.sh 写死路径**：`start.sh:6` 是 `cd /workspace/banban-system`，部署 CLI 在
   `start.sh:80` 写死 `/data/user/plugins/...`。当前检出目录是
   `/workspace/banban-system-4urdv0vb`，因此**不执行 start.sh**；测试按同一判定逻辑直接校验产物。
   这是已知残余问题，需后端/运维决策，测试侧不修。
3. **Flask 可能未安装**：本机系统 Python 3.13 无 `flask`（`ModuleNotFoundError`），
   所以集成用例默认跳过；仓库也没有 requirements.txt。手动安装方式见上。
4. **网络与 refresh-light 抖动**：默认套件零网络。集成用例需要东财/腾讯/新浪，且
   server 启动会跑 `run_all.py`。本次东财、新浪均返回 HTTP 200（未复现新浪 403），
   启动到就绪共约 14 秒；12~18 秒的 refresh-light 抖动本次未复现，保留为已知波动项。
   网络失败时用例会 `SkipTest`（等待超时）而不是伪装通过。
5. **/api/dashboard phase 存在公式分叉（残余差异）**：
   `server.py:275-280` 的 `_calc_phase` 只用 ZTPool 内炸板率 `blow_up_rate`；
   `run_all.py:595-606` 用含跳水的 `blow_up_true_rate` 判 phase。
   当前快照是 `blow_up_rate=45.0 / blow_up_true_rate=59.3`：
   按 server 公式 45.0 < 50 会判「分歧期」，而归档 phase 是「冰点/退潮」——
   在这种「两率跨 50% 阈值」的行情下，集成断言会真实失败。
   本次实测两率都 ≥50 所以通过。该差异未修（不改业务代码），留给后端评估。
6. **backtest --stats 依赖 history/**：若无归档文件，脚本走「无统计数据」分支，
   相关 3 个结构用例会 `skip` 并注明环境原因；有归档时才对表头/数据行做硬断言。
7. **不提交**：本目录只新增测试与说明；测试不改 `run_all.py / backtest.py / server.py / start.sh / pages/*`。
   跑集成用例后请按上面的步骤还原 `run_all_result.json`。
