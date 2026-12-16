# banban-system `server.py` 移植分支独立复验

- 复验时间：2026-12-16 19:51–20:00 CST（系统日期 `2026年12月16日`，新鲜度闸门可用）
- 分支：`port/server-preload-20261216`，HEAD `bde439a`
- 提交：`3bf8672` 启动预载 / `7ae7abb` 新浪探测超时+降级 / `bde439a` 预载时间语义
- 指定基线：`18d7752`
- 复验方式：独立 clone + worktree（`/tmp/bb-head` = bde439a，`/tmp/bb-base` = 18d7752），软链 `/workspace/banban-system -> /tmp/bb-head`；Flask 3.1.3 装在 `/tmp/bb_libs`，走 `PYTHONPATH`。未修改任何仓库代码，未 commit / push。

## 结论速览

| # | 检查项 | 结果 |
|---|---|---|
| 1 | diff 仅 server.py；RLock / `sent.get('phase')` / `max_lianban` 派生仍在；无 `_calc_phase` | ⚠️ 基线 `18d7752..HEAD` 通过；按字面 `origin/main..HEAD` 不通过（main 已前进到 `751df11`） |
| 2 | 冷启动有/无 JSON、preloaded 三字段、full_refreshed_at、缺文件 ERROR | ✅ 通过（额外发现 `null`/`[]` JSON 会使启动崩溃，低风险） |
| 3 | refresh-light ≤10s 且 ok；忙时 `skipped:job_busy`；/api/run 不挂起且完成后 preloaded=false | ❌ 不通过：`job_busy` 完全未实现，忙时 refresh-light 阻塞 8.23s 后仍返回 `ok:true`；其余通过 |
| 4 | 新浪超时/403/RemoteDisconnected 保留旧值、down/degraded/last_success_at、恢复清标记 | ✅ 通过（真实 403/超时也复现并恢复） |
| 5 | 浏览器实看无新增控制台错误 | ✅ 通过：仅 main 既有 L211 `TypeError` + favicon 404，无新增；刷新时间展示被 L211 阻断 |
| 6 | `bash start.sh` exit 0；`backtest.py --stats` 与 18d7752 零 diff；CI | ⚠️ start.sh / stats 通过；CI BLOCKED（gh 未登录、公开 API 限流） |

---

## 1. diff 与 main 既有不变量

### 1.1 实际 ref 状态

```console
$ git -C /tmp/bb-head rev-parse --short HEAD origin/main
bde439a
751df11

$ git log --format='%h %ad %s' --date=iso -1 18d7752
18d7752 2026-12-16 19:44:22 +0800 ci: 每次提交自动跑回归用例

$ git log --format='%h %ad %s' --date=iso -1 bde439a
bde439a 2026-12-16 19:47:38 +0800 feat(server): 预载时间语义 ...

$ git log --format='%h %ad %s' --date=iso -1 origin/main
751df11 2026-12-16 19:50:50 +0800 fix: 缓存移出归档目录并统一情绪行输出
```

**问题：复验时 `origin/main` 已不是 `18d7752`，而是 `751df11`；任务前提「main 未动」不成立。**
`751df11` 在分支 HEAD（19:47:38）之后提交（19:50:50），改的是 `.gitignore` / `backtest.py` / `run_all.py`，没有改 `server.py`。

### 1.2 字面检查命令不通过

```console
$ git -C /tmp/bb-head diff --stat origin/main..HEAD
 .gitignore  |  3 --
 backtest.py | 12 ++++----
 run_all.py  | 16 +++++++----
 server.py   | 94 ++++++++++++++++++++++++++++++++++++++++++++++++++++++-------
 4 files changed, 99 insertions(+), 26 deletions(-)
```

### 1.3 按指定基线 18d7752 则只有 server.py

```console
$ git -C /tmp/bb-head diff --name-status 18d7752..HEAD
M       server.py

$ git -C /tmp/bb-head diff --stat origin/main..HEAD -- server.py
 server.py | 94 ++++++++++++++++++++++++++++++++++++++++++++++++++++++++-------
 1 file changed, 84 insertions(+), 10 deletions(-)
```

`git merge-tree --write-tree origin/main bde439a` 退出 0，无冲突；合并树相对 `origin/main` 也只差 `server.py`。结论：**4 文件差异来自 main 前进，不是分支改了另外 3 个文件；但分支需要 rebase/merge 到当前 main 后再按 `origin/main..HEAD` 验收。**

### 1.4 RLock / 情绪派生不变量

