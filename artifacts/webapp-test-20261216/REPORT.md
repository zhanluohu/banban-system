# 绑定技能实测报告 · 2026-12-16

> 执行人：测试工程师（本任务沙箱）
> 被测对象：`pages/index.html`（本地 Flask 5055 / 本地静态 8080）与线上 `https://37q43okmd7zywz20dm3.traesite.cn/`
> 环境：Linux，系统日期 2026-12-16，Python 3.13.5，Flask 3.1.3，Google Chrome 157（Xvfb :99）

## 0. 结论先行

1. **`webapp-testing` 技能在本环境中不存在**，不是"有但坏了"。证据：
   - 本会话可用技能清单只有 `TRAE-browseruse`、`skill-creator`、`trae-remote-official:chrome-devtools:chrome-devtools`、`trae-remote-official:chrome-devtools:chrome-performance`；
   - `/data/user/skills` 为空目录；`/data/user/plugins` 下只安装了 `chrome-devtools` 一个插件；
   - 仓库 `skills/` 下 11 个目录（creative-toolkit、stock-analysis、token-optimizer 等）**没有任何一个**是 webapp-testing，`grep -ri webapp` 全库无命中。
   - 因此「把 webapp-testing 真跑一遍」这一条无法执行；改用真正绑定的 `TRAE-browseruse` 完成了等价的页面加载 + 控制台检查（见第 2 节）。
2. 真正绑定且**可以跑**的只有 `TRAE-browseruse`：三个 URL 全部真实打开、真实取控制台/网络、真实截图，**0 条控制台报错**。
3. `chrome-devtools` / `chrome-performance` 背后是同一个 MCP server（`npx chrome-devtools-mcp@latest`，v1.16.0），该 server **在本沙箱里不可用**：所有工具调用超时，其中一次返回协议级错误 `Target.setDiscoverTargets timed out`。
4. `skill-creator` 是"创建技能"的元技能，本次没有创建技能的需求，触发条件不满足，未执行（不属于缺陷）。

## 1. 技能可用性逐条判定

| 技能 | 能不能用 | 实际产出 | 报错 / 缺什么 |
|---|---|---|---|
| `webapp-testing`（用户指定） | **不存在** | 无 | 环境里没有该技能：`/data/user/skills` 空、插件只有 chrome-devtools、仓库 skills/ 无此目录 |
| `TRAE-browseruse` | **可用** | 3 个 URL 的网络/控制台/DOM 证据 + 3 张截图 + 1 次按钮交互回归 | 无报错。注意 `browser_evaluate` 的参数是 `script` 不是 `function`，用错会静默返回 `EVAL ERR undefined` |
| `trae-remote-official:chrome-devtools:chrome-devtools` | **不可用** | 无（只有失败证据） | 5 次调用全部超时：`list_pages`×3、`new_page`×1、`take_screenshot`×1（后者报 `Target.setDiscoverTargets timed out. Increase the 'protocolTimeout' setting`）、`lighthouse_audit`×1。MCP 进程存在（pid 15492，chrome-devtools-mcp 1.16.0），但它自己拉起的 Chrome（pid 16008，`--remote-debugging-pipe`）CDP 握手不通 |
| `trae-remote-official:chrome-devtools:chrome-performance` | **不可用** | 无 | 与上一条同一 MCP server，`lighthouse_audit` 同样超时，无法取 Lighthouse/性能 trace |
| `skill-creator` | 可用但**不适用** | 无 | 仅在"创建/新增技能"时触发；本次无创建需求，未生成任何文件 |

## 2. 实测执行记录（TRAE-browseruse 真跑）

### 2.1 起服务

```bash
# 后端（Flask 5055，含 /api/dashboard 与静态页）
cd /workspace/banban-system-imo21d1b && python3 -u server.py
# 静态托管（模拟纯静态站）
cd /workspace/banban-system-imo21d1b && python3 -m http.server 8080 --directory pages
```

`bash start_flask.sh` 在本工具沙箱里返回 `❌ Flask 启动失败`（日志为空）：该脚本用 `nohup ... &` 起进程，命令结束后子进程被沙箱回收，3 秒后的健康检查自然连不上。换成常驻后台方式启动即成功 —— 属**执行环境差异，不是代码缺陷**。

### 2.2 三个入口的结果

