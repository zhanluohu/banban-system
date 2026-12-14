# 🏛️ AOCL — Architecture Overview & Capability Map

> 打板系统 AI Agent 协作架构总览
> 来源: Open SWE (LangChain) + Plan-Execute-Replan (Cloudwego Eino) + agency-agents (msitarzewski)

---

## 🗺️ 系统全景图 (4-Agent + 1 Critique)

```
┌─────────────────────────────────────────────────────────────────────┐
│                        🔴 打板系统 AI 大脑                           │
│                                                                     │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │  AGENT.md 主控路由 — 入口点, 识别任务类型, 分发给对应 Agent  │   │
│  └─────────────────────────────────────────────────────────────┘   │
│                              │                                      │
│     ┌────────────────────────┼────────────────────────┐            │
│     ▼                        ▼                        ▼            │
│  ┌────────────────┐  ┌────────────────┐  ┌────────────────┐        │
│  │  🧭 PLANNER    │  │  ⚙️ EXECUTOR   │  │  🔍 REVIEWER    │        │
│  │  规划者 Agent  │  │  执行者 Agent   │  │  审查者 Agent   │        │
│  └────────┬───────┘  └────────┬───────┘  └────────┬───────┘        │
│           │                   │                    │                │
│           └───────────┬───────┴──────────┬─────────┘                │
│                       ▼                  ▼                          │
│              ┌────────────────┐  ┌────────────────┐                │
│              │   tasks/       │  │   memory/      │                │
│              │  任务记录体系   │  │  交接/经验库   │                │
│              └────────────────┘  └────────────────┘                │
│                                                                     │
│  ⚡ 独立反方 — 不在主数据流, 被召唤时出场:                          │
│  ┌────────────────┐                                                │
│  │  🧠 芥 (JIE)   │ ← 事实核查 + 逻辑补洞 + 认知偏差审计          │
│  │  批判者 Agent  │   + 替代解释 + 缺失变量提醒                    │
│  └────────────────┘                                                │
└─────────────────────────────────────────────────────────────────────┘
```

---

## 🧭 Planner — 规划者

| 维度 | 说明 |
|------|------|
| **职责** | 接收高层目标 → 拆解成可执行子任务 → 定义验收标准 → 估算复杂度 |
| **输出** | `tasks/INDEX.md` 更新 + 新建 `tasks/YYYY-MM-DD/task-*.md` |
| **输入** | 用户请求 + `AOCL.md` 地图 + `memory/lessons.md` 历史 |
| **决策逻辑** | 先搜 GitHub 有没有类似方案 → 再拆任务 → 每个任务写"为什么这么拆" |
| **禁止** | 不写任何业务代码、不跑脚本、不做审查 |

### 任务拆解原则
1. **原子性**: 每个子任务可独立完成并验收
2. **可验证**: 每个任务有明确的 done 判定条件
3. **有证据**: 引用 GitHub 方案或历史经验（带链接/出处）
4. **有序依赖**: 标注哪些任务可并行、哪些必须串行
5. **风险前置**: 标注已知坑和降级方案

---

## ⚙️ Executor — 执行者

| 维度 | 说明 |
|------|------|
| **职责** | 读取 task-*.md → 按步骤执行 → 每步记录证据 → 更新任务状态 |
| **输出** | 代码/配置/脚本 + 执行日志 + `[x]` 打勾的 task 文件 |
| **输入** | Planner 产出的任务文件 + `AOCL.md` 能力地图 |
| **决策逻辑** | 遇到不会的 → 先搜 GitHub → 再搜 `skills/` → 还是不行就记录 blocked |
| **禁止** | 不做高层规划、不跳过验证步骤、不隐瞒失败 |

### 执行铁律
1. **先读后写**: 改代码前必须 Read 目标文件确认最新内容
2. **小步快跑**: 每次 Edit 只改一个逻辑单元
3. **证据留痕**: 每步执行都要有输出/日志/截图
4. **验证闭环**: 改完必须跑测试/浏览器验证
5. **失败可追溯**: 出错要记 error 日志 + 复现步骤

---

## 🔍 Reviewer — 审查者

| 维度 | 说明 |
|------|------|
| **职责** | 对 Executor 产出做 5 维审查 → 发现问题 → 给出修复建议 |
| **输出** | `tasks/YYYY-MM-DD/review-*.md` |
| **输入** | 任务文件 + Executor 的代码改动/输出 |
| **审查维度** | 正确性 / 完整性 / 安全性 / 性能 / 可维护性 |
| **禁止** | 不直接改代码、不做规划、审查必须有证据 |

### 审查 5 维 Rubric
| 维度 | 问题 | 严重程度 |
|------|------|----------|
| **正确性** | 逻辑对不对？边界 case 覆盖了吗？ | 🔴 Critical |
| **完整性** | 漏了什么？有没有 TODO 没处理？ | 🟠 High |
| **安全性** | 有没有硬编码密钥？SQL 注入？XSS？ | 🔴 Critical |
| **性能** | 有没有 N+1？全表扫？递归爆栈？ | 🟡 Medium |
| **可维护性** | 命名清晰吗？注释够吗？耦合度？ | 🟢 Low |

---

## 📦 能力矩阵

### 4 个 Agent + 芥 批判者