```console
$ git -C /tmp/bb-head show HEAD:server.py | grep -n "RLock\|'phase': sent.get('phase')\|'max_lb': sent.get('max_lianban')"
243:_LOCK = threading.RLock()
517:            'phase': sent.get('phase'),
519:            'max_lb': sent.get('max_lianban'),

$ git -C /tmp/bb-head grep -c "_calc_phase" HEAD -- server.py
0
```

三处均在，`_calc_phase` 未恢复。1.4 通过。

---

## 2. 冷启动预载

### 2.1 有 JSON（真实 `run_all_result.json`）

```console
$ cd /tmp/bb-head && PYTHONPATH=/tmp/bb_libs python3 -c "import server; ..."
2026-12-16 19:52:51,832 INFO 📦 启动预载 OK: 数据日期=20261216 生成时间=2026-12-16 19:52:24
full_refreshed_at=1797421944 情绪=冰点/退潮 炸板=59.1% 最高板=3 (preloaded=true)

_PRELOAD = {'preloaded': True, 'date': '20261216', 'at': '2026-12-16 19:52:24'}
_MEM.full_refreshed_at = 1797421944
```

`/api/dashboard`（test_client）：

```text
HTTP 200
phase = '冰点/退潮'
blow_up_rate = 59.1
max_lb = 3
preloaded = True
preloaded_date = '20261216'
preloaded_at = '2026-12-16 19:52:24'
full_refreshed_at = 1797421944
degraded = False
degraded_reason = None
result.sentiment.phase = 冰点/退潮
result.date = 20261216 result.time = 2026-12-16 19:52:24
full_refreshed_at == parsed(time) ? True
preloaded_date == result.date ? True
preloaded_at == result.time ? True
phase == sentiment.phase ? True
max_lb == sentiment.max_lianban ? True
```

说明：`preloaded_at` 的语义是 **JSON 的 `time`（数据生成时间）**，不是服务预载时刻；`full_refreshed_at` 与它同源（epoch 1797421944 = 19:52:24）。若接口契约期望「预载发生时刻」，则字段名/语义不符，需要确认。

### 2.2 无 JSON

```console
$ cd /tmp/bb-cold-nodata && PYTHONPATH=/tmp/bb_libs python3 -c "import server; ..."
2026-12-16 19:52:59,388 ERROR 📦 启动预载跳过: /tmp/bb-cold-nodata/run_all_result.json 不存在 → _MEM.result 保持空缓存
HTTP 200
phase = None
preloaded = False
preloaded_date = None
preloaded_at = None
full_refreshed_at = 0
degraded = True
degraded_reason = 'no_full_result'
result = None
```

ERROR 日志带实际路径，进程不崩，Dashboard 200 且降级原因正确。通过。

### 2.3 额外发现（低风险）：合法 JSON 但不是对象会崩启动

```console
$ printf 'null' > run_all_result.json && python3 -c "import server; print('IMPORT_OK')"
  File "/tmp/cold_null/server.py", line 266, in preload_result
    gen_at = int(time.mktime(time.strptime(d.get('time'), '%Y-%m-%d %H:%M:%S')))
AttributeError: 'NoneType' object has no attribute 'get'

$ printf '[]' > run_all_result.json && ...
AttributeError: 'list' object has no attribute 'get'
```

非法 JSON 文本会被 `except Exception` 捕获并保持空缓存；但 `null` / `[]` 解析成功后在 `d.get('time')` 处抛 `AttributeError`（未捕获），server 无法启动。当前 `run_all.py` 只写对象，触发概率低；但「解析失败不崩」的承诺只覆盖了 JSONDecodeError。

`time` 字段缺失时行为：WARNING + 回退文件 mtime，`preloaded_at=None`、`full_refreshed_at=mtime`，服务可启动。

---

## 3. `/api/refresh-light` 与 `/api/run`

### 3.1 refresh-light 时延（真实 HTTP，6 次）

```console
$ curl -X POST http://localhost:5055/api/refresh-light
refresh-light #1 HTTP=200 time=5.441820s body={"light_refreshed_at":1797422329,"ok":true}
refresh-light #2 HTTP=200 time=1.040376s body={"light_refreshed_at":1797422330,"ok":true}
refresh-light #3 HTTP=200 time=1.094375s body={"light_refreshed_at":1797422331,"ok":true}
refresh-light #4 HTTP=200 time=5.047376s body={"light_refreshed_at":1797422336,"ok":true}
refresh-light #5 HTTP=200 time=0.975393s body={"light_refreshed_at":1797422337,"ok":true}
refresh-light #6 HTTP=200 time=1.185873s body={"light_refreshed_at":1797422339,"ok":true}
```

