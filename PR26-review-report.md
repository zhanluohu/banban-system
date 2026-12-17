# PR #26 迭代检查报告

> 评审对象：`docs: 收尾一轮（锚点现算/基线刷新/停推口径/lessons #67）`
> 链接：https://github.com/zhanluohu/banban-system/pull/26
> 源分支：`trae/agent-docs-wrapup`（head `a53d9c7`） → 目标分支：`main`（base `0325948`）
> 变更规模：9 个文件，+94 / −58，**全部为 Markdown**，无代码/前端/脚本/测试代码改动
> 评审时间：2026-12-17 15:20 CST｜环境：本机检出 `3cffc16`（main），与 PR head 内容 `git diff` 为空
>
> **重要事实**：该 PR 已于 2026-12-17 15:13:44 CST 合入 main（squash → `3cffc16`），`gh pr view 26` 状态为 `MERGED`。
> 本次为**合并后回溯评审**，结论中的「需修改项」应以补一个 docs 修补 PR 的方式落地，不再改动本 PR 分支。

---

## 一、结论

| 项目 | 结果 |
|---|---|
| **总体结论** | **需修改（不阻断）** |
| 阻断项（P0） | 0 |
| 必须修复（P1） | 5 项：1 处台账重号 + 4 处锚点指向错误 |
| 建议修复（P2） | 4 项：口径横向比较冲突、lessons 行数偏差、INDEX JSON 体积过期、口径文档基线过期 |
| 运行时风险 | 无（纯文档，未触碰任何可执行逻辑） |
| 可合并性 | 若在合并前评审：**修完 P1 后可合并**；现已被合入，等价动作为追加 docs 修补 PR |

判定理由：改动范围干净、口径单一来源、禁区未碰、全部回归与闸门通过；但本 PR 的核心卖点是「锚点按 `0325948` 全量现算」，实测 SPEC 内仍有 4 处 `run_all.py` 锚点指向错误代码（其中 1 处与同文件 §4.3 的已修正写法自相矛盾），且漂移台账新增条目与既有条目重号、条数声明失真。属于「目标未达成」，不属阻断。

---

## 二、改动范围确认

### 2.1 变更文件清单

| 文件 | 性质 | 改了什么 |
|---|---|---|
| `docs/SPEC-T1-risk-gate-v1.md` | 规格 | 锚点重算、补「实现状态（PR #25）」、§4 阈值现状 |
| `INDEX.md` | 事实源 | 停推段改逐策略理由、s6 不推送、tests 23→24、冰点锚点 |
| `agents/PROMPT.md` | 行为手册 | 停推段同步（①⑩负期望/⑤扣费中性/⑨持有期错配/⑥不推） |
| `docs/口径-gap与胜率归因.md` | 口径唯一来源 | 新增 §6「停推清单与逐策略理由」（8 行表） |
| `docs/文档漂移台账.md` | 台账 | 修 #7/#25，新增 #26/#27/#28，条数 25→28 |
| `memory/lessons.md` | 教训 | 新增 #67（合并后行号漂移），条数 61→62 |
| `INDEX_MAP_V2.md` / `HANDOFF.md` | 索引/交接 | lessons 62 条、各文档行数与条数同步 |
| `tests/README.md` | 测试说明（文档） | 基线改为 235 passed / 5 skipped / 240 项 / 24 文件 |

### 2.2 是否触及敏感面

| 面 | 是否触及 | 依据 |
|---|---|---|
| 情绪阈值（5 档闸门/仓位公式） | ❌ 未触及 | diff 内无 `run_all.py` / 阈值表改动 |
| 策略规则（10 策略 + s11 影子） | ❌ 未触及 | 仅文档描述，`RULES` 与 scan 函数零改动 |
| 数据源（东财/腾讯/新浪/涨停池） | ❌ 未触及 | 无 `http_get`、解析、降级相关改动 |
| 部署脚本（`start.sh` / `start_flask.sh` / trae-deploy） | ❌ 未触及 | 无脚本改动；site id 与 `BANBAN_DEPLOY_CLI` 未变 |
| 前端 `pages/index.html` | ❌ 未触及 | 无改动（仅在 SPEC 中更新引用行号） |
| 测试代码 | ❌ 未触及 | `tests/*.py` 零改动，`tests/README.md` 仅文档 |

