# Downloads the pinned Tesseract OCR Windows installer and installs it into the folder that
# packaging\aera-windows.spec copies into the Aera bundle.
# UNVERIFIED on a Windows machine as of 2026-12-25: run it on a Windows runner or desktop and check
# build\tesseract\tesseract.exe and build\tesseract\tessdata\eng.traineddata before shipping.
#
# Source: https://github.com/tesseract-ocr/tesseract/releases/tag/5.5.6
# Release asset: tesseract-ocr-w64-setup-5.5.6.20261219.exe
param(
    [string]$Destination = "build\tesseract",
    [string]$CacheDir = ".runtime\ocr"
)

$ErrorActionPreference = 'Stop'
$Version = '5.5.6.20261219'
$Release = '5.5.6'
$Url = "https://github.com/tesseract-ocr/tesseract/releases/download/$Release/tesseract-ocr-w64-setup-$Version.exe"
$Sha256 = '094084a2c183be3b2d834ae5e15a942ebb85695ea164b1364e50d650c931d7e8'

$Repo = Split-Path -Parent $PSScriptRoot
if (-not [System.IO.Path]::IsPathRooted($Destination)) { $Destination = Join-Path $Repo $Destination }
if (-not [System.IO.Path]::IsPathRooted($CacheDir)) { $CacheDir = Join-Path $Repo $CacheDir }
New-Item -ItemType Directory -Force -Path $CacheDir | Out-Null
$Installer = Join-Path $CacheDir "tesseract-ocr-w64-setup-$Version.exe"

if (-not (Test-Path $Installer)) {
    Write-Host "==> download Tesseract $Version"
    & curl.exe -fsSL -o $Installer $Url
    if ($LASTEXITCODE -ne 0) { throw "Downloading Tesseract failed (exit code $LASTEXITCODE)." }
}
$Actual = (Get-FileHash -Algorithm SHA256 -Path $Installer).Hash.ToLowerInvariant()
if ($Actual -ne $Sha256) {
    throw "Tesseract installer hash mismatch: expected $Sha256, got $Actual."
}

$Exe = Join-Path $Destination 'tesseract.exe'
if (-not (Test-Path $Exe)) {
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    $Target = (Resolve-Path $Destination).Path
    if ($Target -match '\s') {
        throw "The Tesseract staging folder must not contain spaces: $Target"
    }
    Write-Host "==> install Tesseract $Version to $Target"
    # NSIS silent install: /D= must be the last argument and must not be quoted.
    $Process = Start-Process -FilePath $Installer -ArgumentList "/S", "/D=$Target" -Wait -PassThru
    if ($Process.ExitCode -ne 0) { throw "Tesseract installer failed (exit code $($Process.ExitCode))." }
}

if (-not (Test-Path $Exe)) { throw "Tesseract was not installed to $Destination." }
$Eng = Join-Path $Destination 'tessdata\eng.traineddata'
if (-not (Test-Path $Eng)) { throw "The English language data is missing: $Eng" }
& $Exe --version | Select-Object -First 2
Write-Host "Tesseract OCR $Version staged at $Destination."
