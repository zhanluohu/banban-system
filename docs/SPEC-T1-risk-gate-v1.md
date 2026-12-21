# SPEC — 全策略 T+1 风险闸门 v1（方案，未实现）

> **口径（2026-12-17 起）**：合法 T+1（D+1 开盘买、D+2 收盘卖，双边 0.3% 已扣）；旧当日回转数字作废。
> **状态（2026-12-17 更新）**：已按用户拍板的「个股级 + 极宽松熔断」落地；**同日复盘后策略级熔断停用**（归档桶 n=0 不可达），T+1 拦截只由个股级闸门承担，见 **§10.7**。实现与原设计稿的偏离见文末 **§10 实施记录**（替代 §2.2 的独立统计文件方案）。§1–§9 保留为设计依据与背景。
> **同日业务决定（PR #23 + 2026-12-17 复核）**：按 **合法 T+1**（D+1 开盘买、D+2 收盘卖、扣 0.3%）结论，11 个策略全部 `push:false` + `push_status:"observe"`（`PUSH_KEYS` 为空）；理由逐策略不同——**s1 37.2%/-1.01%（n=156）、s10 46.3%/-0.51%（n=1239）**、**s5 48.3%/+0.08% 但中位 -0.55%（左尾重，不构成 edge）**、**s9 33.9%/-1.84%（仅 15 日，旧同日回转 51.5% 作废）**、**s3 42.2%/-0.62%（n=2926）、s8 42.6%/-0.35%（n=1710）、s6 39.0%/-0.78%（n=3651）**、**s7 盘中实时无收盘快照/归档不存预警价 → 无法回测**。策略逻辑、门槛、归档与看板保留。口径见 `docs/口径-gap与胜率归因.md` §2.2。
> **基线**：`main` @ `0325948`（2026-12-17，PR #25 合入 T+1 闸门与 s3 双段后），所有行号在该提交的干净工作区用 `grep -n` / `wc -l` 现算；**每次合并后必须重算**（lessons #67）。
> **需求原话**：「所有策略都必须体现 T+1 现实——今天买、明天到未来 5 天亏钱的概率，不能出现『今天推荐、明天跌停或跌 7% 以上』。」
> **业务前提**：本系统只做主板（10% 涨跌幅），ST/退已过滤；D0=今天收盘，D+1=下一交易日。所有概率都是**历史频率**，不是预测，也不是实盘承诺（见 §2.5）。

---

## 0. 结论先行（一页版）

1. 现有 JSON 里每个候选只有 `score + reasons + 行情字段`，**没有任何 T+1 风险量**；选股逻辑只回答「明天会不会涨」，不回答「明天最差会亏多少」。这是缺口，不是 bug。
2. 仓库已经有能算出风险量的原始数据：`backtest.py --backfill` 会给每条归档写 `d1_gain/d3_gain/d5_gain`（`backtest.py:429-464`），`backtest_history.py` 的 replay 也有 `exits.d1/d3/d5.ret`（`backtest_history.py:1079-1134`）。**不需要新数据源**。
3. 方案分四层：候选输出标注 → 排序 → 推送硬拦 → 前端标注。**只有推送层做硬拦截**（`run_all.py:3367` `push_notify`），候选输出层 v1 只标注不删票（保留观察与回测样本）。
   **实现状态（2026-12-17，PR #25）**：个股级字段 + 极宽松熔断已落地为 `apply_t1_risk()`（`run_all.py:2896`，`run()` 里 `:3266` 调用），推送跳过在 `:3391-3394`；本文其余部分（三套阈值、60 日统计表 `strategy_t1_risk.json`、排序层）仍是待落地设计。
4. 统计落盘复用「权重文件」模式：新增 `backtest.py --risk` → `strategy_t1_risk.json`（入库、`run_all.py` 启动加载），口径与 `strategy_weights.json` 完全同构（`backtest.py:615-672` 是模板）。
5. 阈值不定死：保守/中性/宽松三套写在 `RULES['T1风险']`，先只标注（三套都不启用拦截），等 60 日 replay + 归档样本出来，按 §4.2 的选择规则二选一。
6. **最大坑不是算法，是口径**：归档回填的 `d1_gain` 基准是 **D0 收盘**（`backtest.py:437-456`），而 replay 的 s1/s5/s8/s9/s10 是 **D+1 开盘入场**（`backtest_history.py:82` `ENTRY_KIND`）。两套收益不可混桶，必须用 `risk_basis` 字段隔离，否则「跌 7% 概率」会系统性偏差——详见 §1.3。

---

## 1. 风险字段

### 1.1 字段表（每个候选都带，11 个策略统一）

