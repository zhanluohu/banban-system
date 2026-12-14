# 📝 Task Template — 任务创建模板

> Planner 产出任务时，复制本模板创建 `task-NN-标题.md`

---

## Task-NN: [一句话标题]

**创建日期**: YYYY-MM-DD
**创建者**: Planner
**状态**: 🟡 pending / 🔵 doing / ✅ done / 🔴 blocked
**复杂度**: S / M / L / XL
**执行者**: Executor / 待定
**审查者**: Reviewer / 待定

---

### 📋 Why — 为什么做

高层目标是什么？这个子任务在整体中的位置？

```
[写清楚业务背景 + 引用来源]
比如: "run_all.py 的 fetch_realtime() 没处理北交所 8/4 开头的代码，
      导致所有 bj 开头的股票行情拉不到。
      来源: lessons.md 里没有 → GitHub agency-agents 项目确认 bj 前缀方案"
```

---

### 🎯 What — 产出物是什么

```
[一句话]
比如: "修改 run_all.py 的 tc() 函数，增加 bj 前缀判断；修改 pct_rate 增加 30%"
```

---

### 👤 How — 怎么做

```markdown
- [ ] Step 1: Read run_all.py 确认当前 tc() 和 pct_rate 实现 (lines 67-90)
- [ ] Step 2: Edit tc() — 在 sz 判断前加 bj 判断
- [ ] Step 3: Edit pct_rate — 在 20% 后加 elif 30%
- [ ] Step 4: python3 -c 验证三类代码的前缀和涨幅
- [ ] Step 5: 跑 run_all.py 确保没报 SyntaxError
```

---

### ✅ Done — 验证条件

```markdown
- [ ] python3 -c "..." 验证 bj830079 / sz000931 / sh688798 三类前缀正确
- [ ] python3 -c "..." 验证 pct_rate 8/4开头→30% / 688/300→20% / 其他→10%
- [ ] python3 run_all.py 20261213 无 SyntaxError
- [ ] fetch_realtime(['830079']) 返回 dict 且 pct_rate=0.30
```

---

### 🔗 Depends On — 依赖

```
前置: (没有)
可并行: Task-02 (前端 JS 同样修改，可同步做)
阻塞: (没有)
```

---

### ⚠️ Risks — 已知风险

```
风险1: 腾讯对北交所行情可能限流
  → 降级: fetch_realtime 里加 try/except，bj 拉不到就跳过
风险2: (如果有)
```

---

### 📚 References — 参考资料

```
- GitHub: https://github.com/msitarzewski/agency-agents — bj 前缀方案
- 历史: lessons.md 没有相关坑
- 代码: run_all.py:46-50 get_limit_up() 已经处理了 bj，fetch_realtime 要对齐
```

---

### 📝 执行记录（Executor 填）

#### YYYY-MM-DD HH:MM 开始
- Read: ...
- 发现: ...
- 搜了: GitHub agency-agents

#### YYYY-MM-DD HH:MM Edit
- Edit: file:line 做了什么
- Edit: file:line 做了什么

#### YYYY-MM-DD HH:MM 验证
```bash
[验证命令 + 输出]
```

#### YYYY-MM-DD HH:MM 完成
- Done 条件 ✅ / ❌
- 交给 Reviewer

---

### 📋 审查结果（Reviewer 填）

> 见 [review-NN-标题.md](file:///workspace/banban-system/tasks/YYYY-MM-DD/review-NN-标题.md)
