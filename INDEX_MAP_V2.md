# 🗺️ 仓库索引地图 v2（INDEX_MAP_V2）

> **版本**: v3.3 / 地图 v2 | **日期**: 2026-12-16 | **范围**: 只读速查，不改代码
> **事实优先级**: 代码（`run_all.py` / `strategy_manifest.json`）> [INDEX.md](INDEX.md) > [agents/PROMPT.md](agents/PROMPT.md) > [SKILL.md](SKILL.md) > lessons 旧条目
> **配套**: [INDEX.md](INDEX.md) 是运维手册；本文件是“找东西”的入口地图；两者冲突时以代码为准，并回改 INDEX。

---

## 0. 先看结论（30 秒）

| 问题 | 结论 |
|------|------|
| 入口读哪个？ | 先 [INDEX.md](INDEX.md)；行为准则看 [agents/PROMPT.md](agents/PROMPT.md)；[SKILL.md](SKILL.md) 只是 10 行跳转页 |
| 现在几个策略？ | **10 个**，key 由 [strategy_manifest.json](strategy_manifest.json) 派生；s9 在 [weak_turn.py](weak_turn.py) |
| 60 日回测怎么定位？ | **s8 主** / **s3 仅尾盘** / **s9 观察** / **s5 试错** / **s1、s6、s10 回避**；s2/s4/s7 未回测 |
| 哪些数据源不能依赖？ | `push2.eastmoney.com`、`push2his.eastmoney.com` 沙箱 **不可达**；`ifzq.gtimg.cn` 已被 WAF 封（501） |
| 东财池能回溯多久？ | ZT/ZB/QS **约 15 个交易日**；60 日回测必须走同花顺 `--source ths` 或 tushare |
| 资金流怎么取多日？ | 用 **emdatah5** 的 `getDBHistoryData`，不要等 push2his；东财与新浪资金流**不可混用** |
| 怎么验收？ | `python3 -m pytest -q`（当前 113 passed / 4 skipped）+ `git diff --name-only` 只应有 `.md` |

---

## 1. 入口地图：三个入口 + 权威顺序

| 文件 | 作用 | 权威性 | 备注 |
|------|------|--------|------|
| [INDEX.md](INDEX.md) | 事实上的 README：四步闸门、11 策略速查、情绪闸门、数据源坑位、回测、部署、教训检索 | **文档第一权威** | 数字/路径过期时以代码为准回改它 |
| [agents/PROMPT.md](agents/PROMPT.md) | Agent 行为准则：铁律 10 条、情绪表、11 策略速查、禁止事项 | **第二权威**（行为层） | 事实引用 `run_all.py → RULES`，不复制参数 |
| [SKILL.md](SKILL.md) | 10 行跳转页，明确“不再维护内容，避免两处漂移” | **仅入口，无独立事实** | 指向 [INDEX.md](INDEX.md)，该文件存在 |
| [strategy_manifest.json](strategy_manifest.json) | 11 策略单一来源：key/tag/持有期/前端顺序/控制台列 | **机器可读事实源** | 改策略先改它，再跑 12 环 checklist（#55） |
| `run_all.py → RULES` | 铁律、阈值、仓位、情绪闸门的最终真值 | **代码最高** | 文档只允许引用，不允许另写一套 |

**权威顺序**：代码（RULES / manifest）→ INDEX.md → agents/PROMPT.md → SKILL.md → lessons 旧条目。
lessons 只信 #15 之后；#24 已作废（被 #48 推翻）；#42 的胜率分数不作设计依据。

### 指向不存在文件的指针（盘点结果）

| 位置 | 状态 | 处置 |
|------|------|------|
| [SKILL.md](SKILL.md) → `INDEX.md` | ✅ 存在 | 无问题；旧的 `/workspace/SKILL.md` 只在 lessons #56 历史记录里出现，不是活指针 |
| INDEX.md 旧文“README 实测” | ❌ 仓库无 README | 已改为“lessons #57 的 60 日回放实测” |
| INDEX.md 旧命令 `/workspace/banban-system/...` | ⚠️ 部署机路径，本检出不存在 | 已改为仓库根相对命令；`start.sh:6` 写死 `cd /workspace/banban-system` 属代码问题，见 §6 |
| lessons #56 提到的 `/workspace/SKILL.md` | ⚠️ 历史记录 | 保留原文作历史，不作为当前入口 |

