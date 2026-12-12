#requires -Version 7.0
<#
.SYNOPSIS
    拉取三个上游代码源（MoviePilot / MoviePilot-Frontend / Windows-MoviePilot）并列出新提交。

.DESCRIPTION
    AmzPilot 是这三个仓库的组合改造：运行方式、目录布局、依赖管理一律照抄原版。
    上游修了 BUG 或改了架构，用本脚本先看"上游改了什么"，再按 SKILL 里的同步流程移植。

    -RepoRoot  本项目根目录（默认脚本所在目录的上一级）
    -Pull      拉取到最新（默认只 fetch，不动工作区）
    -Proxy     覆盖默认代理地址

.EXAMPLE
    pwsh -File scripts\sync_upstream.ps1
    pwsh -File scripts\sync_upstream.ps1 -Pull
#>
param(
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
    [switch]$Pull,
    [string]$Proxy = 'http://192.168.0.55:7897'
)

$ErrorActionPreference = 'Continue'
$env:HTTP_PROXY = $Proxy
$env:HTTPS_PROXY = $Proxy

$sources = @(
    @{ Name = 'MoviePilot(后端)';     Path = 'D:\doubao\AMZ\reference\MoviePilot' },
    @{ Name = 'MoviePilot-Frontend(前端)'; Path = 'D:\doubao\AMZ\reference\MoviePilot-Frontend' },
    @{ Name = 'Windows-MoviePilot(Windows 壳)'; Path = 'D:\doubao\AMZ\_ref\Windows-MoviePilot' }
)

foreach ($src in $sources) {
    Write-Host ""
    Write-Host ("=== " + $src.Name + " ===") -ForegroundColor Cyan
    $path = $src.Path
    if (-not (Test-Path (Join-Path $path '.git'))) {
        Write-Host ("缺少本地克隆: " + $path) -ForegroundColor Red
        Write-Host "克隆: git clone --branch v3 <url> $path" -ForegroundColor Yellow
        continue
    }
    $branch = (git -C $path rev-parse --abbrev-ref HEAD).Trim()
    if ($branch -ne 'v3') {
        Write-Host ("当前分支 " + $branch + "，上游主线是 v3，切回: git -C " + $path + " checkout v3") -ForegroundColor Yellow
    }
    $before = (git -C $path rev-parse HEAD).Trim()
    Write-Host ("当前 HEAD: " + $before.Substring(0, 7) + " (" + $branch + ")")

    git -C $path fetch --all --prune 2>&1 | Out-Null
    $new = git -C $path log --oneline ("HEAD..origin/" + $branch) 2>$null
    if (-not $new) {
        Write-Host "上游没有新提交" -ForegroundColor Green
    }
    else {
        if ($new -is [string]) { $new = @($new) }
        Write-Host ("上游新增 " + $new.Count + " 个提交（尚未合并）:") -ForegroundColor Yellow
        $new | ForEach-Object { Write-Host ("  " + $_) }
    }

    if ($Pull) {
        git -C $path pull --ff-only 2>&1 | ForEach-Object { Write-Host ("  " + $_) }
        $after = (git -C $path rev-parse HEAD).Trim()
        if ($after -ne $before) {
            Write-Host ("已更新 " + $before.Substring(0, 7) + " -> " + $after.Substring(0, 7)) -ForegroundColor Green
        }
    }
}

Write-Host ""
Write-Host "接下来：按 .user_skills\amzpilot\SKILL.md 的「同步上游修复的流程」逐条移植，然后跑验证闭环。" -ForegroundColor Cyan
Write-Host "本项目远端（供 git log 对照）: git -C `"$RepoRoot`" remote -v" -ForegroundColor DarkGray
