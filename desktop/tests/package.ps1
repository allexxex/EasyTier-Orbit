# Offline ZIP and import smoke test. Only reads the pinned runtime; never launches Orbit or EasyTier.
[CmdletBinding()]
param([string]$Runtime,[ValidatePattern('^[0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9_-]+)?$')][string]$OutputName,[switch]$ArchiveOnly)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$desktop=Split-Path -Parent $PSScriptRoot
if (!$Runtime) { $Runtime=Join-Path $desktop 'src-tauri/core' }
$version=(Get-Content (Join-Path $desktop 'package.json') -Raw | ConvertFrom-Json).version
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid release version' }
if (!$OutputName) { $OutputName = $version }
if ($OutputName.Split('-')[0] -ne $version) { throw 'Output directory must match the release version' }
$release=Join-Path $desktop "release/$OutputName"
$name="EasyTier-Orbit-$version-win-x64.zip"
$archive=Join-Path $release $name
$hash=(Get-FileHash -LiteralPath $archive).Hash.ToLowerInvariant()
if ((Get-Content -LiteralPath (Join-Path $release 'SHA256SUMS') -Raw).Trim() -cne "$hash  $name") { throw 'Bad digest' }
$expected=@('easytier-orbit.exe','Import-Core.ps1','README.md','notices/THIRD-PARTY-NOTICES.zip',
    'notices/vue.txt','notices/lucide-vue.txt','notices/fontsource-variable-inter.txt',
    'notices/tauri-api-MIT.txt','notices/tauri-api-APACHE.txt',
    'bundled-core/easytier-core.exe',
    'bundled-core/wintun.dll',
    'notices/EasyTier-2a1d058-source.tar.gz',
    'notices/EasyTier-Bundled-README.txt',
    'notices/EasyTier-Bundled-SHA256SUMS',
    'notices/EasyTier-GPL-3.0.txt',
    'notices/EasyTier-LGPL-3.0.txt',
    'notices/EasyTier-Wintun-LICENSE.txt') | ForEach-Object { "EasyTier-Orbit/$_" }
$zip=[IO.Compression.ZipFile]::OpenRead($archive)
try {
    if (Compare-Object -ReferenceObject $expected -DifferenceObject @($zip.Entries.FullName) -CaseSensitive) { throw 'ZIP contains unexpected or missing entries' }
} finally { $zip.Dispose() }

function Assert-OrbitRejection([string]$Directory,[string]$Pattern) {
    try { $null=& $helper -Source $Directory }
    catch {
        if ($_.Exception.Message -notmatch $Pattern) { throw }
        return
    }
    throw "Import should have been rejected: $Pattern"
}

$base=[IO.Directory]::CreateDirectory((Join-Path $desktop "results/$version")).FullName
$id='smoke-'+[Guid]::NewGuid().ToString('N')
$temp=Join-Path $base $id
if (Test-Path -LiteralPath $temp) { throw 'Scratch path already exists' }
$null=[IO.Directory]::CreateDirectory($temp)
try {
    [IO.Compression.ZipFile]::ExtractToDirectory($archive,$temp)
    $app=Join-Path $temp 'EasyTier-Orbit'
    $helper=Join-Path $app 'Import-Core.ps1'
    foreach ($pair in @{
        'Import-Core.ps1'='scripts/Import-Core.ps1'
        'README.md'='README.md'
        'easytier-orbit.exe'='src-tauri/target/orbit-portable/release/easytier-orbit.exe'
        'notices/THIRD-PARTY-NOTICES.zip'="../release/materials/$version/THIRD-PARTY-NOTICES.zip"
    }.GetEnumerator()) {
        if ((Get-FileHash -LiteralPath (Join-Path $desktop $pair.Value)).Hash -ne (Get-FileHash -LiteralPath (Join-Path $app $pair.Key)).Hash) { throw 'Extracted bytes differ from build' }
    }
    Write-Output "PASS ZIP digest, exact 17-file allowlist and extracted bytes $hash"

    $source=[IO.Directory]::CreateDirectory((Join-Path $temp 'source with spaces')).FullName
    $target=Join-Path $app 'core'
    Assert-OrbitRejection '.' 'absolute, local'
    Assert-OrbitRejection $source 'Missing or linked'
    if ($ArchiveOnly) {
        # The public build does not fetch or redistribute EasyTier or its drivers.
        foreach ($file in 'easytier-core.exe','wintun.dll','Packet.dll') {
            [IO.File]::WriteAllText((Join-Path $source $file),'invalid test input')
        }
        Assert-OrbitRejection $source 'SHA-256 mismatch'
        if (Test-Path -LiteralPath $target) {throw 'Unexpected runtime installation'}
        Write-Output 'PASS portable archive and invalid runtime rejection'
        return
    }
    $files='easytier-core.exe','wintun.dll','Packet.dll'
    foreach ($file in $files) { Copy-Item -LiteralPath (Join-Path $Runtime $file) -Destination $source }
    $bad=Join-Path $source 'Packet.dll'
    [IO.File]::AppendAllText($bad,'bad')
    Assert-OrbitRejection $source 'SHA-256 mismatch'
    if (Test-Path -LiteralPath $target) { throw 'Invalid input installed' }
    Write-Output 'PASS relative path, missing file and corrupted source rejected before import'

    Copy-Item -LiteralPath (Join-Path $Runtime 'Packet.dll') -Destination $bad -Force
    [IO.File]::WriteAllText((Join-Path $source 'unrelated.txt'),'do not import')
    $result=& $helper -Source $source
    if ($result -notlike 'PASS *copied and verified*') { throw 'Missing import success' }
    if (Compare-Object -ReferenceObject $files -DifferenceObject @((Get-ChildItem -LiteralPath $target -Force).Name) -CaseSensitive) { throw 'Unexpected file copied' }
    foreach ($file in $files) {
        if ((Get-FileHash -LiteralPath (Join-Path $Runtime $file)).Hash -ne (Get-FileHash -LiteralPath (Join-Path $target $file)).Hash) { throw 'Bad import digest' }
    }
    $result=& $helper -Source $source
    if ($result -notlike 'PASS Existing*No changes.*') { throw 'Expected idempotent import' }
    Write-Output 'PASS local import, three exact hashes, unrelated file excluded, duplicate import no changes'

    $existing=Join-Path $target 'Packet.dll'
    [IO.File]::AppendAllText($existing,'bad')
    $before=(Get-FileHash -LiteralPath $existing).Hash
    Assert-OrbitRejection $source 'Existing core is invalid'
    if ($before -ne (Get-FileHash -LiteralPath $existing).Hash) { throw 'Existing file changed' }
    if (Get-ChildItem -LiteralPath $app -Filter '.orbit-import-*' -Force) { throw 'Staging was not cleaned up' }
    Write-Output 'PASS invalid existing core left unchanged and no staging residue'
} finally {
    $path=(Resolve-Path -LiteralPath $temp).ProviderPath
    if ($path -ne (Join-Path $base $id) -or (Split-Path -Parent $path) -ne $base -or $id -notmatch '^smoke-[a-f0-9]{32}$' -or
        ((Get-Item -LiteralPath $path).Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Unexpected scratch path' }
    Remove-Item -LiteralPath $path -Force -Recurse
}
if (Test-Path -LiteralPath $temp) { throw 'Scratch deletion failed' }
Write-Output 'PASS scratch removed; no executable launched'
