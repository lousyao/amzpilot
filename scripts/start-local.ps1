# AmzPilot 本地启动（对齐 MP 的监听方式）
#
# - 后端：uvicorn 监听 PORT（默认 3556）
# - 前端：backend/public/server.js 托管 frontend/dist 并反代 /api，监听 NGINX_PORT（默认 3555，0.0.0.0）
#
# 用法（PowerShell）：
#   powershell -ExecutionPolicy Bypass -File scripts\start-local.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\start-local.ps1 -Restart

param(
  [int]$Port = 3556,
  [int]$NginxPort = 3555,
  [switch]$Restart,
  [switch]$SkipFrontend
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$node = (Get-Command node -ErrorAction SilentlyContinue).Source
$logs = Join-Path $root 'logs'
New-Item -ItemType Directory -Force -Path $logs | Out-Null

if ($Restart) {
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like '*app.main*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
  Get-CimInstance Win32_Process -Filter "Name='node.exe'" |
    Where-Object { $_.CommandLine -like '*server.js*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
  Start-Sleep -Seconds 3
}

# 后端
$backendUp = $null -ne (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
if (-not $backendUp) {
  $env:CONFIG_DIR = Join-Path $root 'backend\config'
  $env:PORT = "$Port"
  $env:NGINX_PORT = "$NginxPort"
  $env:PYTHONUNBUFFERED = '1'
  Start-Process -FilePath $python -ArgumentList '-m', 'app.main' `
    -WorkingDirectory (Join-Path $root 'backend') `
    -RedirectStandardOutput (Join-Path $logs 'backend-3556.out.log') `
    -RedirectStandardError (Join-Path $logs 'backend-3556.err.log') `
    -WindowStyle Hidden | Out-Null
  Write-Host "后端启动中：http://127.0.0.1:$Port（冷启动约 40-60 秒）"
} else {
  Write-Host "后端已在监听 $Port"
}

# 前端（MP 式：node 托管 dist + 反代 /api）
if (-not $SkipFrontend) {
  $frontendUp = $null -ne (Get-NetTCPConnection -State Listen -LocalPort $NginxPort -ErrorAction SilentlyContinue)
  if (-not $frontendUp) {
    if (-not $node) { throw '未找到 node，无法启动前端服务' }
    $env:PORT = "$Port"
    $env:NGINX_PORT = "$NginxPort"
    Start-Process -FilePath $node -ArgumentList 'server.js' `
      -WorkingDirectory (Join-Path $root 'backend\public') `
      -RedirectStandardOutput (Join-Path $logs 'frontend-3555.out.log') `
      -RedirectStandardError (Join-Path $logs 'frontend-3555.err.log') `
      -WindowStyle Hidden | Out-Null
    Write-Host "前端启动：http://localhost:$NginxPort"
  } else {
    Write-Host "前端已在监听 $NginxPort"
  }
}
