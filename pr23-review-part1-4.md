# PR #23 评审报告（第 1–4 部分）

> 评审对象：`zhanluohu/banban-system` PR #23
> 标题：`fix(推送): s1/s5/s9/s10 T+1 负期望停推观察（只停推送，策略与看板保留）`
> 事件：`pr.updated`｜触发人：zhanluohu｜PR 状态：**MERGED**（2026-12-17 06:33:17Z）
> 评审方式：只读评审 + 本地跑检查；**未合并、未推送、未改 PR 分支**，**未执行 `bash start.sh`**（会触发站点发布），改用等价闸门。

---

## 0. 结论速览

| 维度 | 结论 |
|---|---|
| 代码行为 | **通过**。推送白名单由 manifest 单一派生，实际生效变化只有 s1/s5；策略逻辑、情绪闸门、数据源、部署脚本、前端均 0 改动 |
| 「只停推送」边界 | **基本干净**。唯一残留是仓位（`_calc_position`）与三层权重仍吃 s1/s5（PR 正文已披露），需业务确认是否接受 |
| 「T+1 负期望」依据 | **不成立/表述错误**。按 D+1 口径 s5≈打平（+0.10%）、s9 为正（+1.03%）；按持有期口径 s8（仍推送）也是 -0.54%，判定规则没有单一可复算式 |
| 回归 | **全绿**。pytest 207 passed / 5 skipped；`--check-registry` 14/14；四道部署前闸门等价检查全过 |
| 团队规范 | **有缺口**。`tests/README.md` 未同步（仍写 21 个文件/199 项）、`INDEX_MAP_V2.md` 未同步、漂移台账未记账；PR 正文声称的 `pages/index.html` 改动**在 diff 中不存在** |
| 最终结论 | **需修改**（代码无阻断缺陷，**文档口径与变更描述必须修**）。PR 已合并，修复走 follow-up PR，不需要回滚 |

---

## 1. 基线记录（SHA）

| 项 | 值 |
|---|---|
| PR base（= 合并时 main） | `46125b8ad48da32082860d07bbd838a6c1b920c3`（`feat(ui): 策略卡片与速查图例改为 manifest 驱动 (#24)`） |
| PR head | `85ed41d49c772fb96a2ac3249e7bf23e552fb5c6`（1 个提交） |
| 合并方式 | Squash → main `d1a95cb174785658988eea249be2e6ec0479fab9` |
| squash 树 vs PR head 树 | `git diff 85ed41d d1a95cb` **为空**（内容完全等价，评审 HEAD 即可代表 PR） |
| diff 规模 | 7 files changed, **+186 / −26** |

获取方式：仓库是浅克隆，已 `git fetch --depth=50 origin main` 与 `git fetch origin refs/pull/23/head:refs/remotes/origin/pr23-head`。工作区停在本地分支 `trae/agent-4b07e5ccf57b4937`，未处于 detached HEAD。

---

## 2. 改动范围（逐文件）

| 文件 | +/− | 实际改动 | 类别 |
|---|---|---|---|
| `strategy_manifest.json` | +13/−5 | `updated`→2026-12-17；s1/s5/s9/s10 追加 `push_status:"observe"` + `push_note`；**s1/s5 的 `push` 由 true 改 false**（s9/s10 原就是 false） | 策略配置（仅推送位） |
| `run_all.py` | +8/−2 | `run()` 增加「⏸ 停推观察」控制台打印（`2820-2824`）；`push_notify` 注释同步（`2844-2845`）；`_PUSH_LABELS[short]` 改 `.get(short, name)`（`2848`） | 推送路径 + 控制台输出 |
| `tests/test_push_policy.py` | +138 | 新增 7 条用例：manifest 标记 / 四策略仍在 JSON key / PUSH_KEYS 只剩 s3/s7/s8 / 前端 STRATS 集合与顺序 / positioning 标签 / 推送正文不含停推票 / `--check-registry` 退出码 | 测试 |
| `INDEX.md` | +7/−4 | 新增「停推·观察」速查行（`58`）与「停推清单」段（`113`）；同步 run_all 行数 3142→3148、tests 21→22、文件清单数字 | 文档 |
| `agents/PROMPT.md` | +2/−0 | 新增停推清单段（`60`） | 文档 |
| `HANDOFF.md` | +16/−14 | 新增停推段（`294`）；策略表 s1/s5/s9/s10 的 push 列改「停推·观察」；函数地图行号顺延（run/push_notify/check_registry） | 文档 |
| `docs/SPEC-T1-risk-gate-v1.md` | +2/−1 | 顶部追加 2026-12-17 决定（`4`）；`§3.3` 注释同步（`205`） | 文档 |

