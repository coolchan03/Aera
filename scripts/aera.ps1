param(
    [Parameter(ValueFromRemainingArguments=$true)]
    [string[]]$AeraArguments
)
$ErrorActionPreference = 'Stop'
$AeraRepo = Split-Path -Parent $PSScriptRoot
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPATH = Join-Path $AeraRepo 'src'
$AeraTemp = Join-Path $AeraRepo '.runtime'
[System.IO.Directory]::CreateDirectory($AeraTemp) | Out-Null
$env:TEMP = $AeraTemp
$env:TMP = $AeraTemp
Push-Location $AeraRepo
try {
    python -B -m aera @AeraArguments
    $AeraExit = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $AeraExit
