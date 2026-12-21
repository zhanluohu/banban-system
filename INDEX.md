# 🗺️ banban-system 索引地图

> **v3.3** | 入口: `bash start.sh` | lessons #66 | 速查: [INDEX_MAP_V2.md](INDEX_MAP_V2.md)
> **口径（2026-12-17 起）**：合法 T+1（D+1 开盘买、D+2 收盘卖，双边 0.3% 已扣），2026-12-17 起生效；旧当日回转（D+1 买 D+1 卖）数字全部作废。

## ⚡ 极简规则（新会话直接读这几行）

**改任何东西之前，先跑完四步闸门：**

```bash
bash start.sh                              # Step1 跑策略+归档+回填+统计+权重+部署（exit 0=全过）
bash start.sh --intraday                   # 盘中发布：只跑策略+闸门+部署，跳过归档/回填/统计/权重（交易日每小时一次）
python3 server.py                          # Step2 起 Flask 后端 (port 5055, 自动定时刷新)
curl http://localhost:5055/api/dashboard   # Step3 验证全链路: result+实时+数据源+大盘
grep -n "关键词" memory/lessons.md          # Step4a 改代码前先查教训
git log --oneline --grep="关键词" -20       # Step4b GitHub 历史 commit 找同类修复
```

> **两种模式：盘中用它（`--intraday`）、收盘用完整链路（`bash start.sh`）。** `--intraday` 只做「跑引擎 → 四道闸门 → 部署」，**整段绕开 `backtest.py`**，因此不会覆盖或改写 `history/` 当日主档；完整链路行为与旧版完全一致。

> **路径说明**: 以上命令均在**仓库根目录**执行（仓库根 = `git rev-parse --show-toplevel`）。`start.sh:11` 已用 `cd "$(dirname "$0")"` 按脚本目录执行，从任意 cwd 调用都不会跑错目录。
> **Step4b 限制**: 仓库为浅克隆（存在 `.git/shallow`、仅 1 个 commit）时 `git log --grep` 无历史可查，跳过此步，改查 `memory/lessons.md` 即可。

**start.sh 五步（任一步失败即 exit 1；第 5 步部署 CLI 缺失/失败同样 exit 1，仅 `--no-deploy` 跳过部署）：**

| 步骤 | 内容 | 目的 |
|------|------|------|
| 1 | `run_all.py` → `backtest.py --archive --backfill --stats --weight` | 跑策略 + 归档 + 回填 D+1/D+3/D+5 + 信号健康度 + 三层记忆权重 |
| 2 | 新鲜度闸门: `JSON.date == 今天` | 拒绝部署旧数据 |
| 3 | 页面自检双闸门: 无 `"cd">6位代码<` 硬编码 + `STRATS` 顺序与 `strategy_manifest.json` 的 `front.order` 一致 | 拒绝部署坏页面 |
| 4 | JSON 结构闸门: `tools/validate_result.py`（manifest 派生策略键 + code/reasons/score/plan 类型） | 拒绝部署结构坏数据 |
| 5 | traesite 部署 `ok:true`（CLI 缺失或失败时打印「❌ 部署失败：原因」并 `exit 1`；`--no-deploy` 跳过） | 上线 |

**`--intraday`（盘中发布）只走 1 → 2 → 3 → 4 → 5，跳过整段回测闭环：**

| 差异 | `bash start.sh`（默认，收盘后） | `bash start.sh --intraday`（盘中，每小时） |
|------|------------------------------|------------------------------------------|
| 引擎 `run_all.py` | ✅ 跑 | ✅ 跑（刷新 JSON 的 `time`） |
| `--archive/--backfill/--stats/--weight` | ✅ 全跑 | ⛔ 全部跳过（不碰 `history/` 主档，不产 `_re` 备份） |
| 新鲜度闸门 / 页面双自检 / JSON 结构闸门 | ✅ 跑 | ✅ 跑 |
| 部署 | ✅ 跑；**CLI 缺失/失败一律 `exit 1`**（不再按旧语义吞错） | ✅ 跑；**CLI 缺失/失败一律 `exit 1`**（部署是该模式唯一产物，不吞错） |
| 退出码 | 引擎/闸门/部署失败一律非 0 | 引擎/闸门/部署失败一律非 0 |

> 入口只认位置参数 `--intraday`；未知参数直接 `exit 2`（避免手误落回完整链路而顺手归档）。

**改完东西之后，再跑一遍 `bash start.sh` 验证闸门仍通过。**

| 规则 | 值 |
|------|-----|
| **只做** | 主板 600/601/603/605/000/001/002/003 |
| **过滤** | 创业板 300/301、科创板 688、北交所 8xx/4xx |
| **市值** | ≤ **100 亿**（统一**流通市值**；妖股榜例外用总市值） |
| **纪律** | 单票 ≤6%、总仓 ≤30%、炸板清、**-7% 止损** |
| **账户回撤** | 峰值回撤 ≥ **10%** → 归零观察 **5 个交易日** + 停推（`RULES['账户回撤']` + `account_drawdown_guard()`；本地数据 `state/account.json`，用 `python3 tools/account_guard.py --current <权益>` 录入；云端用 `BANBAN_ACCOUNT_JSON` Secret 注入同一份 JSON；**两者都缺失 = unknown，不生效也不猜**） |
| **冰点** | 炸板率 ≥ **72%**（全市场口径）或 最高板≤1 → 追板全停、0 仓 |
| **分歧** | 炸板率 **67~72%** → 追板减半，总仓 ≤15% |
| **震荡** | 炸板率 **61~67%** → 严格纪律，总仓 ≤20% |
| **回暖/主升** | 炸板率 <61%：最高板<7=回暖、≥7=主升；仓位一律 **20% 封顶**（shadow 目标 25/30，观察 20 个交易日） |
| **11策略** | ①竞价追板 ③尾盘选票 ⑤2板接力 ②盘中预判 ④尾盘预判 ⑥龙回头 ⑦冲板预警 ⑧T-1埋伏 ⑨弱转强 ⑩龙虎榜 ⑪提前埋伏(影子) |
| **🧪 观察模式** | **2026-12-17 起全部 11 策略 `push:false` + `positioning:"观察 · 不占仓位"`；`PUSH_KEYS` 空、`_calc_position` 输出 `executable:false` / `total_pos_pct:0` / `per_stock_pct:0`，`sentiment.trading_status="observe_only"`。依据 250 日**合法 T+1** 回测（20251208~20261218，D+1 开盘买、D+2 收盘卖、扣 0.3%、`fill_check=PASS`）：合成组合 -0.72%/笔、胜率 40.8%，**7/7 策略净均值为负**（含 s5 -0.78%、中位 -2.21%）（`backtest_out/hb_20251208_20261218.md`）。数据抓取/情绪/归档/回测/妖股榜/可买清单计算全不动，只是不推送、不给仓位** |
| **停推·观察** | 全部 11 策略 `push:false` + `push_status:observe`，`PUSH_KEYS` 为空 → 一条都不推；理由逐策略见口径文档 §6（①⑩⑤⑥⑧⑨ 合法 T+1 为负或左尾重、③ s3 转负、⑦盘中实时无收盘快照→不可回测）。代码/门槛/看板全保留 |
| **后端** | Flask `server.py` port **5055**（启动完整刷新+盘中5min轻量+15:05收盘完整；内存态`_MEM`互斥锁） |
| **前端** | 先 fetch `/api/dashboard`，失败回退 `run_all_result.json`；大盘指数+数据源健康徽章+刷新时间；「🔄 刷新快照」按钮本地走后端、静态站重读 JSON（见 §部署 & 线上页面） |
| **线上** | https://37nnich32djjngil31j.traesite.cn/ （site id 可用 `BANBAN_SITE_ID` 覆盖） |

--- 下面是详细参考（需要深挖时再看） ---

## 📁 文件清单（按职责分组，行数以 `wc -l` 为准）

