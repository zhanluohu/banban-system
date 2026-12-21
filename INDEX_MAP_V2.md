# 🗺️ 仓库索引地图 v2（INDEX_MAP_V2）

> **版本**: v3.3 / 地图 v2 | **日期**: 2026-12-21 | **范围**: 只读速查，不改代码
> **口径（2026-12-17 起）**：合法 T+1（D+1 开盘买、D+2 收盘卖，双边 0.3% 已扣）；旧当日回转数字作废。
> **事实优先级**: 代码（`run_all.py` / `strategy_manifest.json`）> 现行回测报告（`backtest_out/hb_20251208_20261218.md`）> [INDEX.md](INDEX.md) > [agents/PROMPT.md](agents/PROMPT.md) > [SKILL.md](SKILL.md) > lessons 旧条目
> **配套**: [INDEX.md](INDEX.md) 是运维手册；本文件是“找东西”的入口地图；两者冲突时以代码为准，并回改 INDEX。

---

## 0. 先看结论（30 秒）

| 问题 | 结论 |
|------|------|
| 入口读哪个？ | 先 [INDEX.md](INDEX.md)；行为准则看 [agents/PROMPT.md](agents/PROMPT.md)；[SKILL.md](SKILL.md) 只是 10 行跳转页 |
| 现在几个策略？ | **11 个**，key 由 [strategy_manifest.json](strategy_manifest.json) 派生；s9 在 [weak_turn.py](weak_turn.py)，s11 为影子版（不占仓位/不推送/不进权重） |
| 妖股榜在哪？ | [run_all.py](run_all.py) 的 `scan_hot_boards()` → JSON 顶层 `hot_boards`；前端 `renderBoards()` 一张表 `bull_start_top5`（全市场主板 · 多头刚启动 Top5），纯展示不进 counts/仓位/权重/归档。旧 `small_cap_yaogu_top5` / `strong_yaogu_top6` 已下线 |
| T+1 风险闸门在哪？ | [run_all.py](run_all.py) 的 `apply_t1_risk()` → JSON 顶层 `t1_risk`（个股 `t1_danger` + 策略 `circuit`）与每条候选 `risk`；前端 `renderT1Risk()` 横幅 + `renderRow()` 标红；口径 [docs/SPEC-T1-risk-gate-v1.md](docs/SPEC-T1-risk-gate-v1.md)，坑位 lessons #66 |
| s3 14:45 预判在哪？ | [run_all.py](run_all.py) 的 `build_s3_preview()` → JSON `s3_preview_1445`（不归档不进回测）；前端 `renderS3Preview()` 嵌在 s3 卡片底部，15:05 后显示与确认版的差异 |
| 250 日回测怎么定位？ | 合法 T+1 全窗口 20251208~20261218（250 个可用交易日，fill_check=PASS）：s1/s3/s5/s6/s8/s9/s10 均为**观察**（7 策略 7/7 净负，胜率均低于 50%，s5 也转负 -0.78%/中位 -2.21%，不构成 edge）；s2/s4/s7 未回测；s11 仅影子观察（回测 0 可用样本，见 §8） |
| 哪些数据源不能依赖？ | `push2.eastmoney.com`、`push2his.eastmoney.com` 沙箱 **不可达**；`ifzq.gtimg.cn` 已被 WAF 封（501） |
| 东财池能回溯多久？ | ZT/ZB/QS **约 15 个交易日**；250 日回测必须走同花顺 `--source ths`（或 tushare）；250 日全窗口已跑通（fill_check=PASS） |
| 资金流怎么取多日？ | 用 **emdatah5** 的 `getDBHistoryData`，不要等 push2his；东财与新浪资金流**不可混用**；已接入妖股榜 |
| 怎么验收？ | `BANBAN_SKIP_FRESHNESS=1 python3 -m pytest -q`（当前 690 passed / 5 skipped / 4 subtests）+ `bash start.sh`（exit 0 且 `date`=今天）+ 前端浏览器实看控制台 |

---

## 1. 入口地图：三个入口 + 权威顺序

