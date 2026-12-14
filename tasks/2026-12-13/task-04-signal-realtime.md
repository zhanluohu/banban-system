# Task-04: 前端弱6/弱8信号实时重算

**创建日期**: 2026-12-13
**创建者**: Planner
**状态**: 🟡 pending
**复杂度**: M
**执行者**: Executor
**审查者**: Reviewer

---

### 📋 Why

现在前端刷新只是更新了 **涨跌%、外内比、换手率、成交额、高开%** 这 5 个数字，
但弱6信号条 (hitbar 的蓝点) 和命中数 (命中6/6) 是 **HTML 里硬编码死的**。

比如一只票本来命中 5/6，盘中价格变了可能变成 3/6，但页面上还是写 5/6。
用户看到的信号强度和真实行情脱节！

**引用:**
- lessons.md 没相关坑
- 弱6/弱8判定逻辑在 run_all.py 里已经定义好了 → 前端 JS 复制一份

### 🎯 What

前端 index.html 的 refreshAll() 函数里加一段 **signalCalc()**：
- 刷新完行情后，根据最新的 pct/buy_power/turnover/vol_yi/gap_up/amp **重新计算弱6命中数**
- 更新 hitbar 的蓝点数量 + 右下角 "命中X/6" 数字
- 弱8同理

### 👤 How

- [ ] Step 1: Read index.html refreshAll() 函数 (lines 197-236) → 确认当前只更新了 data-f 元素
- [ ] Step 2: 在 fetchRealtime 返回的数据结构里，补上 amp (振幅) 字段 — 当前 JS fetchRealtime 已经算了 amp 但没存进 all[]
- [ ] Step 3: 加 signalCalcS2(d) 函数 — 对应 run_all.py 的弱6逻辑
- [ ] Step 4: 加 signalCalcS4(d) 函数 — 对应 run_all.py 的弱8逻辑
- [ ] Step 5: refreshAll 里，更新完数字后，调用 signalCalc 更新 hitbar + 命中数
- [ ] Step 6: 浏览器打开，等 30s 刷新后看 hitbar 是否变化

### ✅ Done

- [ ] JS fetchRealtime 输出的 data 对象含 amp 字段
- [ ] signalCalcS2 返回 {hit: 5, signals: {W1:true, W2:false, ...}}
- [ ] hitbar 的 span.on 数量 = hit 数
- [ ] "命中5/6" 数字和 hitbar 蓝点数一致
- [ ] 浏览器测试: 打开页面 → 手动等刷新 → 看 hitbar/命中数变化 (周末行情不动，可改 pct 测试)
- [ ] Console 无 JS 报错

### 🔗 Depends On

- 无前置（完全前端，可和 01-03 并行）
- 但 Task-05 (HTML 动态生成) 会重写页面，所以 Task-04 最好在 Task-05 之前或同时做

### ⚠️ Risks

- JS 和 Python 逻辑可能不一致 → 降级: 严格按 Python run_all.py 的 弱6/弱8 条件一行一行翻译
- 页面加载时 initial hitbar 是硬编码的 → 降级: 首次 load 500ms 后的 refreshAll 会重算覆盖

### 📚 References

- run_all.py strategy2: W1=-5~5%, W2=外/内≥1.2, W3=换手≥2%, W4=成交≥0.3亿, W5=高开<5%, W6=振幅≥3%
- run_all.py strategy4: T1=-5~5%, T2=外/内≥1.1, T3=换手≥1.5%, T4=成交≥0.2亿, T5=高开<3%, T6=振幅≥2%, T7=曾涨停(已确定), T8=收盘红盘(pct≥0)

---

### 📝 执行记录

Executor 填这里...

### 📋 审查结果

Reviewer 填这里...