---

## 三、回归与闸门结果

说明：未直接执行 `bash start.sh`（full 模式会联网抓行情、改写 `run_all_result.json` / `history/` / `strategy_weights.json`，超出「只读评审、不提交改动」的约束），改为执行其全部闸门的等价检查。

| # | 检查 | 命令 | 结果 |
|---|---|---|---|
| 1 | 全量回归 | `python3 -m pytest -q` | ✅ **235 passed, 5 skipped, 4 subtests passed, 0 failed**，exit 0，429.85s |
| 2 | 注册表一致性 | `python3 run_all.py --check-registry` | ✅ **14/14 项一致**，exit 0 |
| 3 | 文档数字闸门 | `python3 tools/check_doc_numbers.py` | ✅ **67 处一致**（行数 30 / lessons 8 / 策略数 29），exit 0 |
| 4 | 闸门①硬编码股票 | `grep -qE '"cd">[0-9]{6}<' pages/index.html` | ✅ PASS（0 处） |
| 5 | 闸门②STRATS vs manifest | 解析 `const STRATS` 与 `front.order` 比对 | ✅ 11 个 key 顺序完全一致 |
| 6 | 闸门③JSON 结构 | `python3 tools/validate_result.py` | ✅ 11 策略 / 52 候选 / `hot_boards` 存在，exit 0 |
| 7 | 闸门④date 当天 | 比对 `run_all_result.json['date']` 与 `date +%Y%m%d` | ✅ `20261217` = `20261217` |

补充核对：

- `lessons.md` 条数：按 `tests/test_doc_index.py` 口径（`## #N` 标题、A/B 各计 1、作废不计）= **62 条**（63 个标题 − #24 作废），与 INDEX/PROMPT/HANDOFF/INDEX_MAP 声明一致 ✅
- `tests/` 测试文件数 = **24**，用例项 `235 + 5 = 240` ✅（与 `tests/README.md` 一致）
- 文档声明行数：INDEX 369 / INDEX_MAP_V2 284 / PROMPT 148 / lessons 1075 / SPEC 418 / 口径 228 / 台账 48 / index.html 955 / server.py 559 ✅ 全部实测一致
- PR 声称的基线 **235 passed / 5 skipped / 240 项** 可复现 ✅；耗时 242.46s 在本机为 429.85s（机器相关，不计为缺陷）

---

## 四、文档锚点与数字现算复核

### 4.1 通过复核的锚点（抽样，逐条 `sed -n` 比对行首符号）

