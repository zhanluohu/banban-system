# banban-system 仓库 triage（GitHub 技能实测产出）

- 采集时间：2026-12-16 23:0x（Asia/Shanghai）
- 仓库：https://github.com/zhanluohu/banban-system（remote origin，本地分支 main 跟踪 origin/main）
- 采集方式：GitHub 连接器（list_pull_requests / list_issues / list_commits）+ 本地 gh（run list / run view）

## 1. Pull Request

连接器 `list_pull_requests(state=all)` 返回 `[]` —— 该仓库当前没有任何 PR（含已关闭）。

## 2. Issue

连接器 `list_issues` 返回 `totalCount=0`，无 open/closed issue。

## 3. 最近提交（连接器 list_commits）

| 时间(UTC) | SHA | 标题 |
| --- | --- | --- |
| 2026-12-16T14:39:36Z | a7d64b6 | merge: 数据链路五项修复 (ST 涨停价/s10 确定性/口径标注/归档覆盖/线上页面回收) |
| 2026-12-16T14:39:32Z | 043835d | chore(data): 12-16 重跑快照 (rate=73.58% caliber=full_market, s10=600103/603926) |
| 2026-12-16T14:37:12Z | 500954f | fix(backtest): export_weights 未初始化 skipped_v1 导致 --weight 抛 UnboundLocalError |

注意：本地检出是**单提交压缩快照**（`git rev-list --count HEAD` = 1，根提交即 a7d64b6），远端历史比本地长；对比分支时不能拿本地父提交做 base。

## 4. CI（gh，连接器不提供 Actions 日志）

- workflow：`.github/workflows/tests.yml`，触发 `push` + `pull_request`，步骤 `pytest -q`，CI 里设 `BANBAN_SKIP_FRESHNESS=1`（历史快照跑新鲜度闸门必然红）。
- 最近 5 次 run 结论全部 `success`，最新一次 run id 49828193126（分支 trae/agent-247986f889ae4d85）。
- 当前没有失败检查，`gh-fix-ci` 无目标可修。

## 5. 结论与下一步

仓库处于「无 PR、无 Issue、CI 全绿」的干净状态；后续改动走 branch → push → PR，评审与 CI 会作用在分支上。本地是压缩快照，跨分支 diff 需以远端历史为准。
