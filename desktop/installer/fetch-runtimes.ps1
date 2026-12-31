#requires -Version 7.0
# Verify the WebView2 Evergreen Standalone x64 installer without executing it.
# To refresh runtimes.json, review https://go.microsoft.com/fwlink/?linkid=2124701
# and pin the final Microsoft URL. The update shell and runtime versions differ.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Destination)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if (!$IsWindows) { throw 'Windows is required to check Authenticode signatures' }

function Assert-OrbitRuntime([string]$Path, $Pin) {
    $file = Get-Item -LiteralPath $Path -Force
    if ($file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $file.Length -ne $Pin.bytes -or (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -ne $Pin.sha256) {
        throw "Unexpected runtime file, size or SHA-256: $Path"
    }
    $signature = Get-AuthenticodeSignature -LiteralPath $Path
    if ($signature.Status -ne 'Valid' -or $signature.SignatureType -ne 'Authenticode' -or
        $signature.SignerCertificate.GetNameInfo('SimpleName', $false) -cne 'Microsoft Corporation' -or
        !$signature.TimeStamperCertificate -or $file.VersionInfo.FileVersion -cne $Pin.fileVersion) {
        throw "Invalid Microsoft signature or file version: $Path"
    }
}

$pins = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'runtimes.json') -Raw | ConvertFrom-Json -AsHashtable
$name = 'MicrosoftEdgeWebView2RuntimeInstallerX64.exe'
if ($pins.Count -ne 1 -or $pins.Keys -cnotcontains $name) { throw 'Unexpected runtime inventory' }
$pin = $pins[$name]
$uri = [uri]$pin.url
if ($uri.Scheme -ne 'https' -or $uri.Host -ne 'msedge.sf.dl.delivery.mp.microsoft.com' -or
    !$uri.IsDefaultPort -or $uri.UserInfo -or $uri.Query -or $uri.Fragment -or $uri.Segments[-1] -cne $name -or
    $pin.sha256 -cnotmatch '^[0-9a-f]{64}$' -or $pin.bytes -lt 100MB -or $pin.bytes -gt 400MB) {
    throw "Invalid runtime pin: $name"
}
$root = [IO.Directory]::CreateDirectory($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Destination))
if ($root.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked runtime directory' }
if (Get-ChildItem -LiteralPath $root.FullName -Force | Where-Object Name -CNE $name) {
    throw 'Unexpected files in WebView2 staging directory'
}
$path = Join-Path $root.FullName $name
if (Test-Path -LiteralPath $path) {
    Assert-OrbitRuntime $path $pin
} else {
    # A partial transfer must never become an input to the packager.
    $partial = Join-Path $root.FullName ("." + [guid]::NewGuid().ToString('N') + '.exe')
    try {
        Invoke-WebRequest -Uri $uri -OutFile $partial -MaximumRedirection 0 -MaximumRetryCount 2 -RetryIntervalSec 5 -TimeoutSec 450
        Assert-OrbitRuntime $partial $pin
        [IO.File]::Move($partial, $path)
    } finally {
        if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial -Force }
    }
}
Write-Verbose "Verified $name ($($pin.runtimeVersion))"
Write-Output $root.FullName
