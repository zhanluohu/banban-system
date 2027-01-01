# 给 DS（DeepSeek）的交接说明 · 2027-01-01

> ⚠️ **先看这条**：仓库里的 `HANDOFF.md`(2026-12-21) 与 `INDEX.md` 已过期，口径全变了
> （它们还写着"11 策略全出 / D+2 收盘卖 / 单票≤6% / 总仓≤30%"）。**别把这两份发给 DS**，
> 以本文为准。事实优先级：代码 > 本文 > `memory/lessons.md`（同题取编号大的）。

## 1. 一句话
A 股主板打板短线系统：Python 抓东财/腾讯/新浪行情与涨停池 → 过闸门 → 写 `run_all_result.json`
→ 单文件看板展示 + 实时后端。**只算不发单**（不接券商，不会被代下单）。

## 2. 当前口径（2027-01-01 起，全部写在 `run_all.py` 的 `RULES` 字典里，单一来源）

### 2.1 闸门链（顺序不可换，前一道不过后面不跑）
1. **总开关** `strategies/market_gate.py`：三条独立计数
   - A 炸板率高（真实炸板率 ≥67%）
   - B 连板萎缩（最高板 ≤2，或比上一交易日掉 ≥2 板）
   - C 亏钱效应（昨日涨停股今日涨幅均值 ≤-3%）
   - 命中 ≥2 或原情绪闸门冰点 → `halt`：0 只，全部策略暂停
   - 命中 1 或炸板率 ≥61% → `reduce`：只出最高分 1 只
   - 全未命中 → `open`：最多 2 只
   - 缺数据的条件**不计命中**，只标 missing（不猜）
2. **打板硬过滤** `_pick_hard_filter`：ST/退市、次新（上市<90 自然日）、流通 15~200 亿、
   换手 5%~25%、成交额 1.5~25 亿、炸板≤2；涨停但换手<5% = 无量虚板、>25% = 爆量出货
3. **题材共振**：同板块当日涨停 ≥2 只（≥4 标"主线强共振"加分）；行业未知不据此否决
4. **位置**：距 52 周低点（近 250 交易日最低价）涨幅 >60% → 位置太高，删
5. **排雷** `risk_scan`：公告硬雷（立案/处罚/风险警示/退市/非标/资金占用）一票否决；
   近 7 天解禁/问询/立案 → 剔除；减持/业绩预警只打标记
6. **打分**：融合分 + 命中策略数 + 题材共振 + 封单占流通 + 估值 + 择龙角色（龙一/龙二加分）
7. **十人投委会** `strategies/committee.py`：10 席独立投票，一票否决出局，赞成≥7 才通过，
   5~6 票只"观察"；情绪席阈值与总开关同线（67/61）

### 2.2 策略池
`PICK_ALLOWED_SHORTS = {s8, s9, s6}`（S8 埋伏 / S9 弱转强 / S6 龙回头）。
S1/S3/S5/S10 已按 250 日回测下线（7/7 策略净均值为负，s8 -0.36% 最优）。
`strategy_manifest.json` 仍是 11 策略的单一来源（名称/持有期/JSON key/push 开关）。

### 2.3 仓位与熔断
- 情绪定仓位（账户上限）：上升期 100% / 均衡期 50% / 分歧 25% / 退潮 0%
- 个股定输赢：**单票固定 20%，一次最多 2 只**（单批 ≤40%）
- 涨幅 >7.5% 还没封板 → 不追
- 账户峰值回撤 ≥12% → 停止开新仓，只处理持仓（净值修复后自动重开）
- 连亏 3 笔 → 仓位×0.5；连亏 5 笔 → 暂停（`state/trades.json`，缺失=unknown 不生效）

### 2.4 出场（取消旧"D+2 收盘一刀切"）
`build_exit_plan()`：强势延续持有 / 冲高乏力先卖 50% / 硬止损 -5%（冰点分歧收紧 -4%）/
时间止损 5 个交易日 / 次日竞价复核（低开≤-2% 放弃、高开>7% 减半）+ 盘中持仓管理
（涨停不动 / 炸板卖一半 / 回封不了清仓 / 龙头断板且板块无梯队 → 持仓全走）。

## 3. 代码地图（行号会漂，用 grep 定位）
| 文件 | 作用 | 关键点 |
|---|---|---|
| `run_all.py` | 主链（**只用标准库**） | `RULES` / `build_daily_picks` / `build_exit_plan` / `build_premarket_check` / `consecutive_loss_guard` / `account_drawdown_guard` / `track_signals` / `write_journal` |
| `server.py` | Flask 后端（唯一第三方依赖 flask） | `/api/dashboard` 60 秒缓存、`/login?token=`、`/health` 免登录、本机免登 |
| `pages/index.html` | 单文件看板 | 可选 `?api=<后端>&token=<口令>` 走实时，否则显示快照并红字提示"不是实时" |
| `strategies/market_gate.py` | 总开关 | `build()` 返回 decision/top_n/checks/metrics |
| `strategies/committee.py` | 十人投委会 | `vote(facts)` → 通过/观察/否决 |
| `strategies/dragon_select.py` | 择龙三维（容量/浮筹/控盘） | 龙一/龙二/中军/跟风 |
| `strategies/regime.py` | 题材四阶段 L1~L4 | 退潮一票否决的依据 |
| `strategies/datasource.py` | 多源兜底 + health() | 东财/腾讯/新浪，`_curl` 返回 bytes |
| `strategies/minute_confirm.py` | 分时确认 | 站上均价线/放量拉升/收盘不漏 |
| `tools/trade_stats.py` | 周度统计 | 胜率/盈亏比/最大回撤/误杀率 |
| `tools/positions_watch.py` | 盘中盯持仓 | 封单/炸板/板块梯队 → 动作 |
| `tools/live.sh` | 家机 + 免费隧道 | up/down/status/url/install-autostart |
| `deploy/install.sh` | 云服务器一键装 | systemd + 时区 + 探活 + 链接 |
| `backtest_history.py` | 合法 T+1 回测 | 成本 0.85%（手续费0.3+滑点2×0.2+炸板0.15），`--no-slip` 复现旧报告 |