> **结论**：三份 md 的相互链接都指向存在的文件；根 `SKILL.md` 已从“指向不存在的 `/workspace/SKILL.md`”改为指向 `INDEX.md`。目前没有活跃的坏指针，只剩 lessons #56 的历史叙述提到旧路径，不作为入口。

> 仍存在的**代码/数据漂移**（本次只改 md，未动代码）：
> - [run_all.py](run_all.py#L1-L8) 顶部 docstring 已改为“11 策略”，与 manifest 一致。
> - [strategy_manifest.json](strategy_manifest.json) 的 s8 `desc` 仍写“3 形态”，代码已有 A/B/C/D 四形态；s9 `desc` 仍写“振幅<8%”，代码已改用真实量比（#49）。
> 这两项列入 §7 的过期文档同步清单，交开发同事修。

---

## 2. 代码地图（一行一个）

| 文件 | 职责边界 | 关键入口 / 耦合 |
|------|----------|----------------|
| [run_all.py](run_all.py) | 主引擎与编排：读 manifest → 抓东财/腾讯 → 情绪闸门 → 11 策略 → 仓位 → 写 JSON → data_freshness → 可选推送 | `run()`（L1674）、`RULES`（L41）、`scan_*` 系列；导入 `weak_turn.scan_weak_turn` |
| [weak_turn.py](weak_turn.py) | s9 弱转强独立模块：D-1 强 ∩ 今日 -5~+5%，真实量比 + 绿盘 + 板块共振打分，top5 | `scan_weak_turn()`（L15）；从 `run_all` 复用 `http_get`/`fetch_realtime`/`fetch_push2ex_pool` |
| [backtest.py](backtest.py) | 每日回测闭环：归档快照、回填 D+1/D+3/D+5 新浪收盘、信号健康度、rule-diff、三层记忆权重导出 | CLI `--archive/--backfill/--stats/--rule-diff/--weight/--all`；读 `history/`，写 `strategy_weights.json` |
| [backtest_history.py](backtest_history.py) | 独立历史回测：ZT/ZB/QS/龙虎榜按 `tc` 翻页缓存，replay 7 策略，D+1/D+3/D+5 收盘出场，自检报告 | CLI `--days/--start/--end/--source/--report-only/--strict-qdate`；不参与每日流程 |
| [server.py](server.py) | Flask 5055 聚合 API：内存态 `_MEM` + 全量/轻量刷新 + 数据源健康 + 大盘 | `full_refresh()` 调 `run_all.py`；`light_refresh()` 拉腾讯/新浪/池；复用 `run_all.http_get_bytes`、`fetch_zb_pool` |

**数据流（一条链）**：

```text
start.sh
  → run_all.py  ── push2ex ZT/ZB/QS + 腾讯实时 ──→ 情绪闸门 → 11 策略 → run_all_result.json
       ↳ weak_turn.py（s9）
       ↳ strategy_manifest.json（策略 key/顺序）
       ↳ strategy_weights.json（三层记忆权重）
  → backtest.py --archive/--backfill/--stats/--weight → history/ + strategy_weights.json
  → pages/index.html（先 fetch /api/dashboard，失败回退 run_all_result.json）
  → server.py（Flask 5055）── /api/dashboard 聚合 result+realtime+datasources
  → backtest_history.py（独立）── .cache/hist + .cache/kline → backtest_out/*.md
```

---

## 3. 数据源地图（2026-12-16 实测）

> 状态三档：**可用** / **沙箱不可达** / **仅当日**（“仅当日”指只能取当天快照，不能回溯）。

| 数据源 | 状态 | 时间范围 | 用途 | 关键坑位 |
|--------|------|---------|------|----------|
| 东财 `push2ex` ZTPool | **可用** | **仅最近约 15 个交易日** | 涨停池、情绪分母 C、s1/s3/s5/s8 | `ltsz`/`amount`/`hs`；`fbt` 是 HHmmss 整数（#47） |
| 东财 `push2ex` ZBPool（炸板池） | **可用** | **仅最近约 15 个交易日** | 情绪分子 B、真实炸板率（#50/#57） | 同日重复行需去重；`qdate` 可能滞后 |
| 东财 `push2ex` QSPool | **可用** | **仅最近约 15 个交易日** | s7 冲板、s8/s9 候选、D-1 强势 | 覆盖 -10%~+20%（#48）；无 `zbc/lbc` |
| 腾讯 `qt.gtimg.cn/q=` | **可用** | **仅当日** | s1 gap_up、s2/s4/s6/s8 实时、炸板跳水 | GBK；**无换手/量比**（#49）；市值 `f[44]`=流通、`f[45]`=总（#60）；批次 ≤80 稳妥 |
| 新浪行情 `hq.sinajs.cn` | **可用**（需 Referer+UA） | **仅当日** | 大盘指数、个股实时；push2 不通时唯一指数源 | 缺 `Referer: https://finance.sina.com.cn/` → **403**；GBK |
| 新浪 K 线 `money.finance.sina.com.cn` | **可用** | 历史日 K | `backtest.py --backfill` 回填 D+1/D+3/D+5 | 只做回填，不参与选股 |
| 东财炸板池（同上 ZBPool） | **可用** | **仅最近约 15 个交易日** | 真实炸板率、板块炸板率 | 与涨停池按代码去重后再算 B |
| 东财 `emdatah5` 资金流 | **可用** | **多日**（实测 2026-06-23 起，约 120 个交易日） | 大盘/个股主力净流入多日序列；**替代 push2his** | 需 `ut`；`fields2=f51,f52,f62,f63`；当前代码未接入 |
| 新浪资金流 `vip.stock.finance.sina.com.cn` | **可用** | 多日 | 个股资金流备选/交叉核验 | **与东财口径不可混用**（#58，大单方向一致率仅 45%） |
| 东财 `datacenter-web` 龙虎榜 | **可用** | 当日（盘中回退 D-1） | s10 上榜/机构游资净买 | `SECURITY_CODE` 是纯 code；今日榜 ~15:30 才出 |
| 东财 `push2.eastmoney.com/api/qt/clist` | **沙箱不可达** | 仅当日 | 板块/行业榜、`f62` 单日主力净流入 | TLS `unexpected eof` → 降级 `hybk_stats`（#50） |
| 东财 `push2his.eastmoney.com` | **沙箱不可达** | 多日 | 多日资金流（旧方案） | TLS `unexpected eof`；改用 emdatah5 |
| 腾讯 `ifzq.gtimg.cn` K 线 | **不可用** | — | 腾讯 K 线（旧方案） | WAF 封死返回 501（#40），禁止再依赖 |
| 同花顺 `data.10jqka.com.cn` limit_up_pool | **可用**（回测专用） | 60 日 | `backtest_history.py --source ths` | 单请求上限 200 条，按 `C` 分页；`open_num` 全 null 日 degraded |

**实测记录**（只读 curl，2026-12-16）：

- `push2ex`：`date=20261216` → ZT tc=32 / ZB tc=21 / QS tc=97；`date=20261201` → tc=65 但 `qdate=20261216`（qdate_stale）；`date=20261116`、`20261016`、`20260916` → `tc=0` 空池。
- 腾讯、新浪 K 线、东财龙虎榜、`emdatah5`、新浪资金流均 HTTP 200；新浪行情缺 Referer 时 403，带 `finance.sina.com.cn` Referer 后 200。
- `push2` / `push2his`：`curl` 报 `OpenSSL SSL_read: unexpected eof`，HTTP 000。

**多日资金流取法（emdatah5，可复制）**：

```bash
curl -s 'https://emdatah5.eastmoney.com/dc/ZJLX/getDBHistoryData?secid=1.600519&fields1=f1,f2,f3&fields2=f51,f52,f62,f63&ut=b2884a393a59ad64002292a3e90d46a5' \
  -H 'Referer: https://emdatah5.eastmoney.com/dc/zjlx/history' -H 'User-Agent: Mozilla/5.0'
# data.klines: "日期,主力净流入(元),收盘,涨跌幅"
# 指数 secid=1.000001；个股 1.600519（沪）/ 0.000001（深）
```

---

## 4. 策略地图（10 个 + s8/s9 关系）

| key | 一句话逻辑 | 数据依赖 | 60 日定位 |
|-----|-----------|----------|-----------|
| `s1_chase_next_day` | 今日封板质量好 → 次日竞价 +2~7% 挂涨停 | ZTPool + 腾讯 `gap_up` | **回避**（D+1 胜率 43.3% / 盈亏比 0.53，n=30） |
| `s2_intraday_predict` | 盘中 0~5% 且弱转强信号 ≥4 → 当日可能涨停 | D-1 ZTPool + 腾讯实时 | **未回测**（盘中无收盘快照） |
| `s3_eod_buy` | 14:00 前封板、非一字、换手 5~20% → 尾盘买 | ZTPool | **仅尾盘**（D+1 胜率 56.5% / 盈亏比 1.79，n=729；入场=当日收盘） |
| `s4_eod_predict_next` | 尾盘未封板但弱转强 ≥5 → 次日涨停 | D-1 ZTPool + 腾讯实时 | **未回测**（尾盘预判无收盘快照） |
| `s5_two_board_relay` | 2 板 + 炸过 1 次 + 10:30 前封 + 换手 ≥8% → 接力 | ZTPool | **试错**（D+1 胜率 41.3% / 盈亏比 1.05，n=121） |
| `s6_dragon_pullback` | 前 5 日封过板 → 缩量绿盘回调低吸 | D-1 ZTPool + 腾讯实时 | **回避**（D+1 胜率 40.3% / 盈亏比 0.68，n=868） |
| `s7_charge_alert` | 盘中 7~9.5% 未封 + 放量 → 5 分钟内可能冲板 | QSPool（前端 JSONP 60s） | **未回测**（实时盘中，仅有前端预警） |
| `s8_prev_day_setup` | 4 形态埋伏：龙回头深跌 / 堆量 2 连阳 / 炸板回封 / 温和回调缩量 | D-1/D-2 ZTPool+QSPool + 腾讯实时 | **主策略**（D+1 胜率 46.3% / 盈亏比 1.23，n=436） |
| `s_weak_turn`（s9） | D-1 强 ∩ 今日 -5~+5%，真实量比+绿盘+板块共振，top5 | D-1 ZTPool+QSPool、今日 QSPool、腾讯实时 | **观察**（D+1 胜率 51.5% / 盈亏比 1.64，n=66；D+3 胜率 35.7%） |
| `s10_dragon_tiger` | 龙虎榜上榜 + 机构/游资净买 + 买占比 ≥60% → 次日竞价 | 东财龙虎榜（不强制 ZT/QS） | **回避**（D+1 胜率 39.7% / 盈亏比 0.84，n=295） |
| `s11_pre_ambush`（影子） | D 收盘 QSPool 首板前（`zttj.ct=0`）+ 涨 1~9.5% 未封板 + 总市值≤100亿 + 换手≥5% + 成交≥1亿 + 板块共振 → 只出名单/分数/D+1 挂单价 | QSPool + 腾讯实时 `total_mv`(f45) + ZTPool hybk 归因 | **影子观察**（不占仓位/不推送/不进权重，与 s8/s9 同票让位） |

**s8 与 s9 的关系**：

- **s8 = ⑧**（`scan_prev_day_setup`，在 [run_all.py](run_all.py#L365)）：看 **形态**，候选来自 D-1/D-2 的 ZT/QSPool，四个形态 A/B/C/D，收盘跑一次。
- **s9 = ⑨**（`scan_weak_turn`，在 [weak_turn.py](weak_turn.py#L15)）：看 **强弱转换**，候选 = D-1 强（涨停或涨≥3%）∩ 今日 -5~+5%，再用真实量比/绿盘/板块共振打分。
- 两者都产出“次日候选”，**允许重叠**；`run()` 按策略分卡输出，s8 与 s9 之间不去重。s8 是当前主策略，s9 因样本少、D+3 衰减快，先观察。
- s11（影子）反过来：与 s8/s9 同票时让位（`dedupe_codes`），且只收首板前（`zttj.ct=0`）、不参与仓位/推送/权重（#59/#60）。

> 60 日口径：`backtest_out/hb_20260915_20261216.md`（60 个交易日，数据源 ths；s1/s3/s5/s6/s8/s9/s10 可 replay，s2/s4/s7 不参与）。

---

## 5. 技能资产（skills/ 11 个）

| 名称 | 处置 | 一句理由 |
|------|------|----------|
| 三省六部制（three-provinces-six-ministries） | **保留** | 多 Agent Plan→Review→Execute→Report 与团队分工同构 |
| 三层记忆系统（three-tier-memory-system-practice） | **保留** | `strategy_weights.json` + lessons 已落地该方法论 |
| 水产市场贡献家（openclawmp-contributor） | **移出** | 市场贡献方法论，与选股/回测无关 |
| 多源科技新闻摘要（Multi Source Tech News Digest） | **移出** | 新闻聚合，不是行情数据源 |
| stock-analysis | **保留** | s10 龙虎榜的 Hot/Rumor Scanner 思路来源（美股架构，A 股数据源需重写） |
| smart-task-planner-skill | **保留** | DAG 依赖/重试与 12 环 checklist 的方法论来源 |
| self-improving-agent | **保留** | lessons/ERRORS 闭环的参考实现 |
| n8n-workflow-automation | **移出** | 仓库明确不引入 n8n/中间件 |
| token-optimizer | **移出** | 依赖缺失 CLI，日常流程不用 |
| creative-toolkit | **移出** | AI 图像生成，与选股/看板无关 |
| openclawmp（水产市场） | **移出** | `openclawmp` CLI 在本环境不可用 |

> `skills/` 下资产**全部不可直接执行**：3 个带脚本的依赖 `uv / mcporter / openclawmp / npx` 与本环境不存在的目录，其余是 SKILL.md + `.metadata.json` 概念资产。不要尝试调用。

**团队 Agent 实际绑定的技能**（平台运行时技能，与 `skills/` 目录是两套体系）：

| 技能 | 用途 |
|------|------|
| Archify | 架构/流程图（本索引地图的图源） |
| webapp-testing | 浏览器实看 `pages/index.html`、查控制台报错 |
| chart-visualization | 回测胜率/盈亏比图表 |
| data-analysis | 回测样本统计与口径复核 |
| report-page | 报告页/速查页产出 |

---

## 6. 测试与部署

### tests/ 覆盖范围

> 下表文件名均位于 `tests/` 目录。

| 组 | 文件 | 覆盖 |
|----|------|------|
| 发布闸门 | `test_start_gates.py`、`test_release_checklist.py` | 新鲜度/硬编码双闸门、`start.sh --weight`、`flask.pid` 卫生 |
| 文档一致性 | `test_doc_index.py` | lessons 编号唯一/条数、INDEX vs PROMPT 版本、skills 清单 vs 目录/版本 |
| 策略与口径 | `test_phase_v2.py`、`test_sentiment_zb_pool.py`、`test_mainboard_filter.py`、`test_position_rules.py`、`test_lessons_regressions.py` | 情绪 v2 五档、归档字段、主板过滤、仓位规格、#36/#43/#56 回归 |
| 数据源 | `test_pool_pagination.py`、`test_ths_source.py`、`test_tushare_source.py`、`test_s10_lhb_fields.py` | 池翻页去重、THS/tushare 源、s10 龙虎榜字段 |
| 回测 | `test_backtest_stats.py`、`test_backtest_history_fixes.py` | `--stats` 九列表头/数据行、历史回测修复 |
| API 集成 | `test_dashboard_api.py` | `/api/dashboard` phase 与 JSON 一致；默认跳过，手动 `BANBAN_RUN_INTEGRATION=1` |

**当前基线（2026-12-16 实跑）**：`python3 -m pytest -q` → **113 passed, 4 skipped, 4 subtests passed**。

### CI workflow

`.github/workflows/tests.yml`：`push` / `pull_request` 触发；`ubuntu-latest` + Python 3.11；`pip install -r requirements-dev.txt`；`python -m pytest -q`；环境变量 `BANBAN_SKIP_FRESHNESS=1`（CI 检出历史快照，关闭本地新鲜度语义；`start.sh` 本身仍强制闸门）。

### start.sh 四步（实际顺序）

| 步骤 | 代码位置 | 内容 |
|------|----------|------|
| 1. 跑引擎 | `start.sh:18` | `python3 run_all.py` → 写 `run_all_result.json` |
| 1.1~1.4 回测闭环 | `start.sh:25/29/34/40` | `--archive` → `--backfill` → `--stats` → `--weight`（权重会刷新） |
| 2. 新鲜度闸门 | `start.sh:45-51` | `JSON.date != 今天` → `exit 1` |
| 3. 页面双自检 | `start.sh:104-132` | ① 无 `"cd">6位代码<`；② `STRATS` 顺序 == manifest `front.order` |
| 4. 部署 | `start.sh:133-157` | `cp` JSON 到 `pages/` → static-web → `trae-deploy`；CLI 缺失只打印“部署跳过”，不 `exit 1` |

### 环境变量

| 变量 | 作用 | 默认 / 说明 |
|------|------|------------|
| `BANBAN_SITE_ID` | 覆盖部署站点 | 默认 `37q43okmd7zywz20dm3` |
| `BANBAN_DEPLOY_CLI` | 指定部署 CLI | 未设时依次找插件内置路径（`start.sh:134`）、共享目录副本（`start.sh:135`）；都没有则跳过部署 |
| `BANBAN_PORT` | Flask 端口 | 默认 `5055` |
| `BANBAN_WEBHOOK` | 可选推送（企业微信/飞书） | 未设则静默跳过 |
| `BANBAN_SKIP_FRESHNESS` | CI 测试用 | CI 设为 `1`；`start.sh` 不读取，闸门仍生效 |
| `BANBAN_RUN_INTEGRATION` / `BANBAN_INTEGRATION_TIMEOUT` | 手动跑 `/api/dashboard` 集成用例 | 默认跳过；超时默认 240s |
| `TUSHARE_TOKEN` | `backtest_history.py --source tushare` | 只读环境变量，不落盘、不进日志 |

> **已知环境约束**：`start.sh:6` 写死 `cd /workspace/banban-system`，检出在别的目录会直接失败；本次只改 md，未动该行。

---

## 7. lessons 主题索引（编号归类，允许交叉）

> 条数口径：`test_doc_index.py` 只统计 `## #N` 标题；当前 55 条。`#10–#14` 是旧格式（无 `##`），不计入标题数，但内容仍有效；`#24` 作废；`#52-A/#52-B` 各计 1 条。

| 主题 | 编号 | 典型问题 |
|------|------|----------|
| **数据源 / 接口 / 字段** | #2 #7 #8 #9 #13 #15 #16 #21 #28 #40 #41 #47 #48 #49 #51 #53 #58 #60 | 腾讯字段/GBK、东财 ltsz/amount/hs、fbt、QSPool 覆盖、静默吞异常、资金流口径、腾讯 f44/f45 市值口径 |
| **口径 / 规则 / 策略** | #3 #4 #10 #11 #12 #14 #17 #19 #20 #23 #25 #26 #34 #36 #37 #42 #43 #46 #50 #57 #59 #60 | 尾盘窗口、涨停价、ST、D-1 池、炸板率、阈值、仓位、预测型 vs 确认型、影子策略隔离、s11 首板前 |
| **并发 / 协作** | #33 #39 #44 | 同一文件串行、4 Agent 分工、Reviewer 时序 |
| **前端 / 展示** | #1 #5 #22 #27 #31 #32 #55 #56 | JS/Python 语法混写、硬编码、刷新逻辑、板块 stocks 缺 name、reasons 类型崩页 |
| **回测 / 权重** | #42 #45 #52-A #52-B #54 | 历史数据源局限、多持有期、rule-diff、三层记忆熔断、s10 输出层遗漏 |
| **部署 / 运维** | #6 #30 #35 #38 | `public/` 目录、瘦身、Webhook、体量判断 |
| **文档 / 流程** | #54 #55 #56 #58 | 全链路 checklist、文档漂移、数据类型契约、口径事实记录 |

### 过期文档同步清单（本次盘点，未全部修改）

| 文件 | 过期点 | 建议 |
|------|--------|------|
| [tests/README.md](tests/README.md) | 仍写“43 tests / 10 failures / 不接 CI”；实际 113 passed / 4 skipped，且已有 `.github/workflows/tests.yml` | 下次改测试文档时同步 |
| [run_all.py](run_all.py#L1-L8) | docstring 原写“9 策略” | 已改为 11 策略（s11 提交） |
| [strategy_manifest.json](strategy_manifest.json) | s8 `desc` 写“3 形态”（代码 4 形态）；s9 `desc` 写“振幅<8%”（代码用真实量比） | 开发同事同步 |
| [memory/lessons.md](memory/lessons.md) | #10–#14 标题无 `##`，不计入标题条数 | 可选：统一格式后按 `## #N` 口径重算条数（当前 55 条，已与 INDEX/PROMPT 对齐） |
| [INDEX.md](INDEX.md) | 已更新文件行数/大小、start.sh `--weight`、数据源状态、策略 60 日定位、skills 处置、lessons 55 条、s11 影子策略 | 本次已完成 |

---

## 8. 本次验收

```bash
git diff --name-only        # 期望只有本次改动涉及的文件（md / 策略代码 / 测试）
python3 -m pytest -q        # 期望 136 passed, 5 skipped
grep -n "^## #60" memory/lessons.md   # 期望唯一
```

- INDEX 内相对路径均已改为仓库根可访问路径；`/workspace/banban-system` 仅作为 `start.sh:6` 的代码事实保留。
- 新 lessons 编号 **#60** 唯一；`#59`（s11 影子隔离）、`#58`（数据口径事实）为前两条。