| 字段 | 类型 | 单位/取值 | 定义（口径） | 缺失时 |
|---|---|---|---|---|
| `d1_loss_prob` | number \| null | %，0–100，1 位小数 | 样本内 D+1 收益 < 0 的比例 | `null` |
| `d1_down7_prob` | number \| null | %，0–100，1 位小数 | 样本内 D+1 收益 ≤ **-7**（铁律止损线）的比例 | `null` |
| `d1_limitdown_prob` | number \| null | %，0–100，1 位小数 | 样本内 D+1 收益 ≤ **-9.8**（主板 10% 跌停，收盘价近似）的比例 | `null` |
| `d3_loss_prob` | number \| null | %，0–100，1 位小数 | 样本内 D+3 收益 < 0 的比例 | `null` |
| `d5_loss_prob` | number \| null | %，0–100，1 位小数 | 样本内 D+5 收益 < 0 的比例 | `null` |
| `worst5d` | number \| null | %，通常 ≤0，2 位小数 | 样本内 **min(d1_gain, d3_gain, d5_gain)**（最差持有体验；不是逐日路径最小值，口径写死避免歧义） | `null` |
| `risk_grade` | string | `low` / `mid` / `high` / `unknown` | 分档见 §1.4；`unknown` 表示样本不足，不代表安全 | `"unknown"`（永不为 null） |
| `sample_n` | int | ≥0 | 该「策略 × phase × risk_basis」桶内已回填样本数 | `0` |
| `sample_range` | string \| null | `YYYYMMDD-YYYYMMDD` | 参与统计的最早~最晚信号日 | `null` |
| `risk_basis` | string | `d0_close` / `d1_open` | 收益基准：D0 收盘买入（归档口径）或 D+1 开盘买入（replay 口径） | `"none"`（无样本） |
| `risk_src` | string | `replay60` / `archive` / `none` | 统计来源，决定上表数字能不能横向比 | `"none"` |
| `risk_asof` | string \| null | `YYYYMMDD` | 统计表生成日（可复现性锚点） | `null` |

**类型纪律**（lessons #56）：字段**必须存在**，缺失写 `null`/`0`/`"unknown"`，不得省略 key；前端必须按 `typeof v === 'number' && isFinite(v)` 判空（仓库已有 `asNum()`，`pages/index.html:234`），`null` 显示 `—`，不能当 0。
**`reasons` 不动**：风险信息不塞 `reasons`（它是选股理由，语义不同），单独字段 + 前端单独 chip。

### 1.2 指标计算（一处定义，两处复用）

```
gain_h  = (sell_close(D+h) / buy_price - 1) * 100      h ∈ {1,3,5}
d1_gain 已由 backtest.py --backfill 写入归档（backtest.py:453-459）
d1_loss_prob      = count(gain_1 <  0)      / n * 100
d1_down7_prob     = count(gain_1 <= -7)     / n * 100     # 与铁律 -7% 止损同线
d1_limitdown_prob = count(gain_1 <= -9.8)   / n * 100     # 主板 10% 跌停（收盘近似）
worst5d           = min(gain_1, gain_3, gain_5)           # 三者都存在时取最小
```

- 跌停用 **-9.8** 而不是 -10：四舍五入与收盘价误差留 0.2 个点缓冲；ST/新股/停牌日不适用于本系统（已硬过滤，见 `run_all.py:200-206`）。
- 分母 `n` 只算**该持有期已回填**的样本；D+5 未到期的样本不进 `d5_loss_prob` 分母（与 `backtest.py:529` `filled` 口径一致），不允许「未到期按 0 算」。
- 样本内同一只票不同日期各算一条，不做去重（与 `export_weights` 一致，`backtest.py:640-644`）。

### 1.3 口径隔离（本 spec 最容易做错的地方）

| 策略 | 真实买入时点 | 回填/回测收益基准 | 允许使用的统计源 |
|---|---|---|---|
| s1 竞价追板 | D+1 竞价/开盘 | replay `ENTRY_KIND` = D+1 开盘（`backtest_history.py:80`、`INDEX.md:291`） | `risk_basis=d1_open`（replay60） |
| s5 2板接力 | D+1 开盘 | 同上 | `d1_open` |
| s8 / s9 / s10 | D+1 开盘 | 同上 | `d1_open` |
| s3 尾盘买入 | D+1 开盘（D0 收盘=封板涨停价，不可成交） | replay `ENTRY_KIND['s3']='open'`（2026-12-17 改）；归档 `buy_close = 归档日收盘` 是 `d0_close`，与真实入场不符 | `risk_basis=d1_open`（待 replay60 表覆盖；归档桶只观察） |
| s6 龙回头 | D0 收盘 | 同上（replay `ENTRY_KIND['s6']='close'`） | `d0_close`（archive 优先，不足回退 replay60） |
| s2 / s4 / s7 / s11 | 盘中/实时/影子 | 无收盘快照或样本不足 | 统一 `risk_src=none`、`risk_grade=unknown`；**不得用其他策略的桶顶替** |

> 归档口径与 replay 口径**不可换算、不可合并**：两者差一个交易日的入场价，D+1 收益在涨停/跌停边界上差异可达 10 个点。实现上以 `(strategy, phase, risk_basis)` 做桶键，`risk_basis` 不同拒绝合并；同一策略若两个源都有，按上表**只取一个**，另一个只在报告里并列展示，不进 JSON。
> **s6 是唯一 archive ↔ replay60 同口径的策略**：replay 只对 s5/s8/s9/s10 与 s1 用 D+1 开盘；s3 自 2026-12-17 起也改 D+1 开盘（D0 收盘价 100% 是涨停价、737 笔可成交 0 笔），只有 s6 明确是 D 收盘（`ENTRY_KIND`），与归档回填的 `buy_close` 同口径。s1/s3/s5/s8/s9/s10 的归档桶虽然也是 `d0_close`，但和真实入场 `d1_open` 不符，**只能观察、不得标注、不得覆盖**。
> **副作用**：可推送策略（s3/s7/s8）里已没有 `d0_close` 基准 → 策略级熔断当前**无候选**（诚实空转）；要恢复必须等 replay60 产出 `d1_open` 基准的统计表（§2.2 的 A 表）。

### 1.4 risk_grade 分档（v1 默认，可随 §4 方案切换）

