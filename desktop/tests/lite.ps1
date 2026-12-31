#requires -Version 7.0
# Read-only check. Stream the NSIS payload into SHA-256 without unpacking or running it.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$NsisZip,
    [string]$SevenZip = '7z.exe',
    [ValidatePattern('^[0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9_-]+)?$')][string]$OutputName
)
$ErrorActionPreference = 'Stop'
$desktop = Split-Path -Parent $PSScriptRoot
$version = (Get-Content -LiteralPath (Join-Path $desktop 'package.json') -Raw | ConvertFrom-Json).version
if (!$OutputName) { $OutputName = $version }
if ($version -notmatch '^[0-9]+\.[0-9]+\.[0-9]+$' -or $OutputName.Split('-')[0] -cne $version) {
    throw 'Release version mismatch'
}
$release = Join-Path $desktop "release/$OutputName"
$publish = Join-Path $release 'publish'
$archive = "EasyTier-Orbit-$version-win-x64.zip"
$installer = "EasyTier-Orbit-$version-Setup-x64.exe"
$setup = Join-Path $publish $installer
$seven = (Get-Command -Name $SevenZip -CommandType Application | Select-Object -First 1).Source
$nsis = (Get-Item -LiteralPath $NsisZip).FullName
if ((Get-FileHash -LiteralPath $nsis).Hash -ne 'c7d27f780ddb6cffb4730138cd1591e841f4b7edb155856901cdf5f214394fa1') {
    throw 'Expected the pinned NSIS 3.11 archive'
}

$items = @(Get-ChildItem -Force -LiteralPath $publish)
if ($items.Count -ne 3 -or (Compare-Object @($archive,$installer,'SHA256SUMS') $items.Name -CaseSensitive) -or
    ($items | Where-Object { $_.PSIsContainer -or ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) })) {
    throw 'Unexpected publish directory contents'
}
$portable = Join-Path $release $archive
$zipHash = (Get-FileHash -LiteralPath $portable).Hash.ToLowerInvariant()
$exeHash = (Get-FileHash -LiteralPath $setup).Hash.ToLowerInvariant()
$zipLine = "$zipHash  $archive"
$exeLine = "$exeHash  $installer"
if ((Get-FileHash -LiteralPath (Join-Path $publish $archive)).Hash -ne $zipHash -or
    (Get-Content -LiteralPath (Join-Path $release 'SHA256SUMS') -Raw) -cne "$zipLine`n" -or
    (Get-Content -LiteralPath (Join-Path $publish 'SHA256SUMS') -Raw) -cne "$zipLine`n$exeLine`n") {
    throw 'Published ZIP or checksum list differs from the build'
}
$info = [Diagnostics.FileVersionInfo]::GetVersionInfo($setup)
if ("$($info.FileMajorPart).$($info.FileMinorPart).$($info.FileBuildPart)" -cne $version -or
    "$($info.ProductMajorPart).$($info.ProductMinorPart).$($info.ProductBuildPart)" -cne $version -or
    $info.FilePrivatePart -ne 0 -or $info.ProductPrivatePart -ne 0) {
    throw 'Installer PE version mismatch'
}
Write-Output "PASS publish file set, digests and installer version $version"

function Get-OrbitEntryDigest([IO.Compression.ZipArchive]$Zip, [string]$Name) {
    $entry = $Zip.GetEntry($Name)
    if (!$entry -or !$entry.Length) { throw "Missing ZIP entry $Name" }
    $stream = $entry.Open()
    try { (Get-FileHash -Algorithm SHA256 -InputStream $stream).Hash }
    finally { $stream.Dispose() }
}

$expected = [Collections.Generic.Dictionary[string,string]]::new([StringComparer]::Ordinal)
$files = @('easytier-orbit.exe','Import-Core.ps1','README.md','notices/THIRD-PARTY-NOTICES.zip',
    'notices/vue.txt','notices/lucide-vue.txt','notices/fontsource-variable-inter.txt',
    'notices/tauri-api-MIT.txt','notices/tauri-api-APACHE.txt',
    'bundled-core/easytier-core.exe',
    'bundled-core/wintun.dll',
    'notices/EasyTier-2a1d058-source.tar.gz',
    'notices/EasyTier-Bundled-README.txt',
    'notices/EasyTier-Bundled-SHA256SUMS',
    'notices/EasyTier-GPL-3.0.txt',
    'notices/EasyTier-LGPL-3.0.txt',
    'notices/EasyTier-Wintun-LICENSE.txt')
