# 安装到华为云（10 分钟）

> 这套系统 = 一个 Python 进程（抓行情 + 算信号 + 提供网页）。云服务器有公网 IP，**不需要隧道**，装完直接 `http://IP:端口` 就能用，数据是真·实时。

## 0. 买机器时怎么选

| 项 | 建议 |
|---|---|
| 规格 | 2 vCPU / 2GB 起（1C1G 也能跑，但抓数据时略慢） |
| 镜像 | **Ubuntu 22.04 LTS**（最省事）；CentOS 7/8、openEuler 也行 |
| 带宽 | 1~3 Mbps 够（只有网页和 JSON，下载量很小） |
| 地域 | 国内（访问东财/新浪/腾讯最稳，海外 IP 容易被限流） |
| 磁盘 | 40GB 系统盘足够 |

## 1. 上传代码（三种方式随便挑一种）

在**你本地电脑**的项目目录里：

```bash
# 方式一：scp 整个目录（推荐，已排除 .git/缓存/密钥）
tar czf /tmp/banban.tar.gz --exclude='.git' --exclude='.cache' --exclude='.live' \
    --exclude='logs' --exclude='__pycache__' --exclude='*.pyc' \
    --exclude='secrets.local.json' --exclude='state/login.txt' -C "$(pwd)/.." "$(basename "$(pwd)")"
scp /tmp/banban.tar.gz root@<公网IP>:/opt/

# 方式二：先 git push 到自己的仓库，再在服务器上 git clone

# 方式三：华为云控制台 → 文件上传
```

在**服务器上**：

```bash
cd /opt && tar xzf banban.tar.gz && cd banban-system && ls run_all.py
```

## 2. 一键安装

```bash
sudo bash deploy/install.sh --port 5055
```

想用 80 端口（就不用带端口号）：`sudo bash deploy/install.sh --port 80`
想自己定口令：`sudo bash deploy/install.sh --port 5055 --password 你的口令`

脚本会做：装 `python3/pip/curl` → `pip install flask` → **时区设成 Asia/Shanghai**（交易时段判断依赖它）→ 写 systemd 服务（崩溃 5 秒自动重启 + 开机自启）→ 探活 → 打印登录地址。

## 3. 放行端口（必做，不做就是打不开）

- **华为云安全组**：控制台 → 弹性云服务器 ECS → 安全组 → 入方向规则 → 添加 `TCP:5055`，源地址 `0.0.0.0/0`
- **服务器本机防火墙**（如果开了）：
  ```bash
  ufw allow 5055/tcp                       # Ubuntu
  firewall-cmd --add-port=5055/tcp --permanent && firewall-cmd --reload   # CentOS
  ```

## 4. 登录使用

| 用途 | 地址 |
|---|---|
| 手机/电脑快速登录 | `http://<公网IP>:5055/login?token=<口令>` ← **存书签，30 天不用再输** |
| 直接看盘面 | `http://<公网IP>:5055/` |
| 健康检查（免登录） | `http://<公网IP>:5055/health` |

口令在安装输出里，也存在服务器 `state/login.txt`。

**让静态站也变实时**（可选）：把现有静态站地址后面加
`?api=http://<公网IP>:5055&token=<口令>`，页面就会每 60 秒拉服务器实时数据（没有后端时自动回退快照）。

> 浏览器如果用 https 访问静态站、而后端是 http，会被浏览器拦（混合内容）。稳妥做法：直接用后端地址访问页面，或给后端配域名 + HTTPS。

## 5. 日常运维

```bash
systemctl status banban          # 状态
journalctl -u banban -f          # 实时日志
systemctl restart banban         # 重启（改完代码/口令）
tail -f logs/server.out          # 应用输出
```

- **更新代码**：覆盖项目文件后 `systemctl restart banban`（保留 `state/`、`history/`、`logs/`）
- **改口令**：`vi state/login.txt` 改成新口令 → `systemctl restart banban`
- **看当日信号日志**：`cat logs/journal-$(date +%Y%m%d).md`、`tail logs/signal_log.jsonl`
- **周度统计**：`python3 tools/trade_stats.py --weeks 4`
- **录入持仓盯盘**：编辑 `state/holdings.json` 后 `python3 tools/positions_watch.py`

