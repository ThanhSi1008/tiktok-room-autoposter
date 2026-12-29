# One-command launcher for TikTok Room Review Auto-Poster Studio (Windows PowerShell)
param(
    [switch]$RebuildFrontend
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path

if ($RebuildFrontend -or -not (Test-Path "$Root\frontend\dist\index.html")) {
    Write-Host "[1/2] Building React Studio UI..." -ForegroundColor Cyan
    Push-Location "$Root\frontend"
    npm run build
    Pop-Location
}

Write-Host "[2/2] Starting FastAPI Studio Server at http://127.0.0.1:8000 ..." -ForegroundColor Green
Push-Location "$Root\backend"
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
Pop-Location
