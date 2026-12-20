# 验收报告 — entry_plan 输出契约 v1（2026-12-20）

> **验收方**：回归测试工程师（独立验收，不写业务代码、不改产品逻辑）
> **被测契约**：`/trae/shared/agv2_9b1ff27f7036034c8ffda379a7811c29eba68ecc/entry-plan-contract/0001-entry-plan-contract-v1.patch`（commit `4026eb4`，新增 `docs/输出契约-持有与预期收益-v1.md`，设计稿、未实现）
> **交付物**：[tests/test_entry_plan_contract.py](../tests/test_entry_plan_contract.py)（43 例，今晚 28 passed / 15 skipped）
> **事实源**：代码 > INDEX.md > HANDOFF.md > PROMPT.md > lessons 旧条目；本报告所有结论均现跑得出，未引用开发/量化结论。

---

## 1. 本轮定位：先锁契约，不等代码

代码未落地（`entry_plan` 0/34），因此本轮**不做功能验收**，只做三件事：

1. 把契约条款逐条翻译成可执行断言（校验器 + 夹具自检）；
2. 用线上 34 条真实候选反向自检校验器，确认实现落地后不会「误杀合规实现」；
3. 跑现有闸门取基线，标出契约本身还缺定义的部分。

「通过」的判定标准：用例跑绿 + 线上 JSON 满足契约。现在线上 JSON 没有 `entry_plan`，所以功能项一律记**不通过（未实现）**，不给「看起来没问题」的模糊结论。

---

## 2. 基线（2026-12-20 现跑，非引用）

| # | 命令 | 结果 | 判定 |
|---|---|---|---|
| 1 | `python3 -m pytest -q` | **1 failed / 439 passed / 20 skipped**；唯一失败 `tests/test_start_gates.py:41`（`run_all_result.json` date=`20261218` ≠ 今天 `20261220`，陈旧快照） | 通过但有保留（见 §5-R1） |
| 2 | `BANBAN_SKIP_FRESHNESS=1 python3 -m pytest -q`（CI 同参，`.github/workflows/tests.yml:12`） | **439 passed / 21 skipped / 4 subtests passed，0 failed** | 通过 |
| 3 | `python3 tools/validate_result.py --file run_all_result.json` | `✅ 11 策略 / 34 条候选 / hot_boards 存在`，exit 0 | 通过 |
| 4 | `python3 tools/check_doc_numbers.py` | `✅ 文档数字一致：共比对 71 处`，exit 0 | 通过 |
| 5 | `python3 -m pytest tests/test_entry_plan_contract.py -q` | **28 passed / 15 skipped** | 用例就绪 |
| 6 | `python3 -m pytest -q`（新增文件前） | 411 passed / 5 skipped → 新增后 439 passed（+28），skip 5→20（+15） | 无回归 |

> 说明：CI 用 `BANBAN_SKIP_FRESHNESS=1` 关掉日期新鲜度语义（历史快照不可能是当天），所以 #1 的单条失败不阻塞 Actions；本地不关，是闸门本意，**未放宽断言**。

---

## 3. 覆盖矩阵（用户清单 → 用例）

| # | 验收项 | 契约依据（patch 行） | 用例 / 校验函数 | 当前状态 |
|---|---|---|---|---|
| 1 | **price 来源与空值** | L143-165 §3.1 | `test_price_source_and_null`、`test_price_source_priority`、`test_price_null_must_not_fill_zero` / `check_price` | 不通过（未实现） |
| 2 | **entry_plan 六字段** | L488-608 §5.2 | `test_six_fields_present` / `check_plan_keys` | 不通过（未实现） |
| 3 | 持有天数区间 | L166-192 §3.2 | `test_hold_days_window`、`test_hold_days_order_and_window`、`test_out_of_scope_hold_days_null` / `check_hold_days` | 不通过（未实现） |
| 4 | 止盈 / 止损 | L194-217 §3.3 | `test_take_profit_stop_loss`、`test_tp_sl_formula` / `check_take_profit_stop_loss` | 不通过（未实现） |
| 5 | 收益分布 | L219-320 §3.4 | `test_expected_return_distribution`、`test_distribution_order` / `check_expected_return` | 不通过（未实现） |
| 6 | 置信度 | L322-359 §3.5 | `test_confidence`、`test_confidence_cap_insufficient`、`test_confidence_level_band`、`test_confidence_note_wording` / `check_confidence` | 不通过（未实现） |
| 7 | 理由 ≥6 且分 support/risk | L361-399 §3.6 | `test_buy_reasons_and_support_count`、`test_buy_reasons_count_and_strength`、`test_support_count_mismatch` / `check_buy_reasons` | 不通过（未实现） |
| 8 | **位置分位与距前高** | L376 §3.6 #4（仅槽位，无独立字段） | `test_price_position_percentile_and_prior_high`、`test_price_position_slot_required`、`test_price_position_block_range` / `check_price_position` | 不通过（未实现）；契约有缺口 G1 |
| 9 | **行业位置与是否龙头** | L401-435 §3.7 | `test_industry_position_and_leader`、`test_industry_core_requires_leader`、`test_industry_isolated_and_unknown` / `check_industry` | 不通过（未实现） |
| 10 | **未来空间** | L207-208 §3.3、L245-247 §3.4 | `test_future_upside_uses_p90_not_limit_up` | 不通过（未实现）；契约有缺口 G2 |
| 11 | **n<30 标样本不足** | L439-454 §4 | `test_sample_insufficient_label`、`test_n_lt_30_must_mark_insufficient`、`test_n_lt_30_bans_prediction_words` | 不通过（未实现） |
| 12 | **reasons 等字段类型契约** | L610-620 §5.3 + lessons #56 | `LiveFieldTypeContractTest` / `check_candidate_types` | **通过** |
| 13 | `entry_plan` 不占用 s11 的 `plan` | L33-35、L488 §5.2 | `test_entry_plan_does_not_overwrite_s11_plan` | 通过但有保留（当前无 s11 候选，无实数据可证） |
| 14 | `plan_meta` 顶层单份 | L460-486 §5.1 | `test_plan_meta` / `check_plan_meta` | 不通过（未实现） |
| 15 | entry_plan 覆盖全部候选 | L766-776 §7.4 | `test_all_candidates_have_entry_plan` | 不通过（未实现） |