最大 5.44s，均 ≤10s 且 `ok:true`。通过（本次未复现「12–18 秒」，但新浪 403/读超时在同一时段真实出现，见第 4 节）。

### 3.2 忙时行为：不通过

`job_busy` 在仓库中不存在：

```console
$ grep -rn "job_busy" --include='*.py' --include='*.html' .
# 无匹配
```

实测：先 POST `/api/run`，0.5s 后 POST `/api/refresh-light`：

```text
19:53:40.351 POST /api/run in flight; now POST /api/refresh-light
api_refresh_light_busy HTTP=200 time=8.231591s
refresh-light body: {"light_refreshed_at":1797422028,"ok":true}
api_run HTTP=200 time=7.606731s
```

预期：忙时应快速返回 `skipped:job_busy`；实际：被全局 `_LOCK` 阻塞 8.23s，等 full_refresh 结束后照常执行并返回 `ok:true`。`/api/run` 持锁期间 `/api/dashboard` 也阻塞：

```text
api_dashboard_during_run HTTP=200 time=7.251364s
api_run HTTP=200 time=7.759657s
```

如果 `run_all.py` 跑到 180s 超时，refresh-light / dashboard 也会被阻塞到接近 180s，直接违反 ≤10s 目标。**这是本批最明确的失败项。**

### 3.3 `/api/run` 完成后的 preloaded 语义

```text
{
  'phase': '冰点/退潮',
  'preloaded': False,
  'preloaded_date': None,
  'preloaded_at': None,
  'light_refreshed_at': 1797422028,
  'full_refreshed_at': 1797422027,
  'degraded': False,
  'degraded_reason': None
}
```

`/api/run` 7.6s 返回 200，不挂起；完成后 `preloaded=false`，三字段清空。通过。

---

## 4. 新浪降级注入

### 4.1 三类失败注入（确定性 payload）

为排除外网波动，先注入一次成功的新浪响应建立「上次成功值」，再分别注入失败：

```text
[seed] key='sh000001=' price=3000.0 last_success_at=1797422113 status='ok' degraded=False
[fail:TimeoutError]        same_values=True price=3000.0 status='down' degraded=True last_success_at=1797422113 unchanged=True
[fail:HTTPError-403]       same_values=True price=3000.0 status='down' degraded=True last_success_at=1797422113 unchanged=True
[fail:RemoteDisconnected]  same_values=True price=3000.0 status='down' degraded=True last_success_at=1797422113 unchanged=True
[recover] price=3100.0 status='ok' degraded=False last_success_at=1797422122 advanced=True
[dashboard degraded]
  realtime.sina={'sh000001=': {... 'price': 3100.0 ...}}
  datasources.sina_hq={'degraded': True, 'last_success_at': 1797422122, 'status': 'down', ...}
  top.degraded=False
```

三种失败都保留上次指数、`status=down`、`degraded=true`、`last_success_at` 不变；恢复后 `status=ok`、`degraded=false`、`last_success_at` 前进。通过。

注入方式说明：真实 `run_all.http_get_bytes` 对超时/403/RemoteDisconnected 统一捕获并返回 `None`（见 `run_all.py:145-151`），所以这里在 `server.http_get` 层对 `hq.sinajs.cn` 返回 `None`，与生产失败路径一致。

### 4.2 真实网络 403 / 超时

同一时段真实抓取出现：

```text
WARNING ⚠️ http_get 失败 (第1次, 重试中): https://hq.sinajs.cn/list=sh000001... HTTPError: HTTP Error 403: Forbidden
WARNING ✅ https://hq.sinajs.cn/list=sh000001 重试第 1 次成功
```

Flask 运行日志中的真实降级/恢复：

```text
19:58:48 WARNING 📉 新浪指数拉取失败 → 保留上次成功值(3条, last_success_at=1797422027), sina_hq 标降级
19:58:49 INFO 🔄 轻量刷新 OK | ZT:32 QS:97 指数:3(降级,沿用上次)
19:58:50 INFO 🔄 轻量刷新 OK | ZT:32 QS:97 指数:3
...
19:58:56 WARNING 📉 新浪指数拉取失败 → 保留上次成功值(3条, last_success_at=1797422330), sina_hq 标降级
19:58:57 INFO 🔄 轻量刷新 OK | ZT:32 QS:97 指数:3
```