### 2.1 类别命中

| 类别 | 是否触及 | 证据 |
|---|---|---|
| 情绪阈值（`RULES['情绪仓位']` / 炸板率档位） | 否 | diff 无 `RULES`、`POS_BY_PHASE`、`phase` 判定改动 |
| 策略规则 / 筛选门槛 / score | 否 | diff 仅在 `run()` 尾部与 `push_notify` 内，10 个 `scan_*` 与 `weak_turn.py` 无改动 |
| 数据源（东财/腾讯/新浪/同花顺） | 否 | 无 `http_get` / `fetch_*` / URL 改动 |
| 部署脚本（`start.sh` / `start_flask.sh`） | 否 | 两个文件均不在 diff |
| 前端（`pages/index.html`） | **否（0 行）** | **见 §2.2 第 2 条** |
| 测试 | 是 | 新增 1 个文件 7 条用例 |
| 主板边界 / site id / 部署 CLI / 依赖 | 否 | 见 §4.4 |

### 2.2 「只停推送、策略与看板保留」核实

**成立，但 PR 描述里有一条虚构改动。**

1. **推送选择只有一处**：`run_all.py:2848-2849` 按 `BY_SHORT[short].get('push')` 过滤，`PUSH_KEYS`（`run_all.py:38`）由 manifest 派生。diff 外没有任何地方读 `push`。
2. **看板/JSON 完全没动**：输出循环仍是 `run_all.py:2810-2813` 对 `CANON_SHORTS × STRATEGY_JSON_KEYS` 全量写入；`out` 里没有 `push`/`push_status` 字段（实测 key 列表只有 `date/time/sentiment/.../11 个策略 key/strategy_weights_used`）。当日产物 s1=1、s5=0、s9=4、s10=5 只，**停推策略照常出票**。
3. **PR 正文/commit body 声称**「`pages/index.html` 新增 `PAUSED_KEYS`，四张卡片标题标「停推·观察」」——**diff 中 `pages/index.html` 为 0 行改动**。真实情况是：`positioning:"停推·观察"` 与 `posTagHtml()` 渲染在 base（#24）就已存在，四张卡片**在本次 PR 之前就已经带该标签**。所以：
   - 功能结果没变（标签本来就在），**不算回归**；
   - 但变更描述与事实不符，且 test 里仍有「只是多一个标题标注」（`tests/test_push_policy.py:76`）的误导性注释——这正是 lessons #64（文档/注释/打印三处说法不一致）那一类坑。
   - 另外它无意中修掉了一个**既有矛盾**：base 里 s1/s5 同时是 `push:true` + `positioning:"停推·观察"`，本次把 push 改 false 后两者才一致。这点应在描述里写清楚（是修矛盾，不是加标签）。
4. **仓位/权重未联动（已披露的残留）**：
   - `_calc_position()` 仍按 `s1/s3/s5` 分配（`run_all.py:2493`），连亏熔断也读 `['s1','s3','s5']`（`run_all.py:2466`）；
   - `backtest.py:626-633` 权重导出只跳过 `SHADOW_KEYS`，s1/s5 仍进 `strategy_weights.json`；
   - 因此「停推」只作用于 webhook 一个出口。PR 正文写了「仓位/门槛不变」，属透明披露，但 INDEX 的停推段（`INDEX.md:113`）只写「看板保留」，没写「仓位与权重仍含 s1/s5」，读者容易误以为推荐层面也停了。
5. **`push_status` 字段目前只被控制台打印消费**（`run_all.py:2821`），前端/后端/JSON 都不读。它和 `positioning` 是两份人工维护的「停推事实」，存在再次漂移的风险（建议加不变式，见 §6）。

### 2.3 核实 a)：s9/s10 是否原本就是 `push:false`

