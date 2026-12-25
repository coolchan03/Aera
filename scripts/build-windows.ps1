# UNVERIFIED: written without a Windows machine; must be run on Windows before use.
<#
.SYNOPSIS
    Windows build and default test run for Aera. Stops at the first failing step.

.DESCRIPTION
    1. Finds Python 3.13 through the py launcher and checks its version.
    2. Creates .venv in the repository (recreated with -Recreate).
    3. Installs requirements-ui.txt, packaging/requirements-test.txt and packaging/requirements-ocr.txt.
       There is no pyproject.toml, so the app is not pip-installed; it runs from src/ via PYTHONPATH.
       A smoke import checks that the UI modules load.
    4. Runs the default pytest suite with QT_QPA_PLATFORM=offscreen. Native GnuCash tests are
       skipped unless AERA_RUN_NATIVE=1, so AERA_RUN_NATIVE and AERA_GNUCASH_PYTHON are cleared here.
    5. With -Package, installs packaging/requirements-build.txt, stages the pinned Tesseract OCR
       with packaging\stage-tesseract.ps1 into build\tesseract, and runs PyInstaller on
       packaging/aera-windows.spec with AERA_REQUIRE_BUNDLED_OCR=1. Output goes to dist\Aera.
       OCR staging is UNVERIFIED until it runs on a Windows machine; it needs network access and
       downloads the pinned Tesseract installer (SHA-256 checked).

    Every native command's exit code is checked. The first failure throws, and the script exits 1.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\build-windows.ps1
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\build-windows.ps1 -Recreate -Package
#>
param(
    [switch]$Recreate,
    [switch]$Package
)

$ErrorActionPreference = 'Stop'
$Repo = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $Repo '.venv'
$VenvPython = Join-Path $Venv 'Scripts\python.exe'
$RuntimeDir = Join-Path $Repo '.runtime'
$Src = Join-Path $Repo 'src'

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)][string]$Step,
        [Parameter(Mandatory = $true)][string]$Exe,
        [string[]]$Arguments = @()
    )
    Write-Host "==> $Step"
    & $Exe @Arguments
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        throw "Step failed: '$Step' (exit code $code)."
    }
}

try {
    Push-Location $Repo

    # Environment shared by every step. TEMP and TMP point into .runtime, as in scripts/aera.ps1.
    [System.IO.Directory]::CreateDirectory($RuntimeDir) | Out-Null
    $env:PYTHONDONTWRITEBYTECODE = '1'
    $env:PYTHONPATH = $Src
    $env:TEMP = $RuntimeDir
    $env:TMP = $RuntimeDir
    $env:QT_QPA_PLATFORM = 'offscreen'
    # Keep native GnuCash tests disabled in the default run.
    Remove-Item Env:AERA_RUN_NATIVE -ErrorAction SilentlyContinue
    Remove-Item Env:AERA_GNUCASH_PYTHON -ErrorAction SilentlyContinue

    # 1. Python 3.13 through the launcher.
    if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
        throw "The 'py' launcher was not found. Install Python 3.13 from python.org with the launcher."
    }
    $BasePython = (& py -3.13 -c "import sys; print(sys.executable)")
    if ($LASTEXITCODE -ne 0 -or -not $BasePython) {
        throw "Python 3.13 was not found through 'py -3.13'."
    }
    $BasePython = ($BasePython | Select-Object -Last 1).Trim()
    Invoke-Checked -Step 'check Python version is 3.13' -Exe $BasePython -Arguments @(
        '-c', "import sys; assert sys.version_info[:2] == (3, 13), sys.version")

    # 2. Virtual environment.
    if ($Recreate -and (Test-Path $Venv)) {
        Write-Host "==> remove existing .venv"
        Remove-Item -Recurse -Force $Venv
    }
    if (-not (Test-Path $VenvPython)) {
        Invoke-Checked -Step 'create .venv' -Exe $BasePython -Arguments @('-m', 'venv', $Venv)
    }
    Invoke-Checked -Step 'check .venv is Python 3.13' -Exe $VenvPython -Arguments @(
        '-c', "import sys; assert sys.version_info[:2] == (3, 13), sys.version")

    # 3. Dependencies and a smoke import.
    Invoke-Checked -Step 'install requirements-ui.txt' -Exe $VenvPython -Arguments @(
        '-m', 'pip', 'install', '-r', (Join-Path $Repo 'requirements-ui.txt'))
    Invoke-Checked -Step 'install test requirements' -Exe $VenvPython -Arguments @(
        '-m', 'pip', 'install', '-r', (Join-Path $Repo 'packaging\requirements-test.txt'))
    Invoke-Checked -Step 'install OCR requirements' -Exe $VenvPython -Arguments @(
        '-m', 'pip', 'install', '-r', (Join-Path $Repo 'packaging\requirements-ocr.txt'))
    Invoke-Checked -Step 'smoke import of UI modules' -Exe $VenvPython -Arguments @(
        '-c', 'import PySide6.QtCore, aera.ui.shell, aera.ui.services; print("PySide6", PySide6.__version__)')

    # 4. Default test suite. Native tests skip themselves unless AERA_RUN_NATIVE=1.
    Invoke-Checked -Step 'default pytest suite (offscreen Qt)' -Exe $VenvPython -Arguments @(
        '-m', 'pytest', '-q')

    # 5. Optional packaging.
    if ($Package) {
        Invoke-Checked -Step 'install requirements-build.txt' -Exe $VenvPython -Arguments @(
            '-m', 'pip', 'install', '-r', (Join-Path $Repo 'packaging\requirements-build.txt'))
        Write-Host "==> stage bundled Tesseract OCR"
        & (Join-Path $Repo 'packaging\stage-tesseract.ps1') -Destination (Join-Path $Repo 'build\tesseract')
        $env:AERA_REQUIRE_BUNDLED_OCR = '1'
        Invoke-Checked -Step 'PyInstaller build of packaging\aera-windows.spec' -Exe $VenvPython -Arguments @(
            '-m', 'PyInstaller', '--noconfirm', '--distpath', (Join-Path $Repo 'dist'),
            '--workpath', (Join-Path $RuntimeDir 'pyinstaller'),
            (Join-Path $Repo 'packaging\aera-windows.spec'))
        Remove-Item Env:AERA_REQUIRE_BUNDLED_OCR -ErrorAction SilentlyContinue
    }

    Write-Host "All steps passed."
    exit 0
}
catch {
    [Console]::Error.WriteLine("BUILD FAILED: " + $_.Exception.Message)
    exit 1
}
finally {
    Pop-Location
}
