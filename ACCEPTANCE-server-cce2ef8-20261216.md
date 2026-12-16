# banban-system `server.py` 六提交独立回归验收记录

- 验收对象：`origin/trae/agent-7cda5a782b4c5d79` 的父提交 `cce2ef8`（六个待验提交：`1df85d4` `b93376e` `d88e5a9` `9e3a6f5` `8487aaf` `cce2ef8`）
- 对照基线：`main` = `9a9872a`
- 执行时间：2026-12-16 19:12–19:30 CST（系统日期 = 当天，满足 `start.sh` 新鲜度闸门）
- 执行方式：只读验收，未修改任何业务代码、未新增依赖到仓库、未 commit / 未 push
- 检出位置：`/workspace/banban-system-bmvcv34f`（本地分支 `verify/cce2ef8`，HEAD = `cce2ef8`）
- 事实源：实际命令输出；下面每条都贴了命令与关键输出

## 0. 结论总表

| # | 待验项 | 判定 | 一句话结论 |
|---|--------|------|-----------|
| 1 | `git diff main..cce2ef8 --stat` 只含 server.py | **FAIL** | 多出 `history/2026-12-16_re18.json`、`history/2026-12-16_re19.json`（来自两个 `feat: update workspace` 提交） |
| 2 | 冷启动三字段派生 / preloaded 语义 / 缺文件不崩 | **PASS** | 三字段与 `result.sentiment` 全等；preload 期 `preloaded=true` 且 `full_refreshed_at`=JSON 生成时间；缺文件有 ERROR 日志、HTTP 200 |
| 3 | refresh-light ≤10s、job_busy、`/api/run` 不挂起 | **PASS** | 空闲 1.23s；run 期间 0.00s 返回 `skipped:job_busy`；`/api/run` 6.68s 返回，完成后 `preloaded=false` |
| 4 | 新浪失败降级保留上次值 + 标记/恢复 | **PASS**（注入验证） | 失败后 3 条旧值保留、`status=down`、`degraded=true`、`last_success_at` 不变；恢复后自动清标记 |
| 5 | 浏览器实看：四值与 JSON 一致、控制台无报错 | **部分 FAIL** | 四值一致；控制台有 1 条 `Unhandled Promise rejection`，但 `pages/index.html` 未改、main 上同样复现 → 非本批引入 |
| 6 | `bash start.sh` exit 0、`backtest.py --stats` 与 main 零 diff | **PASS** | exit 0（7 秒）、新鲜度 20261216 通过、无硬编码股票；stats 输出 md5 完全相同 |

---

## 1. 环境与前置（含踩到的环境差异）

```text
$ date
2026年 12月 16日 星期三 19:12:55 CST
$ python3 -V
Python 3.13.5
$ python3 -c "import flask"
ModuleNotFoundError: No module named 'flask'          # 冷启动无 Flask，符合预期
```

处理方式（只影响验收环境，不进仓库）：

1. **start.sh 写死路径**：第 6 行 `cd /workspace/banban-system`，沙箱无此目录 → 建软链，未改脚本
   ```text
   $ ln -sfn /workspace/banban-system-bmvcv34f /workspace/banban-system
   $ readlink -f /workspace/banban-system
   /workspace/banban-system-bmvcv34f
   ```
2. **Flask 安装（PEP 668 + HOME 不可写）**：`pip install --break-system-packages flask` 直接失败，原因是 `HOME=/home/trae` 不存在：
   ```text
   ERROR: Could not install packages due to an OSError: [Errno 13] 权限不够: '/home/trae'
   ```
   改为 `--target` 落地后注入 `PYTHONPATH`：
   ```text
   $ python3 -m pip install --break-system-packages --target /tmp/bb_libs flask
   Successfully installed blinker-1.9.0 click-8.4.2 flask-3.1.3 itsdangerous-2.2.0 jinja2-3.1.6 markupsafe-3.0.3 werkzeug-3.1.9
   $ PYTHONPATH=/tmp/bb_libs python3 server.py     # 启动方式
   ```
