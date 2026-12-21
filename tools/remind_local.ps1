# 本地盘中提醒: 拉线上清单 → 判"现在能不能买" → 推手机
# 用法:
#   powershell -NoProfile -File tools\remind_local.ps1 -Window a        # 早盘窗口
#   powershell -NoProfile -File tools\remind_local.ps1 -Window b        # 尾盘窗口
#   powershell -NoProfile -File tools\remind_local.ps1 -Mode picks      # 收盘后推明天整份清单
#   powershell -NoProfile -File tools\remind_local.ps1 -Window a -DryRun
#
# 为什么走本地: GitHub Actions 的 cron 常延迟 5~20 分钟, 本机在交易时段基本都开着,
# Task Scheduler 到点就跑。推送渠道优先级:
#   1) 环境变量 $env:BANBAN_FEISHU_WEBHOOK (或 BANBAN_WEBHOOK)
#   2) 文件 config\feishu_webhook.txt 第一行 (飞书群机器人 webhook)
#   3) 都没有 → 只写 reminders\*.md 本地文件, 不推手机 (日志会说明)
[CmdletBinding()]
param(
  [ValidateSet('a', 'b')][string]$Window = 'a',
  # intraday = 盘中判"现在能不能买"; picks = 收盘后把明天整份清单推手机
  [ValidateSet('intraday', 'picks')][string]$Mode = 'intraday',
  [string]$Repo = 'C:\Users\QIPAI\Documents\Trae-CN\default\banban-system',
  [string]$Python = 'C:\Users\QIPAI\AppData\Local\Programs\Python\Python312\python.exe',
  [string]$Webhook = '',
  [switch]$DryRun
)

$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'

$logDir = Join-Path $Repo 'reminders'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd_HHmm'
$logFile = Join-Path $logDir "local_$stamp`_$Mode`_$Window.log"

function Write-Log($msg) {
  $line = "[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $msg
  Add-Content -Path $logFile -Value $line -Encoding UTF8
  Write-Output $line
}

# webhook: 参数 > 环境变量 > 配置文件
function Resolve-Webhook {
  if ($Webhook) { return $Webhook }
  foreach ($k in 'BANBAN_FEISHU_WEBHOOK', 'FEISHU_WEBHOOK', 'BANBAN_WEBHOOK', 'WEBHOOK_URL') {
    $v = [Environment]::GetEnvironmentVariable($k)
    if ($v) { return $v }
  }
  $f = Join-Path $Repo 'config\feishu_webhook.txt'
  if (Test-Path $f) {
    $line = (Get-Content $f -TotalCount 1)
    if ($line) { return $line.Trim() }
  }
  return ''
}

try {
  Set-Location $Repo

  # 1) 拿线上最新清单 (本地 run_all_result.json 可能不是最新)
  $live = Join-Path $Repo '.cache\live_result.json'
  New-Item -ItemType Directory -Force -Path (Split-Path $live) | Out-Null
  try {
    Invoke-WebRequest -Uri ("https://zhanluohu.github.io/banban-system/run_all_result.json?cb=" + (Get-Random)) `
      -OutFile $live -TimeoutSec 30 -UseBasicParsing | Out-Null
    Write-Log "线上清单已下载"
  } catch {
    if (Test-Path $live) { Write-Log "线上清单下载失败, 用上次缓存: $($_.Exception.Message)" }
    else { Write-Log "线上清单下载失败且无缓存, 中止: $($_.Exception.Message)"; exit 0 }
  }

  # 2) 判定 + 落盘 (remind.py / push_picks.py 都会自己写 reminders\*.md)
  $hook = Resolve-Webhook
  if ($hook -and -not $DryRun) { $env:BANBAN_FEISHU_WEBHOOK = $hook }
  if ($Mode -eq 'picks') {
    $stampPath = Join-Path $logDir ("picks_" + (Get-Date -Format 'yyyyMMdd_HHmm') + ".md")
    $argv = @((Join-Path $Repo 'tools\push_picks.py'), '--json', $live, '--out', $stampPath)
  } else {
    $argv = @((Join-Path $Repo 'tools\remind.py'), '--window', $Window, '--json', $live)
  }
  if ($hook -and -not $DryRun) { $argv += @('--webhook', $hook) }
  if ($DryRun) { $argv += '--dry-run' }

  $out = & $Python @argv 2>&1
  $out | ForEach-Object { Write-Log $_ }

  if ($DryRun) { Write-Log "DRY-RUN: 未推送"; exit 0 }
  if ($hook) { Write-Log "推送完成 (webhook)" }
  else { Write-Log "未配置 webhook (config\feishu_webhook.txt 或 BANBAN_FEISHU_WEBHOOK) → 只写本地 reminders\*.md" }
} catch {
  Write-Log "异常: $($_.Exception.Message)"
}
exit 0