| 文件 | 作用 | 权威性 | 备注 |
|------|------|--------|------|
| [INDEX.md](INDEX.md) | 事实上的 README：四步闸门、11 策略速查、情绪闸门、数据源坑位、回测、部署、教训检索 | **文档第一权威** | 数字/路径过期时以代码为准回改它 |
| [agents/PROMPT.md](agents/PROMPT.md) | Agent 行为准则：铁律 11 条、情绪表、11 策略速查、禁止事项 | **第二权威**（行为层） | 事实引用 `run_all.py → RULES`，不复制参数 |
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
| INDEX.md 旧命令 `/workspace/banban-system/...` | ⚠️ 部署机路径，本检出不存在 | 已改为仓库根相对命令；`start.sh:11` 已用 `cd "$(dirname "$0")"`，从任意 cwd 调用都按脚本目录执行 |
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
| [run_all.py](run_all.py) | 主引擎与编排：读 manifest → 抓东财/腾讯 → 情绪闸门 → 11 策略 → 仓位 → 写 JSON → data_freshness → 可选推送；含妖股榜 `scan_hot_boards()`（全市场主板 · 多头刚启动）、T+1 闸门 `apply_t1_risk()`、s3 时间窗 `build_s3_preview()` | `run()`、`RULES`、`scan_*` 系列、`apply_t1_risk()` / `build_s3_preview()`、`scan_hot_boards()` / `fetch_sina_market_list()`；导入 `weak_turn.scan_weak_turn` |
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
| 东财 `push2ex` QSPool | **可用** | **仅最近约 15 个交易日** | s7 冲板、s8/s9/s11 候选、D-1 强势 | 覆盖 -10%~+20%（#48）；无 `zbc/lbc`；**不是涨停池超集**（ZT 32 只里 19 只不在 QS）；**`lb` 不是量比，量比只认腾讯 `f[49]`**（#62/#65） |
| 新浪全市场列表 `Market_Center.getHQNodeData?node=hs_a` | **可用** | 当日滚动快照 | **妖股榜唯一池来源**（全市场主板扫描） | `num` 封顶 100，56 页 5581 只串行 3.7~7.6s；GBK；`amount`=元、`mktcap`=万元(总市值)、`turnoverratio`=%；先按 `getHQNodeStockCount` 算应收页数，应收页内空 `[]` 不是末页（重试仍空 → 整份作废）；任一页失败整份作废 |
| 腾讯 `qt.gtimg.cn/q=` | **可用** | **仅当日** | s1 gap_up、s2/s4/s6/s8 实时、炸板跳水、妖股榜量比/封板 | GBK；`f[38]`=换手、`f[49]`=**量比**（#65）；市值 `f[44]`=流通→`float_mv`、`f[45]`=总→`total_mv`（#60）；`f[47]`=涨停价；批次 ≤80 稳妥 |
| 新浪行情 `hq.sinajs.cn` | **可用**（需 Referer+UA） | **仅当日** | 大盘指数、个股实时；push2 不通时唯一指数源 | 缺 `Referer: https://finance.sina.com.cn/` → **403**；GBK |
| 新浪 K 线 `money.finance.sina.com.cn` | **可用** | 历史日 K | `backtest.py --backfill` 回填 D+1/D+3/D+5；妖股榜 MA/zt5/zt10 | `scale=240` 盘中不含今日 K → 榜单用实时价补一根；缓存 `.cache/kline`（1h TTL） |
| 东财炸板池（同上 ZBPool） | **可用** | **仅最近约 15 个交易日** | 真实炸板率、板块炸板率 | 与涨停池按代码去重后再算 B |
| 东财 `emdatah5` 资金流 | **可用** | **多日**（实测 2026-06-23 起，约 120 个交易日） | 大盘/个股主力净流入多日序列；**替代 push2his**；妖股榜的主力/大单/特大单 1/2/3/5/10 日 | 需 `ut`；`fields2=f51,f52,...,f55,f56,...,f62,f63`；`f52=f55+f56` 必须校验；`rc=100` = secid 不存在；已接入 `run_all.fetch_em_flow_history()` |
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
curl -s 'https://emdatah5.eastmoney.com/dc/ZJLX/getDBHistoryData?secid=1.600572&fields1=f1,f2,f3&fields2=f51,f52,f62,f63&ut=b2884a393a59ad64002292a3e90d46a5' \
  -H 'Referer: https://emdatah5.eastmoney.com/dc/zjlx/history' -H 'User-Agent: Mozilla/5.0'