## 6. 数据写入哪里（备份就备这些）

| 目录/文件 | 内容 | 要不要备份 |
|---|---|---|
| `state/login.txt` | 登录口令 | ✅ |
| `state/holdings.json` | 你的持仓 | ✅ |
| `state/trades.json` | 成交记录（连亏熔断用） | ✅ |
| `state/account.json` | 账户权益（回撤熔断用） | ✅ |
| `history/` | 每日归档（回测与情绪对比） | ✅ |
| `logs/` | 信号日志 / 交易日志 | 建议 |
| `run_all_result.json` | 最新快照 | 不用（会重算） |

## 7. 可能踩到的坑

| 现象 | 原因 / 解决 |
|---|---|
| 打不开页面 | 安全组没放行端口；或 `systemctl status banban` 看服务是否在跑 |
| 页面能开但数据空 | 首次要抓 1~3 分钟；`journalctl -u banban` 看是否有「数据源健康」告警 |
| 提示 `externally-managed-environment` | 用 Ubuntu 24 时 pip 被锁，脚本已自动加 `--break-system-packages`；手动装也加这个参数 |
| 时间不对（情绪阶段错） | 时区没设：`sudo timedatectl set-timezone Asia/Shanghai` |
| 东财接口偶发 403 | 免费源限流，系统已有腾讯/新浪兜底；持续失败就在安全组换台机器 IP 或加个代理 |
| 想用域名 + HTTPS | 域名绑定 IP 后，用 Nginx 反代 `127.0.0.1:5055` + certbot 签证书；正规域名需备案，纯 IP 访问不需要 |

## 8. 安全提醒

- 口令就是唯一钥匙，别发群里；`state/login.txt` 权限已设 600。
- 不需要 22 端口对外时，安全组只放行你的常用端口。
- 这套系统只做计算和展示，**不接券商交易接口**，不会被代下单。

---

## 9. 以后怎么更新（两种，任选一种）

> 核心：只覆盖**代码**，`state/`（口令/持仓/成交）、`history/`、`logs/` 一律不动；
> 更新前自动备份到 `/tmp/banban-backup-<时间>.tgz`，跑完自动探活，失败会打印回滚命令。

### 方式 A：从 GitHub 直拉（最省事，前提是仓库能公开访问）

```bash
# 1) 本地: 提交并推送（Trae 这边改完我已经 push 过, 你也可以自己 git push）
git push origin main

# 2) 服务器: 一条命令拉最新并重启
cd /opt/banban-system && sudo bash deploy/update.sh --git
```

输出会显示拉到哪个版本（`版本 3c6bc30`）和探活结果。**仓库是私有的就用方式 B**（服务器没 token 拉不了）。

### 方式 B：传更新包（私有仓库 / 只想灰度某次改动）

```bash
# 1) 本地打「只含代码」的包（自动排除 state/logs/.git/密钥/快照）
bash tools/pack_release.sh
#   ✅ 更新包: ../banban-update-20270101-1930.tar.gz

# 2) 上传 + 更新
scp banban-update-20270101-1930.tar.gz root@<公网IP>:/tmp/u.tgz
ssh root@<公网IP> 'cd /opt/banban-system && bash deploy/update.sh --file /tmp/u.tgz'
```

### 常用变体

```bash
bash deploy/update.sh --git --branch main          # 指定分支
bash deploy/update.sh --dir /tmp/newcode           # 直接用某个目录覆盖（调试用）
bash deploy/update.sh --file /tmp/u.tgz --no-restart   # 只换代码不重启
```

### 出问题怎么办

```bash
# 回滚到更新前的 state/history（代码用 git 回退或重传旧包）
tar xzf /tmp/banban-backup-20270101-1930.tgz -C /opt/banban-system
systemctl restart banban
journalctl -u banban -n 80 --no-pager
```

> ⚠️ 一个坑（教训 #100）：更新包会连 `deploy/update.sh` 本身一起覆盖。所以**改完脚本要先提交/重新打包再更新**，
> 否则服务器上的脚本会退回旧版本（表现为更新命令无输出、直接退出）。

---

## 10. Windows 服务器（复用现有机器）

