# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Michael Foresto
# Builds dist\photoharness\photoharness.exe and dist\photoharness-setup-VERSION.exe on Windows.
# GitHub runs this for every release. To run it yourself: Python 3.12 and Inno Setup 6, then
#   powershell -ExecutionPolicy Bypass -File packaging\build-windows.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

python -m pip install --quiet --upgrade pip
python -m pip install --quiet . pyinstaller
if ($LASTEXITCODE) { throw "Installing photoharness failed." }
$raw = @()
python -m pip install --quiet rawpy
if ($LASTEXITCODE -eq 0) { $raw = @("--collect-all", "rawpy") } else { Write-Warning "rawpy didn't install, so this build won't preview camera RAW files." }

$version = (python -c "import photoharness; print(photoharness.__version__)").Trim()
Remove-Item -Recurse -Force build, dist -ErrorAction SilentlyContinue
python packaging\collect_licenses.py build\licenses
if ($LASTEXITCODE) { throw "Collecting licenses failed." }

python -m PyInstaller --noconfirm --clean --name photoharness --console `
  --icon "$root\packaging\photoharness.ico" `
  --collect-data photoharness --collect-all pi_heif @raw `
  --distpath "$root\dist" --workpath "$root\build\pyinstaller" --specpath "$root\build" `
  "$root\packaging\launcher.py"
if ($LASTEXITCODE) { throw "PyInstaller failed." }
if (-not (Test-Path "$root\dist\photoharness\_internal\photoharness\page.html")) { throw "The app's page was left out of the build." }

$iscc = Get-Command iscc -ErrorAction SilentlyContinue
if (-not $iscc) {
  $path = Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"
  if (-not (Test-Path $path)) { choco install innosetup --yes --no-progress | Out-Null }
  $iscc = $path
}
& $iscc "/DAppVersion=$version" "$root\packaging\photoharness.iss"
if ($LASTEXITCODE) { throw "Inno Setup failed." }
Write-Host "Built dist\photoharness-setup-$version.exe"