# data.klines: "日期,主力净流入(元),收盘,涨跌幅"
# 指数 secid=1.000001；个股 1.600572（沪）/ 0.000001（深）
```

---

## 4. 策略地图（11 个 + s8/s9/s11 关系）

| key | 一句话逻辑 | 数据依赖 | 250 日定位（合法 T+1，250 日 20251208~20261218，扣 0.3%，fill_check=PASS；来源 `backtest_out/hb_20251208_20261218.md`） |
|-----|-----------|----------|-----------|
| `s1_chase_next_day` | 今日封板质量好 → 次日竞价 +2~7% 挂涨停 | ZTPool + 腾讯 `gap_up` | **观察**（胜率 37.8% / 均值 -0.98% / 盈亏比 0.71，n=156；信号 166 / no_fill 0） |
| `s2_intraday_predict` | 盘中 0~5% 且弱转强信号 ≥4 → 当日可能涨停 | D-1 ZTPool + 腾讯实时 | **未回测**（盘中无收盘快照） |
| `s3_eod_buy` | 14:00 前封板、非一字、流通市值≤100亿、score≥50；换手 6~20% 仅加分 → 尾盘买 | ZTPool | **观察**（合法 T+1 胜率 41.5% / 均值 -0.71% / 盈亏比 0.76，n=2813，no_fill 107 已剔；旧 56.5% 作废：入场=D0 收盘=涨停价、可成交 0 笔） |
| `s4_eod_predict_next` | 尾盘未封板但弱转强 ≥5 → 次日涨停 | D-1 ZTPool + 腾讯实时 | **未回测**（尾盘预判无收盘快照） |
| `s5_two_board_relay` | 2 板 + 炸 1~2 次 + 10:30 前封 + 换手 ≥8% → 接力 | ZTPool | **观察**（胜率 41.5% / 均值 -0.78% / 中位 -2.21% / 盈亏比 0.79，n=200，no_fill 27 已剔；左尾重，不构成 edge） |
| `s6_dragon_pullback` | D-1 涨停池 → 今日绿盘（pct≤0）+ 振幅≤12% 回调低吸；无缩量门槛、无 score 门槛 | D-1 ZTPool + 腾讯实时 | **观察**（胜率 39.0% / 均值 -0.78% / 盈亏比 0.64，n=3646） |
| `s7_charge_alert` | 盘中 7~9.5% 未封 + 放量 → 5 分钟内可能冲板 | QSPool（后端快照名单；P0-3 起前端无 JSONP 自算） | **未回测**（盘中实时无收盘快照，仅有后端名单预警） |
| `s8_prev_day_setup` | 4 形态埋伏：龙回头深跌 / 堆量 2 连阳 / 炸板回封 / 温和回调缩量 | D-1/D-2 ZTPool+QSPool + 腾讯实时 | **观察**（胜率 42.7% / 均值 -0.36% / 盈亏比 0.88，n=1711，no_fill 4 已剔） |
| `s_weak_turn`（s9） | D-1 强 ∩ 今日 -5~+5%，真实量比+绿盘+板块共振，top5 | D-1 ZTPool+QSPool、今日 QSPool、腾讯实时 | **观察**（胜率 40.0% / 均值 -1.21% / 盈亏比 0.67，n=60，no_fill 1 已剔；仅 15 日 20261130~20261218；D+3 33.9%、D+5 32.6%；旧同日回转 51.5% 作废） |
| `s10_dragon_tiger` | 龙虎榜上榜 + 主板 + 流通市值≤100亿（`float_mv`=f44）→ 次日竞价；净买/买占比仅加分，无 score 门槛 | 东财龙虎榜（不强制 ZT/QS） | **观察**（胜率 43.9% / 均值 -0.78% / 盈亏比 0.79，n=1043，no_fill 197 已剔；线上/回放已统一流通市值） |
| `s11_pre_ambush`（影子） | D 收盘 QSPool 首板前（`zttj.ct=0`）+ 涨 1~9.5% 未封板 + 流通市值≤100亿（`float_mv`=f44）+ 换手≥5%（输出 `to`）+ 成交≥1亿 + 量比 `vol_ratio`（f49）+ 板块共振 → 只出名单/分数/D+1 五档挂单价 | QSPool + 腾讯实时 `float_mv`(f44) + ZTPool hybk 归因 | **影子观察**（不占仓位/不推送/不进权重，与 s8/s9 同票让位；回测 0 可用样本，见 §8） |

> **2026-12-21 P1 统一**：11 策略市值统一**流通市值**（`mv`+`mv_basis:"float"`），妖股榜例外保留总市值（`caliber.mv_basis:"total"`）；`lb` 仅作连板数，s7/s11 量比→`vol_ratio`、s8/s9 成交额比→`amount_ratio`、s9/s11 换手→`to`（s1/s3/s5/s7/s9/s11 来源东财池 `hs`，s2/s4/s6 输出行不含 `to`，T+1 闸门/打分兜底读腾讯 f38，s10 无换手）；情绪闸门按**方案 C**：仅冰点清空全部 11 策略，其余 phase 仅展示·策略全出（待验证），不改运行逻辑、无 allowlist，启用 phase 差异化需先回测验证。详见 [docs/口径-P1统一-20261221.md](docs/口径-P1统一-20261221.md)。

**s11 D+1 五档（v4-5tier，影子只展示）**：负档 L1/L2/L3 = 0.970P/0.950P/0.930P，正档 M1/M2 = 1.035P/1.070P，每档 1.2%、满配 6%；gap<-5% 放弃 / -5~+3% 五档 / +3~+7% 只挂 M1/M2 / ≥+7% 不挂。基准 `P0` = **池数据日 D 收盘价**（写入 `plan.p0_date`），跨日/盘前回退池内 `p`；D+1 涨跌停由 `P0×1.10 / P0×0.90` 推，不用腾讯 `f47/prev` 的 D 日口径（否则 M1/M2 误跳）。止损：负档 `max(成本×0.93, 0.905P)` / 正档 `max(成本×0.95, 0.990P)`。规格：`docs/SPEC-s11-五档埋伏-v4.md`，坑位见 lessons #61。

**s8 与 s9 的关系**：

- **s8 = ⑧**（`scan_prev_day_setup`，在 [run_all.py](run_all.py#L586)）：看 **形态**，候选来自 D-1/D-2 的 ZT/QSPool，四个形态 A/B/C/D，收盘跑一次。
- **s9 = ⑨**（`scan_weak_turn`，在 [weak_turn.py](weak_turn.py#L15)）：看 **强弱转换**，候选 = D-1 强（涨停或涨≥3%）∩ 今日 -5~+5%，再用真实量比/绿盘/板块共振打分。
- 两者都产出“次日候选”，**允许重叠**；`run()` 按策略分卡输出，s8 与 s9 之间不去重。s8 是当前主策略，s9 因样本少、D+3 衰减快，先观察。
- s11（影子）反过来：与 s8/s9 同票时让位（`dedupe_codes`），且只收首板前（`zttj.ct=0`）、不参与仓位/推送/权重（#59/#60）。

> 现行口径：`backtest_out/hb_20251208_20261218.md`（250 个可用交易日，数据源 ths，fill_check=PASS；s1/s3/s5/s6/s8/s10 覆盖全窗口，**s9 因 QS 池仅约 15 日、实际样本 20261130~20261218 共 15 个交易日**，s2/s4/s7 不参与）；历史 60 日报告 `backtest_out/hb_20260915_20261216.md` 仅作对照。

### 4.1 妖股榜 · 全市场主板多头刚启动（纯展示，不是策略）

| 项目 | 结论 |
|------|------|
| JSON | 顶层 `hot_boards.{bull_start_top5, meta, session, asof}`（`run_all.scan_hot_boards`）；旧 `small_cap_yaogu_top5` / `strong_yaogu_top6` 都已下线不再输出 |
| 候选池 | **新浪全市场主板快照** `Market_Center.getHQNodeData?node=hs_a`（56 页 5581 只 → 主板 3193 → 非 ST 3053）；东财 ZT/QS 池只有几十只，只用于涨停剔除 |
| 漏斗 | 全市场 → 主板（排除 300/301/688/8xx/4xx、ST/退）→ 涨停剔除三判（`p>=ztp` / 腾讯 `sealed` / `∈ZTPool`，名单+逐判计数写 `meta`）→ 涨幅 0~9.5% → 换手≥3% → 成交≥1.5 亿 → 总市值 15~100 亿（`mktcap/1e4`，回退腾讯 `f[45]`）→ 量比≥1.5（腾讯 `f[49]`）→ 多头刚启动（MA5>MA10>MA20 + 3 日内金叉 + 站上 MA20 1~5 日 + MA20 上行 + 拐头前斜率 ≤0.2%）→ 防追高（距 MA20 ≤20%、近 5 日 ≤15%、近 20 日 ≤25%）→ 首次启动（近 5 日无涨停）；不足 5 只如实少于 5，不放宽门槛 |
| 资金流 | `emdatah5 getDBHistoryData`：f52 主力 / f55 大单 / f56 特大单，合成 1/2/3/5/10 日；`f52=f55+f56` 校验 |
| 形态/zt5/zt10 | 新浪日 K 60 根不复权（盘中无今日 K → 实时价补一根）；K 数 <26 不上榜；`zt5` 必须 = 0 |
| 前端 | `pages/index.html` 的 `renderBoards()`，一张表（全市场主板 Top5）在策略卡片上方；表头两行按 22 列 `rowspan/colspan` 对齐；新增「量比」「MA状态」列 |
| 降级标注 | 列表失败=空榜；ZTPool 失败=partial；日 K 失败/不足、总市值/量比缺失、资金流失败 → 表上方列「原因 + 影响字段」，逐行加降级标签，不静默显示 `—` |
| 性能 | 单次 ≈8~11s；5000 只全量日 K 最坏 ≈47s（<60s），不新增缓存层，日 K 复用 `.cache/kline`（1h TTL） |
| 边界 | 不进 counts/仓位/推送/权重/`history/` 归档；`server.py` 不用改（`result` 自动透传） |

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
| 发布闸门 | `test_start_gates.py`、`test_release_checklist.py`、`test_start_modes.py` | 新鲜度/硬编码双闸门、`start.sh --weight`、`flask.pid` 卫生；`--intraday` 不调 `backtest.py`/不改 `history/` 主档、两种模式退出码 |
| 文档一致性 | `test_doc_index.py` | lessons 编号唯一/条数、INDEX vs PROMPT 版本、skills 清单 vs 目录/版本 |
| 防幻觉工具 | `test_validate_result.py`、`test_doc_numbers.py` | `run_all_result.json` 结构闸门（正常/缺字段/类型错）、文档数字与磁盘一致 |
| 策略与口径 | `test_phase_v2.py`、`test_sentiment_zb_pool.py`、`test_mainboard_filter.py`、`test_position_rules.py`、`test_lessons_regressions.py` | 情绪 v2 五档、归档字段、主板过滤、仓位规格、#36/#43/#56 回归 |
| 数据源 | `test_pool_pagination.py`、`test_ths_source.py`、`test_tushare_source.py`、`test_s10_lhb_fields.py` | 池翻页去重、THS/tushare 源、s10 龙虎榜字段 |
| 回测 | `test_backtest_stats.py`、`test_backtest_history_fixes.py` | `--stats` 九列表头/数据行、历史回测修复 |
| API 集成 | `test_dashboard_api.py` | `/api/dashboard` phase 与 JSON 一致；默认跳过，手动 `BANBAN_RUN_INTEGRATION=1` |

**当前基线（2026-12-21 实跑）**：`BANBAN_SKIP_FRESHNESS=1 python3 -m pytest -q` → **690 passed, 5 skipped, 4 subtests passed**（58 个 `test_*.py`、共 695 项；含 `test_start_modes.py` 的模式回归与 `test_validate_result.py` / `test_doc_numbers.py` / `test_review_stats.py` 的闸门回归）。

### CI workflow

`.github/workflows/tests.yml`：`push` / `pull_request` 触发；`ubuntu-latest` + Python 3.11；`pip install -r requirements-dev.txt`；独立 step 依次跑 `python3 tools/check_doc_numbers.py` 文档数字闸门、`python3 tools/review_stats.py`（文本 + `--markdown`，真执行不是只 import）、`python -m pytest -q`；环境变量 `BANBAN_SKIP_FRESHNESS=1`（CI 检出历史快照，关闭本地新鲜度语义；`start.sh` 本身仍强制闸门）。

### start.sh 五步（实际顺序）

| 步骤 | 代码位置 | 内容 |
|------|----------|------|
| 0. 模式判定 | `start.sh:15-27` | 无参数 = `full`；`--intraday` = 盘中发布；`--no-deploy` 跳过部署；其他参数 `exit 2` |
| 1. 跑引擎 | `start.sh:41-45` | `python3 run_all.py` → 写 `run_all_result.json`（两种模式都跑） |
| 1.1~1.4 回测闭环 | `start.sh:66-95` | `--archive` → `--backfill` → `--stats` → `--weight`（权重会刷新）；**仅 `MODE=full`，`--intraday` 整段跳过** |
| 2. 新鲜度闸门 | `start.sh:52-62` | `JSON.date != 今天` → `exit 1` |
| 3. 页面双自检 | `start.sh:147-176` | ① 无 `"cd">6位代码<`；② `STRATS` 顺序 == manifest `front.order` |
| 4. JSON 结构闸门 | `start.sh:177-181` | `python3 tools/validate_result.py`：顶层字段 + manifest 派生策略键 + 候选 `code/reasons/score/plan` 类型；失败 `exit 1` |
| 5. 部署 | `start.sh:183-250` | `cp` JSON 到 `pages/` → static-web → `trae-deploy`；`full`/`--intraday` 部署失败（含 CLI 缺失）一律打印 `❌ 部署失败：原因` 并 `exit 1`；`--no-deploy` 整段跳过部署调用 |

> **模式取舍**：`--intraday` 盘中每小时发布只做「引擎 → 闸门 → 部署」，不碰 `backtest.py`，因此 `history/` 当日主档不会被覆盖（不是靠 `_re` 备份兜底）；收盘后仍用完整链路 `bash start.sh`。详见 [INDEX.md](INDEX.md) §启动流程。

### 环境变量

| 变量 | 作用 | 默认 / 说明 |
|------|------|------------|
| `BANBAN_SITE_ID` | 覆盖部署站点 | 默认 `37nnich32djjngil31j` |
| `BANBAN_DEPLOY_CLI` | 指定部署 CLI | 未设时依次找插件内置路径（`start.sh:189`）、共享目录副本（`start.sh:190`）；都没有或部署失败一律 `exit 1`（`--no-deploy` 跳过部署） |
| `BANBAN_PORT` | Flask 端口 | 默认 `5055` |
| `BANBAN_WEBHOOK` | 可选推送（企业微信/飞书） | 未设则静默跳过 |
| `BANBAN_SKIP_FRESHNESS` | CI 测试用 | CI 设为 `1`；`start.sh` 不读取，闸门仍生效 |
| `BANBAN_RUN_INTEGRATION` / `BANBAN_INTEGRATION_TIMEOUT` | 手动跑 `/api/dashboard` 集成用例 | 默认跳过；超时默认 240s |
| `TUSHARE_TOKEN` | `backtest_history.py --source tushare` | 只读环境变量，不落盘、不进日志 |

> **已知环境约束**：`start.sh:11` 已用 `cd "$(dirname "$0")"`，检出在任意目录都能跑；部署 CLI 仍按 `start.sh:189-190` 的固定路径查找，缺失或部署失败一律 `exit 1`（只想出 JSON 不上线用 `--no-deploy`）。

---

## 7. lessons 主题索引（编号归类，允许交叉）

> 条数口径：`test_doc_index.py` 只统计 `## #N` 标题；当前 **88 条**（活跃）。`#10–#14` 是旧格式（无 `##`），不计入标题数，但内容仍有效；`#24` 作废；`#52-A/#52-B` 各计 1 条；原重号的第二条 `#57`（冰点 0 仓，2026-12-17）已改为 `#63`。

