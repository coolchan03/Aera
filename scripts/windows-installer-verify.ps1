# Builds the installer from dist\Aera, installs it silently, runs the installed app's native
# self-check, uninstalls, and appends the outcome to the bundle stages file.
param([string]$Dist = "dist\Aera", [string]$Logs = "build\bundle-logs", [string]$Out = "build\installer")
$ErrorActionPreference = "Stop"
$started = Get-Date
$code = 1
New-Item -ItemType Directory -Force $Logs, $Out | Out-Null
Start-Transcript -Path (Join-Path $Logs "06-installer.log") | Out-Null
try {
    $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
    if (-not (Test-Path $iscc)) { choco install innosetup -y --no-progress | Out-Host }
    if (-not (Test-Path $iscc)) { throw "Inno Setup compiler not found" }
    $version = [regex]::Match((Get-Content src\aera\__init__.py -Raw), '__version__ = "([^"]+)"').Groups[1].Value
    & $iscc "/DSourceDir=$((Resolve-Path $Dist).Path)" "/DOutputDir=$((Resolve-Path $Out).Path)" "/DAppVersion=$version" packaging\aera.iss | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "ISCC exit $LASTEXITCODE" }
    $setup = (Get-ChildItem $Out -Filter "Aera-setup-*.exe").FullName
    $target = Join-Path $env:RUNNER_TEMP "aera-installed"
    $p = Start-Process $setup -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/CURRENTUSER", "/DIR=$target" -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "installer exit $($p.ExitCode)" }
    if (-not (Test-Path (Join-Path $target "_internal\licenses\THIRD_PARTY_NOTICES.txt"))) { throw "licence notices missing" }
    $result = Join-Path (Resolve-Path $Logs).Path "installed-selfcheck.json"
    $p = Start-Process (Join-Path $target "Aera.exe") -ArgumentList "--native-selfcheck", $result -Wait -PassThru
    Get-Content $result | Out-Host
    if ($p.ExitCode -ne 0) { throw "installed self-check exit $($p.ExitCode)" }
    $p = Start-Process (Join-Path $target "unins000.exe") -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES" -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "uninstaller exit $($p.ExitCode)" }
    Start-Sleep -Seconds 5
    if (Test-Path (Join-Path $target "Aera.exe")) { throw "Aera.exe is still there after uninstall" }
    Write-Host "installer verified"
    $code = 0
}
catch { Write-Host "installer verification failed: $_" }
finally {
    Stop-Transcript | Out-Null
    $seconds = [int]((Get-Date) - $started).TotalSeconds
    Add-Content -Path (Join-Path $Logs "stages.tsv") -Value "06-installer`t$code`t$seconds" -Encoding utf8
}
exit $code