| grade | 条件（同时满足） | 语义 |
|---|---|---|
| `high` | `d1_down7_prob ≥ 阈值H` **或** `d1_limitdown_prob ≥ 阈值LD`，且 `sample_n ≥ 30` | 历史上经常出现 -7% 以上回撤 |
| `mid` | `d1_loss_prob ≥ 55` 且未触发 high，且 `sample_n ≥ 30` | 亏钱概率偏高但尾部尚可 |
| `low` | `d1_loss_prob < 55` 且未触发 high，且 `sample_n ≥ 30` | 相对稳 |
| `unknown` | `sample_n < 30` 或 `risk_src=none`，或 `d1_down7_prob is null` | 样本不足，**不当作安全**；前端必须显式写「样本不足」 |

`阈值H / 阈值LD` 由 §4 的三套方案给出，默认写入 `RULES['T1风险']`，`assert_rules_ready()`（`run_all.py:138-151`）增加「三套阈值必须 保守≥中性≥宽松」的单调性断言。

---

## 2. 数据从哪来

### 2.1 两张统计表，各管一段

| 表 | 生成者 | 覆盖策略 | 样本量 | 用途 |
|---|---|---|---|---|
| A. 60 日 replay 表 | `backtest_history.py`（新增 `--export-risk`） | s1/s3/s5/s6/s8/s9/s10（`SUPPORTED` 7 个） | 60 日（s9 约 15 日，QS 池限制） | 冷启动就有样本；新策略上线前唯一的参照 |
| B. 归档增量表 | `backtest.py`（新增 `--risk`） | 全部 11 个（有归档就有）；口径固定 `d0_close`，只有 s6 与真实入场一致、可用于标注 | 每日 +1 天，D+5 到期才计入 | s6 的标注来源；其余策略只做观察（口径与入场不符） |

- 两张表**各自独立**落盘，最后合并成运行时文件 `strategy_t1_risk.json`；合并规则：同 `(strategy, phase, risk_basis)` 时 **B 覆盖 A**（真实线上优先），B 的 `sample_n < 30` 时回退 A 并在 `risk_src` 标 `replay60`。**跨 basis 永不合并**：s1/s5/s8/s9/s10 的归档桶（`d0_close`）不覆盖 replay 桶（`d1_open`），也不参与标注。
- 60 日表是一次性/按需刷新（`backtest_history.py` 缓存 `.cache/hist/`、`.cache/kline/`，见 `INDEX.md:287`），不每天跑；归档表每天增量。

### 2.2 落盘格式（新文件 `strategy_t1_risk.json`，入库）

与 `strategy_weights.json`（`backtest.py:667-672` 写法）同构，schema v1：

```json
{
  "schema": "t1_risk_v1",
  "generated_at": "2026-12-17 15:10:02",
  "asof": "20261217",
  "disclaimer": "历史频率统计，非预测；样本<30 不参与拦截",
  "sources": {"replay60": {"range": "20260915-20261216", "days": 60},
              "archive":  {"range": "2026-12-16-2026-12-17", "days": 2}},
  "strategies": {
    "s1": {
      "分歧期": {
        "risk_basis": "d1_open",
        "risk_src": "replay60",
        "sample_n": 52,
        "sample_range": "20260915-20261216",
        "d1_loss_prob": 55.8,
        "d1_down7_prob": 11.5,
        "d1_limitdown_prob": 1.9,
        "d3_loss_prob": 61.2,
        "d5_loss_prob": 58.0,
        "worst5d": -18.4
      }
    }
  }
}
```

- **示例数字仅示形态，不是实测值**，落地时必须由脚本生成，禁止手填。
- 文件缺失或 schema 不符 → `run_all.py` 打印 warning 并整体降级为 `unknown`，**不允许**用默认 0 或 50% 兜底（禁止静默兜底）。
- 文件入库（与 `strategy_weights.json` 一致），便于线上页面与本地复盘对同一份统计。

### 2.3 分桶

- 主桶：`(strategy_short, phase, risk_basis)`。`phase` 取归档 `sentiment.phase`，`phase_version != 'v2-fullmarket'` 的旧档进 `v1-未分桶`、**不参与**（与 `backtest.py:505-507`、`:633-635` 完全同口径）。
- phase 桶 `sample_n < 10` → 回退到「该策略全 phase 池」，并在 JSON 写 `risk_scope:"all"`；仍 `<10` → `unknown`。
- 影子 s11：可以统计（用来观察），但 `risk_grade=high` **不参与推送拦截**（它本来就不推送），也不进 `strategy_weights.json`（`export_weights` 已跳过 `SHADOW_KEYS`，`backtest.py:637`）。

### 2.4 每日增量更新

```
bash start.sh（full 模式，start.sh:74-103）
  run_all.py
  backtest.py --archive        # 新增当天候选
  backtest.py --backfill       # 回填 D+1/D+3/D+5（start.sh:82）
  backtest.py --stats
  backtest.py --risk           # 新增：重算 strategy_t1_risk.json（放在 --backfill 之后）
  backtest.py --weight
```

- **幂等全量重算，不做增量 diff**：读 `history/*.json`（排除 `_re`，`backtest.py:367`）全量重算。理由：当前归档 < 100 份 × 每份几十条，成本可忽略；增量合并的状态错一次会污染所有后续决策，收益不抵风险。
- **失败不覆盖**：无合格归档 / 回填样本为 0 时保留旧文件并打印原因（照抄 `export_weights` 的 `--weight` 语义，`backtest.py:663-666`）。
- `--all` 从四连变五连（`backtest.py:685` 注释与 `INDEX.md:248-251` 同步改），`--intraday` 整段跳过（不改，`start.sh:74` 的条件分支天然覆盖）。
- 统计表自带 `asof`；`run_all.py` 加载时若 `asof` 距今 > 5 个交易日，打 warning「统计过期」但继续用（不阻断出票，避免把数据问题变成停更）。

