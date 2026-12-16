# PR #3 独立回归验收报告（2026-12-16）

## 0. 结论

| 验收项 | 结果 |
| --- | --- |
| pytest 全量（含 Flask 集成用例） | ✅ 通过：136 passed, 1 skipped, 4 subtests (8.00s) |
| `python3 run_all.py --check-registry` | ✅ 通过：14/14 项一致，退出码 0 |
| `bash start.sh` 退出码 | ✅ 通过：exit 0（策略引擎 9 秒） |
| JSON `date` = 今天 20261216 | ✅ 通过 |
| `pages/index.html` 无硬编码 6 位个股代码 | ✅ 通过 |
| 页面 STRATS 与 manifest/后端策略清单一致 | ✅ 通过（11/11，顺序完全一致） |
| 附加：`/api/dashboard` 与 `run_all_result.json` 的 phase/炸板率口径一致 | ✅ 通过 |

**判定：未发现阻断缺陷，PR 可接受回归。** 本任务只跑检查，未改动任何源码、未合并、未推送、未触碰 PR 分支。

---

## 1. 验证对象与环境

**仓库**：https://github.com/zhanluohu/banban-system

**PR #3**：`fix: 一批小修 (start.sh cwd / s11 卡片 / 仓位文档 / 影子权重 / 炸板率口径 / QSPool 量比)`

| 项 | 值 |
| --- | --- |
| 源分支 | `fix/batch-minor-20261216` |
| PR head | `2eacef9df0ff31572d3b251d07312fa70115418c`（本次检出目标） |
| 目标分支 base | `main` @ `f0e68473cb1efaa0d0731e9c50e272a5b42b9fe9` |
| 状态 | 已合并（merged_at 2026-12-16T15:38:16Z），merge commit `447d6f6` |
| 规模 | 5 commits / 5 files / +34 −10 |

**检出方式**（未使用 `checkout` 切换主工作区分支，避免污染仓库状态）：

```bash
cd /workspace/banban-system-tnop8w0f
git fetch --no-tags --depth=50 origin +refs/pull/3/head:refs/remotes/pr/3-head
git worktree add --detach /tmp/banban-pr3 2eacef9df0ff31572d3b251d07312fa70115418c
cd /tmp/banban-pr3 && git rev-parse HEAD   # 2eacef9...
```

**检出目录与 start.sh 的 cd 是否一致**：一致。head 版 `start.sh` 已把写死的 `cd /workspace/banban-system` 改为 `cd "$(dirname "$0")"`，因此在任意目录检出都能落到脚本所在目录。实测从 `/tmp` 调用 `bash /tmp/banban-pr3/start.sh` 成功（exit 0），证明该修复生效。

**环境前提**：

| 前提 | 状态 |
| --- | --- |
| 系统日期为当天 | ✅ `date +%Y%m%d` → `20261216` |
| Flask 可用 | ✅ 3.1.3（`/home/trae/.local/lib/python3.13/site-packages/flask`） |
| 检出目录 = start.sh 执行目录 | ✅ 由 `cd "$(dirname "$0")"` 保证 |
| Python | 3.13.5（`/usr/bin/python3`，`python3` 被 `/usr/local/bin/python3` launcher 转发） |

---

## 2. 逐项结果

### 2.1 pytest 全量

**命令（含集成用例）**

```bash
cd /tmp/banban-pr3
BANBAN_RUN_INTEGRATION=1 python3 -m pytest -q -rs
```

**结果**：`136 passed, 1 skipped, 4 subtests passed in 8.00s`，退出码 0。

唯一跳过项按设计跳过（数据依赖，不是失败）：

```
SKIPPED [1] tests/test_backtest_stats.py:95: 当前没有已回填样本，--stats 按设计不输出合计行
```

**环境修正记录（重要，复现时必看）**：默认跑 `python3 -m pytest -q` 只能得到 `132 passed, 5 skipped`，其中 4 条 `tests/test_dashboard_api.py` 集成用例被跳过，原因写的是 "Flask 未安装"，但 Flask 实际已装。根因：`python3` 是 `python-mcp-launcher.py` 包装器，`python3 -m pytest` 会被解析到独立的临时环境（内含 pytest 9.1.1，但没有 Flask），因此测试内 `import flask` 失败（`HAS_FLASK=False`）。环境修复（不改仓库、不动闸门）：

```bash
/usr/bin/python3 -m pip install --user --break-system-packages "pytest>=8"
# 之后 pytest 与 Flask 同解释器，python3 -m pytest --version 不再出现 "Resolving missing Python module"
```

**等价复验（不想装 pytest 时的官方手动方式，已实测通过）**

