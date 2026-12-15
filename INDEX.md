# 🗺️ banban-system 索引地图

> **版本** v3.2  **最后更新** 2026-12-16  **入口** `bash start.sh` → 9策略 + 情绪闸门 + 板块热榜 + data_freshness + 部署

---

## 🚀 快速上手（新会话必看，30 秒读完）

### 三条一键命令

```bash
# 跑策略引擎（10-20秒）
cd /workspace/banban-system && python3 run_all.py

# 完整流程：跑+归档+回测回填+部署线上（1-2分钟）
bash /workspace/banban-system/start.sh

# 看今日 JSON
cat /workspace/banban-system/run_all_result.json | python3 -m json.tool | head -80
```

### 核心规则（铁律 10 条 + 参数）

| 项 | 值 |
|----|-----|
| 只做 | **主板**（600/601/603/605/000/001/002/003） |
| 过滤 | 创业板 300/301、科创板 688、北交所 8xx/4xx |
| MAX_MV | **市值 ≤ 100 亿** |
| 炸板暂停 | 炸板率 ≥ **50%** → 冰点，追板全停 |
| 炸板减半 | 炸板率 ≥ **35%** → 分歧期，追板减半 |
| 纪律 | 单票 ≤ 6%、总仓 ≤ 30%、炸板立即清、**-7% 止损** |
| 情绪闸门 | **5 级**：冰点 → 分歧 → 震荡 → 回暖 → 主升 |
| 策略数 | **9 个**（见 §🎯 策略速查表） |
| 教训库 | **#51 条**（改逻辑前 `grep -n "关键词" memory/lessons.md`） |

### 数据源地图（字段覆盖率 100% 标注）

```
┌─ 东财 push2ex.eastmoney.com ──────────────────────────┐
│ ZTPool  → ltsz/amount/hs/zbc/lbc/fbt/hybk/zdp (全100%)│
│ QSPool  → 同 ZTPool + lb(量比) (全100%, 除zbc/lbc)     │
└──────────────────────────────────────────────────────┘
┌─ 腾讯 qt.gtimg.cn/q= (GBK, retry 3次, lessons #40) ───┐
│ fetch_realtime() → gap_up/amp/buy_power/sealed/touched_high │
│ ❌ 不提供换手率/量比 (lessons #49)                     │
└──────────────────────────────────────────────────────┘
┌─ push2.eastmoney.com/api/qt/clist ─────────────────────┐
│ 板块概念/行业涨幅榜 (⚠️沙箱可能 RemoteDisconnected)     │
│ 失败降级 hybk_stats 涨停板归因 (lessons #50)           │
└──────────────────────────────────────────────────────┘
```

### run() DAG 依赖图（数据源层→策略层→收敛层）

```
数据源层（顺序，依赖关系）:
  D1: scan_today_limit_up(today)         → zt
  D2: scan_today_limit_up(d1)            → d1_zt  [独立]
  D3: fetch_realtime(zt+d1)              → rt, rt_d1  [depends: D1,D2]
  D4: fetch_realtime(QSPool 全量)          → zbd_count  [depends: D1]
  D5: scan_sector_board(zt)               → sector  [depends: D1]
  D6: scan_prev_day_setup()               → s8  [独立]
  D7: weak_turn.scan_weak_turn()          → s9  [独立]

策略层（D1-D7 全部完成后可并行）:
  S1: strategy1 + 竞价纪律二次过滤  [depends: D1, D3]
  S2: strategy2                      [depends: D2, D3]
  S3: strategy3                      [depends: D1]
  S4: strategy4                      [depends: D2, D3]
  S5: strategy5                      [depends: D1]
  S6: strategy6                      [depends: D2, D3]
  S7: scan_charge_watch             [独立]

收敛层:
  E1: analyze_sentiment(zt, zbd_count) → sent  [depends: D1, D4]
  E2: 冰点降级所有策略  [depends: S1-S9, E1]
  E3: _calc_position   [depends_on: E1]
  E4: data_freshness + save  [depends_on: 全部]
  E5: push_notify  [depends_on: E4]
```

