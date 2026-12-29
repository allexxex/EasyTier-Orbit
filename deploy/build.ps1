# Offline build. The deployment archive never includes site configuration, credentials or upstream binaries.
[CmdletBinding()]
param([Alias('Dev06')][switch]$Dev, [switch]$Diagnostics, [switch]$RelayRecovery)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$go = Join-Path $root '.tools/go/bin/go.exe'
if (!(Test-Path -LiteralPath $go)) { $go = (Get-Command go.exe -CommandType Application).Source }
$py = (Join-Path (Split-Path -Parent (Get-Command node.exe).Source) '../../python/python.exe')
if (!(Test-Path -LiteralPath $py)) { $py=(Get-Command python.exe -CommandType Application).Source }
$packArgs = @()
if (([int]$Dev.IsPresent + [int]$Diagnostics.IsPresent + [int]$RelayRecovery.IsPresent) -gt 1) {
    throw 'Use one build target at a time.'
}
if ($RelayRecovery) {
    $packArgs = @('--relay-recovery')
} elseif ($Diagnostics) {
    $packArgs = @('--diagnostics')
} elseif ($Dev) {
    $packArgs = @('--dev')
}
& $py -IB "$PSScriptRoot/pack.py" --go "$go" @packArgs
if ($LASTEXITCODE) { throw 'Offline build or packaging failed' }