| 主题 | 编号 | 典型问题 |
|------|------|----------|
| **数据源 / 接口 / 字段** | #2 #7 #8 #9 #13 #15 #16 #21 #28 #40 #41 #47 #48 #49 #51 #53 #58 #60 #62 #65 | 腾讯字段/GBK、东财 ltsz/amount/hs、fbt、QSPool 覆盖、静默吞异常、资金流口径、腾讯 f44/f45 市值口径、emdatah5 字段映射、腾讯 f38/f49 与全市场列表 |
| **口径 / 规则 / 策略** | #3 #4 #10 #11 #12 #14 #17 #19 #20 #23 #25 #26 #34 #36 #37 #42 #43 #46 #50 #57 #59 #60 #61 #62 #63 #64 #65 #66 #67 | 尾盘窗口、涨停价、ST、D-1 池、炸板率、阈值、仓位、预测型 vs 确认型、影子策略隔离、s11 首板前、五档挂单/正档止损、妖股榜口径与 v2 全市场门槛、冰点 0 仓代码级执行（含影子清空）、s3 预判版与双段窗口、文档锚点必须在合并后的 main 上重算 |
| **并发 / 协作** | #33 #39 #44 | 同一文件串行、4 Agent 分工、Reviewer 时序 |
| **前端 / 展示** | #1 #5 #22 #27 #31 #32 #55 #56 #62 | JS/Python 语法混写、硬编码、刷新逻辑、板块 stocks 缺 name、reasons 类型崩页、妖股榜两张表 |
| **回测 / 权重** | #42 #45 #52-A #52-B #54 #61 | 历史数据源局限、多持有期、rule-diff、三层记忆熔断、s10 输出层遗漏、s11 五档回测限制 |
| **部署 / 运维** | #6 #30 #35 #38 | `public/` 目录、瘦身、Webhook、体量判断 |
| **文档 / 流程** | #54 #55 #56 #58 | 全链路 checklist、文档漂移、数据类型契约、口径事实记录 |