3. **网络**：`pull`/`pypi`/东财可用；`hq.sinajs.cn` 在本沙箱返回 `Forbidden`（403），正好真实触发新浪降级分支（见第 5 节）。
4. **分支获取**：`git fetch` 成功，未使用共享盘 bundle（`/trae/shared/.../banban-server-updates-20261216.bundle` 未被读取，保持原样，未删除）。
5. `server.py` 的 `HAS_FLASK` 兜底是既有的**死代码**：文件顶部无条件执行 `app = Flask(...)`，没装 Flask 时 import 直接 `NameError`，不会走内置 `http.server`。属 main 既有问题，不在本批 diff 内，仅记录。

---

## 2. 第 1 项：diff 只应包含 server.py —— FAIL

```text
$ git diff main..cce2ef8 --stat
 history/2026-12-16_re18.json | 148 +++++++++++++++++++++++++++
 history/2026-12-16_re19.json | 148 +++++++++++++++++++++++++++
 server.py                    | 236 +++++++++++++++++++++++++++++++------------
 3 files changed, 467 insertions(+), 65 deletions(-)

$ git diff main..cce2ef8 --name-status
A	history/2026-12-16_re18.json
A	history/2026-12-16_re19.json
M	server.py
```

定位来源：

```text
$ git log --oneline --name-status cce2ef8 --not main
3e4bc8c feat: update workspace
A	history/2026-12-16_re19.json
2c33285 feat: update workspace
A	history/2026-12-16_re18.json
```

- 六个待验提交本身**只动了 server.py**；这两个文件由夹在中间的 `2c33285`（re18）、`3e4bc8c`（re19）两个 `feat: update workspace` 运行产物提交带入。
- `main..cce2ef8` 实际是 8 个提交，不是 6 个；`origin/trae/agent-7cda5a782b4c5d79` 的 tip `85a86da`（`feat: update workspace`）在 `cce2ef8` 之上，未纳入本次验收。
- 影响面已量化：这两个 history 文件**不影响** `backtest.py --stats` 输出（见第 7 节零 diff），但会让"只动 server.py"的承诺不成立，且把盘中运行产物混进了功能提交。
- 建议（交后端开发）：`git rebase -i` 丢弃两个 workspace 提交或拆成独立 PR；不在本次验收内代改。

其余六个提交存在性校验：

```text
1df85d4 ok   b93376e ok   d88e5a9 ok   9e3a6f5 ok   8487aaf ok   cce2ef8 ok
```

---

## 3. 第 2 项：冷启动两种情形 —— PASS

### 3.1 实机冷启动（有 `run_all_result.json`），19:15:41 起

启动日志：

```text
2026-12-16 19:15:41,798 INFO 📦 启动预载 OK: 数据日期=20261216 生成时间=2026-12-16 19:15:14 full_refreshed_at=1797419714 情绪=冰点/退潮 炸板=59.1% 最高板=3 (preloaded=true)
2026-12-16 19:15:41,806 INFO 🧠 完整刷新 run_all.py 开始...
2026-12-16 19:15:49,726 INFO 🧠 完整刷新 OK | 日期:20261216 情绪:冰点/退潮
2026-12-16 19:15:55,015 INFO 🔄 轻量刷新 OK | ZT:32 QS:97 指数:0(降级,沿用上次) 实时:20
```

每 1s 采一次 `/api/dashboard`（elapsed, preloaded, preloaded_at, full_refreshed_at, light_refreshed_at, phase）：

```text
(0.0, True,  '2026-12-16 19:15:14', 1797419714, 0,          '冰点/退潮')
(5.1, True,  '2026-12-16 19:15:14', 1797419714, 0,          '冰点/退潮')
(6.1, False, None,                  1797419749, 0,          '冰点/退潮')
(11.1,False, None,                  1797419749, 1797419755, '冰点/退潮')
```