恢复后 `/api/dashboard`：

```text
sina_hq= {"degraded": false, "last_success_at": 1797422338, "status": "ok", ...}
```

### 4.3 观察（main 既有）：新浪 key 带 `=`

```text
$ python3 -c "import server; print(list(server.fetch_sina(['sh000001'])))"
keys= ['sh000001=']
```

`fetch_sina` 用 `line.split('"')[0].split('_')[-1]` 取代码，得到 `sh000001=`（尾部 `=`）。页面前端 `labels={sh000001:'上证',...}` 匹配不到，指数条实际显示：

```text
sh000001= -0.15% · sz399001= +0.32% · sz399006= +1.29%
```

该解析代码在 `18d7752` 与 HEAD 完全相同，不是本批引入；但会影响第 4 项「保留指数」在页面上的可读性，建议单独修。

另：新浪降级时 `datasources.sina_hq.degraded=true`，但 Dashboard 顶层 `degraded` 仍为 `false`（顶层只反映 full_refresh / 数据过期）。若前端/告警只看顶层，会漏掉指数降级。

---

## 5. 浏览器实看

用桌面 Chrome（CDP 9222）打开 `http://localhost:5055/`，5 秒后抓取 DOM + 控制台：

```json
{
  "probe": {
    "title": "打板系统 v3.3",
    "sub": "交易日 20261216 · 生成于 2026-12-16 19:55:44 · 1 分钟前",
    "ds_status_exists": false,
    "idx_bar": "sh000001= -0.15% · sz399001= +0.32% · sz399006= +1.29%",
    "banner_display": "block",
    "strategy_sections": 10,
    "body_has_phase": true,
    "body_has_refresh_seconds": false
  },
  "events": [
    {
      "type": "exception",
      "text": "Uncaught (in promise)",
      "desc": "TypeError: Cannot set properties of null (setting 'innerHTML')\n    at loadStatic (http://localhost:5055/:378:52)"
    },
    {
      "type": "log.error",
      "text": "Failed to load resource: the server responded with a status of 404 (NOT FOUND)",
      "url": "http://localhost:5055/favicon.ico"
    }
  ]
}
```

- 页面正常渲染：情绪横幅、10 个策略区块、指数条都有。
- 控制台只有 **main 既有 L211 问题**（`renderAll` 用 `#sub.innerHTML=...` 覆盖掉其中的 `#ds_status`，随后 `loadStatic` 在 index.html:378 对 null 赋值）和 favicon 404；没有本批新增错误。
- **刷新时间展示受 L211 影响**：`body_has_refresh_seconds=false`，`#ds_status` 不存在，`loadStatic` 第 5 步（`light_refreshed_at` / `full_refreshed_at`）永远执行不到。后端新字段值正确，但页面看不到；修复 L211 后才能验证展示。
- 页面加载前已确认 `pages/index.html` 在 `18d7752..HEAD` 无 diff，L211 在 `18d7752` 同样存在。