| 策略 | base `push` | head `push` | 实际生效变化 |
|---|---|---|---|
| s1 `s1_chase_next_day` | **true** | false | **是（停推）** |
| s5 `s5_two_board_relay` | **true** | false | **是（停推）** |
| s9 `s_weak_turn` | false | false | 否（仅加 `push_status`/`push_note` 标注） |
| s10 `s10_dragon_tiger` | false | false | 否（仅加标注） |
| s3 / s7 / s8 | true | true | 不变（推送集合） |

base 推送集合 = `s1/s3/s5/s7/s8`（5 个）；head = `s3/s7/s8`（3 个）。
**结论：a) 属实——s9/s10 原本就不推送，实际生效的停推只有 s1、s5。** PR 标题「s1/s5/s9/s10 停推」会让读者以为四个策略行为都变了，建议描述改为「s1/s5 停推；s9/s10 补 observe 标注（原已不推）」。

### 2.4 核实 b)：「T+1 负期望」的表述与依据口径

数字唯一来源 = `docs/口径-gap与胜率归因.md` §2.2（表）+ `backtest_out/hb_20260915_20261216.md` §3（D+1/D+3/D+5）。
期望按「胜率×均盈 + (1−胜率)×均亏」现算（单位 %）：

| 策略 | hold | D+1（n / 胜率 / 盈亏比 / 期望） | D+3（n / 胜率 / 盈亏比 / 期望） | 是否支撑「负期望」 |
|---|---|---|---|---|
| s1 | 1 | 52 / 44.2% / 0.72 / **−0.71%** | 50 / 30.0% / 0.45 / −2.79% | ✅ D+1 就为负 |
| s5 | 1 | 121 / 41.3% / 1.05 / **+0.10%** | 118 / 46.6% / 1.00 / −0.01% | ❌ **≈打平，不是负** |
| s9 | 3 | 66 / 51.5% / 1.64 / **+1.03%** | 56 / 35.7% / 0.53 / **−2.50%** | ⚠️ D+1 为正，**只有 D+3（持有期）为负** |
| s10 | 3 | 295 / 41.4% / 0.84 / **−0.41%** | 285 / 40.7% / 0.86 / −0.79% | ✅ 为负（但见下方口径限制） |
| s3（仍推） | 3 | 729 / 56.5% / 1.79 / +1.37% | 717 / 46.3% / 1.24 / +0.80% | 正，保留合理 |
| s8（仍推） | 3 | 436 / 46.3% / 1.23 / +0.43% | 420 / 44.0% / 0.87 / **−0.54%** | ⚠️ **持有期也是负的，却仍在推送** |
| s6（本就不推） | 5 | 868 / 40.3% / 0.68 / −0.78% | 844 / 37.0% / 0.62 / −1.59% | 负，但早已不推 |

问题清单：

1. **s5 用「负期望」站不住**：D+1 +0.10%、D+3 −0.01%，两个口径都≈0。若业务理由是「无统计优势、不做」，就应写成「期望≈0（n=121/118），无正优势→停推观察」，不能写「负期望」。
2. **s9 在 D+1 明确为正**（51.5% / 1.64 → +1.03%）。它成立的是「D+3 持有期 −2.50%」，而 INDEX/PROMPT/HANDOFF/manifest note 一律写「T+1 负期望」，与引用的同一组数字自相矛盾（`INDEX.md:113` 甚至把 41~51% / 0.72~1.64 全归到「T+1」名下）。
3. **判定规则没有单一可复算式**：若规则是「持有期期望<0」，s8（−0.54%）也应停推；若规则是「D+1 期望<0」，s5/s9 不该被这条规则命中（s9 反而为正）。四个策略用两套口径拼出来，评审无法复算，后续也没法给别人解释。
4. **s10 的统计口径受限**：`docs/口径-gap与胜率归因.md:158` 明写「s10 的 41.4% 只作参考，不作 s10 参数调优依据」；`§2.2` 注明回测用**流通市值**、线上用**总市值**，候选集不可比。用它做停推依据，需要在文档里显式说明「业务接受该口径限制」。
5. **s9 样本只有 15 个交易日**（n=66），文档已标；但停推清单没带这个限制，容易被当成 60 日结论。
6. **T+1 纪律要求未满足**：团队规范要求给样本量 n、区间、**D+1/D+3/D+5 亏损概率、跌 7% 概率、跌停概率、P10**；本次文档只给胜率/盈亏比。作为「推送策略取舍」可以接受，但既然写成「期望为负」这种统计断言，至少要带 n 与持有期，最好补亏损概率。
7. **依据归口不准**：文档把依据指向 `docs/SPEC-T1-risk-gate-v1.md`，但该 SPEC 的 §3.3 是**逐票 `d1_down7_prob` 硬拦截**且「阈值未定不启用」，本次是**按策略静态停推**，两者不是同一机制；真正的**数字**来源是 `docs/口径-gap与胜率归因.md`。建议「机制出处=SPEC，数字出处=口径文档」分开写。

