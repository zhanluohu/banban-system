# 手动/兜底触发 GitHub 日更 (daily-run)
#
# 为什么需要它: 2026-12-21 那周 GitHub 的 cron 一次都没真正触发过 (Actions 里只有 push 与
# workflow_dispatch 两种记录), 所以「等定时器」这件事必须有一条人为可控的兜底。
#
# 用法:
#   powershell -ExecutionPolicy Bypass -File tools\dispatch_daily.ps1
#   powershell -ExecutionPolicy Bypass -File tools\dispatch_daily.ps1 -RegisterTask
#
# -RegisterTask 会注册一个「工作日 15:26」的 Windows 计划任务 (BANBAN_DailyDispatch)。
# Token 不落盘: 运行时从 Windows 凭据管理器 (git credential) 现取, 取不到就报错退出。
# 取消: Unregister-ScheduledTask -TaskName BANBAN_DailyDispatch -Confirm:$false
param(
    [string]$Repo = "zhanluohu/banban-system",
    [string]$Workflow = "daily-run.yml",
    [string]$Ref = "main",
    [switch]$RegisterTask
)

$ErrorActionPreference = "Stop"

function Get-GitHubToken {
    $in = "protocol=https`nhost=github.com`n`n"
    $out = $in | git credential fill 2>&1
    $line = ($out -split "`n") | Where-Object { $_ -match '^password=' } | Select-Object -First 1
    if (-not $line) { throw "Windows 凭据管理器里没有 github.com 的 token, 先 git push 一次" }
    return $line.Substring(9).Trim()
}

if ($RegisterTask) {
    $self = $PSCommandPath
    $action = New-ScheduledTaskAction -Execute "powershell.exe" `
        -Argument "-ExecutionPolicy Bypass -NoProfile -File `"$self`""
    $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At "15:26"
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopOnIdleEnd
    Register-ScheduledTask -TaskName "BANBAN_DailyDispatch" -Action $action `
        -Trigger $trigger -Settings $settings -Description "banban 日更兜底: 调 GitHub workflow_dispatch" -Force | Out-Null
    Write-Output "OK: 已注册工作日 15:26 的 BANBAN_DailyDispatch"
    return
}

$tok = Get-GitHubToken
$body = @{ ref = $Ref } | ConvertTo-Json -Compress
$headers = @{
    "User-Agent"    = "banban-dispatch"
    "Authorization" = "Bearer $tok"
    "Accept"        = "application/vnd.github+json"
}
$uri = "https://api.github.com/repos/$Repo/actions/workflows/$Workflow/dispatches"
Invoke-RestMethod -Method Post -Uri $uri -Headers $headers -Body $body -ContentType "application/json" | Out-Null

Start-Sleep -Seconds 6
$runs = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/actions/workflows/$Workflow/runs?per_page=1" -Headers $headers
$run = $runs.workflow_runs[0]
Write-Output "已触发: run#$($run.run_number) event=$($run.event) status=$($run.status)"
Write-Output "日志: $($run.html_url)"