```bash
cd /tmp/banban-pr3
BANBAN_RUN_INTEGRATION=1 python3 -m unittest tests.test_dashboard_api -v
# test_blow_up_rate_uses_true_caliber ... ok
# test_dashboard_has_core_keys ... ok
# test_nested_result_phase_matches_artifact ... ok
# test_top_level_phase_matches_artifact ... ok
# Ran 4 tests in 4.035s / OK
```

**关键用例覆盖（与 lessons 对齐）**

| 文件 | 覆盖点 |
| --- | --- |
| `tests/test_start_gates.py` | 两道硬闸门：JSON date=今天、index.html 无硬编码股票行、JSON 驱动 |
| `tests/test_lessons_regressions.py` | #36 候选池用 D-1 涨停池、#43 zt_list 无 gap 字段、#56 reasons 一律 list + 前端 `Array.isArray` 防御 |
| `tests/test_backtest_stats.py` | `backtest.py --stats` 输出结构 |
| `tests/test_dashboard_api.py` | `/api/dashboard` 顶层 phase == `run_all_result.json.sentiment.phase`；顶层炸板率为全市场真值口径 |

### 2.2 策略注册表自检

```bash
cd /tmp/banban-pr3 && python3 run_all.py --check-registry
```

**结果**：退出码 0，`14/14 项一致`。

```
🧾 策略注册表自检 — strategy_manifest.json (version v3.3, updated 2026-12-16)
  ✅ manifest 结构  ✅ 影子策略约束  ✅ RULES['策略']  ✅ STRATEGY_HOLD
  ✅ weights mapping 顺序  ✅ 冰点降级元组顺序  ✅ print_strategy  ✅ print_summary labels
  ✅ counts 顺序  ✅ 输出 JSON key  ✅ push_notify 集合  ✅ backtest STRATEGY_KEYS/FULL
  ✅ start.sh keys/labels  ✅ index.html STRATS
  结果: 14/14 项一致  → 退出码 0
```

### 2.3 start.sh 闸门等价检查

**命令**（从无关目录调用，同时验证 cwd 修复；为避免对外真实发布，故意把部署 CLI 指向不存在的路径，部署不在本次闸门内）

```bash
cd /tmp && BANBAN_DEPLOY_CLI=/nonexistent/trae-deploy bash /tmp/banban-pr3/start.sh
echo $?      # 0
```

**结果**：`START_EXIT=0`，策略引擎耗时 9 秒。日志关键行：

```
✅ 策略引擎跑完 (9秒)
✅ 数据新鲜度校验通过: 20261216
📊 情绪: 冰点/退潮 | 炸板率: 73.58% | 最高板: 3
⚙️ 追板: ❌暂停 → 空仓!
✅ 页面自检通过 (无硬编码股票)
✅ 页面 STRATS 顺序与 manifest front.order 一致
⚠️ 部署跳过 (CLI 不可用, 来源: env (BANBAN_DEPLOY_CLI))   ← 本次故意跳过，非失败
```

**闸门 1：JSON date 为当天**

```
$ date +%Y%m%d            → 20261216
run_all_result.json.date  → 20261216   （time: 2026-12-16 23:41:11）
pages/run_all_result.json → 20261216   （部署副本同步）
```

**闸门 2：页面无硬编码 6 位股票代码**

```bash
grep -cE '"cd">[0-9]{6}<' pages/index.html      # 0（start.sh 内置同款正则）
grep -oE '[0-9]{6}' pages/index.html | sort | uniq -c
#   1 000001   1 399001   1 399006   ← 大盘指数代码（sh000001/sz399001/sz399006），非个股
#   1 121922   1 243044   1 300000   ← CSS 色值 / 定时器毫秒数
```

结论：无个股代码残留。

**闸门 3：页面 STRATS 与 manifest/后端策略清单一致**

```
page keys : ['s8_prev_day_setup','s_weak_turn','s7_charge_alert','s1_chase_next_day','s3_eod_buy',
             's5_two_board_relay','s2_intraday_predict','s4_eod_predict_next','s6_dragon_pullback',
             's10_dragon_tiger','s11_pre_ambush']
manifest  : 同上（按 front.order 排序）
MATCH: True
```

### 2.4 附加：PR 改动点定向复核（不在原始清单内，但属于本次改动风险点）

1. **`/api/dashboard` 炸板率口径 + phase 一致性**（PR 修改 `server.py`）：手工起服务后比对

```
dashboard.phase          = 冰点/退潮   == artifact 冰点/退潮     MATCH: True
blow_up_rate      = 73.58  == sentiment.blow_up_true_rate
blow_up_rate_pool = 56.25  == sentiment.blow_up_rate（池内旧值保留）
rate_caliber      = full_market == sentiment.rate_caliber
max_lb = 3   degraded = False
```