**判定：b) 不成立（表述与依据口径需要重写）**；停推结论对 s1/s10 有数据支撑，对 s9 需改口径为持有期，对 s5 需改口径为「≈打平/无优势」，并说明为什么 s8 仍推。

---

## 3. 回归记录

环境：Python **3.13.5**（CI 为 3.11）、Flask 3.1.3、系统日期 2026-12-17、`BANBAN_SKIP_FRESHNESS` 未设置、`BANBAN_RUN_INTEGRATION` 未设置。工作树 `git status` 干净。

| # | 检查 | 命令 | 结果 | 说明 |
|---|---|---|---|---|
| 1 | pytest 全量 | `python3 -m pytest -q` | **PASS** | `207 passed, 5 skipped, 4 subtests passed in 319.43s`，exit 0 |
| 2 | 注册表自检 | `python3 run_all.py --check-registry` | **PASS** | `14/14 项一致 → 退出码 0`（含 `push_notify 集合 一致`、`index.html STRATS 一致`） |
| 3 | 闸门1 新鲜度 | JSON `date` vs `date +%Y%m%d` | **PASS** | JSON `date=20261217`，系统 `20261217` |
| 4 | 闸门2 无硬编码股票 | `grep -nE '"cd">[0-9]{6}<' pages/index.html` | **PASS** | 0 命中 |
| 5 | 闸门2 附加扫描 | 页面全部 6 位数字串 | **PASS** | 仅 `000001/399001/399006`（`pages/index.html:801` 指数标签）与 `300000`（`:836` 五分钟定时器），无个股代码 |
| 6 | 闸门3 STRATS 顺序 | 页面 `STRATS` vs manifest `front.order` | **PASS** | 11 个 key 完全一致：`s8, s_weak_turn, s7, s1, s3, s5, s2, s4, s6, s10, s11` |
| 7 | 闸门4 JSON 结构 | `python3 tools/validate_result.py` | **PASS** | `11 策略 / 55 条候选 / hot_boards 存在` |
| 8 | 文档数字闸门（CI 第 1 步） | `python3 tools/check_doc_numbers.py` | **PASS** | 66 处一致，exit 0 |
| 9 | 评审统计（CI 第 2 步） | `python3 tools/review_stats.py` | **PASS** | 10 条记录，exit 0 |
| 10 | GitHub Actions | PR head `85ed41d` 的两个 `pytest` check run | **PASS** | 均为 `SUCCESS`（2026-12-17 06:30–06:31Z） |
| 11 | `bash start.sh` 本体 | — | **未执行（有意）** | 会 `cp` 产物并调用部署 CLI 对外发布；改用 #3–#7 覆盖 start.sh 的 4 道部署前闸门 |

补充说明：

- **未重跑 `python3 run_all.py`**：会实时抓东财/腾讯/新浪并覆盖 `run_all_result.json`（同时影响归档口径），属评审外的副作用。本次校验的是仓库内当日产物（`time=2026-12-17 13:41:09`），其候选数与 PR 正文自述一致（s1=1、s5=0、s9=4、s10=5）。
- 5 条 skip 全部为环境/数据条件跳过，非失败：4 条 `test_dashboard_api.py` 集成用例（需 `BANBAN_RUN_INTEGRATION=1`）、1 条 `test_backtest_stats.py:97`（当前无已回填样本）。
- 单独复跑 `tests/test_push_policy.py` 通过（含 7 条新用例）。