### 2.5 「统计结果不是预测」的落地写法

- JSON 顶层 `risk_meta.disclaimer` + 每个候选的 `sample_n/sample_range` 必须一起输出；只有概率没有 n 的一律视为无效数据。
- 前端文案固定用「历史 D+1 大跌频率」，**禁止**出现「下跌概率」「必跌」等预测措辞；页脚已有的 NFA 声明（`pages/index.html:116`）保留。
- 文档与报告里同口径：任何「降到 X%」的结论必须附 `n / 区间 / risk_basis`，否则不作为验收依据（lessons #56 的同类要求）。

---

## 3. 拦在哪一层

### 3.0 总顺序（`run_all.py` `run()`，行号现算）

```
3102       run()
3228-3233  strategy_vars（3228-3231）/ assert（3232）/ mapping（3233）
3234       weights = load_strategy_weights()
3235-3257  三层记忆截断/熔断（保持原样，权重逻辑不动）
3259-3262  冰点期清空（保持原样，仍清 11 个策略）
3266       [已落地] apply_t1_risk()：标注 + 个股级拦截，不删票（策略级熔断已停用）
3268-3278  控制台打印
3282      counts
3328-3351 写 JSON（含 t1_risk / t1_block / danger_stats）
3367      push_notify（个股级拦截在 3391-3394）
```

### 3.1 第一层：候选输出（只标注，不删票）

- 位置：`run_all.py:3266` 的 `apply_t1_risk()` 调用处（`strategy_vars` 在 3228-3232、`mapping` 在 3233；权重截断 `3235-3257`、`load_strategy_weights()` `3234` 都在它之前），新增 `annotate_t1_risk(strategy_vars, sent.get('phase'), risk_table)`。**已落地版本**是 `apply_t1_risk()`（定义 `:2896`，调用 `:3266`），落在冰点清空之后。
- 行为：给**每一条**候选写 §1.1 的全部字段；**不删除、不截断**任何候选。
- 理由：删票会同时污染回测样本与观察名单；s11 是影子策略，删了就没有观察数据。
- JSON：字段直接挂在候选上（与 `score` 同级），`risk_meta` 放顶层：`{asof, threshold_scheme, threshold_h, blocked_count, blocked_by_strategy, disclaimer}`。
- 实现要点：`annotate` 必须纯函数（不改输入表），便于 `backtest_history.py` 的模拟复用同一份代码。

### 3.2 第二层：排序（风险做次级键，不改各策略主排序）

- 位置：`run_all.py:3266` 之后、`print_strategy()` 之前（**尚未实现**；注意权重截断 `3235-3257` 早于标注，要按本条实现需把截断逻辑后移），一次稳定排序：
  `lst.sort(key=lambda r: RISK_RANK[r['risk_grade']])`，`RISK_RANK = {low:0, mid:1, unknown:2, high:3}`。
- 稳定排序 + 低阶键 = 同 grade 内保持各策略原有顺序（`s1` score 排序 `run_all.py:2334`、`s3` `2304`、`s5` seal_min `2329`、`s7` `411`、`s8` `550`、`s10` `759`、`s11` `981`、`s9` `weak_turn.py:174`），**不要在各 scan 函数里重复插风险逻辑**（11 处重复必然漂）。
- 效果：高风险沉底，权重截断（`2729-2734` 只留 top1/top2）优先保留低风险票——这一层对实盘影响最大，但不需要新阈值。
- 回滚：删掉这一行 sort 即可，JSON 不变。

### 3.3 第三层：推送（唯一硬拦截）

- 位置：`run_all.py:3367` `push_notify()`，拦截点 `3391-3394` 的循环内（**已落地**：`t1_danger` 剔除 + 策略级熔断停推）：

```python
for short in CANON_SHORTS:
    if not BY_SHORT[short].get('push'):   # 原逻辑: push=true 才推 (2026-12-17 起 = s3/s8; s1/s5/s7/s9/s10 已停推)
        continue
    arr = out.get(key, [])
    kept = [x for x in arr if not blocked(x, rules)]      # 新增
    if not kept and arr:
        lines.append(f"**{label}** 全部 {len(arr)} 只被 T+1 风险闸门拦截（D+1 ≤-7% 频率 ≥{H}%，n≥30）")
        continue
    ... 原 top3 文案 ...
```

- `blocked(x) := x['sample_n'] >= 30 and x['d1_down7_prob'] is not None and x['d1_down7_prob'] >= H`，**`unknown` 永不拦截**（无样本不是高危，宁可放行也不误伤）。
- 阈值方案未启用时（§4 的 P0 阶段）`H = None` → `blocked` 恒 False，推送行为与今天完全一致。
- 只在推送层拦、不在 JSON 层删：看板仍能看到被拦票并带红色标注，方便验证闸门是否误杀；推送是唯一「用户会直接照着买」的出口，所以硬拦放在这里。
- 回滚：`H=None` 即恢复，无需改代码。

### 3.4 第四层：前端标注

