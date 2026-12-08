# 一键复跑入口（PowerShell）。用法： .\run.ps1
# 可选：先设置 $env:PG16_URL 指向 PostgreSQL 16 实例（不设置则跳过数据库层验证）。
$ErrorActionPreference = "Stop"
$py = if ($env:PYTHON) { $env:PYTHON } else { "python" }
Set-Location -Path $PSScriptRoot
& $py "scripts/run_all.py"
exit $LASTEXITCODE
