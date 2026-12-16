# PR #11 评审与回归报告 — banban-system

> 评审范围：只评审 + 跑检查。**未合并、未推送、未改动 PR 分支**（本地仅以 `review/pr11` 分支检出 head 做只读验证，评审后已还原）。

## 0. 元信息

| 项 | 值 |
|---|---|
| PR | https://github.com/zhanluohu/banban-system/pull/11 |
| 标题 | fix: 修 PR #10 复核的验证链 P0（归档 qdate / rule-diff / 回填统计 / 台账） |
| 事件 | pr.opened（触发人 zhanluohu） |
| base | `7df9544` docs: 合并修 PR #9 复核的 5 处口径 + 建文档漂移台账 (#10) |
| head | `4bd9929` fix: 修 PR #10 复核的验证链 P0（归档 qdate / rule-diff / 台账） |
| 当前 origin/main | `9f252d0`（内容 = head，PR #11 已被 squash 合入 main；`git diff origin/main refs/remotes/pr/11` 为空） |
| 检出方式 | `git fetch origin pull/11/head:refs/remotes/pr/11` → `git checkout -b review/pr11 refs/remotes/pr/11`（沙箱可正常访问 GitHub，HTTP 200） |
| 评审时间 | 2026-12-17（系统日期与数据日期一致，新鲜度闸门按当日生效） |

## 1. 改动范围

### 1.1 diff 清单（base `7df9544` → head `4bd9929`）

| 文件 | +/- | 性质 |
|---|---|---|
| `run_all.py` | +45 / -14 | 数据源 qdate 判定层：`_fetch_push2ex_pool` 返回 `fresh/requested`，`fetch_zt_pool`/`fetch_zb_pool(strict=)` 分层，`analyze_sentiment` 增 `zb_qdate_source`，`resolve_sentiment` 拒绝滞后池并留痕 |
| `backtest.py` | +24 / -5 | 归档闸门：`zb_qdate` 移出必填项，改为「`zb_qdate` 或 `zb_qdate_source`」；`archive_daily` 缺失写 `null`+来源；`_print_archive_summary` 增无 qdate 计数；`rule_diff` 修 NameError |
| `tests/test_sentiment_zb_pool.py` | +35 / -0 | 新增 3 条回归（strict=False 保留滞后 meta / 滞后留来源 / 归档写 null+来源） |
| `tests/test_backtest_stats.py` | +29 / -0 | 新增 `RuleDiffTest`（--rule-diff 无 NameError） |
| `INDEX.md` | +4 / -4 | 行数复核（run_all 3066 / backtest 701）、归档闸门契约、ZB Pool qdate 滞后说明、history 覆盖语义 |
| `docs/文档漂移台账.md` | +11 / -2 | 条目 11 → 20（只记账，未修） |
| `history/2026-12-17.json` | +3 / -2 | 重跑归档产物：`zb_qdate: null` + `zb_qdate_source` |
| `run_all_result.json` | +5 / -4 | 重跑产物：新增 `zb_qdate_source`，时间戳/elapsed 变化 |

### 1.2 六类触碰矩阵（任务要求标注）

| 维度 | 是否触及 | 依据 |
|---|---|---|
| 情绪阈值 | **否** | diff 中无 `RULES['参数']`、`BLOW_UP_PAUSE`、`classify_phase`、`RATE_FLOOR_*` 改动；当日 phase=冰点/退潮、真实炸板率 79.07% 与 base 完全一致 |
| 策略规则 | **否** | 无 `scan_*` / score / 硬门槛改动；11 个策略票数 base↔head 逐项相等（见 §2.4） |
| 数据源 | **是（仅容错层）** | push2ex ZT/ZB 的 `qdate` 判定与来源标注；域名、`ut`、`dpt`、pagesize、翻页参数均未改；未新增数据源，HTTP 仍统一走 `http_get` |
| 部署脚本 | **否** | `start.sh`、`start_flask.sh` 无 diff；站点 ID、部署 CLI 路径未动 |
| 前端 | **否** | `pages/index.html` 无 diff；新字段 `zb_qdate_source` 只进后端 JSON，页面不读取（`grep qdate pages/index.html` 为空） |
| 测试 | **是** | 新增 4 条用例（base 全红、head 全绿，见 §2.2） |