| 锚点 | 实际内容 | 判定 |
|---|---|---|
| `run_all.py:3013` | `def run():` | ✅ |
| `run_all.py:3139-3144` | `strategy_vars` / `assert` / `mapping` | ✅ |
| `run_all.py:3145` | `weights = load_strategy_weights()` | ✅ |
| `run_all.py:3146-3166` | 三层记忆截断/熔断（3149 影子跳过、3160-3166 top1/top2） | ✅ |
| `run_all.py:3168-3173` | 冰点期清空 11 策略（含 s11） | ✅ |
| `run_all.py:3177` | `t1_block, t1_danger_codes = apply_t1_risk(...)` | ✅ |
| `run_all.py:3193` | `counts = [...]` | ✅ |
| `run_all.py:3239-3265` | `out = {...}` 写 JSON（含 `t1_risk`/`t1_block`） | ✅ |
| `run_all.py:3276` / `3278` | `push_notify(out, sent, sb)` 调用 / `def push_notify` | ✅ |
| `run_all.py:3303-3319` | 循环内 `if short in _circuit` / `elif _danger` 拦截面 | ✅ |
| `run_all.py:3431` | `def check_registry():` | ✅ |
| `run_all.py:2803` | `def apply_t1_risk(...)` | ✅ |
| `run_all.py:2210/2242/2267` | s1/s3/s5 排序行 | ✅ |
| `run_all.py:396/535/743/961` | s7/s8/s10/s11 排序行 | ✅ |
| `run_all.py:43` / `106-112` / `167-180` | `RULES` / `T1_RULES` / `def assert_rules_ready` | ✅ |
| `run_all.py:3296` | 注释「s1/s5/s9/s10 为 T+1 负期望」（台账 #27 已记录待随代码改） | ✅ |
| `pages/index.html:312/379/381/163-175/793/146/11-123` | `renderRow`/`asNum`/`renderAll`/`STRATS`/`fetchLive7`/冰点提示/CSS | ✅ |
| `INDEX.md:93/260-263/65/286/290` | 11 策略速查表/回测闭环/文件清单/cache/replay 口径 | ✅ |
| `backtest.py:418-453/426-445/604-661` | 回填 d1/d3/d5、buy_close、`export_weights` | ✅ |
| `backtest_history.py:80/1077-1132` | `ENTRY_KIND` / `replay_one` | ✅ |

### 4.2 未通过的锚点（4 处，均在 `docs/SPEC-T1-risk-gate-v1.md`）

| # | 位置 | 文档写的 | 实际内容 | 应为 | 严重度 |
|---|---|---|---|---|---|
| A1 | `docs/SPEC-T1-risk-gate-v1.md:83` | `assert_rules_ready()`（`run_all.py:137-150`） | 137-150 是 `print_rules_banner()` 里打印铁律的循环 | `run_all.py:167-180`（同文件 §4.3 已写对，**同文自相矛盾**） | P1 |
| A2 | `docs/SPEC-T1-risk-gate-v1.md:195` | 权重截断（`2667-2672` 只留 top1/top2） | 2667-2672 在 `t1_stock_flags()` docstring 内，与权重无关 | `run_all.py:3146-3166` | P1 |
| A3 | `docs/SPEC-T1-risk-gate-v1.md:56` | 主板硬过滤见 `run_all.py:199-205` | 199-205 是 `http_get` 的请求头字典 | `run_all.py:236-242`（`def is_mainboard`） | P1 |
| A4 | `docs/SPEC-T1-risk-gate-v1.md:324` | `run_all.py:2722` 标注 + `1562` 加载 | 2722 是 `_re` 备份跳过；1562 是妖股榜 `zt5` 首次启动判定 | 标注 `run_all.py:3177`；加载 `run_all.py:2711`（`load_archive_t1_stats`） | P1 |

> 这 4 处都落在 PR 所称「SPEC 内 15 处 `run_all.py:N` 全部合法」的范围内。「合法」只代表行号未越界（`run_all.py` 共 3610 行），不代表指向正确。按 `memory/lessons.md` #67 的验收要求（抽锚点 `sed -n "<行>p"` 比对行首符号），A1/A3 会被直接抓出。

### 4.3 数字复核