| 位置 | 改动 | 注意 |
|---|---|---|
| `pages/index.html:312-360` `renderRow()` | 候选行加一个 chip：`high` 红「D+1≤-7% 11.5%(n=52)」；`mid` 黄「亏损 60%」；`unknown` 灰「样本不足」；`null` 显示 `—` | 用 `asNum()` 判空（`:379`），不拼 `undefined%` |
| `pages/index.html:163-175` `STRATS` | **只加展示字段/图例，不改 key、不新增条目** | `check_registry()`（`run_all.py:3515`）与 `start.sh:161-184` 用正则解析 `STRATS`，新增非策略条目会直接失配（lessons #62） |
| `pages/index.html:381-400` `renderAll()` | 卡片标题旁汇总「本卡 3 只中 1 只样本不足」 | 不要自动折叠/隐藏高风险票，避免用户以为没推荐 |
| `pages/index.html:11-123` CSS | 新增 `.risk-high/.risk-mid/.risk-unknown` 三个标签样式 | 与现有 `.tag` 一致，不引框架 |
| `pages/index.html:558` / ：771 `renderT1Risk()` | s7 前端 JSONP 自算（原 `fetchLive7()`）已按 P0-3 删除：s7 名单只来自后端 `s7_charge_alert`，**与其它策略同源带风险字段** | 后端 s7 快照没有 T+1 样本时仍显示「样本不足」，不能默认「低风险」 |
| `pages/index.html:146` 冰点提示 | 冰点期本来就清空，无需改；但风险图例要在空态也可见 | 避免「空表=无风险」的误读 |

### 3.5 计数与可观测

- `risk_meta.blocked_count / blocked_by_strategy` 写进 JSON（`out` 构造处 `run_all.py:3328-3351`，已落地字段为 `t1_risk` / `t1_block`），并在控制台打印一行 `🛡️ T+1 风险闸门: 拦截 N 只（s8 2 / s10 1）`。
- `counts`（`run_all.py:3282`）统计的是**拦截前**的候选数，保持与看板卡片一致；推送条数与 `counts` 的差额由 `risk_meta` 解释，避免「页面 8 只、推送 5 只」被当成 bug。

---

## 4. 阈值怎么定

### 4.1 三套方案（写进 `RULES['T1风险']`，三套均未启用；原 25%/10% 默认已于 2026-12-17 停用）

| 方案 | `H`（d1_down7_prob 拦截线） | `LD`（跌停线） | 附加条件 | 预期影响（**估算，待数据校准**） |
|---|---|---|---|---|
| 保守 | **8%** | **2%** | `n≥30`；`high` 另需 `d1_loss_prob≥55` | 预计拦掉推送候选 25–40%；漏放率最低，可能误杀 s3/s9 这类高胜率策略的强势票 |
| 中性 | **12%** | **3%** | `n≥30` | 预计拦 10–20%；推荐作为默认候选 |
| 宽松 | **18%** | **5%** | `n≥30`，且**只标注不拦**（推送仅降序） | 拦截 0 只，纯提示；等同「加字段不改行为」 |

- 三套都要求 `sample_n ≥ 30`；`n<30` 一律 `unknown`、不拦截。这个下限与回测报告「n<10 只给胜率不给盈亏比」（`backtest_history.py:1129`）同源，30 是统计稳定性的工程折中。
- 阈值不是拍脑袋：`H` 的锚点是「铁律 -7% 止损」——超过 1/8 的样本会击穿止损线，就不该在推送里出现；`LD` 锚点是跌停，2–5% 已属尾部。**具体数字必须用 §5 的基线数据回填后再定稿**。

### 4.2 选择流程（数据出来再二选一）

1. 先跑出基线：`d1_down7_prob` 的全策略分布（中位数/75 分位/最大值）。若最大值 < 8%，三套方案等价，直接选**中性**（避免为不存在的风险加复杂度）。
2. 若 75 分位 ≥ 12%：默认选**中性**；若「被拦样本里实际 -7% 占比」< 60%（误杀多），降到**宽松**。
3. 若出现「未拦截但 D+1 跌停」的样本（漏放），且漏放数 ≥ 3：升到**保守**。
4. 每次切换只改 `RULES['T1风险']['scheme']` 一个键，改完必须留一份对照报告（§5.3）。

### 4.3 参数落点

- `RULES` 已存在 `'T1风险'`（`run_all.py:43` 起），运行时读成 `T1_RULES`（`run_all.py:106-113`）；**2026-12-17 起策略级熔断停用**（`策略熔断='disabled'`，25/10 进 `未启用`），现行生效的只有个股级 `t1_danger`；上表三套候选阈值仍作为后续分档参数，未启用。
- `assert_rules_ready()`（`run_all.py:168-181`）加断言：`conservative.H <= neutral.H <= loose.H`、`LD` 同序、`min_samples >= 10`。
- 阈值是业务规则，改动要走评审并同步 §8 清单；**不要**在 `push_notify` 里写死数字。

---

## 5. 回测怎么验证

### 5.1 指标（同区间、同候选集，只变闸门）

| 指标 | 定义 | 方向 |
|---|---|---|
| **D+1 大亏率**（主指标） | 推送候选里 `d1_gain ≤ -7` 的比例 | 必须下降 |
| D+1 跌停率 | `d1_gain ≤ -9.8` 的比例 | 必须下降 |
| 拦截精确率 | 被拦候选中实际 `≤-7%` 的占比 | 越高越好（< 50% 说明误杀） |
| 漏放率 | 未被拦但 `≤-7%` 的数量 / 全部 `≤-7%` 数量 | 越低越好 |
| 覆盖率 | 被拦数 / 推送候选数 | 观察，不设硬指标 |
| D+1 胜率 / 盈亏比 | 沿用现有口径（`backtest_history.py:1118-1134`） | 不允许显著变差 |
| 推送条数 | 每日推送候选数 | 掉太多要复核 |
| worst5d 分位 | 拦截前后 p10/p50 | 观察尾部 |

### 5.2 实验设计（防未来函数）