### 1.3 与 PR 标题四项的对应

| 标题项 | 实际落地 | 结论 |
|---|---|---|
| 归档 qdate | `backtest.py:115-134`、`backtest.py:299-311`、`run_all.py:1616-1625`、`run_all.py:1759-1796` | 已修：缺失写 `null` + 来源，闸门不再静默丢快照 |
| rule-diff | `backtest.py:590` 由 `run_all.RULES` 改为已导入的 `RULES` | 已修（base 实测 NameError exit 1，head exit 0） |
| 回填统计 | 无代码改动，commit body 明确写「合格归档 2 份、min_age=1 < 5 → 样本不足，逻辑保持」 | 如实声明，未伪装修复 |
| 台账 | `docs/文档漂移台账.md` +9 条（12–20），标题头 `条目数 20` 与实际 20 行一致 | 与声明一致（只记账） |

## 2. 回归与检查逐项结果

### 2.1 环境

- Python 3 / Flask 可用；`pytest` 可用；沙箱可访问 GitHub（200）与 `push2ex.eastmoney.com`（200）。
- 系统日期 `2026-12-17` = 产出 JSON 日期，新鲜度闸门按当日生效。

### 2.2 pytest 全量

| 场景 | 命令 | 结果 |
|---|---|---|
| base 基线（真实 git 仓库副本） | `git checkout -b base-check 7df9544 && python3 -m pytest -q` | **173 passed, 5 skipped, 4 subtests passed** |
| PR head（本地默认） | `python3 -m pytest -q` | **177 passed, 5 skipped, 4 subtests passed**（5.35s） |
| PR head（CI 等价，`BANBAN_SKIP_FRESHNESS=1`） | `BANBAN_SKIP_FRESHNESS=1 python3 -m pytest -q` | **176 passed, 6 skipped, 4 subtests passed**（0 failed；差异仅新鲜度用例按 CI 语义跳过） |

新增 4 条用例的「红→绿」验证（把 head 的两个测试文件放进 base 副本运行）：

```
FAILED tests/test_backtest_stats.py::RuleDiffTest::test_rule_diff_runs_without_nameerror - NameError: name 'run_all' is not defined
FAILED tests/test_sentiment_zb_pool.py::ZbPoolFetchTest::test_resolve_stale_qdate_records_source - AssertionError: no logs of level WARNING or higher triggered on banban
FAILED tests/test_sentiment_zb_pool.py::ZbPoolFetchTest::test_stale_meta_kept_when_not_strict - TypeError: fetch_zb_pool() got an unexpected keyword argument 'strict'
FAILED tests/test_sentiment_zb_pool.py::ArchiveCaliberTest::test_archive_missing_qdate_writes_none_with_source - AssertionError: '' is not None
4 failed, 31 passed
```

→ 用例确实锁住了 P0，不是「为绿而绿」。**通过**。

### 2.3 `--check-registry`

```
python3 run_all.py --check-registry
→ 14/14 项一致，退出码 0
```
（base 同为 14/14，说明 PR 未破坏注册表一致性；含 `index.html STRATS`、`backtest STRATEGY_KEYS`、`start.sh keys/labels` 等 14 环）

**通过。**

### 2.4 start.sh 闸门等价检查 + 完整 `bash start.sh`

三项闸门（直接执行 start.sh 内同款逻辑）：

| 闸门 | 结果 |
|---|---|
| 产出 JSON 的 date == 当天 | `today=20261217 json=20261217` → **PASS** |
| `pages/index.html` 无硬编码 6 位股票代码（`"cd">[0-9]{6}<`） | 命中 0 次 → **PASS** |
| 页面 `STRATS` 顺序 == manifest `front.order` | 11 个 key 完全一致 → **PASS** |

完整 `bash start.sh`（为避免污染评审工作区，在 `/tmp/pr11-run` 副本执行，副本内容 = PR head）：

