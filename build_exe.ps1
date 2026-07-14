param(
    [string]$Python = "$env:USERPROFILE\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$BuildVenv = Join-Path $ProjectRoot ".venv-build"
$VenvPython = Join-Path $BuildVenv "Scripts\python.exe"
$ExePath = Join-Path $ProjectRoot "dist\TicketCropper.exe"

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Python was not found at: $Python"
}

Set-Location $ProjectRoot

if (-not (Test-Path -LiteralPath $VenvPython)) {
    Write-Host "Creating local build environment..."
    & $Python -m venv $BuildVenv
}

Write-Host "Installing runtime and build dependencies..."
& $VenvPython -m pip install --upgrade pip
& $VenvPython -m pip install -r requirements.txt -r requirements-build.txt

Write-Host "Building TicketCropper.exe..."
& $VenvPython -m PyInstaller `
    --clean `
    --noconfirm `
    --onefile `
    --windowed `
    --name TicketCropper `
    --distpath (Join-Path $ProjectRoot "dist") `
    --workpath (Join-Path $ProjectRoot "build") `
    --specpath (Join-Path $ProjectRoot "build") `
    (Join-Path $ProjectRoot "ticket_cropper_gui.py")

if (-not (Test-Path -LiteralPath $ExePath)) {
    throw "Build finished but the exe was not found: $ExePath"
}

Write-Host "Built: $ExePath"
