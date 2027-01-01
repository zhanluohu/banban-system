# 打板系统 · Windows 服务器一键更新
#
# 用法（服务器上, 管理员 PowerShell）:
#   .\deploy\update-windows.ps1 -Git                    # 从 GitHub 拉最新 main 并重启
#   .\deploy\update-windows.ps1 -Zip C:\tmp\u.zip      # 用上传的更新包覆盖并重启
#   .\deploy\update-windows.ps1 -Git -NoRestart        # 只换代码不重启
#
# 安全约定（与 Linux 版 deploy/update.sh 完全一致）:
#   · 只覆盖代码; state\(口令/持仓/成交) history\ logs\ 一律不动
#   · 覆盖前备份到 C:\backup\banban-state-<时间>.zip, 失败可回滚
#   · 不覆盖 run_all_result.json (服务器自己会重算)
#   · 重启后探活 /health, 失败会打印回滚命令
param(
  [string]$Zip = '',
  [switch]$Git,
  [string]$Branch = 'main',
  [string]$Repo = 'https://github.com/zhanluohu/banban-system.git',
  [string]$Dir = 'C:\banban-system',
  [int]$Port = 5055,
  [string]$TaskName = 'banban-live',
  [switch]$NoRestart
)

$ErrorActionPreference = 'Stop'
function Say($m) { Write-Host $m }

$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()
           ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { throw '请用【管理员】PowerShell 运行' }
if (-not (Test-Path (Join-Path $Dir 'run_all.py'))) { throw "$Dir 不是项目目录（没有 run_all.py）" }
if (-not $Git -and -not $Zip) { throw '用法: update-windows.ps1 -Git 或 -Zip <更新包路径>' }

# ---------- 备份 ----------
New-Item -ItemType Directory -Force C:\backup | Out-Null
$ts = Get-Date -Format 'yyyyMMdd-HHmmss'
$bk = "C:\backup\banban-state-$ts.zip"
$targets = @()
foreach ($p in @('state', 'history')) {
  if (Test-Path (Join-Path $Dir $p)) { $targets += (Join-Path $Dir $p) }
}
if ($targets.Count -gt 0) {
  Compress-Archive -Path $targets -DestinationPath $bk -Force
  Say ("💾 已备份 → {0} ({1:N0} KB)" -f $bk, ((Get-Item $bk).Length / 1KB))
} else {
  Say '💾 无 state\history 可备份（首次安装？）'
}

# ---------- 取新代码 ----------
$tmp = Join-Path $env:TEMP ("banban-upd-" + $ts)
New-Item -ItemType Directory -Force $tmp | Out-Null
$src = $null
$rev = 'unknown'

if ($Git) {
  if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    throw '服务器没装 git。改用 -Zip 传包，或先 winget install --id Git.Git'
  }
  Say "⬇️ 拉取 $Repo ($Branch) ..."
  & git clone --quiet --depth 1 --branch $Branch $Repo (Join-Path $tmp 'src')
  if ($LASTEXITCODE -ne 0) { throw 'git clone 失败（仓库私有？改用 -Zip 传包）' }
  $src = Join-Path $tmp 'src'
  $rev = (& git -C $src rev-parse --short HEAD).Trim()
  Say "   版本 $rev"
} else {
  if (-not (Test-Path $Zip)) { throw "找不到更新包: $Zip" }
  Say "📦 解包 $Zip ..."
  Expand-Archive -Path $Zip -DestinationPath (Join-Path $tmp 'x') -Force
  if (Test-Path (Join-Path $tmp 'x\run_all.py')) {
    $src = Join-Path $tmp 'x'
  } else {
    $hit = Get-ChildItem (Join-Path $tmp 'x') -Recurse -Filter 'run_all.py' -File |
           Select-Object -First 1
    if (-not $hit) { throw '更新包里没有 run_all.py' }
    $src = $hit.DirectoryName
  }
  $rev = "pkg-$ts"
}

# ---------- 覆盖（robocopy: 只同步代码） ----------
Say '🔁 同步代码（保留 state\ history\ logs\ 与快照 json）...'
$xd = @('state', 'history', 'logs', '.git', '.cache', '.live', '__pycache__')
$xf = @('run_all_result.json', 'secrets.local.json', 'run_live.bat',
        'flask.log', 'flask.pid', '*.pyc')
& robocopy $src $Dir /E /XD $xd /XF $xf /NFL /NDL /NJH /NJS /NP | Out-Null
$rc = $LASTEXITCODE
# robocopy: 0~7 正常, ≥8 才是失败
if ($rc -ge 8) { throw "robocopy 失败 (exit $rc)" }
foreach ($d in @('logs', 'state')) {
  New-Item -ItemType Directory -Force (Join-Path $Dir $d) | Out-Null
}
Say "✅ 代码已更新 → $rev"
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue

if ($NoRestart) { Say '⏭ 跳过重启 (-NoRestart)'; exit 0 }

# ---------- 重启 + 探活 ----------
Say "🔄 重启计划任务 $TaskName ..."
Stop-ScheduledTask  -TaskName $TaskName -ErrorAction SilentlyContinue
Start-ScheduledTask -TaskName $TaskName
Say '⏳ 探活（最多 180 秒，首轮抓数据较慢）...'
$ok = $false
for ($i = 0; $i -lt 90; $i++) {
  try {
    $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 "http://127.0.0.1:$Port/health"
    if ($r.StatusCode -eq 200) { $ok = $true; break }
  } catch { Start-Sleep -Seconds 2 }
}
Write-Host ''
if ($ok) {
  Say "✅ 更新成功, 版本 $rev"
  Say "   打开: http://<公网IP>:$Port/"
  exit 0
}
Say '❌ 180 秒内 /health 未通过。回滚命令:'
Say "   Expand-Archive '$bk' -DestinationPath '$Dir' -Force"
Say "   Stop-ScheduledTask -TaskName $TaskName ; Start-ScheduledTask -TaskName $TaskName"
Say "   看日志: Get-Content $Dir\logs\server.err -Tail 60"
exit 1