- **walk-forward，不是全样本回看**：第 D 日用的统计表只能来自 **信号日 < D** 且 **D+5 已到期** 的样本；实现上在 `backtest_history.py` 里按日推进，先建表再判当日候选。
- 对照组：同一区间、同一候选集，`scheme=off`（今天的行为）。
- 区间：60 日 replay 全区间；分两段（前 30 日建表 / 后 30 日评估），再反向跑一次，避免单段偶然。
- 分层：按 `phase` 与 `strategy` 分别出表——闸门在冰点期的候选本来就清零，混在一起会稀释结论。
- 样本不足：被拦样本 < 30 时只出观察值，不下「有效」结论（与 `min_samples` 一致）。

### 5.3 产物与命令

```bash
# 1) 导出 60 日风险表（新增）
python3 backtest_history.py --start 20260915 --end 20261216 --source ths --export-risk
#    → backtest_out/t1_risk_60d.json（gitignore，backtest_out/*.json 不入库）

# 2) 模拟闸门（新增，walk-forward，A/B 同区间）
python3 backtest_history.py --start 20260915 --end 20261216 --source ths \
        --risk-gate-sim conservative,neutral,loose
#    → backtest_out/risk_gate_sim_20260915_20261216.md（入库，作为验收证据）

# 3) 归档侧增量表 + 回归
python3 backtest.py --risk && python3 -m pytest -q

# 4) 端到端
bash start.sh && python3 tools/validate_result.py
```

### 5.4 通过标准（写进 PR 描述，缺一不算过）

1. 主指标：三种方案各自的 D+1 大亏率对比 `off` 基线，**保守/中性至少一套下降 ≥ 30% 相对值**，且绝对大亏率 ≤ 5%。
2. 误杀可控：被选中方案的拦截精确率 ≥ 60%，且 D+1 胜率相对基线下降 ≤ 3 个百分点。
3. 不破坏现有闸门：`bash start.sh` exit 0、`tools/validate_result.py` exit 0、`pytest` 全绿、`run_all.py --check-registry` 14/14。
4. 可复现：报告里每个数字带 `n / 区间 / risk_basis`。

---

## 6. 对 12 环 checklist 的影响

### 6.1 现有 12 环（`HANDOFF.md` §11.3，实为 13 个落点）之外，新增 5 环

| 环 | 位置 | 新策略上线必须做什么 |
|---|---|---|
| 14 | `backtest.py:270-283` 归档精简白名单 | 把 `risk_grade/d1_down7_prob/d1_loss_prob/sample_n/risk_src/risk_basis` 加入归档；**不加就会被 slim 丢掉**，事后无法复盘闸门是否误杀 |
| 15 | `backtest.py:615-672` / `--risk` | 新策略自动进桶（按 `STRATEGY_KEYS` 遍历）；确认 `SHADOW_KEYS` 的处理符合影子语义 |
| 16 | `run_all.py:2916` 标注（`row['risk'] = compute_strategy_t1_risk(...)`）+ `2872` 加载（`load_archive_t1_stats()`） | 新策略的 `risk_basis` 必须显式声明（`d0_close` / `d1_open`），不允许默认 |
| 17 | `tools/validate_result.py:88-112` | 新增字段类型校验：概率为 `number|null` 且 0–100、`risk_grade` 枚举、`sample_n` 为 int；只报第一处错误 |
| 18 | `pages/index.html:190` + `:121` | 新卡片必须渲染 `unknown` 态；`STRATS` 只加 key 不改结构 |

### 6.2 新策略上线的最小闭环（17 环版）

`RULES` → `scan_*` → `run()` 调用 → `print_strategy` → `counts` → JSON → `backtest.py` 注册表 → `start.sh` 摘要 → `INDEX.md` → `PROMPT.md` → `index.html STRATS` → `server.py` 数据源 → `assert_rules_ready` → **归档白名单** → **`--risk` 分桶** → **`run()` 标注/`risk_basis`** → **`validate_result` 类型** → **前端 unknown 态**。

> 验收：新策略首日 `risk_grade` 必须是 `unknown`（无样本），前端显示「样本不足」，**不得**借用同 phase 其他策略的概率。

---

## 7. 实施步骤（小步、每步可回滚、每步有验收命令）

| 步 | 内容 | 验收命令 | 回滚 |
|---|---|---|---|
| P0 | 只加字段：`--risk` 生成表 + `run_all.py` 标注 + 前端 chip；`scheme='off'` | `python3 backtest.py --risk && python3 run_all.py && python3 tools/validate_result.py && python3 -m pytest -q` | 删 `strategy_t1_risk.json`、`annotate` 调用、前端 chip（JSON 其它字段不变） |
| P1 | 排序（§3.2） | 同上 + 看板人工比对排序 | 删一行 `sort` |
| P2 | 推送硬拦，先 `loose`（只记录不拦）跑 5 个交易日 | `bash start.sh`；`curl -s localhost:5055/api/dashboard \| grep risk_meta` | `scheme='off'` |
| P3 | 按 §5 出对照报告，二选一（中性/保守） | `backtest_history.py --risk-gate-sim ...` 报告 | `scheme='off'` |
| P4 | 文档同步（§8）+ lessons 追加 | `python3 tools/check_doc_numbers.py` | 回滚文档 commit |

**前置验收手段**（先补再动业务逻辑）：`bash start.sh` 的 5 道闸门、`curl /api/dashboard` 的 `phase`、`backtest.py --all` 五连跑通。这些今天都可用，不需要新增基础设施。

---

## 8. 过期文档同步清单（本次 spec 落地时必须一起改）

