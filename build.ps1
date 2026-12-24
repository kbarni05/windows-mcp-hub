# Build Windows-MCP Hub v3.0 (with Skydive Co-Pilot) into a standalone Windows GUI executable (.exe)
$ErrorActionPreference = "Stop"

$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectDir

# Find uv on PATH or common user install locations
$uvCmd = Get-Command uv -ErrorAction SilentlyContinue
if ($uvCmd) {
    $uv = $uvCmd.Source
} else {
    $candidates = @(
        (Join-Path $env:USERPROFILE ".local\bin\uv.exe"),
        (Join-Path $env:USERPROFILE ".cargo\bin\uv.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\uv\uv.exe")
    )
    $uv = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
}

if (-not $uv) {
    Write-Host "uv not found. Installing uv..." -ForegroundColor Yellow
    irm https://astral.sh/uv/install.ps1 | iex
    $uv = Join-Path $env:USERPROFILE ".local\bin\uv.exe"
}

Write-Host "[1/4] Creating virtual environment & installing dependencies..." -ForegroundColor Cyan
& $uv venv .venv --allow-existing
& $uv pip install --python .venv\Scripts\python.exe -r requirements.txt pyinstaller

Write-Host "[2/4] Generating multi-size app icon..." -ForegroundColor Cyan
& .venv\Scripts\python.exe generate_icon.py

Write-Host "[3/4] Building standalone Windows-MCP-Hub.exe with PyInstaller..." -ForegroundColor Cyan
& .venv\Scripts\pyinstaller.exe `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name "Windows-MCP-Hub" `
    --icon "assets\app_icon.ico" `
    --add-data "assets\app_icon.ico;assets" `
    --collect-all customtkinter `
    --hidden-import mcp_hub_core `
    --hidden-import copilot `
    --hidden-import copilot.main `
    --hidden-import copilot.capture `
    --hidden-import copilot.overlay `
    --hidden-import copilot.controller `
    --hidden-import copilot.agent `
    --hidden-import pynput.keyboard._win32 `
    --hidden-import pynput.mouse._win32 `
    app.py

Write-Host "[4/4] Done!" -ForegroundColor Green
Get-Item "$ProjectDir\dist\Windows-MCP-Hub.exe" | Select-Object FullName, Length, LastWriteTime
