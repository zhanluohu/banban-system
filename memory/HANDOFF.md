# 🤝 HANDOFF — 交接清单

> **每个新会话第一个读这个**
> 最后更新: 2026-12-13 19:55

---

## ✅ 上一个会话完成了什么

### 1. 打板系统 4Tab 初版 (2026-12-11)
- `run_all.py` 四合一脚本
- `pages/index.html` 4Tab 前端
- 30s 自动刷新 + 悬浮按钮 + 顶部刷新按钮
- 部署到 https://37nnich32djjngil31j.traesite.cn/

### 2. 科创板 + 北交所板块支持 (2026-12-13)
- ✅ Python `run_all.py:69-72` tc() 加 bj 前缀
- ✅ Python `run_all.py:88-90` pct_rate 加 30%
- ✅ 前端 JS tc() 加 bj 前缀 + 4 类板块完整覆盖
- ✅ 警告文案更新: "科创板20% / 北交所30%板需权限"
- ✅ 页面已重新部署

### 3. AI Agent 协作体系 (2026-12-13)
- ✅ agents/ 目录完整搭建
- ✅ 3 Agent (Planner/Executor/Reviewer) AGENT.md 定义
- ✅ AOCL.md 架构地图
- ✅ tasks/INDEX.md + TEMPLATE.md
- ✅ memory/HANDOFF.md + lessons.md

---

## 🟡 待办任务

| # | 任务 | 优先级 | 状态 |
|---|------|--------|------|
| - | (暂无) | - | - |

---

## 🔧 关键技术参数（别忘）

```
腾讯行情字段 (f数组):
  f[3]  = 价格
  f[4]  = 昨收
  f[37] = 成交额(万元)   ← 不是 f[44]!
  f[44] = 总市值(亿元)   ← 不是 f[37]!
  换手率 = f[37]/1e4/f[44]*100
  成交额(亿) = f[37]/1e4

板块判断 (两个地方要一致!):
  tc() 前缀:
    4/8开头 → bj (北交所)
    0/3/2开头 → sz (深市主板/创业板)
    其他 → sh (沪市主板/科创板)
  涨停幅度:
    688/300/301 → 20%
    8/4开头 → 30%
    其他 → 10%

封板时间窗口:
  seal_min = h*60 + m
  策略1/3: 780~895 (13:00~14:55)
  策略3:   780~870 (13:00~14:30) ← 必须在 14:30 前

市值过滤: ≤ 100 亿 (用 total_mv = f[44])

部署:
  Site ID: 37nnich32djjngil31j
  部署脚本: /data/user/plugins/trae-remote-official/deployment/0.0.43/skills/deployment/scripts/trae-deploy
  页面: bash trae-deploy deployments create --site-id 37nnich32djjngil31j --source-dir /path/to/dir --execution-config /tmp/exec_cfg.json
  public 目录必须在 source-dir 里
```

---

## 🚨 已知坑（详细版见 lessons.md）

1. JS 里不能写 Python 三元运算符！
2. f[37]/f[44] 不能搞反！
3. tc() 函数 Python 和 JS 必须保持一致！
4. Python f-string 里写 HTML 时 `{}` 冲突，JS 函数用 `{{}}` 包裹
5. 部署时 source-dir 必须包含 public 子目录

---

## 📚 参考链接

- 在线页面: https://37nnich32djjngil31j.traesite.cn/
- 核心脚本: `/workspace/banban-system/run_all.py`
- 前端页面: `/workspace/banban-system/pages/index.html`
- 架构地图: `/workspace/banban-system/agents/AOCL.md`
- 经验库: `/workspace/banban-system/memory/lessons.md`

---

## 🎯 下一个会话建议做什么

1. **每日自动跑** — 写 cron 或定时任务，每天收盘后自动跑 run_all.py
2. **北交所实际测试** — 目前只跑了主板/科创板，北交所真实行情还没验证过
3. **弱8信号命中可视化** — 前端可以加进度条动画
4. **Agent 体系实战演练** — 用 Planner 拆一个新需求，走完整 Executor → Reviewer 流程

---

## 📖 新会话启动协议

```
1. Read agents/AOCL.md        → 理解架构
2. Read agents/AGENT.md       → 确定角色
3. Read tasks/INDEX.md        → 看状态
4. Read memory/HANDOFF.md     → 本文件
5. Read memory/lessons.md     → 别踩坑
```

**读完这 5 个文件才能开始干活！**
