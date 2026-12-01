param([switch]$Native)
$ErrorActionPreference = 'Stop'
$AeraRepo = Split-Path -Parent $PSScriptRoot
$AeraTemp = Join-Path $AeraRepo '.runtime'
[System.IO.Directory]::CreateDirectory($AeraTemp) | Out-Null
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPATH = Join-Path $AeraRepo 'src'
$env:TEMP = $AeraTemp
$env:TMP = $AeraTemp
$env:AERA_RUN_NATIVE = if ($Native) { '1' } else { '0' }
if ($Native -and -not $env:AERA_GNUCASH_PYTHON) {
    throw 'Set AERA_GNUCASH_PYTHON to the supported P: native interpreter before enabling native tests.'
}
Push-Location $AeraRepo
try {
    python -B -m unittest discover -s tests -v
    $AeraExit = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $AeraExit