### 已知限制（不能解决的）

| 限制 | 原因 | 当前处理 |
|------|------|----------|
| 大盘指数实时 | push2 在沙箱 RemoteDisconnected | 情绪闸门靠炸板率/最高板已够准 |
| 腾讯无换手/量比 | lessons #49 已证 | 已全部改用东财 hs/amount |
| push2 WAF 偶发 | RemoteDisconnected | scan_sector_board 降级 hybk_stats |
| 收盘跑快照 | start.sh 只收盘跑 | 盘中跑需单独触发 |

---

## 📁 文件清单（8 个 + skills/OpenClaw 资产 + history/归档）

| 文件 | 大小 | 作用 | 改之前先读什么 |
|------|------|------|---------------|
| `run_all.py` | 63K / 1183 行 | 策略引擎（9策略+情绪闸门+数据源+竞价纪律+仓位模块+data_freshness） | 先 grep `RULES` + lessons #51 (http_get retry) |
| `weak_turn.py` | 7.5K / 183 行 | s9 弱转强精选独立模块 | 量比用真实 amount，别用 amp 代理（#49） |
| `backtest.py` | 13K | 回测闭环（归档/回填/统计） | CLI: `python3 backtest.py --archive/--backfill/--stats/--all` |
| `start.sh` | 4.4K / 83 行 | 一键启动（跑引擎→新鲜度闸门→自检闸门→部署） | 先看闸门条件 |
| `agents/PROMPT.md` | 4K | Agent 行为准则手册（铁律+情绪+策略速查） | 只读行为 |
| `memory/lessons.md` | 4.4K / 620 行 | 历史教训 **#51 条** | 改任何逻辑前先 `grep -n "关键词" lessons.md` |
| `pages/index.html` | 16K / 360 行 | 线上页面（JSON 驱动 + ⑦ JSONP 实时） | 改完必须过自检 |
| `run_all_result.json` | — | 每日 JSON 输出（start.sh 自动 cp 到 pages/） | 含 data_freshness 健康度 |
| `history/` | 自动创建 | 每日快照归档（T+1 回填结果） | 只追加不覆盖，_reN 防覆盖 |
| `skills/` | 11 个资产 | OpenClaw 经验+技能（见 §🛠️ OpenClaw 资产） | 方法论迁移参考，无可执行代码 |

---

## 🎯 9 策略速查表

| # | JSON key | 策略名 | 硬门槛 | 实时度 | 情绪闸门店员 |
|---|----------|--------|--------|--------|--------------|
| ① | `s1_chase_next_day` | 竞价追板 | 炸≤2、连板1~3、封板10:00~14:40、换手≥5%、成交≥1亿、非独食 | 快照 | 冰点暂停 |
| ② | `s2_intraday_predict` | 盘中0~5%预判 | 弱转强信号≥4、主板 | 快照（每日） | 冰点暂停 |
| ③ | `s3_eod_buy` | 尾盘买入博板 | 封板<14:00、非一字、市值≤100亿、换手5~20% | 快照 | **分歧期仍可**（唯一） |
| ④ | `s4_eod_predict_next` | 尾盘0~5%预判 | 弱转强≥5、未封板过 | 快照 | 冰点暂停 |
| ⑤ | `s5_two_board_relay` | 2板接力 | 连板=2、炸≥1、封板≤10:30、换手≥8% | 快照 | 冰点暂停 |
| ⑥ | `s6_dragon_pullback` | 龙回头绿盘 | 前5日封板、振幅<12%、缩量 | 快照 | 冰点暂停 |
| ⑦ | `s7_charge_alert` | **冲板预警⚡** | 7~9.5%未封板、换手≥4%、成交≥1亿、打分≥55 | **前端 JSONP 60s 实时** | 冰点只观察 |
| ⑧ | `s8_prev_day_setup` | **T-1埋伏💡** | 3形态：A龙回头深跌/B堆量2连阳/C炸板回封 | 收盘跑一次 | 冰点暂停 |
| ⑨ | `s_weak_turn` | **弱转强精选💪** | 今日-5~+5% ∩ D-1强、主板、≤100亿、换手≥3%、今日未封板；真实量比+绿盘+板块共振打分，top5（`weak_turn.py`） | 收盘跑一次 | 冰点截断 top2 |

