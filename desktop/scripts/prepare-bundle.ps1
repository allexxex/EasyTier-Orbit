# Fetch the exact audited upstream build for the public candidate.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Destination)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
if(Test-Path -LiteralPath $Destination){throw 'Choose a fresh bundle staging directory'}
$base=New-Item -ItemType Directory -Path $Destination
$base=$base.FullName
$release=Join-Path (Split-Path -Parent $root) 'release'
if (Test-Path -LiteralPath (Join-Path $release 'windows-bundle.json')) {
    # Only generated stable candidates have a lock. A bad lock or download must
    # fail the build, never fall back to the older development core.
    & python -IB (Join-Path $release 'windows_bundle.py') $base
    if ($LASTEXITCODE -ne 0) { throw 'Official Windows bundle failed validation' }
    Write-Output (Join-Path $base 'bundle')
    return
}
$zip=Join-Path $base 'official.zip'
# The upstream nightly asset expired. The immutable 0.11.6 portable
# distribution carries the same two upstream files and corresponding source.
Invoke-WebRequest -Uri 'https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.6/EasyTier-Orbit-0.11.6-win-x64.zip' -OutFile $zip -MaximumRetryCount 3
if((Get-FileHash -LiteralPath $zip).Hash -ne 'dd147392b9f8f7bee3b793845dfd3b2b5749b82a7e31abda6314a73667e3dd05'){throw 'Unexpected core carrier archive'}
Add-Type -AssemblyName System.IO.Compression.FileSystem
$bundle=New-Item -ItemType Directory -Path (Join-Path $base 'bundle')
$core=New-Item -ItemType Directory -Path (Join-Path $bundle.FullName 'bundled-core')
$notices=New-Item -ItemType Directory -Path (Join-Path $bundle.FullName 'notices')
$archive=[IO.Compression.ZipFile]::OpenRead($zip)
try {
    foreach($name in 'easytier-core.exe','wintun.dll'){
        $entries=@($archive.Entries | Where-Object {$_.FullName -ceq "EasyTier-Orbit/bundled-core/$name"})
        if($entries.Count -ne 1){throw "Missing upstream file: $name"}
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entries[0],(Join-Path $core.FullName $name))
    }
    $src=Join-Path $notices.FullName 'EasyTier-2a1d058-source.tar.gz'
    $source=$archive.GetEntry('EasyTier-Orbit/notices/EasyTier-2a1d058-source.tar.gz')
    if(!$source){throw 'Missing corresponding core source'}
    [IO.Compression.ZipFileExtensions]::ExtractToFile($source,$src)
} finally {$archive.Dispose()}
foreach($file in Get-ChildItem -LiteralPath (Join-Path $root 'bundled-notices') -File){
    Copy-Item -LiteralPath $file.FullName -Destination $notices.FullName
}
if((Get-FileHash -LiteralPath $src).Hash -ne '10908a8a5095a19ef47f252a1aed036a252c7632422c4c7a49dbb96882ffaea6'){throw 'Source archive digest mismatch'}
# package.ps1 independently verifies every file against fixed pins.
Write-Output $bundle.FullName