> 适合：你已经有一台 Windows 云服务器在跑别的东西（比如 80 端口的静态站）。
> 后端用一个**新端口**（默认 5055），**不动 80、不动 8771、不动 IIS 和 C:\quant**。

```powershell
# ① 把项目放到 C:\banban-system（三种方式任选）
#    · RDP 远程桌面拖拽压缩包后解压
#    · 服务器上直接拉：git clone https://github.com/zhanluohu/banban-system.git C:\banban-system
#    · 从你电脑经 WinRM 复制（电脑 DS 可代做）

# ② 管理员 PowerShell 一键装（Python + Flask + 时区 + 计划任务 + 防火墙）
cd C:\banban-system
powershell -ExecutionPolicy Bypass -File .\deploy\install-windows.ps1 -Port 5055

# ③ 华为云安全组放行 TCP 5055
# ④ 打开脚本打印的地址： http://<公网IP>:5055/login?token=<口令>
```

Windows 与 Linux 的差异，脚本里已经处理：

| 项 | Linux | Windows（本脚本） |
|---|---|---|
| 守护方式 | systemd `Restart=always` | 计划任务 `-AtStartup` + `RestartCount 999` |
| 时区 | `timedatectl` | `Set-TimeZone China Standard Time` |
| 编码 | UTF-8 默认 | `PYTHONUTF8=1` + 口令文件无 BOM 写入（`server.py` 已用 `utf-8-sig` 兼容） |
| 防火墙 | ufw/firewalld | `New-NetFirewallRule` |
| 启动 | `systemctl restart` | `Stop/Start-ScheduledTask -TaskName banban-live` |

常用：
```powershell
Get-Content C:\banban-system\logs\server.out -Tail 40 -Wait     # 看日志
Stop-ScheduledTask  -TaskName banban-live
Start-ScheduledTask -TaskName banban-live
```

> 想让外部用 80 访问？不要抢静态站的 80。两个做法：
> ① IIS 里给静态站加一个虚拟目录/子域反向代理到 `127.0.0.1:5055`；
> ② 直接用 `http://IP:5055`（最简单，推荐先用这个验证）。

---

## 11. Windows 服务器上「以后怎么更新」

> 与 Linux 的 `deploy/update.sh` 同一套约定：**只覆盖代码**，`state\`（口令/持仓/成交）、
> `history\`、`logs\` 一律不动；更新前自动备份；更新后自动探活；失败给回滚命令。

### 方式 A：服务器直拉 GitHub（推荐，一条命令）

```powershell
cd C:\banban-system
powershell -ExecutionPolicy Bypass -File .\deploy\update-windows.ps1 -Git
```

首次用需要在服务器装 git：

```powershell
winget install -e --id Git.Git
# 装完重开一个 PowerShell 窗口（PATH 才生效）
```

### 方式 B：传更新包（服务器不能出网 / 仓库私有）

```powershell
# 你电脑上（或电脑 DS）把包传到服务器 C:\tmp\u.zip 后：
cd C:\banban-system
powershell -ExecutionPolicy Bypass -File .\deploy\update-windows.ps1 -Zip C:\tmp\u.zip
```

### 变体

```powershell
.\deploy\update-windows.ps1 -Git -NoRestart      # 只换代码不重启（夜间批量改）
.\deploy\update-windows.ps1 -Git -Branch dev     # 换分支
.\deploy\update-windows.ps1 -Zip C:\tmp\u.zip -Port 8080   # 换了端口时
```

### 它做了什么

1. 备份 `state\` + `history\` → `C:\backup\banban-state-<时间>.zip`
2. `git clone --depth 1` 或解包，用 **robocopy** 同步到 `C:\banban-system`
   （排除 `state\ history\ logs\ .git\ .cache\ .live\ __pycache__` 与 `run_all_result.json`、
   `secrets.local.json`、`run_live.bat`）
3. `Stop/Start-ScheduledTask banban-live`
4. 等 `/health` 最多 180 秒；失败打印回滚命令

### 回滚

```powershell
Expand-Archive "C:\backup\banban-state-<时间>.zip" -DestinationPath "C:\banban-system" -Force
Stop-ScheduledTask -TaskName banban-live ; Start-ScheduledTask -TaskName banban-live
```