### 过期文档同步清单（本轮已同步本轮改动）

| 文件 | 过期点 | 建议 |
|------|--------|------|
| [tests/README.md](tests/README.md) | 已同步：基线改为 `pytest -q` 实跑数字（690 passed / 5 skipped / 4 subtests）、补全 58 个测试文件、去掉旧沙箱路径 | 改测试文件时同步 |
| [run_all.py](run_all.py#L1-L8) | docstring 原写“9 策略” | 已改为 11 策略（s11 提交） |
| [strategy_manifest.json](strategy_manifest.json) | s8 `desc` 写“3 形态”（代码 4 形态）；s9 `desc` 写“振幅<8%”（代码用真实量比） | 开发同事同步 |
| [memory/lessons.md](memory/lessons.md) | #10–#14 标题无 `##`，不计入标题条数 | 可选：统一格式后按 `## #N` 口径重算条数（当前 88 条，已与 INDEX/PROMPT 对齐） |
| [INDEX.md](INDEX.md) | 已更新文件行数/大小、start.sh 双模式（`--intraday`）、s11 五档 P0 口径、冰点期清空范围（含 s11）、妖股榜 v2（全市场主板 · 多头刚启动）、T+1 风险闸门、s3 尾盘 14:45/15:05 双段、停推清单逐策略理由、妖股榜 v2 复核六修、lessons 88 条 | 本轮已完成 |
| [HANDOFF.md](HANDOFF.md) | 已刷新（2026-12-21）：§0–§15 行号按现行代码重算；回测数字同步 `hb_20251208_20261218.md`；风控/可成交性/高开闸门/ATR 口径与 lessons 88 条已同步 | 已完成；后续改动仍同步维护 |

---

## 8. 本次验收

```bash
git diff --name-only        # 只应有本轮改动涉及的文件（前端/run_all/测试/md）
python3 -m pytest -q        # 以实跑为准（本轮基线见 PR）
grep -n "^## #62" memory/lessons.md   # 期望唯一
```

- INDEX 内相对路径均已改为仓库根可访问路径；`start.sh` 已按脚本目录定位。
- 新 lessons 编号 **#62** 唯一；`#61`（s11 五档/正档止损）、`#60`（腾讯 f44/f45 市值口径）为前两条。
- s11 回测现状（只排查、未改回测逻辑）：0 个已回填可用样本 + 4 个结构性偏差——归档裁剪掉 plan/入场价、回填用归档日收盘而非 D+1 档位成交、`min_age≥5`（2026-12-20 P0-5 已改为按各持有期到期日回填）且仅 1 份合格归档、影子策略不进权重/仓位闭环。