判定：

- **preloaded 语义正确**：整轮 `run_all.py`（19:15:41.8→19:15:49.7，约 8s；采样 0–5.1s 段）期间 `preloaded=true`、`preloaded_at`=JSON 的 `time`、`full_refreshed_at`=`1797419714`（= 19:15:14，JSON 生成时间，不是当前时间）；刷新完成瞬间翻为 `false`，`full_refreshed_at` 更新为 19:15:49（本轮完成时间）。
- 全程 HTTP 200，页面不空窗（旧数据 + preloaded 标记），无挂起。
- `light_refreshed_at=0 → 1797419755` 说明启动轻量刷新约 5s 完成（新浪 403 走降级仍算成功）。

### 3.2 确定性用例：有 / 无 JSON（模块级冷启动，独立进程）

```text
############ CASE A1: 有 run_all_result.json ############
📦 启动预载 OK: ... full_refreshed_at=1797419774 ... (preloaded=true)
_PRELOAD: {'preloaded': True, 'date': '20261216', 'at': '2026-12-16 19:16:14'}
dashboard HTTP 200
  phase='冰点/退潮' blow_up_rate=59.1 max_lb=3
  result.sentiment= {'phase': '冰点/退潮', 'blow_up_rate': 59.1, 'max_lianban': 3}
  三字段一致: True True True
  JSON.time=2026-12-16 19:16:14 → expected epoch=1797419774, dashboard full_refreshed_at=1797419774, equal=True

############ CASE A2: 无 run_all_result.json ############
ERROR 📦 启动预载跳过: /tmp/cold_without/run_all_result.json 不存在 → _MEM.result 保持空缓存, preloaded=false
_MEM.result is None: True
_PRELOAD: {'preloaded': False, 'date': None, 'at': None}
dashboard HTTP 200
  phase=None blow_up_rate=None max_lb=None preloaded=False full_refreshed_at=0
  result.sentiment= {}
```

判定：

- 有 JSON：`phase/blow_up_rate/max_lb` 与 `result.sentiment.phase/blow_up_rate/max_lianban` **逐字段全等**（`_calc_phase` 重复规则已删，唯一规则源成立）。
- 无 JSON：**不崩**（进程正常、HTTP 200），有 `ERROR` 级日志说明跳过原因，三字段为 `null` 而不是伪造值，`preloaded=false`——符合"缺文件不得伪装成有数据"。
- `full_refreshed_at` 与 JSON `time` 的 epoch 精确相等，时间语义可复核。

复现脚本（`/tmp/harness_coldstart.py` 核心，`ROOT=/tmp/cold_with|/tmp/cold_without`）：

```python
import sys, os, time
sys.path.insert(0, ROOT); sys.path.insert(0, '/tmp/bb_libs'); os.chdir(ROOT)
import server
server._MEM['light_refreshed_at'] = int(time.time())   # 屏蔽 dashboard 60s stale 自动起线程
d = server.app.test_client().get('/api/dashboard').get_json()
sent = (d.get('result') or {}).get('sentiment') or {}
assert d['phase'] == sent['phase']
assert d['blow_up_rate'] == sent['blow_up_rate']
assert d['max_lb'] == sent['max_lianban']
```

---

## 4. 第 3 项：refresh-light / job_busy / `/api/run` —— PASS

实测（19:16:1x，branch 5055）：

```text
dashboard HTTP 200 t=0.02s
  phase dash='冰点/退潮' sentiment='冰点/退潮' equal=True
  blow_up_rate dash=59.1 sentiment=59.1 equal=True
  max_lb dash=3 sentiment.max_lianban=3 equal=True

--- /api/refresh-light (空闲) ---
  HTTP 200 elapsed=1.23s body= {"light_refreshed_at": 1797419774, "ok": true}

--- POST /api/run 期间并发 POST /api/refresh-light ---
  refresh-light during run: HTTP 200 elapsed=0.00s body= {"light_refreshed_at": 1797419774, "ok": true, "skipped": "job_busy"}
  /api/run: HTTP 200 elapsed=6.68s ok=True skipped=None full_refreshed_at=1797419781 (2026-12-16 19:16:21)
  dashboard after run: preloaded=False phase='冰点/退潮' full_at=1797419781
```