| 文件 | 位置 | 改什么 |
|---|---|---|
| `INDEX.md` | 93 起（11 策略速查表） | 每个策略行补「T+1 风险」列或脚注；s11 行注明「只标注不拦截」 |
| `INDEX.md` | 260-263（回测闭环） | `--all` 四连 → 五连（含 `--risk`）；补 `strategy_t1_risk.json` 一行 |
| `INDEX.md` | 65 起（文件清单） | 新增 `strategy_t1_risk.json` 行（大小以 `stat` 现算） |
| `agents/PROMPT.md` | 策略速查 + 启动流程 | 推送前硬拦语义；`unknown` 不等于安全 |
| `HANDOFF.md` | §4.5 JSON 契约、§6 策略表、§10.2 闸门、§11.3 12 环 | 新字段、新 CLI、17 环 |
| `docs/文档漂移台账.md` | 表格 | 新增「风险字段缺失」条目，修掉后追加已修标记 |
| `memory/lessons.md` | 末尾 | 新增一条：统计口径两套不可混桶（`d0_close` vs `d1_open`） |
| `strategy_manifest.json` | 各策略 `front.tip` | 可选：卡片提示补一句「按历史 D+1 大跌频率标注」 |
| `tests/README.md` | 覆盖表 | 新增风险字段/闸门用例 |

---

## 9. 未决问题（需业务拍板，不阻塞 P0）

1. `H`/`LD` 最终取值（§4.2 的选择规则已给，但样本要等 10–20 个交易日归档）。
2. 是否允许「推送全被拦」时改发一条空结果通知——当前方案是发「全部被拦」文案，silent skip 会让用户以为系统没跑。
3. s2/s4/s7 永久 `unknown` 是否可接受；若不可接受，需要先给这三类盘中策略建收盘快照（属于新功能，不在本 spec 范围）。
4. 冰点期清空与风险闸门的先后：当前设计是「先标注/排序/推送拦截，最后冰点清零」，冰点期推送本来就不发策略（`strategies_on=False` 时 `push_notify` 仍会推空数组），落地时确认冰点期是否连「全部被拦」提示都不发。

---

## 10. 实施记录（2026-12-17 已落地，用户拍板口径）

> 本节是**已实现的事实**，优先于 §1–§9 的设计稿。代码：`run_all.py` 的 `RULES['T1风险']`、`t1_stock_flags()`、`load_archive_t1_stats()`、`compute_strategy_t1_risk()`、`apply_t1_risk()`、`build_s3_preview()`；前端 `renderT1Risk()` / `renderS3Preview()`。

### 10.1 现行阈值（`RULES['T1风险']`，v2 2026-12-17）

| 层级 | 条件 | 动作 |
|---|---|---|
| 个股级 | `距MA20 > 15%` **且**（龙虎榜净卖 **或** `换手 > 15%`） | `t1_danger=true`，**不推送**；页面标红「高危·出货嫌疑」，就近标口径：60 日回放 `20260915-20261216`、`n=196`（去重）/`236`（候选行）、s3/s1/s5/s8/s9/s10 按 D+1 开盘、s6 按 D0 收盘买入 → **D+5 中位 -7.23%、D+1 跌停率 8.5%** |
| 策略级 | 原 `P(D+1≤-7%) ≥ 25%` 或 `P(跌停) ≥ 10%`（`n≥30`） | **已停用**（2026-12-17）：归档桶 `n=0`，阈值永远不可达 → 由个股级闸门替代；25/10 进 `disabled_thresholds` 留档 |
| 样本不足 | `n < 30` 或基准不可比 | `risk_grade=unknown`：**不拦**、页面写「样本不足」，不当 0 |

### 10.2 为什么不采用 18%/5%、8%/2%，以及 25%/10% 为什么也停用

- 18%/5%、8%/2% 实测**精确率 11.9%**：被拦候选里只有约 1/8 在 D+1 真的跌破 -7%，其余是误杀；**误杀 88%**。两套直接进 `disabled_thresholds`（`RULES['T1风险']['未启用']`，`assert_rules_ready()` 断言必须保留）。
- 25%/10% 是 PR #25 落地的「极宽松熔断」，但它的前提是「某策略该 phase 已回填样本 `n≥30`」。事实是：`history/` 只有 2 份合格归档（2026-12-16/17），`d1_gain` 从未成功回填（`backtest.py --backfill` 要求归档 ≥5 天），且归档基准 D0 收盘只对 s6 可比（s3 已改 D+1 开盘） → 每个桶 `n=0`。**降阈值百分比解决不了 `n=0`**，所以 2026-12-17 起策略级熔断停用，T+1 拦截只走个股级闸门（§10.7 有 60 日回放样本支撑）。`circuit` 字段保留为空 list 以维持 JSON 契约，页面横幅明示「策略级熔断已停用」。

### 10.3 统计口径（与 §2.2 的偏离，务必看清）

- **不新增 `strategy_t1_risk.json`、不改 `backtest.py`**：`run_all.py` 启动时扫 `history/*.json`（排除 `_re` 备份）里已回填的 `d1_gain`，按 `(策略, phase)` 聚合出 `sample_n / d1_loss_prob / d1_down7_prob / d1_limitdown_prob / worst5d / sample_range`。
- **归档基准 = 归档日 D0 收盘**（`backtest.py --archive/--backfill` 口径），因此只有真实入场也是 D0 收盘的 **s6** 可展示概率；s1/s3/s5/s8/s9/s10（真实入场 D+1 开盘）与 s2/s4/s7/s11（无收盘快照）一律 `unknown`，`risk_note` 写明「基准不可比」，**不混桶**（§1.3 的纪律）。
- 当前 `history/` 只有 2 份合格归档（2026-12-16/17），**全部没有 `d1_gain`**（2026-12-17 未满 5 天、从未成功回填），所以线上全部 `unknown`、策略级熔断 `n=0`——这是诚实状态；等 `backtest.py --backfill` 跑出样本后才可能展示概率，不需要也不允许手填概率。
- `assert_rules_ready()` 锁定个股 15%/15%、`策略熔断='disabled'`、最小样本 30、个股级复算常数（n=196/236、D+5 中位 -7.23%、D+1 跌停率 8.5%），并断言未启用的 18/8/25 阈值仍在档。

