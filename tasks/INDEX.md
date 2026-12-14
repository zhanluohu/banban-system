# 📋 Task Index — 全局任务索引

> **接手指南**: 每个新会话都先读这个文件
> 最近更新: 2026-12-13

---

## 📊 统计

| 状态 | 数量 | 说明 |
|------|------|------|
| 🟡 pending (待执行) | 0 | 全部完成 |
| 🔵 doing (执行中) | 0 | - |
| ✅ done (完成) | 10 | 01-07 升级 + 前序 3 项 |
| 🔴 blocked (阻塞) | 0 | - |

---

## 🗂️ 任务列表（按日期倒序）

### ✅ 2026-12-13 系统升级 P0+P1+P2 (全完成)

| # | 任务 | 状态 | 复杂度 | 关键改进 |
|---|------|------|--------|----------|
| 5 | **炸板率改独立接口 + 晋级率** | ✅ done | M | 24.0%→20.8% 更准 + 晋级率 26.3% |
| 6 | **is_trading_day 缓存** | ✅ done | S | 5878x 加速 |
| 7 | **前端情绪周期卡片** | ✅ done | M | 🎭 回暖期/炸板15/炸板率20.8%/晋级26.3% |

### ✅ 2026-12-13 系统升级 P0+P1 (上轮)

| # | 任务 | 状态 | 复杂度 | 依赖 | 文件 |
|---|------|------|--------|------|------|
| 1 | 非交易日检测 + 友好提示 | ✅ done | S | 无 | [task-01](file:///workspace/banban-system/tasks/2026-12-13/task-01-trading-day-check.md) |
| 2 | ST/退市股过滤 | ✅ done | S | 无 | [task-02](file:///workspace/banban-system/tasks/2026-12-13/task-02-st-filter.md) |
| 3 | 情绪周期指标模块 | ✅ done | M | 01 | [task-03](file:///workspace/banban-system/tasks/2026-12-13/task-03-sentiment.md) |
| 4 | 前端弱信号实时重算 | ✅ done | M | 无 | [task-04](file:///workspace/banban-system/tasks/2026-12-13/task-04-signal-realtime.md) |

> Planner 诊断见: [planner-diagnosis.md](file:///workspace/banban-system/tasks/2026-12-13/planner-diagnosis.md)

---

### ✅ 2026-12-13 北交所 + 科创板板块支持

| # | 任务 | 状态 | Executor | Reviewer | 文件 |
|---|------|------|----------|----------|------|
| 1 | Python tc() 加 bj 前缀 | ✅ done | - | - | [run_all.py](file:///workspace/banban-system/run_all.py#L69-L72) |
| 2 | Python pct_rate 加 30% | ✅ done | - | - | [run_all.py](file:///workspace/banban-system/run_all.py#L88-L90) |
| 3 | 前端 JS tc() 加 bj 前缀 | ✅ done | - | - | [index.html](file:///workspace/banban-system/pages/index.html#L152-L157) |

---

### ✅ 2026-12-11 4Tab 打板系统初版

| # | 任务 | 状态 | 文件 |
|---|------|------|------|
| 1 | run_all.py 四合一脚本 | ✅ done | [run_all.py](file:///workspace/banban-system/run_all.py) |
| 2 | 前端 4Tab 页面 | ✅ done | [pages/index.html](file:///workspace/banban-system/pages/index.html) |
| 3 | 自动刷新 + 悬浮按钮 | ✅ done | [pages/index.html:142-262](file:///workspace/banban-system/pages/index.html#L142-L262) |
| 4 | 部署上线 | ✅ done | https://37nnich32djjngil31j.traesite.cn/ |

---

### 🔴 历史修复（已归档）

| 日期 | 坑 | 修复 | 见 |
|------|----|------|----|
| 12-11 | JS 里混了 Python 三元运算符 | 改成 JS 语法 | lessons.md#1 |
| 12-11 | f[37]/f[44] 搞反了 | 交换字段 | lessons.md#2 |
| 12-11 | 尾盘窗口 13:30 应该 13:00 | seal_min < 780 | lessons.md#3 |

---

## 🔗 快速跳转

```
所有任务文件 → tasks/YYYY-MM-DD/task-*.md
审查报告   → tasks/YYYY-MM-DD/review-*.md
交接记录   → memory/HANDOFF.md
经验库     → memory/lessons.md
架构地图   → agents/AOCL.md
```

---

## 📝 如何添加新任务

Planner 产出任务后，在本文件加一行：

```markdown
| NN | 任务标题 | 🟡 pending | - | - | [task-NN-*.md](file:///workspace/banban-system/tasks/2026-12-13/task-01-xxx.md) |
```

Executor 开始执行时改状态为 🔵 doing，Reviewer 通过后改 ✅ done。