## 4. 数据源与已知坑（这些坑别重踩）
- 东财 `push2ex`：涨停池/炸板池主源（中文键：代码/名称/行业/连板数/炸板次数/今日封单/换手率/首次封板时间/流通市值/成交额）
- 腾讯 `gtimg`：批量实时（GBK 编码）
- 新浪：`hq.sinajs.cn` 直连 403，**必须走 curl**（`_curl` 已改返回 bytes，否则 GBK 解码炸掉整条兜底链）
- 同花顺 fuyao 端点不可达（key 在 `secrets.local.json`，已 gitignore，别提交）
- 巨潮返回 0 条；雪球需 token → 都只当兜底
- **炸板状态要读炸板池**，只看涨停池会得出"没炸板"的错误结论（炸板未回封的票不在涨停池里）
- 跑起后端会重跑 `full_refresh` 覆盖 `run_all_result.json`（静态站会瞬间空白）→ `git checkout -- run_all_result.json`
- 服务器时区必须 `Asia/Shanghai`，否则情绪阶段/交易时段判断全错
- 目标环境 Python ≥3.10（无 3.12 专属语法），主链不依赖 pandas/numpy

## 5. 部署形态（两种）
- **云服务器**（推荐，华为云 Ubuntu 22.04）：`sudo bash deploy/install.sh --port 5055` → 安全组放行 → `http://IP:5055/login?token=口令`
- **家里电脑 + 免费隧道**：`bash tools/live.sh up`（cloudflared 自动装，崩了自动拉起）
- 看板地址：`https://37nnich32djjngil31j.traesite.cn/`（静态快照兜底）

## 6. 测试与验证
- `python3 -m pytest -q` → 约 749 通过；**有 6~7 个历史遗留失败**（文档行数/doc-numbers、日期、四舍五入类），与主链无关
- 主链自检：`python3 run_all.py 20261231`（指定日期可回放）
- 页面冒烟：`node tests/picks_smoke.js pages/index.html run_all_result.json`

## 7. 还没做的（如果要 DS 接着干，从这些里挑）
1. 盘中定时重跑：交易时段每 5 分钟自动跑扫描并覆盖快照（cron/systemd timer/APScheduler），现在页面 60 秒只是拉快照
2. 集合竞价数据（9:25 后的竞价量与强弱）→ 目前盘前只能给"昨日涨停今日溢价"，竞价本身没有
3. 周度统计自动跑（每周日 cron + 结果写入 logs/）
4. 静态站每日快照自动部署（现在要手动 `trae-deploy`）
5. 出场规则的回测验证：新 `build_exit_plan` 只在实盘逻辑层，尚未进回测口径

## 8. 发给 DS 的最小文件集
**必发**：本文
**核心（建议全发）**：`run_all.py`、`strategies/market_gate.py`、`strategies/committee.py`、
`strategies/datasource.py`、`strategies/dragon_select.py`、`strategies/minute_confirm.py`、
`server.py`、`pages/index.html`、`strategy_manifest.json`、`memory/lessons.md`（#95~#100 是最近口径）、
`tools/trade_stats.py`、`tools/positions_watch.py`、`deploy/install.sh`、`deploy/INSTALL-华为云.md`
**按需**：`backtest_history.py`、`strategies/regime.py`、`risk_scan.py`、`announcements.py`、`history/*.json`（近 5 个）
**不要发**：`HANDOFF.md`/`INDEX.md`（过期）、`secrets.local.json`、`state/`（口令与持仓）、`.git/`、`logs/`

## 9. 直接粘给 DS 的任务模板
```
你在接手一个 A 股打板短线系统（Python 标准库 + Flask，无 pandas）。
先读《给 DS 的交接说明》，再读 run_all.py 的 RULES 字典（所有口径的唯一来源）。
约束：
1) 主链只用标准库，别引入 pandas/numpy/akshare；网络请求必须有兜底且失败可见
2) 缺数据一律标 missing/unknown，不按 0 或满分猜
3) 改任何门槛/权重前，先说明它会改变哪条回测口径；没有回测证据的改动只能做标记不能做门槛
4) 保持 RULES 单一来源，不要在函数里硬编码阈值
5) 中文注释，改动后跑 pytest -q 并说明失败项是否为历史遗留
我的任务：<在这里写你要它做的事>
```
