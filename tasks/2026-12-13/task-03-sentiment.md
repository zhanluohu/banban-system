# Task-03: 情绪周期指标模块

**创建日期**: 2026-12-13
**创建者**: Planner
**状态**: 🟡 pending
**复杂度**: M
**执行者**: Executor
**审查者**: Reviewer

---

### 📋 Why

现在系统只看"个股信号"，完全不知道"大盘情绪"。
比如当 **炸板率 > 50%**、**连板高度只到 2 板** 时，追板策略胜率暴跌，但系统还是照常推荐。

**引用:**
- 华安证券研报: 情绪周期五阶段 (冰点/回暖/主升/分歧/退潮)
- lessons.md 没相关坑
- 东方财富涨停池 akshare 可以算炸板率
- 腾讯行情可以算大盘涨跌家数

### 🎯 What

新建 `sentiment.py` 模块，产出情绪指标字典：
```python
sentiment = {
    'date': '20261212',
    'limit_up_count': 45,       # 涨停家数
    'limit_down_count': 12,     # 跌停家数
    'blow_up_rate': 0.35,       # 炸板率 = 炸板次数 / (涨停数+炸板数)
    'max_lianban': 5,           # 连板最高板
    'lianban_count': 8,         # 连板家数 (≥2板)
    'phase': '分歧',            # 情绪阶段 (冰点/回暖/主升/分歧/退潮)
    'advice': '炸板率35% 主升期, 追板策略正常使用'
}
```

run_all.py 开头先算情绪 → 输出里加 📊 情绪模块 → 策略结果里加情绪建议。

### 👤 How

- [ ] Step 1: 读 run_all.py fetch_zt() 输出 → 看涨停池有哪些字段能算炸板/连板
- [ ] Step 2: 新建 sentiment.py，实现 calc_sentiment(zt) 函数
- [ ] Step 3: 情绪阶段判定逻辑 (参考华安研报)
- [ ] Step 4: run_all.py import sentiment，在 print_section 前输出情绪
- [ ] Step 5: python3 run_all.py 输出里加 📊 情绪卡片

### ✅ Done

- [ ] sentiment.py 独立 import 不报错
- [ ] calc_sentiment(zt) 返回 dict 含全部 7 个字段
- [ ] `blow_up_rate` 计算正确 (炸板次数 / 总尝试)
- [ ] 情绪阶段判定: 炸板率>50% → 退潮, 涨停>80 + 炸板<20% → 主升
- [ ] run_all.py 输出里有情绪卡片
- [ ] run_all_result.json 加了 `sentiment` 字段

### 🔗 Depends On

- 最好先完成 Task-01 (交易日检测) — 非交易日没涨停池，情绪算不出

### ⚠️ Risks

- akshare 涨停池的 `炸板次数` 字段可能不是实时的 → 降级：用 `涨停价` 对比 `最高价` 算是否曾到涨停
- 连板高度要遍历涨停池按名称/代码分组 → 降级：先不算，输出空 max_lianban

### 📚 References

- 华安证券研报《涨停板背后的Alpha》情绪周期模型
- akshare 涨停池: `stock_zt_pool_em(date=)` 返回字段含 `连板数` 和 `炸板次数`

---

### 📝 执行记录

Executor 填这里...

### 📋 审查结果

Reviewer 填这里...