$zip = [IO.Compression.ZipFile]::OpenRead($portable)
try {
    if ($zip.Entries.Count -ne $files.Count) { throw 'Unexpected portable ZIP entries' }
    foreach ($name in $files) { $expected[$name] = Get-OrbitEntryDigest $zip "EasyTier-Orbit/$name" }
} finally { $zip.Dispose() }
$plugins = @{}
$zip = [IO.Compression.ZipFile]::OpenRead($nsis)
try {
    $expected['notices/nsis.txt'] = Get-OrbitEntryDigest $zip 'nsis-3.11/COPYING'
    $expected['notices/nsis-modern-ui-2.txt'] = Get-OrbitEntryDigest $zip 'nsis-3.11/Docs/Modern UI 2/License.txt'
    foreach ($dll in 'nsDialogs.dll','System.dll') {
        $plugins['$PLUGINSDIR\' + $dll] = Get-OrbitEntryDigest $zip "nsis-3.11/Plugins/x86-unicode/$dll"
    }
} finally { $zip.Dispose() }

function Get-OrbitSetupDigest([string]$Name) {
    # Preserve binary stdout on all supported PowerShell versions.
    $start = [Diagnostics.ProcessStartInfo]::new($seven)
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    foreach ($arg in 'x','-so','-bsp0','-bse2','-spd','--',$setup,$Name) { $start.ArgumentList.Add($arg) }
    $proc = [Diagnostics.Process]::Start($start)
    try {
        $hash = (Get-FileHash -Algorithm SHA256 -InputStream $proc.StandardOutput.BaseStream).Hash
        $proc.WaitForExit()
        if ($proc.ExitCode) { throw "Cannot read NSIS entry $Name" }
        $hash
    } finally { $proc.Dispose() }
}

$runtimeName = 'MicrosoftEdgeWebView2RuntimeInstallerX64.exe'
$pins = Get-Content -LiteralPath (Join-Path $desktop 'installer/runtimes.json') -Raw | ConvertFrom-Json -AsHashtable
if ($pins.Count -ne 1 -or $pins.Keys -cnotcontains $runtimeName) { throw 'Expected only the pinned WebView2 installer' }
$plugins['$PLUGINSDIR\' + $runtimeName] = $pins[$runtimeName].sha256.ToUpperInvariant()
$listing = & $seven l -slt -sccUTF-8 -- $setup
if ($LASTEXITCODE -or $listing -cnotcontains 'Type = Nsis' -or $listing -cnotcontains 'Method = Deflate') {
    throw 'Expected an NSIS setup with zlib compression'
}
$entries = @($listing | Where-Object { $_.StartsWith('Path = ') } | Select-Object -Skip 1 |
    ForEach-Object { $_.Substring(7) })
foreach ($dll in $plugins.Keys) {
    if ($entries -cnotcontains $dll -or (Get-OrbitSetupDigest $dll) -cne $plugins[$dll]) {
        throw "Unexpected installer plugin $dll"
    }
}
$paths = @($entries | Where-Object { $_ -cne '$PLUGINSDIR\modern-wizard.bmp' -and $_ -cnotin $plugins.Keys })
$uninstall = @($paths | Where-Object { $_ -cmatch '(^|\\)Uninstall\.exe$' })
if ($uninstall.Count -ne 1 -or $paths.Count -ne $expected.Count + 1) { throw 'Unexpected NSIS entry list' }
$prefix = $uninstall[0].Substring(0, $uninstall[0].Length - 'Uninstall.exe'.Length)
if ($prefix -cnotin @('', '$INSTDIR\', ('$INSTDIR.' + $version + '.installing\'))) { throw 'Unexpected NSIS root' }
foreach ($name in $expected.Keys) {
    $path = $prefix + $name.Replace('/','\')
    if ($paths -cnotcontains $path -or (Get-OrbitSetupDigest $path) -cne $expected[$name]) {
        throw "Missing or altered NSIS payload $name"
    }
}
Write-Output 'PASS installer matches all seventeen portable files, both NSIS licenses and the WebView2 offline package'
