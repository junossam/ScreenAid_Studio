$ErrorActionPreference = 'Stop'

Set-Location -LiteralPath $PSScriptRoot

$buildTemp = Join-Path $PSScriptRoot '.tmp'
New-Item -ItemType Directory -Force -Path $buildTemp | Out-Null
$env:TEMP = $buildTemp
$env:TMP = $buildTemp

# $ErrorActionPreference does not cover a native command's exit code, so a
# failed pip or PyInstaller run would otherwise carry on to "Build complete".
function Assert-LastExitCode([string]$step) {
    if ($LASTEXITCODE -ne 0) {
        throw "$step failed (exit code $LASTEXITCODE)."
    }
}

function Test-BuildDependencies([string]$pythonPath) {
    # On a fresh .venv this import is expected to fail and print a traceback.
    # Windows PowerShell 5.1 turns a native command's redirected stderr into
    # error records, which 'Stop' would make fatal, so relax it just here.
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $pythonPath -c "import PySide6, PyInstaller" 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } finally {
        $ErrorActionPreference = $previous
    }
}

$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    py -3.13 -m venv .venv
    Assert-LastExitCode "Creating .venv with Python 3.13 (py -3.13 -m venv .venv)"
}

if (Test-BuildDependencies $python) {
    Write-Host "Build dependencies already installed."
} else {
    Write-Host "Installing build dependencies..."
    & $python -m pip install --upgrade pip
    Assert-LastExitCode "Upgrading pip"
    & $python -m pip install -r requirements.txt
    Assert-LastExitCode "Installing requirements.txt"
    & $python -m pip install -r requirements-build.txt
    Assert-LastExitCode "Installing requirements-build.txt"
}
& $python -m PyInstaller `
    --clean `
    --noconfirm `
    --onedir `
    --windowed `
    --name ScreenAidStudio `
    --contents-directory internal `
    --icon (Join-Path $PSScriptRoot 'resources\tray_icon.ico') `
    --version-file (Join-Path $PSScriptRoot 'version_info.txt') `
    --manifest (Join-Path $PSScriptRoot 'app.manifest') `
    --runtime-hook (Join-Path $PSScriptRoot 'hooks\pyi_rth_screenaid_paths.py') `
    --specpath (Join-Path $buildTemp 'spec') `
    --exclude-module PySide6.QtQml `
    --exclude-module PySide6.QtQuick `
    --exclude-module PySide6.QtQuickWidgets `
    --exclude-module PySide6.QtQuick3D `
    --exclude-module PySide6.QtNetwork `
    --exclude-module PySide6.QtPdf `
    --exclude-module PySide6.QtPdfWidgets `
    --exclude-module PySide6.QtVirtualKeyboard `
    --exclude-module PySide6.QtMultimedia `
    --exclude-module PySide6.QtMultimediaWidgets `
    --exclude-module PySide6.QtBluetooth `
    --exclude-module PySide6.QtWebEngineCore `
    --exclude-module PySide6.QtWebEngineWidgets `
    --exclude-module PySide6.QtWebChannel `
    --exclude-module PySide6.QtWebSockets `
    --exclude-module PySide6.QtSensors `
    --exclude-module PySide6.QtPositioning `
    --exclude-module PySide6.QtSerialPort `
    --exclude-module PySide6.QtRemoteObjects `
    --exclude-module PySide6.QtCharts `
    --exclude-module PySide6.QtDataVisualization `
    --exclude-module PySide6.QtDesigner `
    --exclude-module PySide6.QtTest `
    --exclude-module PySide6.Qt3DCore `
    --exclude-module PySide6.Qt3DRender `
    main.py
Assert-LastExitCode "PyInstaller"

$dist = Join-Path $PSScriptRoot 'dist\ScreenAidStudio'
New-Item -ItemType Directory -Force -Path (Join-Path $dist 'config') | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $dist 'locales') | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $dist 'resources\click_indicators') | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $dist 'docs') | Out-Null

Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'config\settings.ini') -Destination (Join-Path $dist 'config') -Force
Copy-Item -Path (Join-Path $PSScriptRoot 'locales\*.ini') -Destination (Join-Path $dist 'locales') -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'resources\tray_icon.ico') -Destination (Join-Path $dist 'resources') -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'resources\tray_icon_preview.png') -Destination (Join-Path $dist 'resources') -Force
Copy-Item -Path (Join-Path $PSScriptRoot 'resources\click_indicators\*.png') -Destination (Join-Path $dist 'resources\click_indicators') -Force
Copy-Item -Path (Join-Path $PSScriptRoot 'docs\*.html') -Destination (Join-Path $dist 'docs') -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'docs\manual.css') -Destination (Join-Path $dist 'docs') -Force
foreach ($name in @('LICENSE', 'portable.flag')) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $name) -Destination $dist -Force
}

Write-Host "Build complete: dist\ScreenAidStudio\ScreenAidStudio.exe"