**证据（同一份现跑数据）**：

```bash
$ python3 -c "..."   # 探针，完整命令见 §6
candidates 34 / has_entry_plan 0 / has_plan 0 / has_price_key 0 / plan_meta False
reasons_types ['list'] / risk_types ['dict'] / score_types ['int']
```

首个候选见 [run_all_result.json:1445-1475](../run_all_result.json#L1445-L1475)（`s1_chase_next_day` 的 `001317`）：有 `reasons/score/r20/r60/ma20_dev/t1_*`，**没有 `price`，也没有 `entry_plan`**——这正是契约 §1.3 自认的两个缺口。

第 12 项「通过」的依据：34/34 候选 `reasons` 全为 `list`、`risk` 全为 `dict`、`score` 全为 `int`，与契约 §5.3 声明一致；用例把该类型契约锁死，后续任何策略把 `reasons` 写成字符串都会失败（lessons #56）。

---

## 4. 契约缺口（未擅自补规则，等裁决）

| 编号 | 缺口 | 影响 | 本用例的临时口径 |
|---|---|---|---|
| G1 | **「距前高」无字段/无公式**：契约只在 §3.6 #4 给了 `距MA20/20日/60日`，没有 20/60 日最高价、分位（`pos60=(close-min60)/(max60-min60)`，该公式仅存在于 [SPEC-今日榜单-妖股Top5-Top6.md:392-395](SPEC-今日榜单-妖股Top5-Top6.md#L392-L395) 的妖股榜，不属本契约） | 用户要的「位置分位与距前高」无法严格验收 | 强制 `buy_reasons` 必含 `price_position` 槽位（source 含 `ma20_dev` 且含 `r20`/`r60`，文案含「距MA20」，原始值缺失必须 `neutral`+「数据缺失」）；若实现新增 `entry_plan.price_position`，则 `pos20/pos60 ∈ [0,100]`、`dist_to_high*_pct ≤ 0` |
| G2 | **「未来空间」无定义**：契约无独立字段 | 同上 | 按 §3.4 P90 上尾 + §3.3 `tp2=+5%` 表达；断言 `p90 ≥ median`、`tp2 < ref×1.10`（禁止拿涨停价当止盈/目标价） |
| G3 | **9 槽位 vs ≥6**：§3.6 写「长度恒为 9」，§11.3-4 只要求 `>=6` | 口径不一致 | 取 `6 ≤ len ≤ 9`，`id ⊆ {strategy,board,volume,price_position,industry,liquidity,capital,compliance,risk_gate}` |
| G4 | **`no_calibration` 未进 §4 封顶表**：§7.4 新增该状态，§4 只列 ok/insufficient/no_sample/no_backtest/out_of_scope | 校准文件缺失时置信度上限无依据 | 只套用 §4 明列的四条封顶（0.40/0.20/0.50/0.30），不推断 `no_calibration` 上限 |
| G5 | **`price` 落点未定**：§3.1 优先级 1 是「候选自身 `price`」，但 §1.1 承认 0/34 | 止盈止损第一版全 `null` | 有 `price` 时强制 `entry_price_ref == price` 且 `entry_price_source="row.price"`；无 `price` 时全 `null` + `missing_price`，**不许写 0** |
| G6 | **二板族 `partial` 依赖 `second_board:*` cohort**：§3.4 要求 `second_board_unverified/expand` 不得标 `exact` | 无 cohort 数据时只能走 `insufficient` | 只禁止 `exact`；`partial/insufficient/none` 均可，不硬凑 |

> 这 6 条不影响用例可执行性，但会让实现「按现在的契约做出来」仍然只能判「通过但有保留」。建议架构师在实现前补 G1/G2/G4，或在契约里显式写「本轮不做」。

---

## 5. 逐项保留意见（不通过的复现）

### R1. 本地日期闸门失败（非本次改动引入）

```bash
python3 -m pytest tests/test_start_gates.py -q
# FAILED tests/test_start_gates.py::StartGateTest::test_result_json_date_is_today
# '20261218' != '20261220'（断言在 tests/test_start_gates.py:41）
```

原因：`run_all_result.json` 是 12-18 的旧快照，今天 12-20 未跑 `bash start.sh`（周末，非交易日）。**未改断言绕过**。CI 设 `BANBAN_SKIP_FRESHNESS=1`，该条不阻塞合并。

### R2. 第 13 项无法实数据验证

`run_all_result.json` 当前 `has_plan 0`（s11 名单为空），所以「`entry_plan` 不覆盖 s11 `plan`」只能靠用例在落地后生效，现在无法给出线上证据。实现时应保证 s11 的 `plan` 仍保留 `ladder_version/levels/stops/size_pct`（对照 [tests/test_s11_shadow.py:73-84](../tests/test_s11_shadow.py#L73-L84)）。

### R3. 浏览器实看：未执行（阻塞于实现）

线上 https://37q43okmd7zywz20dm3.traesite.cn/ 部署的是无 `entry_plan` 的旧版本，没有可核对的新 UI。等实现合并 + 部署后按 §6 第 6 步执行；本轮**不给前端结论**，也不拿旧页面冒充通过。

---

## 6. 复现命令（全部在仓库根目录）

```bash
cd /workspace/banban-system-rdgw1bv1

# 1) 契约用例（现在：28 passed / 15 skipped）
python3 -m pytest tests/test_entry_plan_contract.py -q

# 2) 全量（本地 1 条日期闸门失败属陈旧数据；CI 同参见下一行）
python3 -m pytest -q
BANBAN_SKIP_FRESHNESS=1 python3 -m pytest -q

# 3) 两道闸门
python3 tools/validate_result.py --file run_all_result.json
python3 tools/check_doc_numbers.py

# 4) entry_plan 覆盖率探针（现在应输出 0/34）
python3 - <<'PY'
import json
d = json.load(open('run_all_result.json'))
keys = [s['key'] for s in json.load(open('strategy_manifest.json'))['strategies']]
rows = [r for k in keys for r in d.get(k, []) if isinstance(d.get(k), list)]
print('candidates', len(rows))
print('has_entry_plan', sum('entry_plan' in r for r in rows))
print('has_price_key', sum('price' in r for r in rows))
print('plan_meta', 'plan_meta' in d)
PY
```

**代码落地后追加（验收清单）**：

```bash
bash start.sh                                        # exit 0，且 JSON date 是当天
curl -s localhost:5055/api/dashboard | python3 -m json.tool | grep -n "entry_plan"
python3 -m pytest -q                                 # 15 条强化用例从 skip 转强校验，必须全绿
```

浏览器：`https://37q43okmd7zywz20dm3.traesite.cn/?v=$(date +%s)`，逐条核对
① 控制台 0 报错；② `null` 字段显示「—」不是 `0`；③ 页面不出现「大概率/小概率/稳赚/目标价/挂单价/胜率」；④ `buy_reasons` 默认折叠且标题为「买入依据 N 条（支持 M）」；⑤ `n<30` 是灰字「样本不足 (n=…)，不作概率结论」；⑥ 计划行写明「估算价/非成交价，D+1 开盘后重算」。
口径：出现「D+1 买、D+1 卖」的当日回转数字被当结论 → 直接判不通过。

---

## 7. 本轮交付

| 文件 | 内容 |
|---|---|
| [tests/test_entry_plan_contract.py](../tests/test_entry_plan_contract.py) | 43 例：26 例校验器自检（2 例正例零误报 + 24 例反例必报错）、2 例线上类型契约（现在即生效）、15 例 `entry_plan` 强化（未实现时 skip，实现后自动生效） |
| 本报告 | 覆盖矩阵、基线、6 处契约缺口、保留意见与复现命令 |

自检说明：校验器用 34 条真实候选构造「合规 entry_plan」跑了零误报（`candidates 34 bad 0`，脚本为一次性 `/tmp` 校验，未入库）；反例覆盖缺 key、null 写 0、持有窗口/顺序、TP/SL 公式、分布倒挂、n<30 未标样本不足、置信度超封顶/分档错/写成胜率、理由不足 6 条、support_count 不一致、strength 越界、位置槽位缺失、行业 core/leader/isolated/unknown 判定、二板族误标 exact。

---

## 8. 总评（能否对外交付）

1. **不能对外交付**：`entry_plan` 契约未落地（0/34 候选、无 `price`、无 `plan_meta`），15 项功能/结构验收 13 项不通过、1 项通过、1 项通过但有保留。
2. 验收用例已就绪并自检通过（28 passed；15 条线上强化用例在无 `entry_plan` 时 skip），实现合并后 `python3 -m pytest -q` 自动转强校验，无需再改测试。
3. 契约有 6 处缺定义（距前高、未来空间、9 vs ≥6、`no_calibration` 封顶、`price` 落点、二板 cohort），建议实现前先补，否则即使做出来也只能判「通过但有保留」。