### 10.4 JSON 契约与前端

- 顶层 `t1_risk`：`version/asof/phase/thresholds/disabled_thresholds/by_strategy/circuit/circuit_status/danger_stats{range,n_unique,n_rows,d1_loss,d3_loss,d5_loss,d5_median,d1_limitdown,basis,source,command}/stocks{total,checked,unknown,danger,danger_codes}`。
- 每条候选：`ma20/ma20_dev/turnover/lhb_net/t1_danger/t1_flags(list)/t1_status` + `risk`（策略概率只展示与 `risk_grade/risk_note/circuit_status`）。
- 前端 `dangerStatsText()` 必须同时渲染「样本区间 + n(去重/候选行) + 买入价口径」；`danger_stats` 缺失时退回「口径见 T+1 风险闸门」，**不许只裸报一个百分比**。数字统一走 `asNum()` 判空，`null` 不当 0。
- `tools/validate_result.py` 校验 `t1_danger` 为 bool、`risk` 为 dict、`t1_risk.circuit` 为 list、`danger_stats` 的 n 为 int 且两个数字为 number。
- 推送：`push_notify` 只跳过 `t1_danger` 行；`circuit` 字段保留但恒为空（策略级熔断已停用）。

### 10.5 s3 尾盘时间窗（随本闸门同 PR 落地）

- `build_s3_preview()`：14:35~15:05 用**实时价**跑 s3 门槛并确认仍封板，输出挂单区间 `price×0.998 ~ price×1.002`（允许 15:00 前下单）；15:05 之后从**上一份 `run_all_result.json`** 继承预判名单，与确认版算 `added/removed/changed/same`。
- 预判版**只写 JSON 字段 `s3_preview_1445`**：不写 `history/`、不进回测（归档只读 manifest 的 11 个策略键）；冰点期 `status=blocked` 不出预判。
- 页面：s3 卡片底部同时显示 14:45 预判表（现价/涨幅/挂单区间/换手/评分/封板）与 15:05 差异（新增/落空/变化/一致）。

### 10.6 待办（不阻塞本次）

1. `backtest.py --backfill` 首次成功回填后，复核 s3 的 `sample_n`（策略级熔断已停用，只影响页面展示）。
2. 若未来要做策略级熔断，必须先解决「归档基准 vs 真实入场」与「每桶 n≥30」两件事，属 §2.2 的独立文件方案，另开任务；在此之前不得把 25/10 重新打开。
3. 用户提到的 `docs/T1闸门-洗盘与出货反推-20261217.md` 在仓库中不存在，已记入 `docs/文档漂移台账.md`；个股级数字已由 §10.7 的实测复算替代（-8.8% / 11.1% 作废）。

### 10.7 个股级闸门的数据依据与复算（2026-12-17）

**结论（页面/JSON 同源，`RULES['T1风险']['个股高危样本']`）**

| 口径 | 样本 | 结果 |
|---|---|---|
| D+5 中位（去重） | `n=196`（同日同代码跨策略只计一次；D+5 已到期 `n=178`） | **-7.23%** |
| D+1 跌停率（候选行） | `n=236`（同票出现在两张卡 = 两次独立推送） | **8.5%**（20/236） |
| D+1 / D+3 / D+5 亏损率（去重） | `n=196 / 188 / 178` | **48.5% / 62.2% / 65.2%** |
| D+1 / D+3 / D+5 ≤-7% 比例（去重） | 同上 | 17.9% / 43.6% / 50.6% |

- **样本区间**：`20260915-20261216`（60 日回放，数据源 ths）。
- **形态**：距 MA20 > 15% 且（换手 > 15% 或 龙虎榜净卖）；换手优先用同花顺涨停池 `turnover_rate`，池外票用新浪日 K `volume / 流通股本` 近似（单位入口归一为 %）。
- **买入价口径**：s1/s3/s5/s8/s9/s10 = D+1 开盘，s6 = D0 收盘（与 `backtest_history.ENTRY_KIND` 一致；s3 的 D0 收盘是封板涨停价，不可成交）；卖出价 = D+1/D+3/D+5 收盘。**不许按涨停价成交**。
- **复算命令**（需要网络，首次拉 800+ 只日 K 约 2~4 分钟，缓存 `.cache/`）：

```bash
python3 tools/t1_danger_stats.py --start 20260915 --end 20261216 --check
# 输出：样本 候选行 236 / 去重 196；D+5 中位 -7.23%；候选行 D+1 跌停率 8.5%
# --check 与 RULES['T1风险']['个股高危样本'] 不一致时 exit 1
```

- **出处**：`backtest_out/hb_20260915_20261216.md`（回放出票）+ 新浪日 K（`money.finance.sina.com.cn`）+ 同花顺 `limit_up_pool`（换手）+ 东财 `RPT_DAILYBILLBOARD_DETAILSNEW`（龙虎榜净买）。
- **口径限制**：流通股本用复算当日新浪快照，若期间送转/增发，重跑会有小幅漂移；漂移 > 0.05pp 时先核对股本变动，再决定是否更新常数，**不许直接手改页面数字**。