| 数字 | 文档声明 | 现算 | 判定 |
|---|---|---|---|
| s1 D+1 | 44.2% / 0.72 / n=52 | §2.2 同值 | ✅ |
| s3 D+1 | 56.5% / 1.79 / n=729 | §2.2 同值 | ✅ |
| s5 D+1 | 41.3% / 1.05 / n=121 | §2.2 同值 | ✅ |
| s6 D+1 | 40.3% / 0.68 / n=868 | §2.2 同值 | ✅ |
| s8 D+1 | 46.3% / 1.23 / n=436 | §2.2 同值 | ✅ |
| s9 D+1 | 51.5% / 1.64 / n=66，D+3 35.7% | §2.2 同值（仅 15 日样本） | ✅ |
| s10 D+1 | 41.4% / 0.84 / n=295 | §2.2 同值 | ✅ |
| lessons 条数 | 62（#1–#67） | 63 标题 − #24 作废 = 62 | ✅ |
| 测试项数 | 240（24 文件） | 240 / 24 | ✅ |
| 台账条数 | 28 条 | 表内 29 行、编号最大 28、**#26 重号** | ❌ 见 B1 |
| `run_all_result.json` | 35,879 字节（`INDEX.md:80`） | 90,412 字节 | ❌ 见 C3 |
| PR #25 行数增量 | 「净增约 468 行」（`lessons.md:1067`） | +506 / −44 = **+462** | ❌ 见 C2 |

---

## 五、按团队规范评审

| 规范项 | 结论 | 说明 |
|---|---|---|
| 口径单一来源 | ⚠️ 基本符合 | §6 落在 `docs/口径-gap与胜率归因.md`，INDEX/PROMPT 改为链接引用，不再各自复述；但 §6 s3 行有横向比较冲突（C1） |
| lessons 红线（同题以编号大的为准） | ✅ 符合 | 只新增 #67（当前最大编号），未改旧条目；#24 作废口径保持；#37（s2/s4 touched_high 语义相反）、#41（最小改动）、#56（reasons 一律 list）不受影响（纯文档） |
| INDEX / PROMPT / lessons 同步 | ✅ 符合 | lessons 62 条在 lessons 头部、INDEX、PROMPT、INDEX_MAP_V2 四处一致；tests 23→24 同步两处 |
| 禁区：site id | ✅ 未动 | `37q43okmd7zywz20dm3` 仅作为上下文行出现，未修改；`BANBAN_SITE_ID`/`BANBAN_DEPLOY_CLI` 零改动 |
| 禁区：主板边界 | ✅ 未动 | `is_mainboard()` 白名单原样 |
| 禁区：第三方依赖 | ✅ 未动 | 无 `requirements*` 改动，仍只有 Flask |
| 禁止 `except: pass` | ✅ 不适用 | 无代码 |
| 改完即自验（#41） | ❌ 不充分 | PR 自述「锚点全部合法 + 16 处行首符号断言通过」，实测仍有 4 处指向错误（4.2），说明自验只做了「越界检查」而非「符号比对」 |

---

## 六、必须修复项（P1）

| # | 文件:行号 | 问题 | 修法 |
|---|---|---|---|
| B1 | `docs/文档漂移台账.md:36` vs `:48` | 新增条目编号 **#26 与既有 #26 重号**（base 已有 26 条，新条目应从 27 起） | 新增三条改为 **#27 / #28 / #29**；同步条数 28→**29**：`docs/文档漂移台账.md:7`、`HANDOFF.md:562`、`HANDOFF.md:601` |
| B2 | `docs/SPEC-T1-risk-gate-v1.md:83` | `assert_rules_ready` 锚点 137-150 错 | 改 `run_all.py:167-180` |
| B3 | `docs/SPEC-T1-risk-gate-v1.md:195` | 权重截断锚点 2667-2672 错 | 改 `run_all.py:3146-3166` |
| B4 | `docs/SPEC-T1-risk-gate-v1.md:56` | 主板硬过滤锚点 199-205 错 | 改 `run_all.py:236-242` |
| B5 | `docs/SPEC-T1-risk-gate-v1.md:324` | `2722` 标注 / `1562` 加载 均错 | 改 `run_all.py:3177`（标注）/ `run_all.py:2711`（`load_archive_t1_stats` 加载） |

## 七、建议修复项（P2/P3）