---

## 4. 团队规范评审

### 4.1 口径是否单一来源

| 检查 | 结论 |
|---|---|
| 推送白名单 | ✅ 单一来源：`strategy_manifest.json` 的 `push` → `run_all.py:38 PUSH_KEYS` → `push_notify:2848`；`--check-registry` 有对应项 |
| 看板定位标签 | ✅ 单一来源：manifest `positioning` → `pages/index.html:180/187/224`；页面无 `PAUSED_KEYS`（测试也断言了） |
| 停推「理由/数字」 | ❌ **多副本**：「T+1 负期望」出现在 `INDEX.md:58,113`、`PROMPT.md:60`、`HANDOFF.md:294,298-307`、`SPEC:4`、`run_all.py:2820,2845`、manifest 4 条 `push_note`、`tests/test_push_policy.py:3-4` —— 共 11 处措辞重复，且没有一处带 n。统计数字的唯一来源本应是 `docs/口径-gap与胜率归因.md`，本次没有引用具体表行 |
| `push_status` vs `positioning` | ⚠️ 两份「停推」事实（字段与文案）无强制绑定，仅靠测试 `test_frontend_paused_badge_matches_manifest` 人工对齐 |

### 4.2 `memory/lessons.md` 红线自查

先 `grep` 了 `推送|push|期望|停推` 与 #55/#59/#64：

- **#35（推送失败静默、零配置可跑）**：未触及，`push_notify` 的 try/except 与「无 webhook 跳过」保持原样 ✅
- **#59（影子策略从仓位/推送/权重三链路同时隔离）**：s11 未被本 PR 改动；但本 PR 只隔离了「推送」一条链路，s1/s5 仍在仓位/权重链路里——语义上容易与 #59 的「三链路」心智混淆，需在文档里写清「本次只做推送层」 ✅（文档已写「仅推送层」）
- **#64（文档/注释/打印三处说法不一致）**：**本 PR 自己踩到两处**——PR 正文声称改 `pages/index.html`（实际 0 行）、`tests/test_push_policy.py:76` 注释「只是多一个标题标注」（实际无标注改动） ❌
- **#55（12 环 checklist）**：本次无新策略/无新 JSON 字段，不适用 ✅
- **#36（候选池自问）**：策略逻辑未动，不适用 ✅

未发现违反 `except: pass`、`http_get` 统一、删 import 等硬规则。

### 4.3 INDEX / PROMPT / lessons 同步

| 文档 | 状态 | 位置 |
|---|---|---|
| `INDEX.md` | ✅ 已同步 | `58` 速查行、`113` 停推清单；`69/76/82` 文件清单数字（run_all 3148 行 / 152K、manifest 9.3K、tests 22 个） |
| `agents/PROMPT.md` | ✅ 已同步 | `60` |
| `HANDOFF.md` | ✅ 已同步 | `294`、`298-307`、`566`；函数地图行号已按 3148 行重算且实测正确（`run()` 2590、`push_notify()` 2827、`check_registry()` 2969、`__main__` 3145-3148） |
| `docs/SPEC-T1-risk-gate-v1.md` | ⚠️ 部分 | `4` 已加「已落地（仅推送层）」，但 `1` 的 H1 仍是「**（方案，未实现）**」，自相矛盾 |
| `INDEX_MAP_V2.md` | ❌ **未同步** | 全文无「停推」；`14` 仍只写 s11 不推送，读者会以为推送集合没变 |
| `tests/README.md` | ❌ **未同步** | 第 38 行仍写「**21 个 `test_*.py` / 199 项**」，且用例表**没有 `test_push_policy.py` 行**；实测 22 个文件、212 项（207 passed + 5 skipped） |
| `memory/lessons.md` | ⚠️ 未追加 | 本次是策略取舍而非踩坑，可不加；但 #64 类的「描述与 diff 不符」建议记一条 |
| `docs/文档漂移台账.md` | ❌ 未记账 | 见 §6 的 3 条建议条目 |

### 4.4 禁区检查

