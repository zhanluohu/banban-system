# PR #16 评审报告 — docs: HANDOFF 同步 --intraday 与防幻觉工具

| 项 | 值 |
|---|---|
| 仓库 | zhanluohu/banban-system（默认分支 `main`） |
| PR | [#16](https://github.com/zhanluohu/banban-system/pull/16) |
| 事件 | `pr.opened`，触发人 `zhanluohu` |
| 评审范围 | 只读评审；不合并、不推送、不改 PR 分支 |
| 评审时间 | 2026-12-17 13:05–13:13（Asia/Shanghai） |
| 评审基线 | PR head `1efb6a4` / base `ddfa6dc` / 合并提交 `e91f94b` |

**一句话结论**：改动范围干净（单文件 `HANDOFF.md`，纯文档），回归、注册表、四道闸门全部通过，但文档内有 **2 处行号锚点与代码不符（P1）**，其中 1 处指向的行根本没有 `exit 1`。判定「需修改（不阻断）」——因 PR 已在 13:01 被合并进 `main`，必须用补丁 PR 修这两处。

---

## 1. PR 事实与改动范围

### 1.1 取 diff 的方式（可复现）

```bash
git fetch origin refs/pull/16/head:pr16      # → 1efb6a46b01a24aed6553dc134f87f8ec08d4abb
git merge-base pr16 <base>                     # base = ddfa6dc
git diff --name-status ddfa6dc pr16            # 真实 PR diff
```

GitHub API（未认证的 REST 被限流，改用已登录的 `gh`）与本地 git 结论一致：

| 项 | 值 | 来源 |
|---|---|---|
| PR state | **MERGED**（不是 open） | `gh pr view 16` |
| mergedAt | 2026-12-17T05:01:15Z（北京时间 13:01:15） | `gh pr view 16` |
| mergeCommit | `e91f94b610d9a6d702256fde9256215f966b3248` | `gh pr view 16` |
| changedFiles | 1（`HANDOFF.md`，+80 −70） | gh / `git diff --stat` |
| headRefName | `docs/handoff-current` | gh |
| `git diff pr16 main` | **空**（main 的树 == PR head 的树） | 本地 git |
| open PR 数 | 0 | `gh pr list --state open` |

> 说明：事件给的是 `pr.opened`，实际该 PR 已被 squash 合并，本环境 `main`（`e91f94b`）就是合并结果。因此本次评审性质是**合并后复核**，发现的问题需要以「跟进 docs PR」的方式修，不能再改本 PR。
> 另注：本环境克隆把 `main` 压成了单提交（无父），所以 `git log --all --grep='HANDOFF 同步'` 同时命中 `e91f94b`（main）与 `1efb6a4`（PR head），但 `git diff pr16 main` 为空足以证明 `main` 已含该改动。

### 1.2 改动文件与影响面

| 文件 | 变更 | 是否触及关键面 |
|---|---|---|
| `HANDOFF.md` | +80 / −70 行 | 文档 |

| 影响面 | 是否触及 | 证据 |
|---|---|---|
| 情绪阈值 / 情绪闸门 | **否** | `run_all.py` 未改，无 diff |
| 策略规则（s1~s11 / shadow / 涨停池） | **否** | 未改 `run_all.py`、`weak_turn.py`、`strategy_manifest.json` |
| 数据源（东财 / 腾讯 / 新浪 / 同花顺） | **否** | 无抓取代码变更 |
| 部署脚本 | **否** | 未改 `start.sh` / `start_flask.sh`，只是文档里引用其行号 |
| 前端 | **否** | 未改 `pages/index.html` |
| 测试 / CI | **否** | 未改 `tests/`、`.github/workflows/tests.yml` |
| 依赖 | **否** | 未改 `requirements-dev.txt`，第三方依赖仍只有 Flask |

> 注意：`git show --stat e91f94b` 会显示几十个文件，那是本环境把 main 压成单提交造成的假象，**不是** PR 的改动范围；PR 的真实 diff 以 `git diff ddfa6dc pr16` 为准。

---

## 2. 回归与闸门

### 2.1 环境前提（先确认，未放宽）

| 前提 | 实测 | 结论 |
|---|---|---|
| 系统日期 | `2026-12-17`（`date +%Y%m%d` = `20261217`） | ✅ 新鲜度闸门可用 |
| Python | 3.13.5 | ✅ |
| Flask | 3.1.3 已安装 | ✅ `start_flask.sh` 无需 pip |
| 根 JSON | `date=20261217 time=2026-12-17 12:42:21 phase=分歧期` | ✅ |

无环境阻塞项。

### 2.2 回归结果

| 项 | 命令 | 结果 | 与 PR 声明是否一致 |
|---|---|---|---|
| 全量回归 | `python3 -m pytest -q` | **192 passed, 5 skipped, 4 subtests passed in 254.43s**，exit 0 | ✅ 数量一致（192/5/4）；耗时 254s > 文档写的 185s，是本沙箱慢，非文档错误 |
| 策略注册表 | `python3 run_all.py --check-registry` | **14/14 项一致**，exit 0 | ✅ 与 HANDOFF §10.2 一致 |
| JSON 契约闸门 | `python3 tools/validate_result.py` | `✅ 11 策略 / 48 条候选 / hot_boards 存在`，exit 0 | ✅ |
| 文档数字闸门 | `python3 tools/check_doc_numbers.py` | `✅ 共比对 34 处（行数 11 / lessons 6 / 策略数 17）`，exit 0 | ✅ 与 PR 描述「34 处一致」一致 |

失败项：**0**。

### 2.3 `start.sh` 闸门等价检查

按验收要求逐条等价核对（未整段执行 `bash start.sh`，理由见 2.4）：

| 闸门 | 等价检查 | 结果 |
|---|---|---|
| 新鲜度（`start.sh:69-75`） | 读根 JSON `date` 与 `date +%Y%m%d` 比对 | ✅ `20261217` == 今天 |
| 页面硬编码股票（`start.sh:128-131`） | `grep -nE '"cd">[0-9]{6}<' pages/index.html` | ✅ 无命中 |
| 页面 STRATS 顺序（`start.sh:134-156`） | 用 `start.sh` 内同一段 python 解析 `const STRATS` 与 `strategy_manifest.json` 的 `front.order` | ✅ 11 项完全一致 |
| JSON 结构（`start.sh:157-161`） | `python3 tools/validate_result.py` | ✅ exit 0 |

### 2.4 未执行的项与理由

- **未跑完整 `bash start.sh`**：该命令在 `full` 模式会 `backtest.py --archive/--weight` 写 `history/` 与 `strategy_weights.json`，并在最后真实调用部署 CLI 发布线上，属于「会改仓库与线上」的副作用，不适合在只读评审里执行。
- 补偿手段：`start.sh` 的模式分支（`full` / `--intraday` / 未知参数 `exit 2` / 盘中部署失败 `exit 1`）由 `tests/test_start_modes.py`（6 条）用桩脚本覆盖，本次全量 pytest 已跑过并通过。
- 记为**未覆盖项**（非阻塞）：`--intraday` 的真实部署耗时（HANDOFF 写 35s）与 `full` 的 36s 均为「PR #13 实测」转述，本次未复验。

### 2.5 GitHub 侧 CI 与可合并状态

| 提交 | 工作流 | 结论 |
|---|---|---|
| `1efb6a4`（PR head） | tests / pytest | **success**（两次运行 05:00:40、05:00:53） |
| `e91f94b`（合并后 main） | tests / pytest | **success**（05:01:18） |
| `ddfa6dc`（base） | tests / pytest | success（05:03:12） |

`mergeable` / `mergeStateStatus` 现为 `UNKNOWN`：PR 已合并，GitHub 不再计算。合并前 CI 为绿。

---

## 3. 规范评审

### 3.1 口径单一来源

| 检查点 | 结论 |
|---|---|
| gap / 胜率口径 | ✅ HANDOFF 把唯一来源指到 `docs/口径-gap与胜率归因.md`，并在 §12 明确「s1 实盘 D0 gap 与回测 D+1 gap 不等价」，没有自造第二套数字 |
| 情绪口径 | ✅ 只引用 `sentiment` 作为唯一真值（`run_all.py:1723-1736`），未在文档里另立阈值 |
| 策略数 | ✅ 全篇 11 策略，与 `strategy_manifest.json` 一致，`--check-registry` 14/14 |
| 与团队约定的优先级顺序 | ⚠️ HANDOFF §1 自述优先级为「代码 > docs/口径 > INDEX.md > PROMPT.md > lessons 旧条目」，团队规范是「代码 > INDEX.md > HANDOFF.md > PROMPT.md > lessons 旧条目」。差异在于把 `docs/口径` 提到 INDEX 之前、且未标明 HANDOFF 自身排位。属表述差异，不构成错误，建议下次顺手对齐。 |

### 3.2 lessons.md 红线

| 检查点 | 结论 |
|---|---|
| 编号连续、无重复 | ✅ 59 个 `## #N` 标题，`#52` A/B 两条，无其它重复；有效 58 条（`#24` 作废不计），与 HANDOFF / INDEX 的「58 条」一致 |
| `#24` 作废、`#42` 不作设计依据 | ✅ HANDOFF §1、§12 均有显式声明 |
| `#57 → #63`（重复编号修复） | ✅ `memory/lessons.md` 现存 `#63`（冰点 0 仓铁律），HANDOFF §2 的描述准确 |
| 是否新增/改动教训 | ✅ 未改 `memory/lessons.md`，本 PR 未新增踩坑条目，符合「文档同步」定位 |

### 3.3 文档数字 / 命令与代码是否一致

抽样复核 30+ 处（`sed -n "<行>p"` 逐条比对内容，非仅看行号范围）：

**一致（节选）**

| 锚点 | 实际内容 | 结论 |
|---|---|---|
| `start.sh` 全篇 | 208 行；13-23 模式解析、44-66 仅 full、48/52/57/63 四步、69-75 新鲜度、124 `cp`、125-126 组装、128-131 硬编码自检、134-156 STRATS 自检、157-161 JSON 闸门、162-173 CLI 三级解析、175 SITE_ID、178 exec_cfg、181 部署、198-208 回显 | ✅ 20 处全部命中 |
| `start.sh:10` | `cd "$(dirname "$0")"` | ✅ |
| `start.sh:3` / `:204-206` | 用法注释 / 三行写死 `/workspace/banban-system` 的回显 | ✅ |
| `run_all.py:137 / 102 / 1723 / 2519 / 2529 / 2674-2680 / 2707 / 2749 / 1395 / 1403 / 133-134` | `assert_rules_ready` / `print_rules_banner` / sentiment dict / `def run()` / `scan_today_limit_up` / 冰点清空 / `build_data_freshness` / `push_notify` / 妖股榜 / `sealed_codes` / banner 路径 | ✅ 全部命中且语义正确 |
| `server.py:213 / 341 / 374 / 492 / 546` | 写死日期健康探测 / `full_refresh` / `refresh_loop` / `/api/dashboard` / `BANBAN_PORT` | ✅ |
| `pages/index.html:96 / 236 / 626 / 697 / 711` | 刷新按钮 / `renderAll` / `loadStatic` / `refreshSnapshot` / 60s s7 轮询 | ✅ |
| 文件行数表 | `run_all.py 3071`、`server.py 559`、`backtest.py 701`、`backtest_history.py 1639`、`start.sh 208`、`start_flask.sh 34`、`pages/index.html 716`、`INDEX.md 356`、`INDEX_MAP_V2.md 279`、`PROMPT.md 143`、`lessons.md 995` | ✅ `wc -l` 全部一致 |
| `tools/` 三脚本行数 | `validate_result.py 184`、`check_doc_numbers.py 163`、`review_stats.py 168` | ✅ |
| `docs/` 5 文件、`文档漂移台账.md` 39 行 / 20 条 / 阻断 0 | — | ✅ |
| `--intraday` 用法 | 「位置参数，不是子命令」；`bash start.sh --intraday` | ✅ 与 `start.sh:13-23` 一致 |

**不一致（必须修 / 建议修）**

| # | 位置 | 文档写的 | 代码实际 | 级别 |
|---|---|---|---|---|
| M1 | `HANDOFF.md:36` | 线上站点默认 `SITE_ID` 锚点 `start.sh:170` | `start.sh:175` 是 `SITE_ID="${BANBAN_SITE_ID:-37q43okmd7zywz20dm3}"`；**170 行是 `CLI="$CLI_SHARED"; CLI_SRC="shared"`**。同一文档 `:494`、`:668` 都写 175，自相矛盾 | **P1 必须修** |
| M2 | `HANDOFF.md:52` | 「盘中部署失败 `exit 1`（`181-185`）」 | `exit 1` 在 `start.sh:190`，盘中失败分支是 `186-190`；181 是部署命令、185 是「✅ 部署成功」。按文档去 grep 181-185 找不到任何 `exit 1` | **P1 必须修** |
| S1 | `HANDOFF.md:486-487` | `184-191` 部署成功 + 盘中失败；`192-196` 默认模式告警 | 成功 `184-185`、盘中失败 `186-190`、默认分支 `else` 在 `191` 起，告警段应是 `191-196`。当前分组把 `191`（`else`）算进了盘中分支 | P2 |
| S2 | `HANDOFF.md:38` | 「本次观测（约 12:30）… `time=2026-12-17 12:23:34`（`aa01ac6` 合并后产物）」 | 文档头部已把基准推进到 `ddfa6dc`，当前根 JSON 是 `12:42:21`。该条仍是旧基准产物，与「所有数字以 ddfa6dc 重算」的声明不协调 | P2 |
| S3 | `HANDOFF.md:512` | `memory/lessons.md:980` | 980 行是空行，`## #63` 标题在 **981** 行 | P3 |
| S4 | `HANDOFF.md:605` | 漂移台账 #7 在 `docs/文档漂移台账.md:19` | 实际在 **17** 行（19 行是 #9）。此行本次被 PR 改过（177→192），顺手修更划算 | P3 |
| S5 | `tools/check_doc_numbers.py`（不在本 PR diff 内） | — | 该脚本 `DOCS = ["INDEX.md", "INDEX_MAP_V2.md", "agents/PROMPT.md"]`，**不含 HANDOFF.md**。而 HANDOFF 恰恰是行号引用最密集的文档，M1/M2 这类错误 CI 抓不到 | 建议项 |
| S6 | PR 描述 | 「HANDOFF 中 113 个文件:行号引用全部在文件范围内」 | 只做了「行号 ≤ 文件总行数」的范围校验；M1/M2 都通过范围校验但内容错。范围校验不足以替代内容校验 | 建议项 |

### 3.4 是否同步 INDEX.md / PROMPT.md / lessons

- 本次未改策略数、JSON 字段、lesson 编号、启动命令语义，因此 `INDEX.md`、`INDEX_MAP_V2.md`、`agents/PROMPT.md`、`memory/lessons.md` **本次无需联动修改**。
- `INDEX.md` 中确实仍有 3 条已知漂移（s9/s11 冰点语义、`run_all_result.json` 33K、文件清单旧数字），HANDOFF §12 已如实登记，且 `check_doc_numbers` 已守护行数/lessons/策略数三类，处理方式符合「先记账不逐条开 PR」的约定。
- 缺口在**守护范围**：HANDOFF 自身不在校验清单内（见 S5）。

### 3.5 是否动禁区

| 禁区 | 结论 |
|---|---|
| 站点 ID `37q43okmd7zywz20dm3` | ✅ 未改（文档仅转述） |
| 部署 CLI 路径（builtin / shared） | ✅ 未改 |
| 主板边界 300/301/688/8xx/4xx 硬过滤 | ✅ 未改；HANDOFF 引用的 `run_all.py:199-205`（`is_mainboard` 白名单）、`289-291`（池过滤）实际存在且语义正确 |
| 第三方依赖只允许 Flask | ✅ 未改 `requirements-dev.txt` |
| 引数据库 / 消息队列 / 容器 / 新 CI 框架 | ✅ 未引入 |
| 静默兜底 `except: pass` | ✅ 无代码改动 |

### 3.6 一条附带事实纠正（供团队知识库更新）

团队背景里写「`start.sh` 写死 `cd /workspace/banban-system`，在别的检出目录执行会失败」——**代码不是这样**：`start.sh:10` 是 `cd "$(dirname "$0")"`，只有回显文案 `start.sh:3`、`204-206` 和 `run_all.py:133-134` 写死了路径。本 PR 的 HANDOFF §3.1 已把这个纠正写对，建议同步修订团队背景描述（事实源优先级：代码 > 文档）。

---

## 4. 评审结论

### 4.1 判定：**需修改（不阻断）**

- 改动是纯文档、单文件，未触及情绪阈值 / 策略规则 / 数据源 / 部署脚本 / 前端 / 测试，未动任何禁区，回归与四道闸门全绿 —— 从「会不会跑坏系统」看**没有阻断理由**。
- 但 HANDOFF 的全部价值在于行号与数字可信，本次存在 2 处 P1 锚点错误，其中 M2 让人无法按文档定位「盘中部署失败 exit 1」，M1 与同文档另外两处结论冲突。
- 由于 PR #16 已于 2026-12-17 13:01 合并（`e91f94b`），上述必须修复项需以**跟进 docs PR** 落地；本报告不合并、不推送、不改 PR 分支。

### 4.2 必须修复项

| # | 文件:行 | 现状 | 改为 | 依据 |
|---|---|---|---|---|
| M1 | `HANDOFF.md:36` | `（默认 \`SITE_ID\`，\`start.sh:170\`）` | `start.sh:175` | `start.sh:170` = `CLI="$CLI_SHARED"`；`start.sh:175` = `SITE_ID="${BANBAN_SITE_ID:-37q43okmd7zywz20dm3}"`；同文 `:494`、`:668` 已是 175 |
| M2 | `HANDOFF.md:52` | `盘中部署失败 \`exit 1\`（\`181-185\`）` | `186-190`（`exit 1` 在 190） | `start.sh:186` 是 `elif [ "$MODE" = "intraday" ]`，`190` 是 `exit 1`；181/185 分别是部署命令与成功回显 |

### 4.3 建议项

| # | 位置 | 建议 |
|---|---|---|
| S1 | `HANDOFF.md:486-487` | 改为 `184-185`（成功）/ `186-190`（盘中失败）/ `191-196`（默认模式软失败），或合并成一行 `184-196` 并注明三段含义 |
| S2 | `HANDOFF.md:38` | 把「本次观测」的产物时间改为 `2026-12-17 12:42:21`，或明确标注「该观测取自 `aa01ac6`，仅作历史留痕」 |
| S3 | `HANDOFF.md:512` | `memory/lessons.md:980` → `:981` |
| S4 | `HANDOFF.md:605` | `docs/文档漂移台账.md:19` → `:17` |
| S5 | `tools/check_doc_numbers.py:17` | 把 `HANDOFF.md` 纳入 `DOCS`；因其大量引用「旧提交/旧数字」叙述，直接纳入会误报，建议先设计白名单（如只校验「文件名 + N 行」表格与 `start.sh:N` 形式），并用 `sed -n` 做内容级校验而不只是范围校验 |
| S6 | PR 描述 / 后续评审模板 | 「行号引用全部在文件范围内」不作为通过依据，至少抽样 `sed -n "<行>p"` 核对内容（本次 M1/M2 正是范围校验漏掉的） |
| S7 | `docs/文档漂移台账.md:17`（#7） | 该行仍写「177 passed」，HANDOFF §12 已指出但台账未回填；建议改 192 或追加「已修于 e91f94b」 |
| S8 | `tests/README.md:20-21`、`:57-63` | 仍写「10 个已知失败 / Ran 43 tests」，实际 192 passed / 5 skipped；已在台账 #7 记账，建议单开小 PR 修（不属本 PR 范围） |

### 4.4 复验命令

```bash
# 1) 回归（本沙箱实测 254s）
python3 -m pytest -q

# 2) 策略注册表（期望 14/14，exit 0）
python3 run_all.py --check-registry

# 3) 部署前四道闸门（等价）
python3 -c "import json,datetime;d=json.load(open('run_all_result.json'));print(d['date'], datetime.date.today().strftime('%Y%m%d'))"
grep -nE '"cd">[0-9]{6}<' pages/index.html || echo "无硬编码股票"
python3 - <<'PY'
import json,re
m=json.load(open('strategy_manifest.json',encoding='utf-8'))
src=open('pages/index.html',encoding='utf-8').read()
keys=re.findall(r"\{key:'([^']+)'",src.split('const STRATS = [',1)[1].split('];',1)[0])
want=[s['key'] for s in sorted(m['strategies'],key=lambda s:s['front']['order'])]
print('STRATS 一致' if keys==want else 'STRATS 不一致')
PY
python3 tools/validate_result.py
python3 tools/check_doc_numbers.py

# 4) 修完上面 M1/M2 后，逐条核对锚点内容（不要只看行号范围）
sed -n '175p' start.sh      # 期望 SITE_ID=...
sed -n '186,190p' start.sh  # 期望 elif intraday ... exit 1
sed -n '36p;52p' HANDOFF.md # 期望 175 与 186-190
```

### 4.5 回滚方式

本 PR 为纯文档改动：

- 若需整体回退 HANDOFF 到合并前版本：`git checkout ddfa6dc -- HANDOFF.md`（或 `git revert e91f94b`）。
- 若只回退 M1/M2 的修复补丁：单独 revert 那个 docs PR 即可，不涉及任何代码、数据、部署产物。
- 风险面：零（无代码/数据/配置变更，`history/` 与线上静态 JSON 均未受影响）。

### 4.6 过期文档同步清单

| 文档 | 本次是否需要改 | 说明 |
|---|---|---|
| `HANDOFF.md` | **是**（已合并，需跟进补丁） | 仅 M1、M2 两处行号；S1–S4 可同批 |
| `INDEX.md` | 否 | 未改策略数/字段/命令/闸门语义；其自身 3 条漂移已由 HANDOFF §12 登记 |
| `INDEX_MAP_V2.md` | 否 | 同上 |
| `agents/PROMPT.md` | 否 | 启动语义（`--intraday`）在 PR #13 时已同步 |
| `memory/lessons.md` | 否 | 无新增教训；`#63` 等编号未变 |
| `docs/文档漂移台账.md` | **建议** | #7 的「177 passed」需回填为 192（或追加已修记录） |
| `tests/README.md` | **建议（另开 PR）** | 基线仍写 10 failed / 43 tests |
| 团队背景描述（start.sh 写死 cd） | **建议** | 实际是 `cd "$(dirname "$0")"`，需纠正描述 |

---

> 第 5 部分（后续补充）待合并，本报告仅含第 1–4 部分。