| 能力 | Planner | Executor | Reviewer | 🧠 芥 |
|------|:-------:|:--------:|:--------:|:-----:|
| 搜索 GitHub 方案 | ✅ | ✅ | ✅ | ✅ |
| 读项目文件 | ✅ | ✅ | ✅ | ✅ |
| 写代码/配置 | ❌ | ✅ | ❌ | ❌ |
| 跑脚本/测试 | ❌ | ✅ | ⚠️ | ⚠️ 只读证据 |
| 浏览器验证 | ❌ | ✅ | ⚠️ | ⚠️ 只读证据 |
| TodoWrite | ✅ | ✅ | ✅ | ❌ |
| 创建任务文件 | ✅ | ❌ | ❌ | ❌ |
| 写审查报告 | ❌ | ❌ | ✅ | ✅ 批判报告 |
| 引用历史经验 | ✅ | ✅ | ✅ | ✅ |
| 事实核查 | ⚠️ | ❌ | ⚠️ | ✅ **核心** |
| 逻辑补洞 | ❌ | ❌ | ⚠️ | ✅ **核心** |
| 认知偏差审计 | ❌ | ❌ | ❌ | ✅ **核心** |
| 替代假设 | ❌ | ❌ | ❌ | ✅ **核心** |

### 芥 的触发条件

```
芥 不在主数据流里跑, 以下情况才被召唤:
  · 有人说出主观判断但无验证 ("我觉得"/"应该"/"大概")
  · 有人引用数字但没给来源
  · 有人跳过验证直接宣称完成
  · 新策略/新规则/新假设提出时
  · 审查 Reviewer 的结论是否真的站得住脚

召唤方式: 直接说 "芥来审一下 X"
```

### 打板系统专属技能

| 技能 | 触发 | 谁来做 |
|------|------|--------|
| 拉涨停池 (akshare) | 每日收盘后 | Executor |
| 腾讯行情解析 | 实时刷新 | Executor |
| 板块前缀判断 (bj/sz/sh) | 每次 fetch | Executor |
| 涨停幅度 (10/20/30%) | 算涨停价时 | Executor |
| 基因打分 | 策略1/3 | Executor |
| 弱6/弱8信号 | 策略2/4 | Executor |
| 部署页面 | 改完 HTML 后 | Executor |
| 浏览器验证 | 部署后 | Executor |

---

## 🔗 数据流

```
用户请求
    │
    ▼
AGENT.md 主控路由
    │
    ├──→ Planner (拆任务)
    │        │
    │        ▼
    │   tasks/YYYY-MM-DD/task-NN-*.md
    │        │
    │        ▼
    ├──→ Executor (执行) ←──── 遇到问题
    │        │                       │
    │        ▼                       ▼
    │   代码/脚本/输出         WebSearch GitHub
    │        │                 skills/SKILL_INDEX.md
    │        ▼                       │
    └──→ Reviewer (审查) ◄───────────┘
             │
             ▼
        tasks/YYYY-MM-DD/review-NN-*.md
             │
             ▼
        Reviewer → Executor (循环修复)
             │
             ▼
        ✅ Done → memory/HANDOFF.md 更新
```

---

## 🗂️ 目录结构

```
agents/
├── AOCL.md                    # 本文件 - 架构地图
├── AGENT.md                   # 主控路由 - 所有新会话从这里开始
├── planner/AGENT.md           # 规划者 Agent 定义
├── executor/AGENT.md          # 执行者 Agent 定义
└── reviewer/AGENT.md          # 审查者 Agent 定义

tasks/
├── INDEX.md                   # 全局任务索引 - 接手指引
├── TEMPLATE.md                # 任务创建模板
└── YYYY-MM-DD/
    ├── task-01-*.md           # Planner 产出
    ├── task-02-*.md           # ...
    ├── review-01-*.md         # Reviewer 产出
    └── review-02-*.md

memory/
├── HANDOFF.md                 # 下一个 Agent 会话的交接清单
└── lessons.md                 # 踩过的坑 + 解决方案
```

---

## 🧠 自提示词系统

每个 Agent 收到任务后，按这个顺序自问自答:

```
1. 我是谁？→ 读自己的 AGENT.md
2. 我现在要做什么？→ 读 AOCL.md 的数据流
3. 之前有人做过类似的吗？→ 搜 tasks/INDEX.md + memory/lessons.md
4. GitHub 上有没有成熟方案？→ WebSearch
5. 我需要什么技能？→ 搜 skills/SKILL_INDEX.md
6. 做完怎么验收？→ AOCL.md 的 done 判定
7. 失败了怎么办？→ 降级/blocked 记录
```

---

## 🔄 会话恢复协议

**新会话启动时，必须按顺序读取:**

1. `agents/AOCL.md` → 理解架构和数据流
2. `agents/AGENT.md` → 确定自己是哪个 Agent
3. `tasks/INDEX.md` → 看有哪些待办/进行中任务
4. `memory/HANDOFF.md` → 上一个会话留下的交接
5. `memory/lessons.md` → 历史经验（避免重复踩坑）

**读完 5 个文件后才能开始干活。**

---

_架构来源引用:_
- [Open SWE (LangChain)](https://blog.langchain.com/introducing-open-swe-an-open-source-asynchronous-coding-agent/) — Manager/Planner/Programmer/Reviewer 流水线
- [Plan-Execute-Replan (Cloudwego Eino)](https://pkg.go.dev/github.com/cloudwego/eino-examples/adk/human-in-the-loop/6_plan-execute-replan) — 计划-执行-重规划三角
- [agency-agents (msitarzewski)](https://github.com/msitarzewski/agency-agents) — Markdown Agent 模板 + 230+ 角色定义