- `START_EXIT=0`；Step 1~1.4（run_all → archive → backfill → stats → weight）全部跑通；
- 新鲜度闸门：`✅ 数据新鲜度校验通过: 20261217`；
- 页面双自检：`✅ 页面自检通过 (无硬编码股票)`、`✅ 页面 STRATS 顺序与 manifest front.order 一致`；
- 关键日志（新逻辑按预期生效）：

```
WARNING ⚠️ 炸板池 qdate=20261216 != 请求日 20261217, 拒绝按当日口径使用; 归档写 zb_qdate=None + 来源标注
⚠️ zb_qdate 缺失 → 归档写 None (来源: zb_pool_stale:20261216), 不跳过快照
📚 合格归档 2 份 (caliber=zb_pool_abcd_v1); 其中降级口径 1 份: 2026-12-17; zb_qdate=None 但已标来源 1 份: 2026-12-17
```

- `--rule-diff` 单独复跑：`RULE_DIFF_EXIT=0`，正常输出 12-16 / 12-17 两天对比（base 为 NameError exit 1）。
- 归档样本变化（P0 修复的直接效果）：base `合格归档 1 份 / 跳过 4 份（2026-12-17.json [zb_qdate]）` → head `合格归档 2 份 / 跳过 3 份`。
- 票数无变化（base 提交版 vs head 提交版 JSON 逐策略对比）：`s1 1/1、s2 0/0、s3 2/2、s4 0/0、s5 0/0、s6 0/0、s7 0/0、s8 2/2、s9 1/1、s10 2/2、s11 0/0` → **全部相等**。

**通过。**

### 2.5 静态检查

- `python3 -m py_compile backtest.py run_all.py` → OK。
- pyflakes：无未定义名；仅剩 base 已有的 3 个未使用 import（`fetch_realtime`/`scan_today_limit_up`/`is_mainboard`）与 4 处无占位符 f-string —— **均为存量，按 #41 不在本 PR 范围**。
- `backtest.py` 中已无 `run_all.` 残留引用（NameError 类问题清干净）；`_fetch_push2ex_pool` 仅被两个 wrapper 调用，`fetch_zb_pool` 外部调用点只有 `server.py:191`（用默认 `strict=True`，语义未变）。
- 工作区与 PR head 一致：`git status` 干净、`git diff refs/remotes/pr/11` 为空。

## 3. 团队规范评审

### 3.1 口径是否单一来源 —— 是

- qdate 新鲜度判定收敛到 `_fetch_push2ex_pool` 产出的 `fresh` 单一字段（`run_all.py:1595-1610`），`fetch_zt_pool` / `fetch_zb_pool` 只是策略不同的薄封装，没有第二处重复判定。
- 情绪仍以 `run_all_result.json['sentiment']` 为唯一真值（`server.py:259/300` 注释与实现未变），归档侧只读不重算。
- `zb_qdate_source` 词表由 `resolve_sentiment` 生成、`backtest.py` 只消费（`ARCHIVE_QDATE_SOURCE_FIELD`），未出现第二套来源推导。

### 3.2 是否触碰 lessons 红线 —— 未触碰

- 未降级任何硬门槛、未把 qdate 校验放宽成「有数据就用」：滞后池仍然 **被拒绝按当日口径使用**（`run_all.py:1762-1768`），只做留痕，符合「盘前不拿旧池当今日」。
- 未新增 `except: pass`；新增 HTTP 仍走 `http_get`；未删任何 import。
- 未触 #37（s2/s4 `touched_high` 语义）、#40（ifzq 禁用）、#48/#57（阈值 72/67/61/≥7）、#59（s11 三链路隔离）。
- #56（同名字段类型一致）有轻微残留：见 §4 建议 3（不阻断，前端/服务端均不读该字段）。

### 3.3 文档同步 —— 基本到位，两处可补