| 入口 | Document | 数据请求 | 控制台消息 | 关键渲染 | 截图 |
|---|---|---|---|---|---|
| `http://127.0.0.1:5055/`（Flask） | 200 | `/api/dashboard?t=...` **200**（4 ms）；东财涨停池 JSONP 200（122 ms） | **0 条** | 标题「打板系统 v3.3」；`冰点/退潮 · 追板暂停`；交易日 20261216；`5/7 数据源在线`；11 个板块块；正文 2258 字符；无 `NaN` / `undefined` | [local-5055-dashboard.jpg](computer:///workspace/banban-system-imo21d1b/artifacts/webapp-test-20261216/local-5055-dashboard.jpg) |
| `https://37q43okmd7zywz20dm3.traesite.cn/`（线上） | 200（118 ms） | `run_all_result.json` **200**（61 ms）；东财 JSONP 200 | **0 条** | 同上；`数据健康 🟢 健康`；交易日 20261216；正文 2628 字符 | [online-traesite.jpg](computer:///workspace/banban-system-imo21d1b/artifacts/webapp-test-20261216/online-traesite.jpg) |
| `http://127.0.0.1:8080/index.html`（纯静态） | 200 | `/api/dashboard` **404**；`./run_all_result.json` **404**；东财 JSONP 200 | **0 条** | 按设计降级：`❌ 后端离线 + 静态 JSON 也找不到 (HTTP 404)`，正文仅 105 字符（无表格数据） | [static-8080.jpg](computer:///workspace/banban-system-imo21d1b/artifacts/webapp-test-20261216/static-8080.jpg) |

第三条的 404 是**预期行为**，不是 bug：`.gitignore` 明确写着 `pages/run_all_result.json` 由 `start.sh` 从根目录 `cp` 过去，本次没跑 `start.sh` 所以副本不存在。

### 2.3 交互回归（点按钮 → 看网络和控制台）

真实点击页头 `🔄 刷新快照`（`onclick="loadStatic()"`）后：

- 新增请求：`/api/dashboard?t=1797434194200` → **200（3 ms）**
- 控制台：**仍为 0 条消息**
- 页面状态保持 `冰点/退潮`

## 3. 顺带做的数据契约抽查

```text
api.phase            = 冰点/退潮
json.sentiment.phase = 冰点/退潮      # 一致
json.date            = 20261216       # = 今天
api.degraded         = False None
```

页面显示的 phase 与 `run_all_result.json` 的 `sentiment.phase` 一致，`/api/dashboard` 未进入降级态。

## 4. 本次新增的「已知失败 / 残余差异」

1. **chrome-devtools MCP 不可用**（阻断级，影响 chrome-devtools 与 chrome-performance 两个技能）。现象：工具调用超时；一次返回 `Target.setDiscoverTargets timed out`。已确认不是配置缺失（`.mcp.json` 与 `plugin-mcp-servers.json` 均正确指向 `chrome-devtools-mcp@latest`，进程已拉起）。
2. **静态直挂 `pages/` 时看板无数据**：需先跑 `start.sh` 生成 `pages/run_all_result.json` 副本；否则降级为一行提示（无控制台报错）。
3. **`start_flask.sh` 的 `nohup &` 在受限沙箱里会被回收**：健康检查误判为启动失败。真实机器上不受影响，但自动化测试里不能用它起服务。
4. **`browser_evaluate` 参数名陷阱**：必须用 `{script: "..."}`（顶层 `return`），写成 `{function: ...}` 只会得到 `EVAL ERR undefined`，容易误判成页面问题。

## 5. 复现命令

```bash
cd /workspace/banban-system-imo21d1b
python3 -u server.py &                       # 5055
python3 -m http.server 8080 --directory pages &   # 8080
curl -s http://127.0.0.1:5055/api/dashboard | head -c 200
# 浏览器侧（TRAE-browseruse）：browser_navigate → browser_console_messages
#                            → browser_network_requests → browser_take_screenshot
```

## 6. 附件

- [local-5055-dashboard.jpg](computer:///workspace/banban-system-imo21d1b/artifacts/webapp-test-20261216/local-5055-dashboard.jpg) — Flask 5055 全页截图
- [online-traesite.jpg](computer:///workspace/banban-system-imo21d1b/artifacts/webapp-test-20261216/online-traesite.jpg) — 线上站全页截图
- [static-8080.jpg](computer:///workspace/banban-system-imo21d1b/artifacts/webapp-test-20261216/static-8080.jpg) — 纯静态 404 降级截图
- [api_dashboard.json](file:///workspace/banban-system-imo21d1b/artifacts/webapp-test-20261216/api_dashboard.json) — `/api/dashboard` 原始响应（13935 字节）
- [http.log](file:///workspace/banban-system-imo21d1b/artifacts/webapp-test-20261216/http.log) — 静态服务器访问日志