| 禁区 | 结论 | 证据 |
|---|---|---|
| 站点 ID 写死项 | ✅ 未改 | `start.sh:177` 仍 `${BANBAN_SITE_ID:-37q43okmd7zywz20dm3}`；`run_all.py:2866`、`INDEX.md:61/336` 未变 |
| 部署 CLI 路径 | ✅ 未改 | `start.sh:165-166` 的 builtin/shared 路径与 `BANBAN_DEPLOY_CLI` 优先级未动 |
| 主板边界 300/301/688/8xx/4xx | ✅ 未改 | `is_mainboard` 及其调用点不在 diff；`tests/test_mainboard_filter.py` 7 条通过 |
| 第三方依赖只有 Flask | ✅ 未新增 | diff 无 import 变更；`requirements-dev.txt` / `pytest.ini` 未改；运行期无新依赖 |
| 数据库/消息队列/容器/前端框架 | ✅ 未引入 | 仅改 JSON 配置、一个打印、一个测试文件与文档 |
| 策略参数 / 情绪闸门 | ✅ 未改 | 见 §2.1 |

---

## 5. 过期文档同步清单（本次改动引发的）

1. `tests/README.md:38`：21 个 `test_*.py` / 199 项 → **22 个 / 212 项**（207 passed + 5 skipped）；用例表补 `test_push_policy.py` 一行（7 条）。
2. `INDEX_MAP_V2.md`：在「现在几个策略？」（`14`）或策略地图补一句「s1/s5/s9/s10 停推观察（push=false），推送只剩 s3/s7/s8」。
3. `docs/SPEC-T1-risk-gate-v1.md:1`：H1「（方案，未实现）」→「v1（仅推送层已落地）」，与 `:4` 一致。
4. `INDEX.md:77`：`agents/PROMPT.md` 体积仍写 `9.9K`，实测 **10,823 B ≈ 10.6K**（行数 148 已正确）。
5. `docs/文档漂移台账.md`：追加 3 条（PR 描述与 diff 不符 / s8 持有期期望为负仍推送的口径待定 / PROMPT 体积数字）。
6. `INDEX.md:80`：`run_all_result.json` 写 35,879 字节，当前实测 **44,700 字节**（非本 PR 引入，属既有漂移，顺手记账即可）。

---

## 6. 必须修复项与建议项

### P0（口径错误，必须修）

| # | 位置 | 问题 | 建议改法 |
|---|---|---|---|
| 1 | `INDEX.md:113`、`agents/PROMPT.md:60`、`HANDOFF.md:294`、`docs/SPEC-T1-risk-gate-v1.md:4`、`strategy_manifest.json:26/108/190/212`、`run_all.py:2820/2845` | 「T+1 负期望」对 s5/s9 不成立 | 改为按持有期的表述并带 n：<br>s1「D+1 期望 −0.71%（n=52）」；<br>s5「D+1 +0.10% / D+3 −0.01%（n=121/118）≈ 打平、无正优势」；<br>s9「D+1 +1.03%（n=66），D+3 −2.50%（n=56）；样本仅 15 个交易日」；<br>s10「D+1 −0.41% / D+3 −0.79%（n=295/285），回测流通市值口径」 |
| 2 | PR 描述 / commit body（无法改历史提交） | 声称改 `pages/index.html`（`PAUSED_KEYS`、四卡标题），实际 0 行 | 在 PR 追加一条更正评论；并在漂移台账记账，避免后人按描述去找 `PAUSED_KEYS` |
| 3 | `tests/test_push_policy.py:76`（注释）、同文件 `3-4`（docstring） | 「只是多一个标题标注」与事实不符 | 删掉该句；docstring 改为「看板定位标签由 #24 的 manifest `positioning` 渲染，本 PR 只改推送白名单」 |
| 4 | `docs/SPEC-T1-risk-gate-v1.md:4`（及 `INDEX.md:113` 的「依据」链接） | 把 SPEC 当数字依据，但 SPEC §3.3 是逐票阈值拦截且「阈值未定不启用」 | 分开写：「机制出处=SPEC §3.3/§7；**数字出处=`docs/口径-gap与胜率归因.md` §2.2 + `backtest_out/hb_20260915_20261216.md` §3**」 |

### P1（业务一致性，需确认后再定）

