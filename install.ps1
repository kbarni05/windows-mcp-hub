# Install/Upgrade Windows-MCP Hub v2.0 to %LOCALAPPDATA%\Programs\Windows-MCP-Hub
# and create Start Menu + Desktop shortcuts (no Administrator rights required).
$ErrorActionPreference = "Stop"

$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$SourceExe = Join-Path $ProjectDir "dist\Windows-MCP-Hub.exe"

if (-not (Test-Path $SourceExe)) {
    Write-Host "Executable not found. Building first..." -ForegroundColor Yellow
    & (Join-Path $ProjectDir "build.ps1")
}

# Gracefully close any running instance before replacing the binary
$running = Get-Process -Name "Windows-MCP-Hub" -ErrorAction SilentlyContinue
if ($running) {
    Write-Host "Closing running Windows-MCP Hub instance..." -ForegroundColor Yellow
    $running | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 800
}

$InstallDir = Join-Path $env:LOCALAPPDATA "Programs\Windows-MCP-Hub"
$TargetExe = Join-Path $InstallDir "Windows-MCP-Hub.exe"

New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
Copy-Item -Force -Path $SourceExe -Destination $TargetExe

$WshShell = New-Object -ComObject WScript.Shell

# Start Menu shortcut
$StartMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
$StartMenuShortcut = $WshShell.CreateShortcut((Join-Path $StartMenuDir "Windows-MCP Hub.lnk"))
$StartMenuShortcut.TargetPath = $TargetExe
$StartMenuShortcut.WorkingDirectory = $InstallDir
$StartMenuShortcut.IconLocation = "$TargetExe,0"
$StartMenuShortcut.Description = "GUI Manager & Visual AI Inspector for Windows-MCP (v2.0)"
$StartMenuShortcut.Save()

# Desktop shortcut
$DesktopShortcut = $WshShell.CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "Windows-MCP Hub.lnk"))
$DesktopShortcut.TargetPath = $TargetExe
$DesktopShortcut.WorkingDirectory = $InstallDir
$DesktopShortcut.IconLocation = "$TargetExe,0"
$DesktopShortcut.Description = "GUI Manager & Visual AI Inspector for Windows-MCP (v2.0)"
$DesktopShortcut.Save()

Write-Host "Installed v2.0 successfully!" -ForegroundColor Green
Write-Host "  App:        $TargetExe"
Write-Host "  Start Menu: Windows-MCP Hub"
Write-Host "  Desktop:    Windows-MCP Hub"