- `/api/refresh-light` 空闲 **1.23s**（≤10s），`ok:true`；新浪 403 时 `fetch_sina(max_retries=0, timeout=4)` 生效，没有把 2 重试 × 8s 的抖动放大。
- 任务忙时 **0.00s 立即返回** `skipped:"job_busy"`，不排队、不重复执行——`_JOB_LOCK` 语义成立。
- `/api/run` **6.68s 正常返回**，`ok:true`；完成后 `preloaded=false`、`preloaded_at=null`，`full_refreshed_at` 前进到本次完成时间。
- 启动约 8s 的完整刷新窗口内，按 1s 节奏连打 22 次 `GET /api/dashboard`，**无一次超时/报错**（采样表每行都有数据），说明 subprocess 期间已不再持 `_LOCK`；空闲态单次实测 0.02s。

### 改前基线（main `9a9872a`，5056 端口，同一台机器）

```text
19:25:19 完整刷新 OK / 19:25:21 轻量刷新 OK        # main 启动就绪
# 然后 POST /api/run，1s 后并发 GET /api/dashboard（客户端 10s 上限）
19:25:29 INFO 🧠 完整刷新 run_all.py 开始...
$ tail server_main2.log → 之后无 "完整刷新 OK"
$ curl -m 3 /api/dashboard → 000 t=3.002s（无响应）
/tmp/main-wt/run_all_result.json 已被写出（time=19:25:29）但 full_refresh 未记录完成
测试脚本整体 120s 被 timeout 杀掉（exit 124），两个并发请求都没拿到响应
```

- 结论：main 上 `/api/run` 期间 `/api/dashboard`、`/api/refresh-light` **一起被卡住**（`_LOCK` 包住 subprocess，且日志停在"开始"不再前进），这正是 `1df85d4` 要修的"刷新把服务锁死"；branch 上同一操作 0.02s 返回。改前/改后差异明确。
- 归因克制说明：main 的 `/api/run` 在我这里表现为**长时间不返回**，`run_all_result.json` 已写出却无完成日志；根因在 `_LOCK` 跨越子进程 + 请求互相阻塞这条路径，是否还有子进程管道阻塞需要后端在 main 上单独复现确认，不作为本批改动的失败项。

---

## 5. 第 4 项：新浪降级保留上次指数 / 恢复清标记 —— PASS（注入验证）

本沙箱 `hq.sinajs.cn` 返回 `Forbidden`（真实 403），冷启动从未成功过，因此"保留上次值"必须注入一次成功样本才能验，注入点只在测试进程内替换 `server.fetch_sina`，**未改仓库代码**：

```text
=== B) 新浪降级注入 ===
[1] 注入成功 → light_refresh=True, sina_indexes=3 条, degraded=False, last_success_at=1797419811
    datasources.sina_hq= {"status":"ok","degraded":false,"last_success_at":1797419811,...}
[2] 注入失败 → light_refresh=True, sina_indexes=3 条, 保留上次=True, degraded=True, last_success_at=1797419811
    datasources.sina_hq= {"status":"down","degraded":true,"last_success_at":1797419811,...}
    dashboard.realtime.sina={"sh000001":{"price":3401.23,"pct":0.55},"sz399001":{...},"sz399006":{...}}
    last_success_at 未变: True
[3] 恢复     → light_refresh=True, degraded=False, status='ok', last_success_at 更新=True
```

对应日志：