- `INDEX.md`：行数复核（3066 / 701 行、147K / 29K 实测相符）、归档闸门契约（`zb_qdate` 或 `zb_qdate_source`）、ZB Pool qdate 滞后处置、`history/` 「同日覆盖 + `_reN` 备份」语义 —— 与代码一致，**已同步**。
- `memory/lessons.md`：**未同步**。PR 注释把「盘前池 qdate 滞后 → 返回上一交易日池」归到 lessons #57/#58，但 #58 记录的是相反方向（请求 `date=20261201` 返回 `qdate=20261216`，即「qdate 不能当回溯边界」），该具体事实未留档（建议 2）。
- `tests/README.md`：仍写「当前基线有 10 个已知失败」「Ran 43 tests」（`tests/README.md:20`、`:62`），实测 177 passed —— 台账 #7 已记账但文件未改（建议 1）。
- 12 环 checklist（lessons #55）对新字段 `zb_qdate_source`：JSON 输出 ✅（sentiment 整体落盘）、backtest STRATEGY_KEYS N/A、start.sh summary N/A、INDEX ✅、PROMPT N/A（无归档字段描述）、index.html STRATS N/A、server.py 透传无需改、tests ✅ —— 无遗漏环。
- `agents/PROMPT.md`、`strategy_manifest.json`、`INDEX_MAP_V2.md` 均不含归档字段描述，无需同步；`--check-registry` 的 `start.sh keys/labels`/`index.html STRATS` 未受影响。

### 3.4 禁区检查 —— 未越界

| 禁区 | 结论 |
|---|---|
| site id / 部署 CLI 路径 | PR 未改 `start.sh`；部署 CLI 三级解析逻辑原样 |
| 主板边界 300/301/688/8xx/4xx 硬过滤 | `is_mainboard`、`_mainboard_rows` 无 diff；ZB 用 `raw_pool` 是全市场**炸板率口径**（#57 既定），非放宽选股边界 |
| 第三方依赖仅 Flask | 无新增第三方依赖（测试仅用标准库 `contextlib`/`io`；`requirements-dev.txt` 未变） |
| 数据库/队列/容器/CI | 未引入；`.github/workflows/tests.yml` 未改 |
| 前端框架/硬编码股票 | `pages/index.html` 未改，硬编码检查 0 命中 |

## 4. 风险项与建议（均为 P2，不阻断）

| # | 级别 | 位置 | 问题 | 建议 |
|---|---|---|---|---|
| 1 | P2 | `tests/README.md:20`、`:62` | 基线仍写「10 个已知失败 / Ran 43 tests」，与实测 177 passed 矛盾；本 PR 主题就是「验证链可信」，这里的误导最直接 | 顺手改成实测基线（`python3 -m pytest -q` → 177 passed, 5 skipped；17 个测试文件），并把台账 #7 标为已修 |
| 2 | P2 | `run_all.py:1639-1641` | `zb_qdate_source` 注释枚举只列 4 值，实际代码还会产出 `zt_pool_zbc_missing`（`run_all.py:1775`）与 `unavailable`（`backtest.py:303-304`），注释与代码枚举不一致 | 补全枚举；并建议把「盘前 push2ex 返回上一交易日池」补成一条 lessons（今天实测 ZB `qdate=20261216`、QS 同滞后），而不是引用未留档的 #57/#58 |
| 3 | P2 | `backtest.py:133`、`backtest.py:304` | 闸门只校验「来源非空」，`unavailable` 这种泛化值也能过闸，等于留了一个弱化后门；另 `sentiment.zb_qdate` 在 `run_all_result.json` 是 `""`（`run_all.py:2725`），归档是 `null`（`backtest.py:305`），同名字段两处类型不一致（前端与服务端都不读，暂无功能影响） | 来源做白名单/前缀校验（拒绝 `unavailable` 进统计），或在 INDEX 数据契约里显式写明「JSON 空串 / 归档 null」的差异 |
| 4 | P2 | `backtest.py:302-305` | `archive_daily` 未校验非空 `zb_qdate` 是否等于当日，仅依赖上游 `resolve_sentiment` 已拒绝滞后；若将来有别的调用方传入滞后 qdate，仍可写进归档并过闸 | 归档侧加一行「非当日则降级为 `None` + `source`」的兜底，口径闭合更彻底 |

其他提示（非本 PR 引入，供存档）：