| 文件 | 大小 / 行数 | 作用 | 改之前先读什么 |
|------|------------|------|---------------|
| `run_all.py` | 308K / 5977 行 | 策略引擎与编排（manifest 派生 11 策略 + 情绪闸门 + 数据源 + 竞价纪律 + 仓位 + data_freshness + 三层记忆熔断 + **T+1 风险闸门**（个股级拦截；策略级熔断停用）+ **首板追高门槛 20 日涨幅 ≤15%（s1 首板子集/s2/s7）+ 60 日涨幅 >80% 或 20 日涨幅 ≥80% 风险标记/仓位折半** + **可成交性预判（D 收盘距涨停价 <0.5% 标记「次日高风险买不进」，只标记不删票）** + **s3 尾盘时间窗** + **每策略输出上限 5 只** + **下行风险快照（`risk_metrics.attach_downside_risk`：候选 `downside` / 顶层 `downside_risk`，只读挂载）**；日清单 `_horizon_plan` 目标=`clamp(0.9×ATR×√hold_days,5,40)`、止损 `clamp(1.5×ATR,4,7)`、`risk_parity_pos_pct` 单票硬截断 6% + `position_limits`；s11 为影子版） | 先 grep `RULES` / `run()` / `apply_t1_risk` / `attach_price_returns` / `attach_no_fill_precheck` / `attach_rt_fields` / `cap_strategy_output` / `risk_metrics` / `_horizon_plan` + lessons #51 (http_get retry)、#66/#68/#69 (T+1 闸门)、#90 (风控口径)、#92 (ATR 计划与高开闸门) |
| `weak_turn.py` | 7.7K / 184 行 | s9 弱转强精选独立模块（D-1 强 ∩ 今日 -5~+5%） | 量比用真实 amount，别用 amp 代理（#49） |
| `backtest.py` | 34K / 792 行 | 回测闭环（归档/回填 D+1/D+3/D+5/统计/rule-diff/权重导出，含 s1~s11；s11 归档但不进权重；归档口径闸门 `zb_pool_abcd_v1`） | CLI: `python3 backtest.py --archive/--backfill/--stats/--rule-diff/--weight/--all` |
| `backtest_history.py` | 108K / 2354 行 | 历史回测（ZT/ZB/QS/龙虎榜按 tc 翻页缓存 + 7 策略 replay + 自检报告，默认**合法 T+1** 出场，D+3/D+5 仅诊断；**高开闸门默认开启**：s3/s5/s8/s9/s10 剔除 D+1 开盘高开 >7%，`--no-gap-guard` 可关；`_ths_hhmmss` 固定 UTC+8） | 独立脚本，不改每日流程；CLI 见 §历史回测 |
| `start.sh` | 10K / 267 行 | 一键启动，两种模式：默认（引擎→归档/回填/统计/**权重**→新鲜度闸门→页面双自检→JSON 结构闸门→部署）/ `--intraday`（引擎→四道闸门→部署，跳过回测闭环，盘中每小时发布）；`--no-deploy` 可叠加，保留全部闸门只跳过部署 CLI（CI runner 用） | 先看闸门条件与模式分支；`start.sh:11` 用 `cd "$(dirname "$0")"` 按脚本目录定位 |
| `start_flask.sh` | 1.0K / 34 行 | Flask 后端 nohup 启动 + PID 文件 + `curl /api/dashboard` 健康检查（缺 Flask 时自动 pip 安装） | `lessons #53 R4`（用 `cd "$(dirname "$0")"`，不受检出目录限制） |
| `server.py` | 28K / 588 行 | Flask 后端 port 5055（`/api/dashboard` 聚合 + 数据源健康 + 定时刷新 + 内存态 `_MEM`） | `bash start_flask.sh` 启动 |
| `strategy_manifest.json` | 9.3K | **11 策略单一来源**：key/tag/持有期/前端顺序/控制台列/前端名称 `label`/定位 `positioning`/推送 `push` 由它派生 | 新增策略先改这里（lessons #55 12 环 checklist） |
| `agents/PROMPT.md` | 13K / 158 行 | Agent 行为准则手册（铁律+情绪+11 策略速查）；事实引用 `run_all.py → RULES` | 只读行为，不作为事实源 |
| `memory/lessons.md` | 148K / 1885 行 | 历史教训 **88 条**（编号 #1–#93；#24 作废不计数，#52 拆 A/B 各计 1 条） | 改任何逻辑前先 `grep -n "关键词" lessons.md` |
| `pages/index.html` | 约 86K（`stat -c %s` 现算，不写死） / 1467 行 | 唯一前端产物（JSON 驱动 + 11 策略卡片（名称/说明/定位标签读 `strategy_manifest.json`）+ 折叠式策略速查图例 + 妖股榜一张表（全市场主板 · 多头刚启动 Top5）+ **T+1 高危标红/口径横幅** + **候选卡「20日涨幅」列 + 60 日涨幅 >80% 风险标记/建议仓位** + **可成交性预判徽标「🚫 次日高风险买不进」（`no_fill=true` 才渲染）** + **板块「🍂退潮」提示（hybk 口径，仅展示）** + **真实炸板率 `blow_up_true_rate` 横幅** + **s3 14:45 预判 vs 15:05 确认差异** + **盘口原始值（振幅/开盘涨幅/封住/触板/D-1 炸板封板）展示** + 「刷新快照」按钮，s11 为影子·观察期卡片 + meta 破缓存 + **「已截取前 5」截断标注**；s7 只展示后端名单，前端 JSONP 自算已删（P0-3）） | 改完必须过页面双自检 |
| `run_all_result.json` | 每日重生成，字节数以 `stat -c %s` 现算为准（不写死） | 每日 JSON 输出（start.sh 自动 cp 到 pages/）；`t1_risk.danger_stats` 带复算口径；`strategy_truncation`/`counts` 由输出上限派生 | 含 `sentiment` / `data_freshness` / `hot_boards` / `strategy_truncation` / `counts` / 11 策略 key |
| `strategy_weights.json` | 1.1K | 三层记忆权重（`backtest.py --weight` 产出，`run_all.py` 启动时加载） | `start.sh` 已跑 `--weight`，会随闸门刷新 |
| `tests/` | 58 个 `test_*.py` + `tests/README.md` + `tests/fixtures/` | pytest 回归基线（闸门/口径/仓位/数据源/文档一致性/结构校验/停推清单） | CI: `.github/workflows/tests.yml` |
| `.github/workflows/tests.yml` | 735B | push/PR 依次跑 `tools/check_doc_numbers.py` 文档数字闸门、实跑 `tools/review_stats.py`（文本 + `--markdown`）、`pytest -q`（Python 3.11，`BANBAN_SKIP_FRESHNESS=1`） | 改测试先看这里 |
| `requirements-dev.txt` / `pytest.ini` | — | 开发依赖（pytest、flask）与 pytest 配置；生产仍只依赖 Flask | `pytest.ini` 限定 `testpaths = tests` |
| `history/` | 自动创建 | 每日快照归档（T+1 回填结果） | 同日重跑覆盖主档，旧版转 `_reN` 备份（备份不参与统计）；归档闸门：`sentiment.caliber` 必须 `zb_pool_abcd_v1`，且 `blow_up_true_rate`/`blow_up_basis`/`zbd_count`/`zb_pool_count`/`zb_new_count`（B 只认这个，不回退 zbd_count）/`degraded`(bool) 齐全，另需 `zb_qdate` 或 `zb_qdate_source`（池 qdate 滞后/缺失时写 `zb_qdate=null` + 来源标注，不静默跳过）才进 `--stats/--weight/--rule-diff`；`history/legacy/` 存旧口径原件（保留追溯，不参与统计） |
| `backtest_out/` | 自动创建 | 历史回测报告 `hb_*.md` + 自检 `selfcheck_*.md`（JSON 不入库） | 只读产物，可重跑覆盖 |
| `skills/` | 11 个资产 | OpenClaw 经验+技能（见 §🛠️ OpenClaw 资产） | 方法论参考；依赖本环境没有的 CLI（uv / mcporter / openclawmp / npx），**实际跑不通** |
| `INDEX_MAP_V2.md` | 本文件配套 | 仓库索引地图 v2：入口/代码/数据源/策略/技能/测试部署/lessons 主题索引 | 速查入口，细节仍以 INDEX.md 为准 |
| [docs/口径-gap与胜率归因.md](docs/口径-gap与胜率归因.md) | — | **口径唯一来源**：实盘/回测/归档的 gap 公式与等价性、7 策略胜率逐条归因（数据源/区间/筛选/n）、2026-12-16 线上一致性对照 | 引用胜率或 gap 结论前先读 |
| [docs/口径-P1统一-20261221.md](docs/口径-P1统一-20261221.md) | — | **P1 口径统一记录**：策略统一流通市值（妖股榜总市值例外）、字段命名（`vol_ratio`/`amount_ratio`/`to`/`mv_basis`）、换手来源、`runtime_issues` 异常可观测、前端 `score=null`、情绪闸门方案 C（仅展示·策略全出·待验证） | 改字段名/市值口径/情绪闸门文案前先读 |
| [docs/策略改造方案-20261221.md](docs/策略改造方案-20261221.md) | — | **策略改造方案（外部团队交接版，自成一体）**：目标口径（每天 1–5 只 / 持有 1–15 天 / 单笔 5–40%）、逐策略诊断、具体改法+回测证据（250 日 9,660 笔、H1/H2、扣成本、no_fill）、落地清单+验收标准、已验证 vs 待验证、风险局限；含 `feat/strategy-retrofit-gates` 已落地 3 项改动 | 交接外部团队（钧哥团队/Trae）时整份给到 |
| [docs/附录-钧哥思路评估-20261221.md](docs/附录-钧哥思路评估-20261221.md) | — | **钧哥团队两思路评估（主文档配套附录）**：① 题材共振硬约束（同花顺涨停池 `reason_type` 代理，Top5 in −0.488% 仍负 → 列 P2-2，需补全量题材成分）；② 回踩价限价挂单+影子成交率（日 K 近似，2% 档成交率 62.4% / 成交后 −0.308%，列 P1-8 影子台账）；§3.4 junge S1 核查（已证伪不可引用）与「左侧深跌缩量」P2-10 小样未过验收 | 数据源盘点 + 小样数字 + 影子账户定义；复算脚本在仓库外 `strategy-retrofit/scripts/{junge_eval.py,left_side_eval.py}` |
| [docs/借鉴与风控清单-20261221.md](docs/借鉴与风控清单-20261221.md) | — | **四来源优缺点拆分（A 可借鉴·待验证 / B 缺点→风控硬约束）**：乌江望月、Leopold、junge、2026 游资环境；逐条核对数据/合法 T+1 回测/现有 RULES·常量·函数，B 列已有与缺失待落地项 | 配套 P2-3/P2-4 与 §5.3 #7~#13；仅核对建议，不改生产代码 |
| [docs/优点融合方案-20261221.md](docs/优点融合方案-20261221.md) | — | **优点融合方案（自成一体，可直接转给用户/钧哥团队）**：四来源优点 × 风控红线六层框架（风控/择时/选股/买点/卖出持有/复核），逐条标来源、类别（已验证有效/待验证/仅思想不可量化）、有无数据/怎么验/缺什么；含用户指定八维逐项评估、书稿《龙头股高胜率擒拿战法》完整 OCR 全六章逐条评估、junge-stock S1 核查（已证伪不可引用）与「左侧深跌缩量」P2-10 小样复测、**P2-11「便宜」× 持有 10/20/60 交易日（§3.8，价格代理仅诊断不外推）与数据可达性复算清单（§6.3，P2-2~P2-11；含 junge 接入审计）**、落地配套（AI 量化参考清单：黑名单/公告排雷/守门员/分阶段验证/信号日志/工具清单，逐项已有/缺/待补）；已验证仅少数几条、不保证赚钱 | 新增 P2-5~P2-11 为建议编号；四来源扫描原文未到；书稿数字为作者教学口径不采信「高胜率」；仅文档不改生产代码 |
| [docs/策略设计与回测-20261221.md](docs/策略设计与回测-20261221.md) | — | **策略设计与回测（独立交付版）**：s8 Q4 / 左侧深跌缩量 P2-10 / 回踩限价 P1-8 / 选股端 8 过滤 + 组合层 1/3/5 只 × 1~15 天与 horizon_plan 网格；全部未过验收（正均值靠小样本子群，去极值/去重/日级 t 不达标）；脚本在仓库外 strategy-retrofit/scripts/strategy_design_eval.py | 仅评估文档，不接入在线/推送；回测胜率≠可成交收益 |
| `minute_kline.py` | 170 行 | **分钟 K 线（60/30/15/5）**：新浪 `CN_MarketData.getKLineData`，不复权，`.cache/kline_min` TTL 600s，`volume_ratio()` 判放量；**只提供数据，未接进任何策略**（接之前先写 SPEC） | 与 `fetch_sina_kline`（240 日 K）两套口径不可混用 |
| `announcements.py` | 191 行 | **公告利空扫描**：东财 `np-anotice-stock` 标题关键词分类（减持/解禁/业绩预警/监管问询/立案调查）；默认关，`BANBAN_ANN_RISK=1` 才跑；只打标记不删票，接口失败 → `news_status=unknown` | 关键词表 `RISK_TAGS` 是唯一分类口径，改前先想清楚会不会误杀 |
| `tools/equity_stats.py` | 198 行 | **净值/最大回撤/夏普**唯一实现：日等权复利曲线 → MDD/卡玛/夏普/最长连亏/最坏单日；被 `tools/backtest_synth.py` 调用写进报告 | 口径见 lessons #76；报告 MDD 是理论曲线，不叠加仓位/情绪闸门 |
| `tools/account_guard.py` | 113 行 | **账户权益台账**：`--current` 录入 → 写 `state/account.json`（峰值只增不减，`--reset` 才降）；规则判定复用 `run_all.account_drawdown_guard()` | 没这个文件 → 回撤硬规则恒 `unknown`（不拦也不猜）；云端用 `BANBAN_ACCOUNT_JSON` Secret 注入 |
| `tools/equity_from_history.py` | 181 行 | **日更净值曲线**：只读 `history/*.json` 的 `d1_gain`（扣双边 0.3%），同日同票去重、每日等权复利 → 累计/MDD/夏普；不联网、秒级；产物 `backtest_out/equity_curve.md` | `start.sh` Step 1.6 调用（只报不拦）；交易日 <20 不出年化/夏普/卡玛 |
| `tools/dispatch_daily.ps1` | 56 行 | **日更兜底触发**：调 GitHub `workflow_dispatch`；token 运行时从 Windows 凭据管理器现取，不落盘；`-RegisterTask` 注册工作日 15:26 计划任务 | 只在本机装；GitHub cron 正常时不需要 |

---

## 🎯 11 策略速查表

| # | JSON key | 策略名 | 硬门槛 | 实时度 | 情绪闸门店员 | 回测定位（合法 T+1，250 日 20251208~20261218，扣 0.3%，`fill_check=PASS`） |
|---|----------|--------|--------|--------|--------------|---------------|
| ① | `s1_chase_next_day` | 竞价追板 | 炸≤2、连板1~3、封板10:00~14:40、换手≥5%、成交≥1亿、非独食；红旗收敛进 reasons（`⚠️`前缀）；**首板子集（连板数=1）再过「20 个交易日涨幅 ≤15%」** | 快照 | 冰点清空；其余仅展示·策略全出（待验证） | **观察**（胜率 37.8% / 均值 -0.98% / 盈亏比 0.71，n=156） |
| ② | `s2_intraday_predict` | 盘中0~5%预判 | 弱转强信号≥4、主板；**首板子集（接力板数=1）再过「20 个交易日涨幅 ≤15%」，连板接力放行**；输出 score+reasons（现有字段聚合，仅展示） | 快照（每日） | 冰点清空；其余仅展示·策略全出（待验证） | **未回测**（盘中策略不进历史 replay） |
| ③ | `s3_eod_buy` | **尾盘选票·次日开盘买** | **D0 收盘出名单，D+1 开盘买入**（T+1：14:45 出的是候选与参考挂单价，不能当场成交）；封板<14:00、非一字、市值≤100亿、score≥50；换手 6~20% 仅加分（无换手硬门槛）；**14:45 出预判版（实时价+挂单区间 `price±0.2%`，**上沿按涨停价封顶**，仅参考不作成交指令），15:05 确认版归档，页面并排标差异**；**不加首板追高门槛**（只带 60 日涨幅风险标记） | 快照 | 冰点清空；其余仅展示·策略全出（待验证） | **观察**（合法 T+1 胜率 41.5% / 均值 -0.71% / 盈亏比 0.76，n=2813，no_fill 107 已剔；旧 56.5% 已作废） |
| ④ | `s4_eod_predict_next` | 尾盘0~5%预判 | 弱转强≥5、未封板过；输出 score+reasons（现有字段聚合，仅展示） | 快照 | 冰点清空；其余仅展示·策略全出（待验证） | **未回测**（盘中/尾盘预判不进 replay） |
| ⑤ | `s5_two_board_relay` | 2板接力 | 连板=2、炸 1~2（**炸≥3 不做**，2026-12-18 补上限）、封板≤10:30、换手≥8%；**不加首板追高门槛**，只受 60 日涨幅 >80% 风险标记 | 快照 | 冰点清空；其余仅展示·策略全出（待验证） | **观察**（胜率 41.5% / 均值 -0.78% / 中位 -2.21%，n=200，no_fill 27 已剔；左尾重，不构成可用 edge） |
| ⑥ | `s6_dragon_pullback` | 龙回头绿盘 | D-1 涨停池、今日 pct≤0（绿盘/平盘）、振幅≤12%；无 score 门槛，score+reasons 仅展示 | 快照 | 冰点清空；其余仅展示·策略全出（待验证） | **观察**（胜率 39.0% / 均值 -0.78% / 盈亏比 0.64，n=3646；D 收盘买 → D+1 收盘卖） |
| ⑦ | `s7_charge_alert` | **冲板预警⚡** | 7~9.5%未封板、换手≥4%、成交≥1亿、打分≥55；**再过「20 个交易日涨幅 ≤15%」（前端只展示后端名单，无 JSONP 自算）** | 后端快照（`run_all.py`） | 冰点清空；其余仅展示·策略全出（待验证） | **停推·观察**（盘中实时无收盘快照/入场价，归档不存预警价→不可回测） |
| ⑧ | `s8_prev_day_setup` | **T-1埋伏💡** | 4形态：A龙回头深跌/B堆量2连阳/C炸板回封/D温和回调缩量 | 收盘跑一次 | 冰点清空；其余仅展示·策略全出（待验证） | **观察**（胜率 42.7% / 均值 -0.36% / 盈亏比 0.88，n=1711，no_fill 4 已剔） |
| ⑨ | `s_weak_turn` | **弱转强精选💪** | 今日-5~+5% ∩ D-1强、主板、≤100亿、换手≥3%、今日未封板；真实量比+绿盘+板块共振打分，top5（`weak_turn.py`） | 收盘跑一次 | 冰点清空；其余仅展示·策略全出（待验证） | **观察**（胜率 40.0% / 均值 -1.21% / 盈亏比 0.67，n=60，no_fill 1 已剔，仅 15 日样本；旧同日回转 51.5% 作废） |
| ⑩ | `s10_dragon_tiger` | **🐉 龙虎榜异动** | 东财龙虎榜上榜、主板、流通市值≤100亿（`float_mv`=f[44]）；不强制 ∩ ZT/QSPool；盘中自动回退 D-1（今日龙虎榜 ~15:30 才出）；净买/买占比≥60%/触板放量仅加分，无 score 门槛 | 收盘跑一次 | 冰点清空；其余仅展示·策略全出（待验证） | **观察**（胜率 43.9% / 均值 -0.78% / 盈亏比 0.79，n=1043，no_fill 197 已剔） |
| ⑪ | `s11_pre_ambush` | **🕳️ 提前埋伏（影子·观察期）** | QSPool 首板前（`zttj.ct=0`，已连板/近期涨停过剔除）、涨+1~+9.5% 未封板、流通市值≤100亿（腾讯 `float_mv`=f[44]）、换手≥5%（输出 `to`）、成交≥1亿、板块热榜共振；只出名单+分数+D+1 挂单价，**不占仓位/不推送/不进权重**，与 s8/s9 同票让位 | 收盘跑一次 | 影子不占仓位；冰点清空；其余仅展示·策略全出（待验证） | **影子观察**（不参与权重与仓位） |

> **字段命名与市值口径（2026-12-21 P1，详见 [docs/口径-P1统一-20261221.md](docs/口径-P1统一-20261221.md)）**：11 策略市值统一**流通市值**（`mv` + `mv_basis:"float"`；`fetch_realtime` 输出 `float_mv`=腾讯 f44、`total_mv`=f45 并存）；**妖股榜例外**（总市值，`caliber.mv_basis:"total"`）。`lb` 仅作连板数；s7/s11 量比→`vol_ratio`（腾讯 f49）；s8/s9 成交额比→`amount_ratio`；s9/s11 换手→`to`（s1/s3/s5/s7/s9/s11 来源东财池 `hs`，s2/s4/s6 输出行不含 `to`，T+1 闸门/打分兜底读腾讯 f38，s10 无换手；前端与 `apply_t1_risk` 保留 legacy `hs` fallback）。前端 `score=null`/非数字显示 `—`，`score=undefined` 不渲染 score 块；运行期非致命异常写入 JSON `runtime_issues`。
> **情绪闸门方案 C（2026-12-21）**：不改运行逻辑——仅冰点（`strategies_on=False`）清空全部 11 策略；其余 phase **策略全出**，本表「情绪闸门店员」列与页面/控制台 action 仅为展示文案「仅展示 · 策略全出（待验证）」，不实现 allowlist；**以后启用 phase 差异化需先回测验证**。
> **口径（2026-12-17 起）**：对外唯一胜率口径 = **合法 T+1（D+1 开盘买、D+2 收盘卖，双边 0.3% 已扣）**；s6 为 D 收盘买 → D+1 收盘卖。旧「D+1 开盘买、D+1 收盘卖」当日回转不可执行，全部作废。
> 250 日口径（P0-1 复跑，2026-12-20）：`backtest_out/hb_20251208_20261218.md`（20251208~20261218，250 个可用交易日，数据源 ths，**当前默认参数**：`exit_rule=legal_t1` / `fill_check=PASS` / `allow_limit_entry=False` / `cost_pct=0.3`；可成交性闸门剔除 `no_fill` 336 笔、不进胜率分母；s1/s3/s5/s6/s8/s10 覆盖全窗口，**s9 因 QS 池仅约 15 日、实际样本 20261130~20261218**；s2/s4/s7 无收盘快照不参与）。复跑命令：`python3 backtest_history.py --days 250 --limit 400 --source ths`（无 `TUSHARE_TOKEN` 时 `--source auto` 只会回退东财、仅有约 15 个交易日，250 日必须显式 `--source ths`）。s8 是 ⑧（形态埋伏），s9 是 ⑨（独立 `weak_turn.py`，D-1 强 ∩ 今日弱）；两者都产出“次日候选”，允许重叠，前端分卡展示。**s11 与 s8/s9 同票时让位给 s8/s9**（`run()` 用 dedupe_codes 剔除）。
> **s1 口径修正（2026-12-17）**：**回测**竞价 gap 过滤改按 **D+1 入场日** 计算（修复前错用 D 日 gap）；同日回转的旧 43.3% / 0.53 已作废，合法 T+1 为 37.8% / 均值 -0.98% / n=156。
> **合成口径**：可回测的 7 个策略（s2/s4/s7 不进统计）的 `exits.legal` 逐笔收益（已扣 0.3%）按 `(date, code)` 同日同票去重（同键保留 `meta.strategies` 顺序中最先出现那笔）、等权平均；**唯一聚合实现 = `tools/backtest_synth.py`**（`python3 tools/backtest_synth.py --json backtest_out/hb_20251208_20261218.json`；同名 JSON 被 `.gitignore` 的 `backtest_out/*.json` 忽略、不入库，复算前需先按报告命令重跑 `backtest_history.py` 生成），结果写回报告「合成组合」段（去重规则/权重/成本/样本起止齐备）。本次 n=8099（逐笔 9629，去重 1530 笔）/ -0.72% / 40.8%；逐笔不去重为 n=9629 / -0.69% / 40.9%。
> **胜率/gap 口径定义**：[docs/口径-gap与胜率归因.md](docs/口径-gap与胜率归因.md)——定义数据源、样本区间、筛选条件与 gap 等价性；**实盘 s1 仍用 D0 gap，与回测 D+1 gap 不等价**，引用前必读。该文档 §2.2 已按 `backtest_out/hb_20251208_20261218.md`（2026-12-21）更新；数字一律以该报告与口径文档 §2.2 为准（12-17 旧报告 10,204 / -0.60% / 41.8% 仅作对照）。

**🎯 首板追高门槛（2026-12-17，`RULES['首板追高']` + `attach_price_returns()`）**: **20 个交易日涨幅 >15% 的首板/冲板候选剔除**（`r20 = 现价 ÷ 20 个交易日前收盘 - 1`，与妖股榜 r20 同口径）。生效范围：**s1 连板数=1、s2 接力板数=1（连板接力放行）、s7**；**s3 尾盘与 s5 二板接力不加**（s2 候选池是 D-1 涨停池，依据只有首板口径单调性，连板未验证）。依据 `docs/题材持续性验证-20261217.md` 首板口径 D+5 均值严格单调（<0% +0.72% n=858 / 0~15% −2.33% / 15~30% −4.18% / 30~50% −5.72%；砍 >15% 保留 77% 样本，D+5 −1.81% → −1.01%）。日K缺失（`r20=null`）不放行也不按 0 猜，逐策略计数写 JSON `return_gates.r20.counts`（`checked/passed/rejected/not_first_board/unknown`）；`backtest.rule_diff` 从 `RULES` 读同一阈值。

**💹 高涨幅风险（`RULES['高涨幅风险']`，不删票）**: **60 日涨幅 >80%** 或 **20 日涨幅 ≥80%** → 候选带 `risk_flags`（`60日涨幅 …` / `20日涨幅 …`）+ `r60`/`r20`；占仓位的 s1/s3/s5 落 `suggest_pos_pct`，按 `仓位折半=2` 折半，**两条同时命中只折一次**。20 日那条**只是风险标记，依据为个案 + 待 250 日回测验证**（2026-12-17 铁流股份 3 板 / 20 日 +84.8%，n=1，**不构成统计结论**）；它只做标记与折半，**不进任何选股门槛，今后也不默认升级为门槛**。审计字段 `return_gates.r20_extreme.codes`。
**💹 高涨幅风险（`RULES['高涨幅风险']` + `attach_suggest_pos()`）**: **60 个交易日涨幅 >80%** → 候选加 `risk_flags` 标记并把**建议仓位折半**（`suggest_pos_pct`，只对占仓位的 s1/s3/s5 生效；不删票、不改筛选门槛），JSON 汇总在 `return_gates.r60`。
**🚫 可成交性预判（`RULES['可成交性预判']` + `attach_no_fill_precheck()`，2026-12-21，台账 #30 选股侧 / 任务单 T5）**: D 收盘价距涨停价 <0.5%（`(D 涨停价 ÷ D 收盘价 - 1) × 100`，`Decimal` 精确比较，严格小于）→ 11 策略每条候选带 `no_fill`（`true`/`false`/`null`，缺价不猜）+ `no_fill_label`（`true` 时「次日高风险买不进」）+ `no_fill_dist_pct`/`no_fill_limit`/`no_fill_close`；顶层 `no_fill_precheck` 汇总（`threshold_pct`/`action=flag_only`/`counts`/`by_strategy`/`codes`）；控制台行尾与页面行内标「🚫 次日高风险买不进」，s3 14:45 预判版同带字段。**只标记不删票**（删票会改策略口径，需单独评审），不改门槛/排序/权重/仓位/推送；回测侧 `no_fill` 闸门在 `backtest_history.py`，不重复做。
**🍂 板块退潮（`sector.sector_decline`，纯展示）**: 东财 `hybk` 行业口径，今日涨停家数 < 上一交易日（`d1_zt` 同池口径：主板≤100亿非ST）→ 页面标「退潮」。**注：题材持续性结论来自同花顺「涨停原因」，与 hybk 分类不通 → 退潮只做提示，不改任何选股阈值/共振门槛**；上一交易日池缺失时 `available=false`（不按 0 家猜）。

**停推清单（2026-12-17 业务批准，全部 11 策略 `push:false` + `observe`）**: 代码/筛选门槛/归档全保留，看板照常出票并标「观察 · 不占仓位」，`PUSH_KEYS` 为空。**理由逐策略（合法 T+1，250 日 20251208~20261218，扣 0.3%，`fill_check=PASS`）**：①`s1` 37.8%/-0.98%（n=156）、⑩`s10` 43.9%/-0.78%（n=1043）、⑤`s5` 41.5%/-0.78%（n=200，中位 -2.21%，左尾重）、⑨`s9` 40.0%/-1.21%（仅 15 日，持有期错配）、③`s3` 41.5%/-0.71%（n=2813）、⑧`s8` 42.7%/-0.36%（n=1711）、⑥`s6` 39.0%/-0.78%（n=3646）、⑦`s7` 盘中实时无收盘快照/归档不存预警价 → 无法回测。合成组合（同日同票去重）**-0.72%/笔、胜率 40.8%、n=8099，7/7 净负**。数字来源 `backtest_out/hb_20251208_20261218.md`；口径定义见 [docs/口径-gap与胜率归因.md](docs/口径-gap与胜率归因.md)（§2.2 已于 2026-12-21 同步新报告数字）。

**s11 影子语义（lessons #59）**: `strategy_manifest.json` 里 `shadow:true` + `push:false`；`backtest.py --weight` 跳过 `SHADOW_KEYS`；`_calc_position` 只吃 s1/s3/s5，影子不占仓位也不占单日新开预算；**冰点期与其余策略一致清空（不保留观察名单，`run_all.py:5288-5293`）**。

**⚖️ 三层记忆权重按样本量收缩（2026-12-21，lessons #79，`WEIGHT_MIN_SAMPLES = 30`）**: `strategy_weights.json` 的 `weight` 不再直接等于「胜率²」，而是 `0.5 + (胜率² − 0.5) × min(1, n/30)`——`samples < 30` 时向中性 0.5 收缩并写 `weight_source: "shrunk"`，`samples ≥ 30` 才写 `"sample"`（完全采用样本值）。权重熔断（胜率 0% → 该策略在该 phase 清零）同样只认 `n ≥ 30`；此前是 `n ≥ 3`，等于用 3 个样本清空整个策略。截断规则不变：`w=0 → top1`、`w<0.3 → top2`；样本不足时权重落在 0.44~0.58 区间，不会误触截断。常数在 `run_all.py` 定义、`backtest.py` 导入，`tests/test_weight_shrinkage.py` 守护两者一致。

**🛡️ T+1 风险闸门 v2（2026-12-17，`RULES['T1风险']` + `apply_t1_risk()`，见 [docs/SPEC-T1-risk-gate-v1.md](docs/SPEC-T1-risk-gate-v1.md) §10）**:
- **个股级（唯一拦截层）**：`距MA20 > 15%` 且（龙虎榜净卖 或 `换手 > 15%`）→ `t1_danger`，**不推送**，页面标红「高危·出货嫌疑」并就近标口径：**60 日回放 20260915-20261216、n=196（去重）/236（候选行）、s3/s1/s5/s8/s9/s10 按 D+1 开盘、s6 按 D0 收盘买入 → D+5 中位 -7.23%、D+1 跌停率 8.5%**（D+1/D+3/D+5 亏损率 48.5%/62.2%/65.2%）。不删票，只拦推送。
- **策略级熔断已停用**：归档按 `(策略, phase)` 聚合的桶 `n=0`（`history/` 仅 2 份合格归档且 D+1 未回填；只有 s6 基准可比），25%/10% 阈值永远不可达 → 2026-12-17 起由个股级闸门替代，25/10 与 18/5、8/2 一并进 `disabled_thresholds` 留档（18/5、8/2 实测精确率 11.9%、误杀 88%）。
- **缺样本**：`n<30` 一律 `unknown`：不拦、页面写「样本不足」，不许当 0。
- **统计口径**：`run_all.py` 运行时扫 `history/*.json`（排除 `_re`）已回填 `d1_gain`，按 `(策略, phase)` 聚合只展示，不新增统计文件；归档基准是 **D0 收盘**，故只有 s6 可用于观察，s1/s3/s5/s8/s9/s10 真实入场 D+1 开盘、s2/s4/s7/s11 无收盘快照，一律 `unknown`（不混桶）。
- **复算命令**：`python3 tools/t1_danger_stats.py --start 20260915 --end 20261216 --check`（读 `backtest_out/hb_20260915_20261216.md` + 新浪日K + 同花顺涨停池换手 + 东财龙虎榜；与 `RULES['T1风险']['个股高危样本']` 逐项比对）。
- JSON 顶层 `t1_risk`（`by_strategy` / `circuit` / `circuit_status` / `danger_stats` / `stocks` / `thresholds` / `disabled_thresholds`）+ 每条候选 `risk`。

**🕒 s3 尾盘时间窗（14:45 预判 / 15:05 确认）**: 14:35~15:05 现场用实时价出预判名单与挂单区间（`price×0.998 ~ price×1.002`），允许 15:00 前下单；15:05 照旧跑完整版并归档，页面同时显示两组并标「新增/落空/变化/一致」。预判版**只写 JSON 字段 `s3_preview_1445`**，不写归档、不进回测（`backtest.archive_daily` 只读 manifest 的 11 个策略键）。冰点期不出预判（`status=blocked`）。
**s11 D+1 计划（量化规格 v4-5tier，影子版只展示）**: 五档 = 负档 L1/L2/L3（0.970P/0.950P/0.930P，低吸）+ 正档 M1/M2（1.035P/1.070P，追强），每档 1.2%、满配 6%（= 铁律3 单票上限）；gap<-5% 放弃、-5~+3% 五档全挂、+3~+7% 只挂 M1/M2、≥+7% 不挂；止损 负档 max(成本×0.93, 0.905P) / 正档 max(成本×0.95, 0.990P)；止盈 负档 T+1 冲 成本×1.08 未封则卖 / 正档 T+1 冲 成本×1.05 未封则卖、T+1 收盘<成本当日清；撤单 触板/14:45 未成交全撤、负档跌破 0.905P、**正档跌破 P**、放量1.5倍下杀、板块-2%、跌停封死；正档限价不追市价。基准 `P0` = **池数据日（D）收盘价**，写入 `plan.p0_date`；跨日/盘前池 `qdate` 落后时回退池内 `p`，不用次日腾讯实时价。D+1 涨跌停由 `P0×1.10 / P0×0.90` 推（主板 10%），**不能**用腾讯 `f47`/`prev` 的 D 日口径，否则 M1/M2 会被误跳。规格原文：[docs/SPEC-s11-五档埋伏-v4.md](docs/SPEC-s11-五档埋伏-v4.md)。
**s11 资金流软加分未接入**: 多日净流入待接东财 `emdatah5`（见 lessons #58 §2），本分支按规格跳过，不用代理数据。

**🔥 妖股榜 · 全市场主板多头刚启动（纯展示，M5 口径 [docs/SPEC-妖股榜合一-多头启动-v1.md](docs/SPEC-妖股榜合一-多头启动-v1.md)；数据源/漏斗 [旧 SPEC](docs/SPEC-全市场主板-多头刚启动榜.md)）**: 看板顶部只有一张表——`bull_start_top5`（上限 5 只）。
**2026-12-17 升级**：小市值榜与强势榜合并成这一张；池从「东财 `ZTPool ∪ QSPool`」换成**新浪全市场主板快照**（`Market_Center.getHQNodeData?node=hs_a`，56 页 5581 只 → 主板 3193 → 非 ST 3053），旧字段 `small_cap_yaogu_top5` / `strong_yaogu_top6` 都不再输出。
漏斗（顺序固定，逐步写 `meta.funnel`）：全市场 → 主板（600/601/603/605/000/001/002/003，排除 300/301/688/8xx/4xx 与 ST/退）→ **涨停剔除三判**（① `p >= ztp`（池内价≥池内涨停价，或现价≥腾讯 `f[47]`）② 腾讯 `sealed` ③ `code ∈ ZTPool`；名单写 `meta.zt_excluded_codes`、逐判计数写 `meta.zt_excluded_detail`，页面回显「涨停剔除 N 只」）→ 涨幅 0~9.5% → 换手 ≥3% → 成交额 ≥1.5 亿 → 总市值 15~100 亿（新浪 `mktcap/1e4`，回退腾讯 `f[45]`；**禁止用 `nmc`/`f[44]` 流通市值**；JSON `caliber.mv_basis:"total"`，是策略统一流通市值之外的唯一例外）→ 量比 ≥1.5（腾讯 `f[49]`；**QSPool 的 `lb` 不是量比**）→ **多头刚启动**（MA5>MA10>MA20 + MA5 上穿 MA10 在 3 日内 + 站上 MA20 1~5 日 + MA20 近 3 日上行 + 拐头前 MA20 的 3 日斜率 ≤0.2%，B3）→ **防追高**（距 MA20 ≤20% 且近 5 日涨幅 ≤15% 且近 20 日涨幅 ≤25%，B6）→ **首次启动**（近 5 日无涨停 `zt5=0`，硬条件）。
筛选不足 5 只就如实少于 5 只，**不放宽任何门槛凑数**。
资金流只用东财 `emdatah5 getDBHistoryData`（`f52` 主力 / `f55` 大单 / `f56` 特大单，合成 1/2/3/5/10 日 + 连续净流入天数 + 区间净额），**不用 push2his**，单位入口归一为亿元；`f52=f55+f56` 不成立标 `inconsistent` 且不参与排序加分。
MA 状态与 `zt5`/`zt10` 用新浪日 K 60 根不复权（盘中不含今日 K → 用实时价补今日一根，`_hot_closes()`）；打分用**启动分** `_hot_score`（新鲜度30+量能25+涨幅20+换手15+成交额10，资金流不进分；`zt10`/`bottom_start` 空转项已摘），排序 `_hot_sort_key`（启动分↓ → 5 日主力净额↓ → 成交额↓ → 代码↑）；口径与依据等级见 `docs/SPEC-妖股榜合一-多头启动-v1.md`。
**降级不静默**：全市场列表失败=空榜 `universe_unavailable`；ZTPool 失败=`partial`；日 K 失败/不足 26 根、总市值/量比缺失（无法判断门槛 → 不上榜）、资金流缺失都会在表上方列出「原因 + 影响字段」，逐行名称下也有「资金流缺失/日K不足」标签；`null` 显示 `—` 但不会被当成 0。
**日频字段盘中不可得**：`session=preview`（当日 15:05 前）时整块截至上一交易日，当日未定格值只进 `flow.today_partial`，不参与排序与连续天数。
**性能**：实测单次 ≈8~11s（列表 3.7~7.6s + 腾讯 39 批 1.4s + 候选日 K/资金流 ~2s）；5000 只全量日 K 最坏 ≈47s（<60s），因此不新增缓存层，日 K 复用 `.cache/kline`（1h TTL）。
定位：不进 `counts`/仓位/推送/权重/回测归档；表头顺序与前端渲染见 `pages/index.html` 的 `renderBoards()`。

**评分口径**: 除 ⑤ s5 外，①~⑪ 统一输出 `score`(int) + `reasons`(list, 永不为 null)；s5 只有硬门槛、不输出 score。`score` 的角色按策略区分：**s1/s3/s7/s8 参与硬门槛**（分别为 `score≥50/≥50/≥55/≥45`）并参与排序；**s9/s10/s11 不设 score 门槛**，但参与排序与 top N 截断；**s2/s4/s6 仅展示/解释**，不参与硬门槛与排序。s2/s4/s6 的分值权重见 `run_all.py` 的 `SCORE_W_S2/S4/S6` 常量，s11 见 `SCORE_W_S11`。前端 `score=null`/非数字显示 `—`，`score=undefined` 不渲染 score 块。

**输出条数上限**: `run_all.py` 的 `cap_strategy_output()` 统一把每个策略（含影子 s11）截到 `MAX_PER_STRATEGY=5` 只——按各策略既有排序只删尾部，不改任何筛选门槛；与冰点清空/权重截断取更严者。被截断的策略写进 JSON `strategy_truncation`（`limit/before/after`），前端卡片标注「（已截取前 5）」；JSON `counts` 与各策略列表长度同源。

**🧾 候选字段契约（盘口原始值，2026-12-19 补；只补字段，不改判定/门槛/排序/仓位）**: 目的是让「炸板≤2」「封板<14:40」这类铁律能逐只复核。名字义与源头必须一一对应，源头没有的一律不补（禁止估、禁止近似值顶替）：
- **D0 口径**（`zb`/`seal_min` 来自东财 ZTPool 的 `zbc`/`fbt`；`amp`/`gap_up`/`sealed`/`touched_high` 来自腾讯 `fetch_realtime`）：`zb`=当日炸板次数(int)、`seal_min`=首次封板时间(当日分钟数, 9999=未知)、`amp`=振幅%(float)、`gap_up`=开盘涨幅%(float)、`sealed`=现价≥涨停价×0.995(bool)、`touched_high`=当日最高≥涨停价×0.995(bool)。
- **D-1 口径**（`d1_zb`/`d1_seal_min`，来自 **D-1 ZTPool** 的 `zbc`/`fbt`，不是今日）：`d1_zb`=D-1 炸板次数(int|None)、`d1_seal_min`=D-1 封板分钟数(int|None)。候选不在 D-1 涨停池（QSPool 来源）→ `None`。
- **谁有哪个字段**：s1/s3/s5 有 `zb`/`seal_min` + 腾讯四项（run() 复用全池 `rt`，不新增请求）；s2/s4/s6/s8/s9 有腾讯四项 + `d1_zb`/`d1_seal_min`；s7/s10/s11 只有腾讯四项（QSPool/龙虎榜**没有** `zbc`/`fbt`，见 lessons #62 → 不可补）；s11 池跨日/盘前时腾讯是 D+1 口径 → 四项一律 `None`（与 `vol.ratio` 同样处理）。
- **缺值语义**：`None` = 源头取不到（前端不渲染，不按 0 显示）；`seal_min=9999` = 池里有行但 `fbt` 缺失/无法解析（既有哨兵）。归档 `backtest.py` 仍只落 `code/name/score/lb/zb/seal_min`，本轮不扩归档字段。

---

## 📡 数据源清单（每个接口已知坑位 + retry 机制）

| 接口 | 状态 | 时间范围 | 用途 | 已知坑位 |
|------|------|---------|------|---------|
| `http_get()` 封装层 | 可用 | — | 所有 HTTP 统一入口 | **max_retries=2, 指数退避**（#51）；bare except 已修；每个失败 `logging.warning` |
| `push2ex.eastmoney.com/getTopicZTPool` | **可用** | **仅最近约 15 个交易日**（实测 20261201 可回溯、20261116 起空池） | 涨停池、情绪分母 C、妖股榜涨停剔除第三判 | 流通市值=`ltsz`、总市值=`tshare`（均为元）、成交=`amount`、换手=`hs`（**不是** lc/cje/hsl）；封板 `fbt` 是 HHmmss 整数（#47） |
| `push2ex.eastmoney.com/getTopicZBPool` | **可用** | **仅最近约 15 个交易日** | 炸板池、情绪分子 B（与涨停池去重） | 同日重复行需去重；`qdate` 可能滞后（盘前返回上一交易日池）：滞后时拒绝按当日口径使用，归档写 `zb_qdate=null` + `zb_qdate_source`，不用错日期 |
| `push2ex.eastmoney.com/getTopicQSPool` | **可用** | **仅最近约 15 个交易日** | 强势股池、s7/s9/s11/D-1 强候选 | 字段同 ZTPool + `lb`(连板数，**不是量比**) + `zttj{days,ct}`(涨停统计，`ct`=窗口内涨停次数，见 #60)；2026-12 实测覆盖 -10%~+20%（#48）；zbc/lbc 不存在；**不是涨停池超集**（ZT 32 只里 19 只不在 QS）；**`lb` 不是量比，量比只认腾讯 `f[49]`**（#62） |
| `money.finance.sina.com.cn` 全市场列表 `Market_Center.getHQNodeData?node=hs_a` | **可用** | 当日**滚动快照**（`ticktime=HH:MM:SS`，无日期） | **妖股榜唯一池来源**（全市场主板扫描） | `num` 服务端封顶 100；56 页/5581 只串行 3.7~7.6s；GBK；`trade`=元、`amount`=**元**、`turnoverratio`=%、`mktcap`=**万元(总市值)**、`nmc`=万元(流通)；单位在 `fetch_sina_market_list()` 入口归一为亿元；先用 `getHQNodeStockCount`（`"5581"`）算应收页数，**应收页内空 `[]` 不是末页**（重试一次仍空 → 整份作废），任一页失败同样整份作废（不拿半份出榜） |
| `qt.gtimg.cn/q=` | **可用** | **仅当日实时** | s1 竞价 gap_up、s2/s4/s6/s8 实时状态、炸板跳水、妖股榜量比/封板 | **GBK** `.decode('gbk')`；`f[38]`=换手、`f[49]`=**量比**（2026-12-17 实测茅台 0.65/平安 1.36）；市值 `f[44]`=流通→`float_mv`、`f[45]`=总→`total_mv`（亿元，#60）；`f[47]`=涨停价；批次 ≤80 稳妥 |
| `ifzq.gtimg.cn/appstock/app/fqkline/get` | **不可用** | — | 腾讯 K 线（旧方案） | **已被 WAF 封死返回 501，禁止再依赖**（#40） |
| `hq.sinajs.cn/list=` | **可用**（需 `Referer: https://finance.sina.com.cn/` + UA） | **仅当日实时** | 大盘指数 + 个股实时（push2 不通时唯一指数源） | 缺 Referer 直接 **403**；GBK；server 探测 3s/0 重试 |
| `money.finance.sina.com.cn` K 线 | **可用** | 历史日 K | `backtest.py --backfill` 回填 D+1/D+3/D+5 收盘；妖股榜 MA/zt5/zt10 | 只做回填与榜单形态，不参与选股；`scale=240` 盘中**不含今日 K** → 妖股榜用实时价补今日一根；缓存 `.cache/kline`（1h TTL） |
| `datacenter-web.eastmoney.com` 龙虎榜 | **可用** | 当日（盘中自动回退 D-1） | s10 龙虎榜上榜/机构游资净买 | `SECURITY_CODE` 是纯 code；今日榜 ~15:30 才出 |
| `emdatah5.eastmoney.com/dc/ZJLX/getDBHistoryData` | **可用** | **多日**（实测回溯到 2026-06-23，约 120 个交易日） | 大盘/个股**主力净流入**多日序列；**可替代 push2his**；妖股榜的资金流来源 | 需 `ut`；`fields2=f51,f52,f53,f54,f55,f56,...,f62,f63` → 日期/主力/小单/中单/大单/特大单/占比/收盘/涨跌幅；`f52=f55+f56` 必须校验；单位元→亿在入口归一；第 6 位 `rc=100` 表示 secid 不存在（不是接口挂了） |
| `vip.stock.finance.sina.com.cn` 资金流 | **可用** | 多日 | 个股资金流备选/交叉核验；当前代码未接入 | 与东财资金流**口径不同，不可混用**（大单方向一致率仅 45%，#58） |
| `push2.eastmoney.com/api/qt/clist` | **沙箱不可达** | 仅当日 | 板块/行业涨幅榜、`f62` 主力净流入单日快照 | TLS `unexpected eof`（旧版 RemoteDisconnected）→ 自动降级 hybk_stats（#50） |
| `push2his.eastmoney.com/api/qt/stock/fflow/daykline/get` | **沙箱不可达** | 多日 | 多日资金流（旧方案） | TLS `unexpected eof`；改用上面的 emdatah5 |
| `data.10jqka.com.cn` limit_up_pool | **可用**（回测专用） | 历史 ≥250 交易日（2026-12-20 实测 20251208~20261218 全部按 tc 拉满） | `backtest_history.py --source ths` 的 ZT 池 | 单请求上限 200 条，必须按 `C` 分页；`open_num` 全 null 日必须 degraded（#57） |
| `money.finance.sina.com.cn` 分钟 K `scale=5/15/30/60` | **可用**（2026-12-21 实测） | 最近约 200 根（`datalen` 上限内） | `minute_kline.fetch_minute_kline()`：分时结构/放量判断 | **不复权**；`volume` 单位=股；60 分钟 bar 的 `day` 是区间**结束**时间（11:30/14:00/15:00）；未接进任何策略 |
| `np-anotice-stock.eastmoney.com/api/security/ann` | **可用**（2026-12-21 实测） | 近 N 天（按 `notice_date` 过滤） | `announcements.py`：减持/解禁/业绩预警/问询/立案 关键词分类 | 只有 `title` 可判，**分类只靠关键词**宁可漏不错杀；失败必须 `unknown`，不得当「没利空」 |

**data_freshness 健康报告**: run() 自动采集 5 个数据源（ZTPool/QSPool/腾讯实时/盘中炸板跳水/板块），输出 🟢🟡🔴 等级 + 覆盖率 + 教训引用，写入 `run_all_result.json.data_freshness` 并控制台打印。

**SSL**: 仅 `fetch_realtime()` 内联 `ssl.create_default_context()` 关闭 verify（run_all.py 内）；东财 push2ex 走标准 urllib。

---

## 🌡️ 情绪闸门表（5 档，自动判定）

| 阶段 | 炸板率范围 | 仓位上限（phase 展示值） | 策略输出（方案 C，2026-12-21） |
|------|-----------|---------|-------------|
| ❄️ 冰点/退潮 | **≥72%** 或 最高板 ≤1 | 0% | **清空全部 11 策略（0 只）** |
| ⚡ 分歧期 | 67~72% | ≤15% | 仅展示 · 策略全出（待验证） |
| 📊 震荡期 | 61~67% | ≤20% | 仅展示 · 策略全出（待验证） |
| 🌱 回暖期 | <61% 且 最高板<7 | ≤20%（shadow 25） | 仅展示 · 策略全出（待验证） |
| 🔥 主升期 | <61% 且 最高板≥7 | ≤20%（shadow 30） | 仅展示 · 策略全出（待验证） |

> **方案 C（2026-12-21）**：不改运行逻辑、不实现 phase→策略 allowlist，仅冰点 `strategies_on=False` 清空全部 11 策略；其余 phase 策略全出，`RULES['情绪闸门']`/`advice` 文案统一为「仅展示 · 策略全出（待验证）」。**以后启用 phase 差异化（分段启停/allowlist）需先回测验证并单独评审**；观察模式下实际可执行仓位恒 0（`trading_status=observe_only`），表中仓位上限仅作展示。
> **口径切换原因（v2-fullmarket）**：炸板率改为全市场 (A+B)/(C+B)，分子分母都不做主板/ST 过滤，阈值同步重标为 72/67/61/≥7。
> 根本原因是**东财 push2ex 池只能回溯约 15 个交易日**，无法做 60 日阈值标定与长周期回测；改用同花顺/全市场口径后才有 60 日样本。
> 注意：不是"口径变了所以要改阈值"这么简单——只换口径不改阈值，59 日里有 93% 的交易日会被判冰点（lessons #57 的 60 日回放实测），闸门等于永久停用。
> 回暖/主升先按 20% 封顶是量化负责人明确要求（不要一次全量放开 25/30），shadow 字段保留原目标，20 个交易日后人工放开。

---

## 🚀 启动流程（5 步 + 3 道闸门）

```bash
bash start.sh                # 收盘后完整链路（默认，行为与旧版一致）
bash start.sh --intraday     # 交易日盘中每小时发布（只发布，不归档不回测）

Step 1. python3 run_all.py      # assert_rules_ready → print_rules_banner → 拉东财 → 11策略 → 写 JSON
Step 1.1~1.4. backtest.py --archive / --backfill / --stats / --weight  # 仅默认模式；--intraday 整段跳过
Step 2. 🚧 新鲜度闸门          # JDATE (run_all_result.json['date']) != 今天 → exit 1
Step 3. 🚧 页面双自检          # ① 无 '"cd">6位代码<' 硬编码；② STRATS 顺序 == manifest front.order
Step 4. 🚧 JSON 结构闸门       # tools/validate_result.py: 顶层字段 + manifest 派生策略键 + 候选 code/reasons/score/plan 类型
Step 5. 部署 traesite          # cp run_all_result.json pages/ → build static-web → site $SITE_ID (默认 37nnich32djjngil31j, 可用 BANBAN_SITE_ID 覆盖)
                               # 部署 CLI 解析: ① BANBAN_DEPLOY_CLI ② 插件写死路径 ③ /trae/shared/.../deploy-plugin 副本
                               # full/--intraday: CLI 找不到或 ok!=true → 打印「❌ 部署失败：原因」并 exit 1；--no-deploy 跳过
```

**盘中发布用法**（交易日每小时一次，cron 示例）：

```bash
# 交易日 9:30–14:30 每小时发布一次（15:00 收盘后改跑完整链路；cron 里用绝对路径）
30 9-14 * * 1-5  cd /path/to/banban-system && bash start.sh --intraday >> /tmp/banban_intraday.log 2>&1
```

- **只做四件事**：跑 `run_all.py` → 新鲜度闸门 + 页面双自检 + JSON 结构闸门 → 部署静态站；JSON 的 `time` 每次刷新到当前时刻。
- **不碰回测闭环**：`--archive/--backfill/--stats/--weight` 整段在 `if [ "$MODE" = "full" ]` 分支里，盘中分支根本不会执行，所以 `history/` 当日主档不会被覆盖，也不会产生 `_re` 备份（不是靠备份兜底）。
- **退出码严格**：引擎失败（`set -e`）、闸门不过（`exit 1`）、部署失败（`exit 1`）都是非 0；未知参数 `exit 2`。
- **默认模式部署失败也硬失败**：`bash start.sh` 无参数 = 收盘后完整链路；部署失败与 `--intraday` 一样打印原因并 `exit 1`，不再按旧语义吞错。
- **`--no-deploy`**：完整链路 + 四道闸门照跑，只跳过部署 CLI 调用（`start.sh:186`），退出码仍是真实结果；CI runner 没有 `trae-deploy` 时用它，避免「部署假成功」。

### ☁️ 关机兜底：GitHub Actions 定时跑（`.github/workflows/daily-run.yml`）

用户电脑关机时由 GitHub 托管 runner 跑收盘链路（免费额度，不买云）：

| 项 | 值 |
|---|---|
| 触发 | `cron: 20 7 * * 1-5`（UTC 07:20 = 北京 15:20，周一~周五）+ 手动 `workflow_dispatch` |
| 节假日 | 「交易日判定」用 push2ex `qdate` 比对今天，非交易日直接跳过（不拿旧池冒充今天）；请求本身失败则 `exit 1` |
| 执行 | `bash start.sh --no-deploy`（归档/回填/统计/权重 + 四道闸门全跑），退出码原样透传，无 `|| true` |
| 归档 | `history/` + `strategy_weights.json` 提交回仓库（`[skip ci]`）；单日归档约 8K，一年约 2M |
| 不入库 | `run_all_result.json`（每日 80K，页面副本本身 gitignore）→ 站点产物走 Actions Artifacts |
| 能力边界 | **不能更新线上 traesite 站点**：runner 上没有 `trae-deploy` CLI（非公开分发、需 Trae 账号凭证），本仓库也没有把 CLI 放进仓库；线上要更新仍需在装有 CLI 的机器执行 `bash start.sh` |

---

## 🌐 部署 & 线上页面

- **线上**: https://37nnich32djjngil31j.traesite.cn/ （默认站点；换站点用 `BANBAN_SITE_ID=<id> bash start.sh`）
- **部署 CLI**: `start.sh` 按 ① `BANBAN_DEPLOY_CLI` 环境变量 ② 插件内置路径（`start.sh:189` 的 `CLI_BUILTIN`，本沙箱不存在时自动跳过）③ `/trae/shared/agv2_76509a2ee9a212b8fcd11224db7cff728708c19c/consolidate/deploy-plugin/0.0.58/skills/deployment/scripts/trae-deploy` 顺序解析，并在部署段打印实际来源（env / builtin / shared）；部署失败（含 CLI 缺失）在 full 与 `--intraday` 下都打印 `❌ 部署失败：<原因>` 并 `exit 1`；`--no-deploy` 显式跳过部署
- **刷新逻辑**:
  - **静态 JSON（①~⑥ + ⑧⑨⑩）**: `bash start.sh` 收盘后刷新一次；盘中需要更新走 `bash start.sh --intraday`（每小时一次）
  - **⑦ 冲板预警**: 只展示后端 `s7_charge_alert` 名单（P0-3 已删前端 JSONP 自算与 60s 轮询，`tests/test_s7_single_source.py` 守护）；随 `run_all.py` 快照刷新
  - **「🔄 刷新快照」按钮**: 重新取数并重渲染，**不是服务端实时刷新**。本地 Flask 场景优先 `/api/dashboard`（3s 超时，失败回退静态 JSON）；静态站（traesite 无后端）`fetch('./run_all_result.json?t=' + Date.now(), {cache:'no-store'})` 重读并重渲染；成功在页面回显「数据生成于 <JSON 的 time>」，失败给明确文案「后端未更新，请稍后重试」，不静默失败
  - 页面副标题显示 "X 分钟前"（基于 JSON 的 `time` 字段）

---

## 🧠 教训检索

`memory/lessons.md` 已 **88 条**（编号 #1–#93；#24 已作废不计数，#52 拆 A/B 各计 1 条，见 #48）。改任何逻辑前 `grep -n "关键词" lessons.md`：

| # | 关键词 | 检索命令 |
|---|--------|---------|
| **68** | 妖股榜 v2 六修: MA 天数 / 新浪空页 / 盘中归档 / QSPool lb / s3 入场价 | `grep -n "days_above_ma20\|getHQNodeStockCount\|lb 不是量比\|可成交 0 笔" lessons.md` |
| **60** | 腾讯 f44/f45 市值口径 / s11 首板前 | `grep -n "f\[44\]\|zttj\|首板前" lessons.md` |
| **59** | s11 影子语义 / 影子隔离三条链路 | `grep -n "影子\|SHADOW_KEYS\|s11" lessons.md` |
| **61** | s11 五档挂单 + 正档止损重锚 / ROUND_HALF_UP | `grep -n "五档\|S11_STOP_POS\|s11_price" lessons.md` |
| **62** | 今日妖股榜 / f44 流通市值 / QSPool 并集 / emdatah5 字段 | `grep -n "妖股榜\|f\[45\]\|emdatah5" lessons.md` |
| **58** | 全市场口径原因 / emdatah5 资金流 / 东财 vs 新浪 | `grep -n "emdatah5\|全市场口径\|45%" lessons.md` |
| **57** | 情绪口径 v2 / 阈值重标 | `grep -n "v2-fullmarket\|阈值\|全市场" lessons.md` |
| **56** | 数据类型契约 / 文档漂移 | `grep -n "数据类型契约\|文档漂移\|Array.isArray" lessons.md` |
| **55** | 全链路 checklist / 静态页缓存 | `grep -n "全链路\|checklist\|缓存" lessons.md` |
| **51** | http_get retry / data_freshness | `grep -n "retry\|data_freshness\|新鲜" lessons.md` |
| **50** | 真实炸板率 / 板块炸板率 | `grep -n "真实炸板\|板块炸板\|hybk_stats" lessons.md` |
| **49** | 腾讯无换手/量比 | `grep -n "换手.*字段\|无.*换手" lessons.md` |
| **48** | QSPool 覆盖 / 弱转强建池 | `grep -n "QSPool\|弱转强" lessons.md` |
| **47** | fbt=HHmmss 整数 | `grep -n "fbt\|封板.*整数\|93009" lessons.md` |
| **43** | 竞价 gap_up 必须 fetch_realtime | `grep -n "gap_up\|竞价" lessons.md` |
| **41** | ssl import 删不得 | `grep -n "ssl" lessons.md` |
| **40** | 腾讯 GBK 编码 + ifzq WAF | `grep -n "GBK\|ifzq\|WAF" lessons.md` |
| **36** | s2/s4/s6 用 D-1 池 | `grep -n "D-1\|d1_zt" lessons.md` |
| **10** | 新鲜度闸门 | `grep -n "新鲜度闸门" lessons.md` |

## 🔙 回测闭环 (P0)

```bash
python3 backtest.py --archive   # 归档今日推荐到 history/
python3 backtest.py --backfill  # 回填 D+1/D+3/D+5 真实收盘价（新浪日 K）
python3 backtest.py --stats     # 按 策略×score×phase 统计胜率/均盈/盈亏比
python3 backtest.py --weight    # 导出 strategy_weights.json（三层记忆权重）
python3 backtest.py --all       # 四连跑 = archive + backfill + stats + weight
```

**注意**: `--all` 是四连（含 `--weight`）；`start.sh` 默认模式已跑 archive/backfill/stats/weight（`start.sh:66-95` 的 `MODE=full` 分支），权重会随闸门刷新；`--intraday` 整段跳过这四步。归档从今天才开始，回填需要次日收盘后跑，样本 ≥10 天才有统计意义 (lessons #45)。
**胜率只认哪一套**: 可引用的胜率只有 `backtest_history.py --source ths` 的 replay，且出场必须是**合法 T+1**（D+1 开盘买、D+2 收盘卖、扣 0.3%；250 日；**s9 因 QS 池只回溯约 15 日**）；旧「D+1 买 D+1 卖」当日回转数字全部作废。归档回填当前**合格归档 5 份（含降级口径 1 份）、已回填 85/123 条候选**（2026-12-21 归档 38 只尚未回填），`strategy_weights.json` 仅 1~5 样本的收缩权重（`weight_source:"shrunk"`），win_rate 不可引用。数据源/区间/筛选/n 见 [docs/口径-gap与胜率归因.md](docs/口径-gap与胜率归因.md)。

## 🧰 防幻觉工具（4 个）

| 工具 | 一行说明 | 验收命令 |
|------|---------|---------|
| [tools/validate_result.py](tools/validate_result.py) | `run_all_result.json` 结构闸门：顶层字段 + manifest 派生策略键 + 候选 code/reasons/score/plan 类型，只报第一处错误 | `python3 tools/validate_result.py`（exit 0=结构合格） |
| [tools/check_doc_numbers.py](tools/check_doc_numbers.py) | 比对 INDEX.md / INDEX_MAP_V2.md / PROMPT.md 里的「文件名+行数」「lessons 条数」「策略数」与磁盘实际，不一致 exit 1 | `python3 tools/check_doc_numbers.py` |
| [tools/review_stats.py](tools/review_stats.py) | 读 `docs/评审记录.jsonl` 输出 issue 总数、阻断率、驳回率、平均问题数、按周趋势（`--markdown` 出表） | `python3 tools/review_stats.py [--markdown]` |
| [docs/评审记录.jsonl](docs/评审记录.jsonl) | 评审度量数据（每行 `{pr,date,verdict,issues_total,issues_blocking,false_positive,missed,fixed_before_merge}`，未知填 null） | `python3 tools/review_stats.py` |

## 🆕 2026-12-21 补齐的 5 项（全部在输出/数据层，未改任何选股门槛）

对照一份通用量化清单逐项核查后的缺口补齐，教训见 lessons #76。**没有一项改动选股/评分/排序/仓位**。

| # | 缺什么 | 补成什么 | 怎么用 | 边界 |
|---|--------|---------|--------|------|
| 1 | 分钟级 K 线 | `minute_kline.py`（60/30/15/5，新浪，不复权，TTL 600s） | `python3 minute_kline.py 600000 --scale 60 --n 10`；代码里 `fetch_minute_kline(code, scale)` / `volume_ratio(bars)` | 只供数据，**未接策略**；与日 K 两套口径不可混用 |
| 2 | 最大回撤 / 夏普 | `tools/equity_stats.py` → 报告「合成组合」段新增 累计净值 / MDD / 年化·卡玛 / 夏普 / 最坏单日·最长连亏 | **backtest_history 跑完自动写入**（`_attach_equity_section()`，失败只告警不影响报告）；手工：`python3 tools/backtest_synth.py --json backtest_out/hb_*.json --write` | 日等权复利理论曲线，**不叠加仓位/情绪闸门**，只做横向比较 |
| 3 | 账户回撤硬规则 | `RULES['账户回撤']` + `account_drawdown_guard()` + JSON `account_dd` + 停推 | `python3 tools/account_guard.py --current 88000`（峰值只增不减，`--reset` 才降） | 文件缺失/数值非法 → `unknown`，不拦也不按 0 猜 |
| 4 | 归档缺 reasons | `backtest.archive_daily` 归档补 `reasons`（list[str]，非列表归一为空） | 自动生效，次日归档起带理由；回填只改 `d*_gain` 不冲掉 | 历史归档没有该字段（`[]` 语义 = 当时没存，不是「没理由」） |
| 5 | 公告类利空 | `announcements.py`（减持/解禁/业绩预警/监管问询/立案调查 关键词分类） | `python3 announcements.py 600000 --days 30`；跑引擎时 `BANBAN_ANN_RISK=1` 给 s1/s3/s5 打 `news_risk` | **默认关**；只打标记不删票；接口失败写 `news_status=unknown` |

新增 5 个单测文件（`test_equity_stats / test_archive_reasons / test_account_guard / test_minute_kline / test_announcements`），全部不联网（夹具 + 打桩）。

### 2026-12-21 第二轮：把「补了但没生效」的四条接通

第一轮补齐的数据/规则大多只在手动跑时生效，云端日更（`daily-run`）里等于不存在。第二轮全部接到日更链路上：

| 项 | 之前 | 现在 |
|---|---|---|
| 最大回撤 / 夏普 | 只有手动跑 `backtest_history` 才写报告 | `tools/equity_from_history.py` 只读 `history/` 的 `d1_gain`、不联网、秒级；已挂进 `start.sh` 的 Step 1.6（**只报不拦**），产物 `backtest_out/equity_curve.md` 随归档提交 |
| 账户回撤 | 云端没有 `state/account.json` → 恒 `unknown` | 支持 `BANBAN_ACCOUNT_JSON` 环境变量/Secret 注入同一份 JSON（优先级高于文件）；`daily-run` 已接 `secrets.BANBAN_ACCOUNT_JSON` |
| 公告利空 | 默认关，云端也没开 | 云端 `daily-run` 固定 `BANBAN_ANN_RISK=1`；**本地仍默认关** |
| 定时触发 | 单条 cron；2026-12-21 首次窗口 GitHub 直接没排队 | 双窗口 `20 7` + `50 7`（UTC），同日重跑幂等（覆盖主档 + 无变更不提交）；另加 `tools/dispatch_daily.ps1` 手动/计划任务兜底 |

净值曲线口径：逐笔 = 归档 `d1_gain`（D0 收盘→D+1 收盘，毛收益）− 双边 0.3%；同日同票去重取 manifest 顺序第一笔；非影子策略；缺失不按 0 计；**交易日 <20 时不出年化/夏普/卡玛**（两天折年会算出 1000%，是噪声）。

> ⚠️ 已知边界：净值曲线用的是归档基准（D0 收盘），s1/s3/s5 真实入场在 D+1 开盘，所以它是「同一批票的等权理论曲线」，只能横向比较，不能当实盘收益。

### 2026-12-21 第三轮：s2/s4/s6/s9 长期为空的根因（lessons #81）

看板上 s1/s2/s4/s5/s6/s7/s9 经常整列为空，逐条查后分出两类：

| 策略 | 为什么空 | 性质 |
|---|---|---|
| s2 / s4 / s6 / s9 | D-1 池回查用 `scan_today_limit_up(d)`，被 `qdate != 请求日 → stale_pool` 判死；而 push2ex 的 `qdate` **恒为接口当前交易日**，历史请求也写今天 → D-1 池恒空，这四个策略的候选池恒空 | **Bug，已修** |
| s1 | 函数直出 7 只，被竞价纪律 `gap_up 2~7%` 二次过滤全砍（当日实际 gap −4.8%~+0.8%） | 设计如此 |
| s5 | 唯一候选被 `_S5_R60_MAX=50`（60 日涨幅 ≤50%）硬门槛砍掉 | 设计如此 |
| s7 | 盘中冲板预警，收盘后跑必然空 | 设计如此 |

修复：`scan_today_limit_up(..., allow_historical=False)` 新增开关——历史日（请求日 < 今天）判据改为「非周末 + 池非空」，`qdate` 不参与；当日 stale 闸门原样保留。`run()` 的 D-1 回查与 `weak_turn.scan_weak_turn()` 的 D-1 回溯传 `True`。修复后实测（20261221）：D-1 池 **39 只**，s2 17 / s4 13 / s6 11 / s9 5（此前全 0）。新增 `tests/test_d1_historical_pool.py`（6 例）锁住「当日必须严、历史必须宽」两条路径。

### 2026-12-21 第四轮：融合榜（多策略共识 Top5）

11 个策略各管一种形态，「同一天被多个策略同时选中」这个共识信号此前没有任何地方体现。新增**只读视图** `build_fusion()`（lessons #82）：

- 公式：`Σ(该策略当前 phase/持有期权重 × 策略内归一化分数) + 0.15 × (命中策略数 − 1)`
- 权重直接取 `strategy_weights.json` 现成值（缺则 0.5 兜底），归一化按**策略内最高分**做，防止 s10（105 分制）靠量纲碾压 s11（35 分制）
- 排除：s11 影子（不占仓位/不进权重）+ s7（盘中即时信号，非次日候选）
- 产物：`run_all_result.json` 的 `fusion` → 页面 `🔗 融合榜` 区块；`history/*.json` 也存一份，便于日后验证「共识到底有没有用」
- **不碰任何单策略门槛/排序/仓位/权重，不进 counts、不进回测收益统计**；因此这张表不会出现任何单策略筛不出来的票

`pages/index.html` 新增 `renderFusion()`（`id="fusion"` 区块，空数据整块隐藏）。本轮踩坑：插入函数时覆盖掉相邻 `function renderBoards(hb){` 头部 → Python 测试全绿但整页 JS SyntaxError 白屏，因此加了 `node --check` 的 CI 闸门（`tests/test_fusion.py`，node 缺失时 skip）。实测 20261221 输出：002609 捷顺科技（s6+s8+s9，3 命中）居首。

### 2026-12-21 第五轮：每只票的「单独分析」落到具体价位 + 个股明细

用户反馈"股票没有单独分析、目标多少、持有多久、有没有千股千面"。查证结论：**分析早就有**（`buy_reason` / `sell_plan` / `entry_plan` / `trade_viability` / `capital_flow` / `sector_resonance`，页面 `_renderTradePlan` 一直在渲染），缺的是「能下单的数字」——目标只有百分比、持有只有 D+n、看不到这只票自己的波动与风险。

- 后端 `_enrich_candidate` 末尾新增 `price_plan`（lessons #83）：参考价 = D0 收盘（涨停池「最新价」），止损价 = 参考价 × 0.93，目标价 = 参考价 × (1 + 该票连板档位历史目标%)，`hold_days` 取 `sell_plan.sell_day`，`hold_natural_days = round(days × 1.4)`，外加一句 `verdict`。**缺价返回 `None`，不写 0 不猜价**
- 前端：`_renderTradePlan` 增「💰 价位」行（参考 / 止损 / 目标 D+1·D+3·D+5，单位元）；新增 `_renderStockDetail(it)` 折叠块 `<details>`，展示题材共振、封单+换手+炸板、D+1 估算买入、历史不亏概率、今日振幅、T+1 风险、建议仓位、一句话结论
- 口径声明写进字段：`ref_basis` = "D0 收盘价（涨停池最新价）"、`note` = "价位由参考价 × 历史档位换算，不是目标价预测"
- **不新增策略、不改门槛/分数/排序/仓位权重；归档 `history/*.json` 仍是精简字段（价位是临场执行信息，不进回测统计）**
- 测试：`tests/test_price_plan.py`（10 例：换算正确、无价不猜、持有天数、verdict、五件套不被破坏、止损<参考<目标）、`tests/test_stock_detail.py`（4 例，含 node 冒烟闸门）、`tests/stock_detail_smoke.js`（10 条渲染断言，最小 DOM stub 真跑函数）
- 实测 20261221：001311 多利科技 参考 16.70 元 → 止损 15.53 元 / 目标 D+3 17.87 元（持 D+3 ≈4 自然日）

### 2026-12-21 第六轮：千股千面（每票按自己的 ATR14 定 目标/止损/持有周期）

用户指出第五轮的问题：所有 1 板票都是 `+7% / D+3 / 止损 -7%`，**参数是连板数的函数，不是这只票的函数**。本轮把个股波动接进决策层（lessons #84）：

- `atr_pct_from_bars()`：ATR14% = 14 日真实波幅均值 ÷ 最新价（新浪日 K，与 r20/r60 同源；丢掉 today 及以后的未完成根，用收盘价补今日一根；不足 15 根返回 `None`）
- `per_stock_plan(atr_pct, lb)` 一次产出三件套，保证不割裂：
  - 目标野心 goal% = 1板 5 / 2板 8 / ≥3板 12（连板决定"想要多少"）
  - 持有天数 N = `ceil((goal / (0.9×ATR))²)` 夹 1..5 → **波动越大持有越短**
  - 目标 D+N% = `0.9×ATR×√N`（波动随时长按 √ 扩展）；止损 = `−clamp(1.5×ATR, 4, 10)`
- 接入点：`run()` 先把全候选的日 K 批量算 ATR（`🌊 个股波动 ATR14: 28 只有效`），再 `_enrich_candidate(..., atr_pct=...)` 覆盖 `sell_plan`；原连板档位留在 `hist_target_gain_pct / hist_sell_day / hist_stop_loss_pct` 供追溯
- 降级：ATR 缺失 → `target_basis='lb_bucket'`，`price_plan.basis` 同步标注，页面显示"按连板档位(ATR缺失)"，**不假装按个股算**
- 页面：价位行显示 `ATR14 x.xx%`；卖出计划加"按个股 ATR14 推导"标签与"连板档位对照（已被 ATR 取代）"一行
- 实测 20261221（28 只候选全部取到 ATR）：持有 D+1 9 只 / D+2 12 只 / D+3 4 只 / D+5 2 只；止损从 −4%（ATR 2.6%）到 −10%（ATR 8.5%）；目标 D+3 从 +5.1%（捷顺科技 ATR 3.26%）到 +12.1%（百傲化学 ATR 7.76%）
- 测试：`tests/test_per_stock_atr.py`（12 例：ATR 算法/不足返回 None/丢今日根/高低波动方向/夹逼边界/两只票必须不同/接入覆盖与降级/真实联网取数）+ `stock_detail_smoke.js` 增至 13 条渲染断言

### 2026-12-21 第七轮：竞价追板口径修正 + 「明日作战计划」面板

用户反馈「竞价追板没有给我股票 / 二板哪些公司符合也没有 / 要明天大盘分析和板块」。查证结论（lessons #85）：

- **s1 不是没候选**：结构候选 7 只（宇环数控/协鑫集成/龙版传媒/中捷资源/铁流股份/七一二/红太阳），被 `2 ≤ gap_up ≤ 7` 全灭；而 `gap_up` 是**当日开盘涨幅**，收盘后拿它筛「明日竞价」是时点错位。修复：只有当日 09:25–15:00 跑才用 gap 过滤，收盘口径只出结构候选并提示「明日竞价 2~7% 才追」
- **s5 是真 0**：今日 2 板仅 3 只（凯撒旅业/峨眉山Ａ/百傲化学），只有峨眉山Ａ 过炸板/换手/10:30 前封/流通≤100亿，最后死于 `_S5_R60_MAX=50`（60 日涨幅>50%），属设计内
- 新增 `build_tomorrow_plan()` 与页面 `#tomorrow` 面板「🎯 明日作战计划」，四块：
  - **A 竞价池**：今日首板 + 炸≤1 + 换手≥5 + 600~880 分封板 + 流通≤100 亿；每只给 `明日触发区间 = D0 收盘 ×1.02 ~ ×1.07` 与按 ATR 算的止损价
  - **B 冲二板池**：首板里 同题材≥3 只涨停 + 没炸 + 10:30 前封
  - **C 低波动池**：ATR≤4.5 + 同题材≥3 + 非 T+1 高危，按 ATR 升序（**不承诺回本**，只是波动小/止损窄/历史不亏概率高）
  - **D 情景 + 检查清单**：炸板率≥60% 或冰点/退潮 → 防守仓位≤30%；≥5 板且炸板率<45% → 进攻≤70%；其余均衡≤50%；另给「竞价高开家数/开盘 15 分钟炸板率/10:00 前首板数」三条临场判据
- 测试：`tests/test_tomorrow_plan.py`（13 例：池过滤/触发价/无价不给价/冲二板共振/低波动筛选/情景三档/免责必带/run 接线/s1 收盘不砍候选/s5 漏斗/无二板/node 渲染冒烟）+ `tests/tomorrow_smoke.js`（10 条真实 JSON 渲染断言）
- 池内票若不在策略候选里（如 001220 世盟股份）→ `atr_fn` 按需补算 ATR，不再默写 -7%；`s5_funnel` 六步漏斗（2板→炸板→换手→封板时间→流通→r60）直接写出「二板为 0 死在 60日涨幅≤50%」
- 实测 20261221：竞价池 6 只（603293 埃泰克 / 002903 宇环数控 / 001220 世盟股份 / 002212 天融信 / 002104 恒宝股份 …）、冲二板 2 只、低波动 3 只、情景=防守 仓位≤30%

### 2026-12-21 第八轮：s5 漏斗口径修复（用真实 r60，不用 >80% 折半名单）

线上出现矛盾：漏斗 6 步全绿写「有 2 板接力标的」，但 s5 输出 0 只。根因（lessons #86）：

- 最后一步写成 `z['代码'] not in r60_codes`，而 `r60_codes` 是 `RET60_RISK=80%` 的**折半名单**；s5 硬门槛是 `_S5_R60_MAX=50` → 60%~79% 被误放行（峨眉山Ａ 实测 **+75.85%**）
- 修法：`apply_return_gates` 多返回 `r60_map={code: r60}`；`build_tomorrow_plan(..., r60_map=)` 用数值判 `≤50`；缺数据的票进 `s5_funnel['r60_unknown']` 并写进 verdict；漏斗末步附 `r60` / `r60_detail`，页面直接显示每只票实测涨幅；2 板票不在任何策略候选里时现算 r60 补进 map
- 测试 +1：62% 必砍 / 18% 放行 / 无数据进 unknown；线上 verdict 变为「今日 2 板接力为 0: 死在「60日涨幅≤50%」(前一步还有 1 只)」

### 2026-12-21 第十轮：排雷（`risk_scan.py`）—— 涨停池里"今晚才公告的雷"

起因：百傲化学（603360）当日涨停进池（10 日内第 5 个涨停），当晚公告《行政处罚事先告知书》
（2024 年报虚假记载）+ **将被实施其他风险警示（ST）**。原来的六维（PE/PB/ROE/资金/封单）全是
"当天能算的数"，而这类雷在**公告文本**里 → 财务指标是滞后确认，公告才是同步信号（lessons #89）。

- 新模块 `risk_scan.py`：东财公告 API（标题 + 日期，多代码逗号拼接 8 只/请求，近 45 天）
- **硬雷**（直接踢出，只进 `blocked` 留档）：风险警示(ST) / 退市风险 / 终止上市 / 立案 / 行政处罚 /
  市场禁入 / 虚假记载 / 财务造假 / 资金占用 / 非标审计意见 / 涉嫌犯罪 / 面值退市 / 股价 <2 元
- **软雷**（保留但 −0.12 分 + 结论前挂 ⚠️）：警示函 / 监管措施 / 问询函 / 冻结 / 司法拍卖 / 减持 /
  质押 / 预亏 / 商誉减值 / 异常波动 / 亏损(PE<0) / 次新股 / 流通市值 <15 亿
- 否定词与语境：`撤销退市风险警示`、`解除质押` 不算雷；`防范…资金占用管理制度`（IPO 常规制度）不算占款
- 取不到公告 → `未知`，不许当"正常"
- 页面新增「🚫 今日被排雷剔除 N 只」（写清代码/名称/命中原因，不是悄悄消失）；卡片加风险徽章
- `daily_picks.blocked` / `blocked_n` / `risk_scanned`；`push_picks.py` 与 `remind.py` 文案同步带上剔除名单
- 实测 20261221：31 只候选 → 3 只高危被踢（协鑫集成 002506 立案 + 1.62 元面值线 / 百傲化学 603360
  ST+处罚 / 埃泰克 603293 误报已修）；清单 5 只里 3 只标 ⚠️（国光连锁 对外担保、宇环数控 亏损、
  英力特 亏损 + ROE −41.9%）
- 测试 `tests/test_risk_scan.py`（15 例：硬雷/软雷/否定词/制度文件误报/取数失败/落地到 blocked）

### 2026-12-21 第十一轮：提醒真到手机（webhook 三通道 + 本地计划任务 + 收盘推明日清单）

- `tools/remind_local.ps1`：拉线上清单 → 判定 → 推送；`-Mode picks` 收盘后推明日整份清单；
  webhook 优先取 参数 > 环境变量 > `config\feishu_webhook.txt`（不入库）
- `tools/push_picks.py`：把 5 只票的买点/目标/止损/六维理由整份发手机（`--webhook` 直推，`--out` 存 md）
- `remind.py` / `push_picks.py` 按 webhook 域名自动选报文：飞书 `msg_type:text`（可选 HMAC-SHA256 签名）
  / 企业微信 `msgtype:markdown` / Server酱 `title+desp`
- 本地计划任务（周一至周五）：09:30 / 09:55 / 10:15（A 早盘）、14:35 / 14:50（B 尾盘）、15:45（明日清单）
- Windows 5.1 三坑（lessons #88）：`.ps1` 必须 UTF-8 **带 BOM**；调外部程序要
  `$ErrorActionPreference='Continue'`；`PYTHONIOENCODING=utf-8` + `[Console]::OutputEncoding`
- 沙盒 `lark-cli` 靠运行时注入的 token 认证，**计划任务里没有 token**，不能当常驻通道
- 测试 `tests/test_push_picks.py`（4 例）

### 2026-12-21 第九轮：每日买入清单 1~5 只（六维理由 + 两档买入窗口 + 盘中提醒）

用户要求「所有策略都拿出来，每天 1~5 只，未来 1~15 天赚 5%~40%，给能买的价格和从题材/交易/数据/资金/公司质地/是否低估/安全线的理由，并在 09:30-10:20 与 14:35-14:53 提醒」（lessons #87）：

- 后端 `build_daily_picks()`：11 策略全部候选去重 → 打分（融合分 + 0.10×(命中数-1) + 题材共振 + 封单占流通 + 低估 − 炸板/亏损）→ 取前 5，同行业最多 2 只
- 每只票给：`entry.a/b`（两档窗口区间 + 放弃条件）、`plan`（`hold_days` = 达到 5% 的最短交易日，`target_pct` = 15 天可及幅度夹 5%~40%，`stop_pct` = clamp(1.5×ATR,4,10)，D+1/3/5/10/15 价位表）、`risk_parity_pos_pct`（1% 风险预算÷止损，上限 25%）、`quality`（good/ok/poor）、`safe_line`（MA20 乖离 + 结论）、六维 `reasons`
- 估值三级口径：行业板块 PE（东财 clist）→ 候选池同行业中位数（n≥2）→ 绝对值兜底，`basis` 明写用了哪一级；盈亏票直接标「亏损 (PE<0)」
- 页面新增 `#picks` 面板「📌 每日买入清单」：卡片式，每张卡含现价/持有/目标/止损/仓位、A/B 窗口、D+1~D+15 价位表、六维理由、质地徽章
- 盘中提醒 `tools/remind.py` + `.github/workflows/intraday-remind.yml`：cron 01:30/01:55/06:35 UTC = 09:30/09:55/14:35 CST，用腾讯实时价判「现在能不能买」，写 `reminders/` 与 Step Summary，有 `BANBAN_WEBHOOK` 才推手机
- 测试：`tests/test_daily_picks.py`（20 例）+ `tests/test_remind.py`（13 例）+ `tests/picks_smoke.js`（12 条真实 JSON 渲染断言）
- 实测 20261221：31 只候选 → 5 只（捷顺科技/华东数控/国光连锁/宇环数控/英力特），其中 3 只「等回踩 MA20」、1 只「可买」、1 只「不买 (跌破 MA20)」——清单本身会明确说"今天别买"



---

## 🕰️ 历史回测 (backtest_history.py，独立脚本)

```bash
python3 backtest_history.py --probe-range                      # 报最远可回溯日期
python3 backtest_history.py --days 20                           # 7 策略（②④⑦ 盘中策略不进统计）
python3 backtest_history.py --start 20261126 --end 20261216
python3 backtest_history.py --days 20 --report-only             # 只用缓存重出报告
python3 backtest_history.py --days 20 --strict-qdate            # 复核：qdate 必须等于请求日
python3 backtest_history.py --days 60 --source tushare          # 需 TUSHARE_TOKEN 环境变量；无权限自动回退东财
```

- 交易日历 = ZTPool 非空（不做工作日推算）；缓存 `.cache/hist/YYYYMMDD/` 与 `.cache/kline/`（均已 gitignore）。
- 池请求 pagesize=500 并按 `data.tc` 翻页拉全，150~250ms 间隔、失败重试 3 次；同码重复行去重后使用。
- qdate 以内容为准：等于请求日=正常；不等但池非空 + 已拉行数==tc + 与 qdate 当日池代码不同 → 接受并标 `qdate_stale`（逐日写入 selfcheck）；池空或与 qdate 池同一批代码 → 失败跳过。`--strict-qdate` 可恢复严格复核。
- 产物：`backtest_out/hb_{start}_{end}.{json,md}` + `selfcheck_{start}_{end}.md`（JSON 不入库）。
- replay 7 策略：s6 入场 D 收盘；s1/s3/s5/s8/s9/s10 入场 D+1 开盘（s3 的 D0 收盘是封板价，不可成交）；**默认出场 = 合法 T+1**（open 入场 D+2 收盘、s6 D+1 收盘），逐笔扣双边 0.3%；D+3/D+5 仅为诊断持有期，旧「D+1 买 D+1 卖」只能 `--legacy-d1-exit` 调试且报告标「不可执行」。阈值全部沿用 run_all / weak_turn。s1 的竞价 gap 2~7% 按 **D+1 入场日** 判（D+1 开盘 / D 收盘 - 1），不是 D 日自身的 gap；**实盘 s1 仍用 D0 gap，两者不等价**，口径与差异见 [docs/口径-gap与胜率归因.md](docs/口径-gap与胜率归因.md)。
- 行情用历史 K 线 + 当日池字段模拟 `fetch_realtime`（pct/成交额/换手取池，振幅/开盘/封板由 K 线或池成员判定），缺失记 `派生行情` 并写入报告。
- 数据源 `--source auto|eastmoney|tushare|ths`（默认 auto）：有 `TUSHARE_TOKEN` 时 ZT/ZB 走 tushare `limit_list_d`（U/Z，2500/页翻页，200 次/分限速），QS/龙虎榜仍走东财；`ths` 走同花顺 `limit_up_pool`（可覆盖 60 日）。token 只读环境变量，不落盘、不进日志/报告。无 token 或无接口权限时明确提示并回退东财（约 15 个交易日）。

## 📐 竞价纪律 + 仓位模块 (run() 自动生效)

- **竞价纪律**: s1 输出后, run() 里用 fetch_realtime 二次过滤 gap_up 2~7%. 低开或高开>7% 自动剔除。**实盘公式 = 当日开盘/昨收 - 1（D0 竞价）**，缺 key 按 0 → 全剔
- **gap 口径唯一来源**: 实盘 D0 gap 与回测 D+1 gap **不等价**（差一个交易日），公式/差异/影响见 [docs/口径-gap与胜率归因.md](docs/口径-gap与胜率归因.md)
- **仓位分配**: 情绪闸门 → 总仓上限 → 连亏熔断 → s1+s3+s5 均分 → 单票 min(计算值, 6%)
- **输出**: `📐 实算: 总仓 X% / 单票 Y% / 最多买 Z 只`

## ⚠️ 禁止事项（三不做）

1. **创业板/科创板/北交所不做** — 300/301/688/8xx/4xx 全部硬过滤
2. **炸≥3次不做** — 筹码不稳定
3. **封板≥14:40不做** — 尾盘跟风偷袭

---

## 🛠️ OpenClaw 资产（11 个，方法论迁移参考）

| 类型 | 名称 | 版本 | 用途 | 处置与理由 |
|------|------|------|------|------------|
| Experience | 三省六部制 | 1.0.0 | 多 Agent 架构 Plan→Review→Execute→Report | **保留**：与团队 Planner/Executor/Reviewer 分工同构 |
| Experience | 三层记忆系统 | 1.0.0 | 工作→短期→长期记忆闭环 | **保留**：`strategy_weights.json` + lessons 已落地该方法论 |
| Experience | 水产市场贡献家 | 1.0.0 | 市场贡献方法论 | **移出**：与本仓库选股/回测无关 |
| Experience | 多源科技新闻摘要 | 1.0.0 | 跨源信息聚合 | **移出**：新闻聚合，不是行情数据源 |
| Skill | **stock-analysis** | **6.2.0** | Hot Scanner + Rumor Scanner（美股，架构可迁移 A 股） | **保留**：s10 龙虎榜的 Rumor Scanner 思路来源 |
| Skill | **smart-task-planner-skill** | 1.0.0 | DAG 任务分解+依赖+重试（**空骨架，方法论可用**） | **保留**：依赖图/12 环 checklist 的方法论来源 |
| Skill | self-improving-agent | 1.0.11 | lessons/ERRORS/FEATURE_REQUESTS 闭环 | **保留**：lessons.md 闭环的参考实现 |
| Skill | n8n-workflow-automation | 1.0.0 | 自动化工作流 | **移出**：仓库不引入 n8n/中间件 |
| Skill | token-optimizer | 1.0.18 | Token 优化 | **移出**：依赖缺失 CLI，日常流程不用 |
| Skill | creative-toolkit | 1.0.13 | AI 图像生成 | **移出**：与选股/看板无关 |
| Skill | openclawmp（水产市场） | 1.0.10 | 市场搜索/安装/发布 agent/skill | **移出**：`openclawmp` CLI 在本环境不可用 |

**注**: 所有 Experience 和部分 Skill 只有 SKILL.md 方法论 + `.metadata.json`，无 scripts/ 可执行代码——是**概念性 skill**；方法论可用，代码需自己实现。

**团队 Agent 实际绑定的技能**（平台运行时技能，与上面 `skills/` 目录是两套体系，互不替代）：

| 技能 | 在本仓库的用途 |
|------|---------------|
| Archify | 画模块/数据流/架构图（本索引地图的图源自它） |
| webapp-testing | 浏览器实看 `pages/index.html`，查控制台报错与渲染 |
| chart-visualization | 回测胜率/盈亏比等图表 |
| data-analysis | 回测样本统计与口径复核 |
| report-page | 产出报告页/速查页（类似本文件） |

---

## 🔗 部署信息

| 项 | 值 |
|----|-----|
| **线上** | `https://37nnich32djjngil31j.traesite.cn/` |
| **GitHub** | `https://github.com/zhanluohu/banban-system.git` |
| **Site ID** | `37nnich32djjngil31j`（默认；可用环境变量 `BANBAN_SITE_ID` 覆盖） |
| **推送** | `BANBAN_WEBHOOK` 环境变量（未设则静默跳过） |
| **部署 CLI** | 优先 `BANBAN_DEPLOY_CLI`；否则用 `start.sh:189` 的插件内置路径；再否则用 `/trae/shared/agv2_76509a2ee9a212b8fcd11224db7cff728708c19c/consolidate/deploy-plugin/0.0.58/skills/deployment/scripts/trae-deploy` |
| **后端端口** | `BANBAN_PORT`（默认 5055） |
| **execution-config** | 必须先 `echo '{}' > /tmp/exec_cfg.json`（不能用进程替换） |

---

## 📝 快速教训关键词表（lessons.md 高频 grep）

```bash
grep -n "f\[44\]\|zttj\|首板前" lessons.md              # 60
grep -n "影子\|SHADOW_KEYS\|s11" lessons.md              # 59
grep -n "emdatah5\|全市场口径\|45%" lessons.md            # 58
grep -n "v2-fullmarket\|阈值\|全市场" lessons.md           # 57
grep -n "retry\|data_freshness\|新鲜度闸门" lessons.md    # 51
grep -n "真实炸板\|板块炸板\|hybk_stats" lessons.md       # 50
grep -n "换手.*字段\|无.*换手" lessons.md                  # 49
grep -n "QSPool\|弱转强" lessons.md                        # 48
grep -n "fbt\|封板.*整数\|93009" lessons.md                # 47
grep -n "gap_up\|竞价" lessons.md                           # 43
grep -n "ssl" lessons.md                                    # 41
grep -n "GBK\|ifzq\|WAF" lessons.md                        # 40
grep -n "D-1\|d1_zt" lessons.md                            # 36
```

## 📌 当前任务单（2026-12-20）

→ [docs/任务单-20261220.md](docs/任务单-20261220.md)：**B 的限流方案（P0，决定 B 能不能上车）**、旧 250 日报表用新闸门重算、测试 11 failed 收口、部署假成功（台账 #01）、选股阶段补可成交性预判、lessons 补两条。

依据：`docs/AB低位口径-20261219.md`（五年：A -0.22%/笔判死，B 全买 +0.74% 但限流到 3/10/30 只全部归零）。