```text
WARNING 📉 新浪指数拉取失败 → 保留上次成功值(3条, last_success_at=1797419811), sina_hq 标降级
INFO 🔄 轻量刷新 OK | ZT:32 QS:97 指数:3(降级,沿用上次) 实时:20
INFO 🔄 轻量刷新 OK | ZT:32 QS:97 指数:3 实时:20          # 恢复后不再带降级标记
```

- 失败时**不覆盖** `_MEM['sina_indexes']`，dashboard 仍出 3 条旧指数，`datasources.sina_hq` 明确 `status=down` + `degraded=true` + `last_success_at`，不把过期值冒充实时值；恢复后标记清除、时间戳更新。
- 真实 403 场景下（冷启动无成功样本）：`sina_hq.status=down, degraded=true, last_success_at=null`，`realtime.sina={}`，不伪造数据，符合预期。
- 细节（非失败，供记录）：`/api/datasources` 单独探测时用的是 `max_retries=0, timeout=3`，该探测**只能读**降级状态，清标记只发生在下一次 `light_refresh`。

---

## 6. 第 5 项：浏览器实看 —— 四值一致，控制台有报错（非本批引入）

浏览器实看（桌面 Chrome 打开 `http://127.0.0.1:5055/`，强制新 URL 规避缓存）：

```json
{
  "href": "http://127.0.0.1:5055/?v=1797420532",
  "bPhase": "冰点/退潮 · 追板暂停",
  "bStats": "涨停 22\n炸板 13\n炸板率 59.1%\n最高板 3\n连板数 3",
  "sub": "交易日 20261216 · 生成于 2026-12-16 19:16:14 · 13 分钟前",
  "ds_status 存在": false
}
```

注意 `ds_status 存在: false`——数据源徽章与"轻量刷新/完整刷新 X 秒前"根本没有渲染出来，这正是下面那条控制台报错的直接后果。

对照 `run_all_result.json`（`server.py` 的 `/api/run` 在 19:16:14 生成）：

```text
date=20261216  time=2026-12-16 19:16:14
sentiment.phase=冰点/退潮  blow_up_rate=59.1  max_lianban=3
```

- phase、炸板率、最高板、刷新时间（`sub` 的"生成于"）**四项与 JSON 完全一致**；页面把 10 个策略块都渲染出来（`strategies` 子节点 10 个）。
- **控制台有 1 条 error**：
  ```text
  [{"level":"error","text":"Unhandled Promise rejection: Cannot set properties of null (setting 'innerHTML')"}]
  ```
- 归因证据：`pages/index.html` 在 `main..cce2ef8` 中**未被修改**（diff 只有 server.py + 两个 history），并且用 **main 代码（9a9872a）起 5056 端口同页**，控制台复现**同一条**报错：
  ```text
  CONSOLE_MAIN: [{"level":"error","text":"Unhandled Promise rejection: Cannot set properties of null (setting 'innerHTML')"}]
  bPhase: "冰点/退潮 · 追板暂停"  bStats: 炸板率 59.1% 最高板 3
  ```
  因此判定为**既有前端问题，不是这六个提交引入**；按"控制台无报错"的字面闸门仍记为 **FAIL**，交前端/既存缺陷清单处理。