截图：[page_5055.png](computer:///workspace/banban-system-nk2lqzp3/verification/artifacts/page_5055.png)

---

## 6. `start.sh`、`backtest --stats`、CI

### 6.1 start.sh

```console
$ ln -sfn /tmp/bb-head /workspace/banban-system
$ cd /workspace/banban-system && bash start.sh
exit=0 elapsed=8s
✅ 策略引擎跑完 (7秒)
✅ 数据新鲜度校验通过: 20261216
✅ 页面自检通过 (无硬编码股票)
✅ 页面 STRATS 顺序与 manifest front.order 一致
⚠️ 部署跳过 (CLI 不可用)
```

JSON 新鲜度：

```text
today=20261216
date= 20261216 time= 2026-12-16 19:52:24
sentiment.phase='冰点/退潮'
sentiment.blow_up_true_rate=67.9
sentiment.max_lianban=3
```

`pages/index.html` 硬编码股票检查：`grep -cE '"cd">[0-9]{6}<'` = 0。

### 6.2 `backtest.py --stats` 与 18d7752 零 diff

```console
$ cd /tmp/bb-base && python3 backtest.py --stats > /tmp/stats_base.txt
$ cd /tmp/bb-head && python3 backtest.py --stats > /tmp/stats_head_after.txt
$ diff -u /tmp/stats_base.txt /tmp/stats_head_after.txt; echo $?
0
$ sha256sum /tmp/stats_base.txt /tmp/stats_head_after.txt
0d05d62b1ebc7748a574fdbdb78d7d652eab9a9845fde407e45fde1c7c495e39  /tmp/stats_base.txt
0d05d62b1ebc7748a574fdbdb78d7d652eab9a9845fde407e45fde1c7c495e39  /tmp/stats_head_after.txt
```

输出 18 行，逐字节一致；`git diff 18d7752..HEAD -- backtest.py` 也为空。

### 6.3 仓库测试（附加）

```console
$ PYTHONPATH=/tmp/bb_libs python3 -m pytest -q
40 passed, 3 skipped, 4 subtests passed in 0.42s
```

### 6.4 CI：BLOCKED

```console
$ gh auth status
You are not logged into any GitHub hosts.

$ gh run list --branch port/server-preload-20261216
gh: To use GitHub CLI in automation, set the GH_TOKEN environment variable.

$ curl https://api.github.com/repos/zhanluohu/banban-system/actions/runs?branch=...
API rate limit exceeded
```

无法确认该分支的 Actions 结果，需要在有 `GH_TOKEN` 的环境补跑。

---

## 失败项与问题清单

### 本批失败（需要处理）

1. **忙时 `skipped:job_busy` 未实现（检查 3 不通过）**
   - 证据：`grep job_busy` 无匹配；`/api/run` 进行中 POST `/api/refresh-light` 返回 `HTTP 200 time=8.231591s {"ok":true}`，而非 `skipped:job_busy`。
   - 影响：full_refresh 最长 180s，期间 refresh-light / dashboard 会被全局 `_LOCK` 阻塞，无法保证 ≤10s。
   - 位置：`/tmp/bb-head/server.py:417-432`（`api_run` / `api_refresh_light` 直接 `with _LOCK`，无 try-acquire / 忙标记）。

2. **验收前提「main 未动」不成立；字面 diff 不是仅 server.py（检查 1 口径问题）**
   - `origin/main` 已从 `18d7752` 前进到 `751df11`（19:50:50，晚于分支 HEAD），`git diff origin/main..HEAD --stat` 输出 4 个文件。
   - 按指定基线 `18d7752..HEAD` 只有 `server.py`；`merge-tree` 无冲突。
   - 处理：先 rebase/merge 当前 main，再按 `origin/main..HEAD` 验收；或明确固定基线 `18d7752`。

### 低风险 / 建议

3. `preload_result()` 对合法非对象 JSON（`null` / `[]`）抛未捕获 `AttributeError`，server 启动失败。建议在 `d.get` 前校验 `isinstance(d, dict)`（`/tmp/bb-head/server.py:258-269`）。
4. 预载日志打印 `sentiment.blow_up_rate`（59.1），而 main 已统一展示 `blow_up_true_rate`（67.9），日志与 start.sh/页面口径不一致（`/tmp/bb-head/server.py:276-278`）。
5. `api_dashboard` 在锁外读取 `_PRELOAD` 三字段（`/tmp/bb-head/server.py:525-527`），与 `full_refresh` 的锁内更新存在极窄竞态；建议在同一个 `with _LOCK` 内取快照。
6. `/api/dashboard` 每个 stale 请求都 `threading.Thread(target=light_refresh)`，无任务去重；启动时实测出现两次并发轻量刷新（flask.log 19:53:19 两条 OK）。这是 main 既有逻辑，但与「忙时 job_busy」缺失同源，建议一并做 job 状态机。

### 已知 main 既有（不计入本批失败）

- `pages/index.html:211` 的 `#sub.innerHTML` 覆写导致 `#ds_status` 被销毁，`loadStatic` 在 `:378` 抛 `Uncaught (in promise) TypeError`；刷新时间/数据源徽章不展示。
- `fetch_sina` 返回 key 带尾部 `=`（`sh000001=`），页面指数条显示原始 key。
- `favicon.ico` 404。
- `start.sh` 写死 `cd /workspace/banban-system`（本次用软链绕过）。
- Flask 在 PEP 668 下需要 `/tmp/bb_libs` + `PYTHONPATH`（本次环境已绕过）。

## 复核命令与环境

```text
工作目录（验收产物）：/workspace/banban-system-nk2lqzp3
分支检出：/tmp/bb-head  (verify/port-server, bde439a)
基线检出：/tmp/bb-base  (verify/base, 18d7752)
软链：/workspace/banban-system -> /tmp/bb-head
Flask：PYTHONPATH=/tmp/bb_libs（Flask 3.1.3）
系统日期：2026-12-16（Asia/Shanghai）
```