| # | 文件:行号 | 问题 | 建议 |
|---|---|---|---|
| C1 | `docs/口径-gap与胜率归因.md:222` | s3 写「D+1 胜率与盈亏比均为 7 策略最高」，但同文 §2.2 明确「s3 入场是 D 收盘，与其余策略不可横向比较」 | 加一句「s3 入场基准为 D0 收盘，横向比较仅供参考」，避免违反本文 §1.3 的口径纪律 |
| C2 | `memory/lessons.md:1067` | 「PR #25 净增约 468 行」，实测 +506/−44 = **+462** | 改为 +462，或写「约 +460」 |
| C3 | `INDEX.md:80` | `run_all_result.json` 写 35,879 字节，实测 90,412 字节（#25 新增 `t1_risk`/`t1_block` 后体积翻倍） | 按 `stat -c %s` 现算更新；`tools/check_doc_numbers.py` 当前不校验字节数，建议同时记入台账 |
| C4 | `docs/口径-gap与胜率归因.md:3` | 代码基线仍写 `aab902c`（PR #8 后），与现主线（3610 行 `run_all.py`）严重脱节 | 更新基线 commit，或删掉具体 commit 改为「以主线代码为准」 |
| C5 | `tests/README.md:74` | 记录固定耗时 242.46s，本机复跑 429.85s（机器相关） | 可保留，但建议注明「耗时为参考值，随机器变化」 |

---

## 八、复验命令

```bash
cd /workspace/banban-system-t8jpt1jb

# 1) 全量回归（期望：235 passed, 5 skipped, 4 subtests, exit 0）
python3 -m pytest -q

# 2) 注册表 + 文档数字闸门（期望：14/14 一致；67 处一致）
python3 run_all.py --check-registry
python3 tools/check_doc_numbers.py

# 3) 修正后的锚点抽查（每条都应命中期望符号）
sed -n '167p;180p' run_all.py      # def assert_rules_ready / 断言结束
sed -n '236,242p' run_all.py       # def is_mainboard
sed -n '3146p;3166p' run_all.py    # 权重截断段
sed -n '2711p;3177p' run_all.py    # load_archive_t1_stats / apply_t1_risk 调用

# 4) 台账编号唯一性（期望：无 DUP，行数 29，最大编号 29）
grep -oE '^\| [0-9]+ \|' docs/文档漂移台账.md | tr -dc '0-9\n' | sort -n | uniq -c | awk '$1>1{print "DUP",$2}'

# 5) start.sh 等价闸门
grep -qE '"cd">[0-9]{6}<' pages/index.html && echo FAIL || echo PASS
python3 tools/validate_result.py
python3 -c "import json,datetime;d=json.load(open('run_all_result.json'));print(d['date'],datetime.date.today().strftime('%Y%m%d'))"
```

---

## 九、结论摘要

PR #26 是纯文档收尾，范围干净：9 份 md、未碰情绪阈值/策略规则/数据源/部署脚本/前端/测试代码，未动 site id、部署 CLI、主板边界与依赖，`pytest`（235 passed / 5 skipped）、`--check-registry`（14/14）、`check_doc_numbers`（67 处）、start.sh 四项等价闸门全部通过，停推口径（`PUSH_KEYS` = s3/s7/s8、s6 不推送、s7 无 D+1 样本）与代码/清单完全一致，`lessons` 62 条与四处文档同步正确。

**结论：需修改（不阻断）**。本 PR 声称「锚点按 `0325948` 全量现算」，实测 `docs/SPEC-T1-risk-gate-v1.md` 仍有 4 处 `run_all.py` 锚点指向错误代码（L83/L195/L56/L324），其中 L83 与同文件 §4.3 的正确写法自相矛盾；漂移台账新增条目与既有 #26 重号，条数应为 29 而非 28。这 5 项需在补丁中修正后，该文档轮次才算收尾完成。

由于 PR 已合入 main（`3cffc16`），未合并前的「可合并」判断为「修完 P1 后合并」；现在的落地方式为追加一个仅改文档的修补 PR（同样只动 md，回滚成本为零）。