- 已定位根因（供前端修复，不在本次代改范围）：[index.html](file:///workspace/banban-system-bmvcv34f/pages/index.html#L211) 的 `renderSub()` 用 `document.getElementById('sub').innerHTML = ...` 整体覆写 `#sub`，把子节点 `<span id="ds_status">` 一起抹掉；随后异步的 `loadStatic()` 走到 [第 378 行](file:///workspace/banban-system-bmvcv34f/pages/index.html#L378) 写 `document.getElementById('ds_status').innerHTML` 得到 `null` → TypeError，被 Promise 吞成 unhandled rejection。后果：**数据源健康徽章、以及"轻量刷新/完整刷新 N 秒前"整块都不渲染**（浏览器实测 `document.getElementById('ds_status') === null`），所以页面上的"刷新时间"只有 `sub` 里的"生成于 <JSON time>"，看不到后端 `light_refreshed_at/full_refreshed_at`。这条与 server.py 六提交无关，但会掩盖本批"预载时间语义"的可见性。
- 另有环境现象：`#idx_bar` 在此浏览器里显示 `sh000001= -0.15% · …`，该格式**不存在于页面源码**（源码 `labels[k]||k`，输出中文名），且 main 与 branch 表现完全相同，判为浏览器侧注入/自动化环境的显示现象，未计入对本批改动的判定。

---

## 7. 第 6 项：`start.sh` 与 `backtest.py --stats` —— PASS

### 7.1 `bash start.sh`

```text
START 2026-12-16 19:14:04
EXIT=0
END 2026-12-16 19:14:11                # 全程约 7 秒
```

关键片段：

```text
✅ 策略引擎跑完 (7秒)
✅ 已归档 2026-12-16_re20.json  共 15 只候选 (s1=1 s3=2 s5=0 ...)
✅ 数据新鲜度校验通过: 20261216
📊 情绪: 冰点/退潮 | 炸板率: 59.1% | 最高板: 3
⚙️ 追板: ❌暂停 → 空仓!
✅ 页面自检通过 (无硬编码股票)
⚠️ 部署跳过 (CLI 不可用)
```

独立复核：

```text
$ date '+%F %T %Z'          → 2026-12-16 19:27:47 CST
$ python3 -c "...print(d['date'], d['time'])"  → 20261216 2026-12-16 19:16:14
$ grep -qE '"cd">[0-9]{6}<' pages/index.html    → 无硬编码 (pass)
$ grep -nE "except[^:]*:\s*pass" server.py      → server.py 无 except: pass
$ grep -nE "except\s*:" server.py               → 无 bare except
```

### 7.2 `python3 backtest.py --stats` 与 main 零 diff

两棵树（`cce2ef8` 29 个 history vs `main` 27 个 history）分别跑，输出逐字节相同：

```text
$ diff -u /tmp/stats_main.txt /tmp/stats_cce2ef8.txt && echo ZERO_DIFF_STDOUT
ZERO_DIFF_STDOUT
$ md5sum /tmp/stats_main.txt /tmp/stats_cce2ef8.txt
70732b45780808ab94e1ce619dc366c6  /tmp/stats_main.txt
70732b45780808ab94e1ce619dc366c6  /tmp/stats_cce2ef8.txt
real 0m0.199s / 0m0.180s，exit 0
```

输出内容（两边一致）：`📊 信号健康度统计 (基于 2 天归档)`，合计 12 样本 / 12 已回填 / 胜率 66.7%。即多出的 `re18`/`re19` 归档**未改变**统计结果（同日快照不重复计入），第 1 项的"多余文件"对回测无功能影响。

---

## 8. 失败项与残余差异清单（本次更新）

| 级别 | 项 | 证据 | 归属 / 建议 |
|------|----|------|-------------|
| P1 | diff 范围超出 `server.py`：多出 `history/2026-12-16_re18.json`、`re19.json` | 第 2 节 `--name-status`；由 `2c33285`/`3e4bc8c` 引入 | 交后端整理提交历史；不影响 `--stats` |
| P2 | 前端控制台 1 条 `Unhandled Promise rejection: Cannot set properties of null`，数据源徽章与刷新时间行不渲染 | 第 6 节；根因 `index.html` L211 覆写 `#sub` 抹掉 `#ds_status`，L378 再写该节点为 null；main 同页复现、`index.html` 未改 | 既有前端缺陷，列入已知失败，不阻断本批 server.py |
| — | 本沙箱 `hq.sinajs.cn` 403 | `curl` 返回 `Forbidden` | 环境限制；降级分支因此被真实触发，`degraded=true` 表现正常 |
| — | `start.sh` 写死 `cd /workspace/banban-system` | 第 1 节 | 既有；验收用软链绕过，未改脚本 |
| — | Flask 未预装 + PEP 668 + `HOME=/home/trae` 不存在 | 第 1 节 pip 报错 | 环境；用 `--target /tmp/bb_libs` + `PYTHONPATH` 解决 |
| — | 启动窗口内每次 `/api/dashboard` 都起一个 `light_refresh` 线程，日志刷"跳过: 已有刷新任务在跑" | 19:14:36–19:15:54 日志，约 1 条/请求 | 不影响正确性；建议后端加"线程在飞"标记，避免线程与日志抖动 |
| — | main 上 `/api/run` 后服务整体无响应（改前基线） | 第 4 节 5056 实测 | 既有 P0，本批 `1df85d4` 已修 |
| — | `HAS_FLASK` 兜底为死代码（无 Flask 时 import 即 NameError） | `server.py` 第 16–22 行 | 既有；建议后端确认是否要真兜底，本次不评价为本批问题 |
| — | 分支 tip `85a86da feat: update workspace` 在 `cce2ef8` 之上，未验收 | `git log` | 若要让 tip 可发布，需复核该提交 |

验收后工作区状态（未提交、未推送，产物来自 `start.sh`）：

```text
$ git symbolic-ref -q HEAD
refs/heads/verify/cce2ef8
$ git status --short
 M pages/run_all_result.json
 M run_all_result.json
?? ACCEPTANCE-server-cce2ef8-20261216.md   # 本验收记录
?? history/2026-12-16_re20.json
```

## 9. 复现命令清单

```bash
# 0) 获取与检出（不动 main）
git fetch origin 'refs/heads/*:refs/remotes/origin/*'
git checkout -b verify/cce2ef8 cce2ef8

# 1) diff 范围
git diff main..cce2ef8 --stat
git diff main..cce2ef8 --name-status

# 2) 环境（沙箱专用）
ln -sfn /workspace/banban-system-bmvcv34f /workspace/banban-system
python3 -m pip install --break-system-packages --target /tmp/bb_libs flask

# 3) 冷启动（实机）
cd /workspace/banban-system && PYTHONPATH=/tmp/bb_libs python3 server.py   # 600s 内采样 /api/dashboard
#    启动日志看 "📦 启动预载" 与 full_refreshed_at

# 4) 冷启动（确定性，有/无 JSON）
mkdir -p /tmp/cold_with && cp server.py run_all_result.json -t /tmp/cold_with && cp -r pages /tmp/cold_with
cp -r /tmp/cold_with /tmp/cold_without && rm -f /tmp/cold_without/run_all_result.json
cd /tmp/cold_with && PYTHONPATH=/tmp/bb_libs python3 harness_coldstart.py with
cd /tmp/cold_without && PYTHONPATH=/tmp/bb_libs python3 harness_coldstart.py without

# 5) 接口
curl -s -X POST http://127.0.0.1:5055/api/refresh-light
curl -s -X POST http://127.0.0.1:5055/api/run &
sleep 1; curl -s -X POST http://127.0.0.1:5055/api/refresh-light    # → skipped:job_busy
curl -s http://127.0.0.1:5055/api/dashboard

# 6) 闸门
cd /workspace/banban-system && bash start.sh; echo EXIT=$?
python3 backtest.py --stats | md5sum        # 与 main 树对比

# 7) 浏览器
DISPLAY=:99 xdg-open http://127.0.0.1:5055/
```

## 10. 清理

- 已移除临时 worktree：`git worktree remove --force /tmp/main-wt`；`git worktree list` 只剩主检出。
- main 基线服务（5056）已停止；branch 服务（5055）保留运行，浏览器标签保留供查看。
- `/tmp/cold_*`、`/tmp/bb_libs`、`/tmp/harness_coldstart.py`、`/tmp/stats_*.txt` 为一次性验收中间件，位于 `/tmp`，不在仓库与交付目录内。
- 共享盘 bundle 未使用、未删除（`clone`/`fetch` 正常，无需备份路径）。
