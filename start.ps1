$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path "config.yaml") -and (Test-Path "config.example.yaml")) {
    Copy-Item "config.example.yaml" "config.yaml"
    Write-Host "Created config.yaml from config.example.yaml (edit it later to enable Telegram alerts)."
}

if (-not (Test-Path "venv\Scripts\python.exe")) {
    Write-Host "Creating Python virtual environment..."
    python -m venv venv
}

$py = ".\venv\Scripts\python.exe"
$needPlaywright = $false
try {
    & $py -c "import playwright, yaml, requests" 2>$null
    if ($LASTEXITCODE -ne 0) { $needPlaywright = $true }
} catch {
    $needPlaywright = $true
}

if ($needPlaywright) {
    Write-Host "Installing Python requirements..."
    & $py -m pip install -r requirements.txt
    Write-Host "Installing Chromium for Playwright..."
    & $py -m playwright install chromium
}

if (-not (Test-Path "frontend\node_modules")) {
    Write-Host "Installing frontend dependencies..."
    npm --prefix frontend install
}

$distIndex = "frontend\dist\index.html"
$needBuild = -not (Test-Path $distIndex)
if (-not $needBuild) {
    $distTime = (Get-Item $distIndex).LastWriteTime
    $latestSrc = Get-ChildItem -Recurse -File "frontend\src" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($latestSrc -and $latestSrc.LastWriteTime -gt $distTime) { $needBuild = $true }
}
if ($needBuild) {
    Write-Host "Building React dashboard..."
    npm --prefix frontend run build
}

Write-Host "Starting Hot Wheels Monitor (monitor + API + React UI) at http://127.0.0.1:8080"
Start-Process "http://127.0.0.1:8080"
& $py -X utf8 web_dashboard.py