2. **`run_all.py` QSPool 量比字段修复**（`lb` 原误用连板字段 `lbc`）：注入样本复现

```
注入 lb=4.7 / lbc=2 → 输出 lb=4.7（reasons 含“量比4.7”），未误取 lbc=2
空池 → [] ；坏 JSON → [] ；http_get 返回 None → []（无异常抛出）
```

实盘结果侧证：`s11_pre_ambush` 输出 `lb` 为 2.2 / 4.5 / 5.8 等非整数值（旧逻辑只会是 1/2/3 这类整数）。

3. **`run_all.py` 权重导出跳过影子策略**：`BY_SHORT` 中 `shadow=True` 仅有 `s11`；对应用例 `tests/test_s11_shadow.py::test_weights_export_excludes_shadow` 通过。

4. **`pages/index.html`（s11 卡片等）**：JS 静态语法检查通过

```bash
node --check /tmp/pr3_page.js      # 退出码 0；s11_pre_ambush 卡片存在
```

---

## 3. 未覆盖项与残余差异（如实记录，不代替 PR 修复）

| 项 | 说明 |
| --- | --- |
| 真实浏览器渲染未做 | 本任务浏览器运行在独立沙箱，无法访问 Agent 沙箱的 `localhost:5055`，故改用 `node --check` + pytest 前端守卫（`test_frontend_has_shadow_card`、reasons 的 `Array.isArray` 断言）替代。若需补做：`bash start_flask.sh` 后打开 `http://localhost:5055/`，查 Console 报错与 s11 卡片渲染。 |
| 部署步骤未真实执行 | 通过 `BANBAN_DEPLOY_CLI=/nonexistent/...` 让 start.sh 走“部署跳过”分支，避免对 `37q43okmd7zywz20dm3` 站点产生对外发布副作用；部署不属于本次验收闸门。 |
| 本网络 `push2.eastmoney.com` 不可达 | 运行期日志出现 `RemoteDisconnected` 并 3 次重试失败，随后降级为 `hybk_stats` 归因（`⚠️ 东财 push2 接口不可达, 板块 Top 降级`），有 WARNING 日志、非静默 `except: pass`，闸门仍通过。此为环境网络差异，非 PR 缺陷。`push2ex.eastmoney.com`、`qt.gtimg.cn` 正常。 |
| `s7 冲板预警` 无自动化用例 | `scan_charge_watch` 的 QSPool 量比修复目前只有本次注入式验证覆盖，仓库无对应回归用例（属测试缺口，非失败）。 |
| `test_backtest_stats.py` 有 1 条按设计跳过 | 依赖“已回填样本”，当前归档无 ≥5 天持有期样本，非失败。 |
| 副作用说明 | `start.sh` 运行会重写 `run_all_result.json`、`pages/run_all_result.json` 与 `history/2026-12-16.json`（测试产物）；源码零改动（`git status` 仅这两个数据文件变更）。 |

---

## 4. 复验命令（可整段复制执行）

```bash
set -e
REPO=/workspace/banban-system-tnop8w0f
cd "$REPO"
git fetch --no-tags --depth=50 origin +refs/pull/3/head:refs/remotes/pr/3-head
rm -rf /tmp/banban-pr3
git worktree add --detach /tmp/banban-pr3 2eacef9df0ff31572d3b251d07312fa70115418c
cd /tmp/banban-pr3

# 0) 环境前提
date +%Y%m%d                                   # 必须等于今天
python3 -c "import flask; print(flask.__file__)"

# 1) pytest 全量（需 pytest 与 Flask 同解释器，见 2.1 环境修正）
BANBAN_RUN_INTEGRATION=1 python3 -m pytest -q -rs

# 2) 注册表自检
python3 run_all.py --check-registry

# 3) start.sh 闸门
cd /tmp && BANBAN_DEPLOY_CLI=/nonexistent/trae-deploy bash /tmp/banban-pr3/start.sh; echo "EXIT=$?"
cd /tmp/banban-pr3
python3 -c "import json;print('date=',json.load(open('run_all_result.json'))['date'])"
grep -cE '"cd">[0-9]{6}<' pages/index.html || true

# 4) 收尾（清理临时 worktree）
cd "$REPO" && git worktree remove --force /tmp/banban-pr3
```

---

## 5. 操作合规声明

- 未修改任何业务代码、阈值、测试用例；仅在 `/tmp/banban-pr3` 的临时 worktree 上运行检查。
- 未合并、未推送、未切换到 PR 源分支；主工作区仓库仍在其原分支 `trae/agent-5536926aa9741382`，无 detached HEAD。
- 唯一新增文件是本报告（工作区内未提交文件）。
