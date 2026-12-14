# Task-02: ST/退市股过滤

**创建日期**: 2026-12-13
**创建者**: Planner
**状态**: 🟡 pending
**复杂度**: S
**执行者**: Executor
**审查者**: Reviewer

---

### 📋 Why

ST 股涨停是 **5%** 不是 10%！`get_limit_up()` 按 10/20/30% 算涨停价，ST 股算出来的涨停价不对。
而且 ST/退市整理板风险极大，中小盘里混进来就是给系统添噪声。

**引用:**
- lessons.md #4 涨停幅度没区分 ST — ST 5% 是另一档
- 东方财富涨停池 akshare 返回的 DataFrame 有 `名称` 字段，`*ST` / `ST` / `退` / `整理` 开头/结尾的要过滤

### 🎯 What

run_all.py 加一个 `is_st(name)` 函数：
- run() 里涨停池 zt 先 `zt = zt[~zt['名称'].str.contains('ST|退|整理')]` 过滤
- 腾讯行情返回的 `name` 里也检查 ST
- 同时修复 get_limit_up() 对 ST 股的处理 → ST 5%

### 👤 How

- [ ] Step 1: Read run_all.py 看 akshare 涨停池 DataFrame 列名 (用 '名称')
- [ ] Step 2: 在 run_all.py 加 `def is_st(name): return 'ST' in str(name).upper() or '退' in str(name)`
- [ ] Step 3: fetch_zt() 返回后过滤 `zt = zt[~zt['名称'].apply(is_st)]`
- [ ] Step 4: get_limit_up() 加 ST 判断：ST → 5%
- [ ] Step 5: python3 -c 验证 get_limit_up('600001', 5.0, is_st=True) 返回 5.25

### ✅ Done

- [ ] `is_st('*ST 金花')` → True
- [ ] `is_st('ST 锐电')` → True  
- [ ] `is_st('退市海润')` → True
- [ ] `is_st('格力电器')` → False
- [ ] `get_limit_up('*ST', 5.0)` → 5.25 (5%)
- [ ] `python3 run_all.py` 输出里没有 ST 股

### 🔗 Depends On

- 无前置（可和 Task-01 并行）

### ⚠️ Risks

- akshare 列名不是 '名称' → 降级：先 `print(zt.columns.tolist())` 确认真实列名
- ST 过滤太严把正常 ST 开头的名字 (如 "ST 开头的科技公司"？) 误伤 → 用正则精确匹配 `(^|\s)ST\b|\*ST|退|整理`

### 📚 References

- akshare 涨停池列名: fetch_zt() 已用 `r['名称']` 所以列名应该是 '名称' 或 '名称'
- 涨停幅度: lessons.md #4 已有 10/20/30 三档，这次加 5%

---

### 📝 执行记录

Executor 填这里...

### 📋 审查结果

Reviewer 填这里...