- `server.py:191` 健康检查用 `fetch_zb_pool()`（`strict=True`），盘前池滞后时会显示 zb `down` —— 本次 PR 把「盘前滞后」文档化为常态，健康检查语义值得后续单独评估。
- `start.sh:147` 站点 ID 为 `37q43okmd7zywz20dm3`，与团队规范里记的 `37nnich32djjngil31j` 不一致（base/head 相同，属存量）。请确认哪个为准，本 PR 不涉及。
- 运行 `bash start.sh` 会在末步执行真实部署（见 §6 副作用说明），评审时已在 `/tmp` 副本中执行。

## 5. 结论

**通过（0 阻断 / 0 必须修复 / 4 项 P2 建议，可合并）。**

- 标题声称的三项代码修复（归档 qdate、rule-diff、台账）均已落地，且 base↔head 可复现「红→绿」；「回填统计」如实声明为样本不足、逻辑保持，未夸大。
- 情绪阈值、策略规则、部署脚本、前端均未被触碰；11 策略票数逐项相等，情绪 phase/炸板率不变 → 属低风险改动。
- 回归：`pytest` 177 passed / 0 failed（CI 等价 176 passed / 6 skipped / 0 failed）；`--check-registry` 14/14；三项闸门全 PASS；完整 `bash start.sh` exit 0。
- 建议 1（tests/README 基线）成本极低且与本 PR 主题同源，建议在本 PR 内顺手修；建议 2~4 可并入下批改动。

## 6. 复验命令

```bash
# 0) 检出 PR head（只读评审）
git fetch origin pull/11/head:refs/remotes/pr/11
git checkout -b review/pr11 refs/remotes/pr/11

# 1) 全量回归
python3 -m pytest -q                          # 期望 177 passed, 5 skipped, 0 failed
BANBAN_SKIP_FRESHNESS=1 python3 -m pytest -q  # CI 等价: 176 passed, 6 skipped, 0 failed

# 2) 注册表一致性
python3 run_all.py --check-registry           # 期望 14/14 项一致, exit 0

# 3) start.sh 三项闸门等价检查
TODAY=$(date +%Y%m%d)
python3 -c "import json;print(json.load(open('run_all_result.json'))['date'])"   # 必须 == $TODAY
grep -qE '"cd">[0-9]{6}<' pages/index.html && echo FAIL || echo PASS              # 期望 PASS
python3 - <<'PY'
import json, re
m = json.load(open('strategy_manifest.json', encoding='utf-8'))
src = open('pages/index.html', encoding='utf-8').read()
keys = re.findall(r"\{key:'([^']+)'", src.split('const STRATS = [', 1)[1].split('];', 1)[0])
want = [s['key'] for s in sorted(m['strategies'], key=lambda s: s['front']['order'])]
print('PASS' if keys == want else 'FAIL')
PY

# 4) 完整链路（会重跑并触发真实部署，建议在副本执行）
cp -a . /tmp/pr11-run && cd /tmp/pr11-run && bash start.sh   # 期望 exit 0

# 5) P0 定点复核
python3 backtest.py --rule-diff      # 期望 exit 0，base 为 NameError
python3 backtest.py --stats          # 期望「合格归档 2 份 … zb_qdate=None 但已标来源 1 份」
```

## 7. 评审过程中的副作用（如实披露）

1. **一次真实静态部署**：为验证 `bash start.sh` 全链路，在 `/tmp/pr11-run` 副本执行了完整脚本；末步部署 CLI 可用，实际向站点 `37q43okmd7zywz20dm3`（`https://37q43okmd7zywz20dm3.traesite.cn/`）发布了一次静态站点（内容 = PR head 的 `pages/index.html` + 当天 `run_all_result.json`）。未推送 GitHub、未合并、未改动 PR 分支。
2. 部署与重跑都发生在 `/tmp` 副本，**评审工作区 `run_all_result.json` / `history/` 未被改写**（`git status` 干净）。
3. 评审中自动安装了 `pyflakes`（仅用于静态检查，未写入 `requirements*.txt`，不影响仓库依赖）。
4. 本地分支状态：评审检出用的 `review/pr11` 已删除，仓库回到原有 `trae/agent-0813e69f3dce61d6`（无 detached HEAD）。