---

## 📡 数据源清单（每个接口已知坑位 + retry 机制）

| 接口 | 用途 | retry | 已知坑位 |
|------|------|-------|---------|
| `http_get()` 封装层 | 所有 HTTP 统一入口 | **max_retries=2, 指数退避** (lessons #51) | bare except 吞异常已修；每个失败输出 `logging.warning` |
| `push2ex.eastmoney.com/getTopicZTPool` | 涨停池 | 走 http_get retry | 流通市值=`ltsz`、成交=`amount`、换手=`hs`（**不是**lc/cje/hsl）；封板原始 `fbt` 是 HHmmss 整数（93009=09:30:09，#47），入库转 "HH:MM:SS" |
| `push2ex.eastmoney.com/getTopicQSPool` | 强势股池 | 走 http_get retry | 字段同 ZTPool + lb(量比)；2026-12 实测覆盖 -10%~+20%（#48）；zbc/lbc 字段不存在（不是缺失） |
| `push2.eastmoney.com/api/qt/clist` | 板块/行业 top | 走 http_get retry | **沙箱可能 RemoteDisconnected** → 自动降级 hybk_stats 涨停板归因（lessons #50） |
| `ifzq.gtimg.cn/appstock/app/fqkline/get` | 腾讯 K 线 | — | **已被 WAF 封死返回 501，禁止再依赖**（lessons #40） |
| `qt.gtimg.cn/q=` | 腾讯实时批量 | **fetch_realtime 内 retry 3次** (lessons #51) | **GBK 编码** `.decode('gbk')`；**返回无换手/量比字段**（#49），换手取 QSPool 的 hs；批次 ≤200 全通 |

**data_freshness 健康报告**: run() 自动采集 5 个数据源（ZTPool/QSPool/腾讯实时/盘中炸板跳水/板块），输出 🟢🟡🔴 等级 + 覆盖率 + 教训引用，写入 `run_all_result.json.data_freshness` 并控制台打印。

**SSL**: 仅 `fetch_realtime()` 内联 `ssl.create_default_context()` 关闭 verify（run_all.py 内）；东财 push2ex 走标准 urllib。

---

## 🌡️ 情绪闸门表（5 档，自动判定）

| 阶段 | 炸板率范围 | 仓位上限 | 追板策略启停 |
|------|-----------|---------|-------------|
| ❄️ 冰点/退潮 | **≥50%** 或 最高板 ≤1 | 0% | **全部暂停** |
| ⚡ 分歧期 | 35~50% | ≤15% | 只开 ③尾盘买入 |
| 📊 震荡期 | 25~35% | ≤20% | ①③⑤ 可用 |
| 🌱 回暖期 | <25% + 连板≥3 | ≤25% | ①③⑤ + ⑦观察 |
| 🔥 主升期 | <25% + 高标≥3 | ≤30% | **全策略启用** |

---

## 🚀 启动流程（4 步 + 2 道闸门）

```bash
bash /workspace/banban-system/start.sh

Step 1. python3 run_all.py      # assert_rules_ready → print_rules_banner → 拉东财 → 9策略 → 写 JSON
Step 2. 🚧 新鲜度闸门          # JDATE (run_all_result.json['date']) != 今天 → exit 1
Step 3. 🚧 页面自检闸门        # grep -E '"cd">[0-9]{6}<' pages/index.html 命中 → exit 1
Step 4. 部署 traesite          # cp run_all_result.json pages/ → build static-web → site 37nnich32djjngil31j
```

---

## 🌐 部署 & 线上页面

- **线上**: https://37nnich32djjngil31j.traesite.cn/
- **刷新逻辑**:
  - **静态 JSON（①~⑥ + ⑧）**: 手动刷新（`start.sh` 跑一次才更新一次）
  - **⑦ 冲板预警**: 前端 JSONP 直连东财 `push2ex.getTopicQSPool`，盘中 9:25–11:35 / 12:55–15:05 **每 60s 自动**刷新
  - 页面副标题显示 "X 分钟前"（基于 JSON 的 `time` 字段）

---

## 🧠 教训检索

`memory/lessons.md` 已 **#51 条**。改任何逻辑前 `grep -n "关键词" lessons.md`：

| # | 关键词 | 检索命令 |
|---|--------|---------|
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
python3 backtest.py --backfill  # T+1 回填每只票的次日结果
python3 backtest.py --stats     # 按 策略×score×phase 统计胜率/均盈/盈亏比
python3 backtest.py --all       # 三连跑 (推荐放进 start.sh 每天自动)
```

**注意**: 归档从今天才开始. 回填需要次日收盘后跑. 样本 ≥10 天才有统计意义 (lessons #45).

## 📐 竞价纪律 + 仓位模块 (run() 自动生效)

- **竞价纪律**: s1 输出后, run() 里用 fetch_realtime 二次过滤 gap_up 2~7%. 低开或高开>7% 自动剔除
- **仓位分配**: 情绪闸门 → 总仓上限 → 连亏熔断 → s1+s3+s5 均分 → 单票 min(计算值, 6%)
- **输出**: `📐 实算: 总仓 X% / 单票 Y% / 最多买 Z 只`

## ⚠️ 禁止事项（三不做）

1. **创业板/科创板/北交所不做** — 300/301/688/8xx/4xx 全部硬过滤
2. **炸≥3次不做** — 筹码不稳定
3. **封板≥14:40不做** — 尾盘跟风偷袭

---

## 🛠️ OpenClaw 资产（11 个，方法论迁移参考）

| 类型 | 名称 | 版本 | 用途 | 迁移状态 |
|------|------|------|------|----------|
| Experience | 三省六部制 | 1.0.0 | 多 Agent 架构 Plan→Review→Execute→Report | 概念参考，无可执行代码 |
| Experience | 三层记忆系统 | 1.0.0 | 工作→短期→长期记忆闭环 | P3 待迁移（自动归因→加权） |
| Experience | 水产市场贡献家 | 1.0.0 | 市场贡献方法论 | 参考 |
| Experience | 多源科技新闻摘要 | 1.0.0 | 跨源信息聚合 | 参考 |
| Skill | **stock-analysis** | **6.2.0** | Hot Scanner + Rumor Scanner（美股，架构可迁移 A 股） | 架构参考 |
| Skill | **smart-task-planner-skill** | 1.0.0 | DAG 任务分解+依赖+重试（**空骨架，方法论可用**） | DAG 依赖图已落地本文件 |
| Skill | self-improving-agent | 1.0.11 | lessons/ERRORS/FEATURE_REQUESTS 闭环 | 已有 lessons.md 机制 |
| Skill | n8n-workflow-automation | 1.0.0 | 自动化工作流 | 参考 |
| Skill | token-optimizer | 1.0.18 | Token 优化 | 参考 |
| Skill | creative-toolkit | 1.0.13 | AI 图像生成 | 参考 |
| Skill | openclawmp（水产市场） | 1.0.10 | 市场搜索/安装/发布 agent/skill | `openclawmp install skill/xxx` |

**注**: 所有 Experience 和部分 Skill 只有 SKILL.md 方法论 + .metadata.json，无 scripts/ 可执行代码——是**概念性 skill**。方法论可用，代码需自己实现。

---

## 🔗 部署信息

| 项 | 值 |
|----|-----|
| **线上** | `https://37nnich32djjngil31j.traesite.cn/` |
| **GitHub** | `https://github.com/zhanluohu/banban-system.git` |
| **Site ID** | `37nnich32djjngil31j` |
| **推送** | `BANBAN_WEBHOOK` 环境变量（未设则静默跳过） |
| **部署 CLI** | `/data/user/plugins/trae-remote-official/deployment/0.0.58/skills/deployment/scripts/trae-deploy` |
| **execution-config** | 必须先 `echo '{}' > /tmp/exec_cfg.json`（不能用进程替换） |

---

## 📝 快速教训关键词表（lessons.md 高频 grep）

```bash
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
