# 打板系统 · Windows 服务器一键安装 (华为云 Windows Server)
#
# 用法（服务器上, 管理员 PowerShell）:
#   .\install-windows.ps1                    # 默认端口 5055, 目录 C:\banban-system
#   .\install-windows.ps1 -Port 8080 -Password 你的口令
#
# 做的事:
#   1) 检查 Python 3.10+ (缺则尝试 winget 安装)
#   2) pip 装 flask
#   3) 时区设成 China Standard Time (情绪阶段判断依赖)
#   4) 生成 run_live.bat (带 UTF-8 与端口/口令环境变量)
#   5) 注册计划任务: 开机自启 + 失败自动重启 (不依赖 NSSM / 不改 IIS)
#   6) 放行防火墙端口
#   7) 探活并打印登录地址
#
# 红线: 只写本目录 + 本端口; 不碰 80(静态站) / 8771 / C:\quant / IIS 站点
param(
  [int]$Port = 5055,
  [string]$Dir = 'C:\banban-system',
  [string]$Password = '',
  [string]$TaskName = 'banban-live'
)

$ErrorActionPreference = 'Stop'
function Say($m) { Write-Host $m }

# ---------- 0. 管理员 ----------
$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()
           ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { throw '请用【管理员】PowerShell 运行本脚本' }
if (-not (Test-Path (Join-Path $Dir 'run_all.py'))) {
  throw "目录 $Dir 里没有 run_all.py，请先把项目解压到 $Dir"
}

# ---------- 1. Python ----------
Say '🐍 检查 Python ...'
$py = (Get-Command python -ErrorAction SilentlyContinue)
if (-not $py) {
  Say '未找到 python，尝试 winget 安装 Python 3.12 ...'
  try {
    winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements --silent
  } catch { Say '⚠️ winget 不可用或安装失败，请手动装 Python 3.10+ 后重跑' }
  $env:Path = [System.Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
              [System.Environment]::GetEnvironmentVariable('Path', 'User')
  $py = (Get-Command python -ErrorAction SilentlyContinue)
  if (-not $py) { throw '仍找不到 python，请手动安装 Python 3.10+ (勾选 Add to PATH) 后重跑' }
}
$ver = (& python -c "import sys;print('%d.%d'%sys.version_info[:2])").Trim()
Say "  Python $ver"
if ([double]$ver -lt 3.10) { throw "Python 版本过低 ($ver)，需要 3.10+" }

Say '📦 安装 Flask ...'
& python -m pip install --quiet --upgrade pip | Out-Null
& python -m pip install --quiet flask
& python -c "import flask" ; if ($LASTEXITCODE -ne 0) { throw 'Flask 安装失败' }

# ---------- 2. 时区 ----------
Say '🕒 时区 → China Standard Time'
try { Set-TimeZone -Id 'China Standard Time' } catch { Say "  ⚠️ 设置时区失败: $_" }
Say ("  现在: " + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))

# ---------- 3. 口令 ----------
if (-not $Password) {
  $pwFile = Join-Path $Dir 'state\login.txt'
  if (Test-Path $pwFile) {
    $Password = (Get-Content $pwFile -Raw).Trim()
    Say '🔐 沿用已有口令 (state\login.txt)'
  } else {
    $bytes = New-Object byte[] 12
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $Password = ([Convert]::ToBase64String($bytes) -replace '[+/=]', 'x').Substring(0, 12)
    New-Item -ItemType Directory -Force (Join-Path $Dir 'state') | Out-Null
    # 无 BOM 写入: 有 BOM 时 Python 读到的口令会多一个 \ufeff, 登录必然失败
    [IO.File]::WriteAllText($pwFile, $Password, (New-Object System.Text.UTF8Encoding($false)))
    Say "🔐 已生成新口令 → $pwFile"
  }
}

# ---------- 4. 启动脚本 ----------
Say '📝 生成 run_live.bat ...'
New-Item -ItemType Directory -Force (Join-Path $Dir 'logs') | Out-Null
$bat = @"
@echo off
cd /d $Dir
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
set BANBAN_PORT=$Port
set BANBAN_PASSWORD=$Password
:loop
python "$Dir\server.py" >> "$Dir\logs\server.out" 2>> "$Dir\logs\server.err"
timeout /t 5 /nobreak >nul
goto loop
"@
Set-Content -Path (Join-Path $Dir 'run_live.bat') -Value $bat -Encoding ascii

# ---------- 5. 计划任务 (开机自启 + 失败重启) ----------
Say "⚙️ 注册计划任务 $TaskName ..."
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
}
$action    = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"$Dir\run_live.bat`"" -WorkingDirectory $Dir
$trigger   = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
             -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Days 0) `
             -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
  -Principal $principal -Settings $settings | Out-Null
Start-ScheduledTask -TaskName $TaskName
Say '✅ 已启动并设为开机自启'

# ---------- 6. 防火墙 ----------
Say "🛡️ 放行防火墙 TCP $Port ..."
if (-not (Get-NetFirewallRule -DisplayName "banban-$Port" -ErrorAction SilentlyContinue)) {
  New-NetFirewallRule -DisplayName "banban-$Port" -Direction Inbound -Protocol TCP `
    -LocalPort $Port -Action Allow | Out-Null
}

# ---------- 7. 探活 ----------
Say '⏳ 等后端就绪 (首次抓数据约 1~3 分钟) ...'
$ok = $false
for ($i = 0; $i -lt 90; $i++) {
  try {
    $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 "http://127.0.0.1:$Port/health"
    if ($r.StatusCode -eq 200) { $ok = $true; break }
  } catch { Start-Sleep -Seconds 2 }
}
$ip = (Get-NetIPAddress -AddressFamily IPv4 |
       Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
       Select-Object -First 1).IPAddress
Write-Host ''
if (-not $ok) {
  Write-Host '⚠️ 90 秒内未就绪，看日志:'
  Write-Host "   Get-Content $Dir\logs\server.err -Tail 40"
} else {
  Write-Host '✅ 后端已就绪'
}
Write-Host '=============================================='
Write-Host "  登录:      http://$ip`:$Port/login?token=$Password"
Write-Host "  直连:      http://$ip`:$Port/"
Write-Host "  口令文件:  $Dir\state\login.txt"
Write-Host '=============================================='
Write-Host ''
Write-Host "⚠️ 还需在【华为云安全组】入方向放行 TCP $Port（80 留给静态站，不要占用）"
Write-Host "重启后端: Stop-ScheduledTask -TaskName $TaskName ; Start-ScheduledTask -TaskName $TaskName"
Write-Host "看日志:   Get-Content $Dir\logs\server.out -Tail 40 -Wait"