| # | 位置 | 问题 |
|---|---|---|
| 5 | `INDEX.md:113` + `docs/SPEC-T1-risk-gate-v1.md:4` | 判定规则缺一条可复算式。按「持有期期望<0」则 s8（`−0.54%`，n=420）也该停推；按「D+1 期望<0」则 s5/s9 不该命中。必须写明用的是哪条，或补 s8 保留的理由 |
| 6 | `run_all.py:2466`、`run_all.py:2493`、`backtest.py:626-633` | 仓位与三层权重仍含 s1/s5。若业务接受，请在 `INDEX.md:113` 明写「仓位/权重未联动，仍按 s1/s3/s5 计算」；若不接受，另开单改 `_calc_position` 的策略集合（会改仓位建议，属业务规则变更，需单独评审） |
| 7 | `tests/README.md:38`、`INDEX_MAP_V2.md` | 文档未同步（见 §5.1、§5.2） |
| 8 | `docs/文档漂移台账.md` | 未记 §5 的 3 条新漂移 |

### P2（可顺手）

| # | 位置 | 建议 |
|---|---|---|
| 9 | `run_all.py:2846-2847` | `_PUSH_LABELS` 里 `s1`/`s5` 已不可达（死条目），删掉；保留 `.get()` 兜底即可 |
| 10 | `run_all.py:3085` 附近（`--check-registry`） | 增加不变式 `push_status=="observe" ⇒ push is False`，防止后续只改 push 不改状态（当前两侧都从 manifest 取，属自证，抓不到语义漂移） |
| 11 | `run_all.py:2866` | 线上链接写死 `37q43okmd7zywz20dm3`（既有，不在本 PR 范围），如需支持 `BANBAN_SITE_ID` 覆盖可另开单 |

### 复验命令

```bash
cd /workspace/banban-system-elvmgqss

# 1) 新增用例
python3 -m pytest -q tests/test_push_policy.py

# 2) 全量回归（CI 同口径；本地约 5 分钟）
python3 -m pytest -q

# 3) 注册表 + 文档数字
python3 run_all.py --check-registry
python3 tools/check_doc_numbers.py

# 4) 部署前四道闸门（不发布）
python3 -c "import json;print(json.load(open('run_all_result.json'))['date'])"; date +%Y%m%d
grep -nE '"cd">[0-9]{6}<' pages/index.html || echo "无硬编码股票"
python3 - <<'PY'
import json, re
m=json.load(open('strategy_manifest.json',encoding='utf-8'))
src=open('pages/index.html',encoding='utf-8').read()
keys=re.findall(r"\{key:'([^']+)'", src.split('const STRATS = [',1)[1].split('];',1)[0])
want=[s['key'] for s in sorted(m['strategies'],key=lambda s:s['front']['order'])]
print('MATCH' if keys==want else ('MISMATCH',keys,want))
PY
python3 tools/validate_result.py

# 5) 文档口径修完后：确认「T+1 负期望」不再对 s5/s9 出现
grep -rn "T+1 负期望" --include=*.md --include=*.py --include=*.json . | grep -v "^./skills/"
```

### 回滚方式

代码回滚只需改配置、不涉逻辑：把 `strategy_manifest.json` 中 s1/s5 的 `push` 改回 `true`，并删除四个策略的 `push_status`/`push_note`（或整体 `git revert d1a95cb`）。回滚后务必重跑 `python3 run_all.py --check-registry`；注意回滚会**恢复 base 的既有矛盾**（s1/s5 卡面写「停推·观察」却仍在推送），因此不建议只回滚一半。

---

## 7. 评审附注（非本 PR 引入，供团队参考）

- `tests/test_start_gates.py:7` docstring 仍写「start.sh 会 cd /workspace/banban-system」，实际 `start.sh:10` 已是 `cd "$(dirname "$0")"`（既有陈旧注释）。
- `start.sh:206-208` 完成横幅仍回显 `/workspace/banban-system/...` 绝对路径（既有）。
- `tests/test_s11_shadow.py:260-262` 的「冰点跳过影子」为误绿用例（台账 #23 已记）。
- `run_all.py:2866` 的推送尾部链接与 `start.sh:177` 的 `BANBAN_SITE_ID` 覆盖机制不一致（写死 vs 可覆盖），属既有设计。
