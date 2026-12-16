# 技能实跑记录（2026-12-16）

环境：/workspace/banban-system-b1ssfnk1（banban-system），gh 已登录 zhanluohu（GH_TOKEN），Flask 3.1.3 可用。

## 结论表

| # | 技能 | 来源 | 可执行 | 产出 | 卡点 |
| --- | --- | --- | --- | --- | --- |
| 1 | TRAE-browseruse | 内置 Skill 注册表 | 是 | `artifacts/skill-smoke/browseruse-dashboard.jpg`（整页渲染截图） | 无（导航不接受 file://，需先起本地 http 服务） |
| 2 | skill-creator | 内置 Skill 注册表 | 是 | `.trae/skills/datasource-health-check/SKILL.md` + 结构校验通过 | 无（首版 description 211 字符超限，已改到 190） |
| 3 | code-review-report / review-code-report | trae-remote-official 插件 | 是 | 原生审查报告卡片：2 文件 / 4 条问题（review-51da7726） | 仓库为单提交压缩快照，无提交级 diff，改审工作区改动 |
| 4 | github（总入口） | trae-remote-official 插件 | 是 | `artifacts/skill-smoke/github-triage.md`（PR/Issue/提交/CI 现状） | 仓库无 PR、无 Issue |
| 5 | gh-fix-ci | trae-remote-official 插件 | 部分 | 脚本实跑输出 + Actions 日志取样（run 49828193126） | 无 PR、无失败检查，rc=1 |
| 6 | gh-address-comments | trae-remote-official 插件 | 部分 | 脚本实跑输出 + `gh pr list`=0 证据 | 无 PR → 无评审线程 |
| 7 | yeet | trae-remote-official 插件 | 部分 | 前置检查与范围确认结果 | 工作区只有冒烟测试产物；且 git push 无凭据 |

## 非技能：仓库 skills/ 目录

`skills/` 下 11 个目录（creative-toolkit、stock-analysis、openclawmp、self-improving-agent 等）是 OpenClaw 方法论资产，**不在 Skill 注册表里、不可被调用**；其依赖 CLI `openclawmp`、`mcporter` 在本环境不存在（`npx`/`uv` 存在但按团队规则不调用）。

## 关键证据

- 浏览器：页面标题 `打板系统 v3.3`，情绪徽章 `冰点/退潮`，10 个策略卡片均渲染，console 无报错。
- 代码审查：两个独立只读校验员对 4 条候选全部判 exists=true（C1 严重度有分歧，按低保留）。
- CI：`gh run list` 最近 5 次全部 success；`gh run view 49828193126 --log` 可正常取日志。
- 推送：`git push --dry-run origin HEAD:refs/heads/skill-smoke-perm-check` → `fatal: could not read Username for 'https://github.com': terminal prompts disabled`。
- 建仓：`gh repo create` → `GraphQL: Resource not accessible by integration (createRepository)`。
