# Package only the release binary, documentation, import helper and notices.
[CmdletBinding()]
param([ValidatePattern('^[0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9_-]+)?$')][string]$OutputName)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$desktop = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $desktop
try {
    $version = (Get-Content package.json -Raw | ConvertFrom-Json).version
    $config = Get-Content src-tauri/tauri.conf.json -Raw | ConvertFrom-Json
    $tag = 'version = "' + $version + '"'
    if ($version -notmatch '^\d+\.\d+\.\d+$' -or $config.version -ne $version -or $config.bundle.resources -or
        !(Get-Content src-tauri/Cargo.toml -Raw).Contains($tag) -or
        !((Get-Content src-tauri/Cargo.lock -Raw) -replace '\r','').Contains(('name = "easytier-orbit"' + [char]10 + $tag)) -or
        !(Get-Content src/health.ts -Raw).Contains("export const version = '$version'") -or
        !(Get-Content src/App.vue -Raw).Contains('EasyTier Orbit {{ version }}') -or
        !(Get-Content README.md -Raw).StartsWith("# EasyTier Orbit $version")) {
        throw 'Release version or resource mismatch'
    }
    $exe = 'src-tauri/target/orbit-portable/release/easytier-orbit.exe'
    $binary = Get-Item -LiteralPath $exe
    $bytes = [IO.File]::ReadAllBytes($binary.FullName)
    if ([Text.Encoding]::UTF8.GetString($bytes).Contains('requireAdministrator')) {
        throw 'The installed client is not portable. Rebuild without -Installer.'
    }
    $pe = [BitConverter]::ToInt32($bytes,60)
    if ($binary.VersionInfo.ProductVersion -ne $version -or [BitConverter]::ToInt32($bytes,$pe) -ne 0x4550 -or
        [BitConverter]::ToUInt16($bytes,$pe+4) -ne 0x8664) { throw 'Unexpected Windows release binary' }
    foreach ($encoding in [Text.Encoding]::UTF8,[Text.Encoding]::Unicode) {
        $imageText = $encoding.GetString($bytes)
        foreach ($path in $env:USERPROFILE,$desktop) {
            if ($path -and ($imageText.Contains($path) -or $imageText.Contains($path.Replace('\','/')))) {
                throw 'Remap local build paths before packaging'
            }
        }
    }
    $pins = [regex]::Matches((Get-Content src-tauri/src/engine.rs -Raw),'"([0-9a-f]{64})"')
    $helper = Get-Content scripts/Import-Core.ps1 -Raw
    if ($pins.Count -ne 3) { throw 'Expected three EasyTier 2.7.2 pins' }
    foreach ($pin in $pins) {
        if (!$helper.Contains($pin.Groups[1].Value)) { throw 'Runtime pin mismatch' }
    }

    $notices = "../release/materials/$version/THIRD-PARTY-NOTICES.zip"
    $expected = (Get-Content "../release/materials/$version/SHA256SUMS" | Where-Object { $_ -match '  THIRD-PARTY-NOTICES\.zip$' })
    if ($expected -ne ((Get-FileHash -LiteralPath $notices).Hash + '  THIRD-PARTY-NOTICES.zip')) {
        throw 'Third party notices digest mismatch'
    }
    $files = [ordered]@{
        'easytier-orbit.exe' = $exe
        'Import-Core.ps1' = 'scripts/Import-Core.ps1'
        'README.md' = 'README.md'
        'notices/THIRD-PARTY-NOTICES.zip' = $notices
        'notices/vue.txt' = 'node_modules/vue/LICENSE'
        'notices/lucide-vue.txt' = 'node_modules/@lucide/vue/LICENSE'
        'notices/fontsource-variable-inter.txt' = 'node_modules/@fontsource-variable/inter/LICENSE'
        'notices/tauri-api-MIT.txt' = 'node_modules/@tauri-apps/api/LICENSE_MIT'
        'notices/tauri-api-APACHE.txt' = 'node_modules/@tauri-apps/api/LICENSE_APACHE-2.0'
    }
    $memory = [IO.MemoryStream]::new()
    $zip = [IO.Compression.ZipArchive]::new($memory,[IO.Compression.ZipArchiveMode]::Create,$true)
    try {
        foreach ($key in $files.Keys) {
            $inputFile = Get-Item -LiteralPath $files[$key]
            $entry = $zip.CreateEntry("EasyTier-Orbit/$key")
            $entry.LastWriteTime = [DateTimeOffset]::new(2000,1,1,0,0,0,[TimeSpan]::Zero)
            $content = $inputFile.OpenRead()
            try {
                $destination = $entry.Open()
                try { $content.CopyTo($destination) } finally { $destination.Dispose() }
            } finally { $content.Dispose() }
        }
    } finally { $zip.Dispose() }
    $memory.Position = 0
    $sha = (Get-FileHash -InputStream $memory -Algorithm SHA256).Hash.ToLowerInvariant()
    $name = "EasyTier-Orbit-$version-win-x64.zip"
    if (!$OutputName) { $OutputName = $version }
    if ($OutputName.Split('-')[0] -ne $version) { throw 'Output directory must match the release version' }
    $outDir = [IO.Directory]::CreateDirectory((Join-Path $desktop "release/$OutputName")).FullName
    $output = Join-Path $outDir $name
    $manifest = Join-Path $outDir 'SHA256SUMS'
    $line = "$sha  $name"
    if (Test-Path -LiteralPath $manifest) {
        if ((Get-Content -LiteralPath $manifest -Raw).Trim() -cne $line) { throw 'Refusing to overwrite an existing release digest' }
    }
    if (!(Test-Path -LiteralPath $output)) {
        $stream = [IO.File]::Open($output,[IO.FileMode]::CreateNew)
        try { $memory.WriteTo($stream) } finally { $stream.Dispose() }
    }
    if ((Get-FileHash -LiteralPath $output).Hash -ne $sha) { throw 'Existing ZIP differs from build' }
    if (!(Test-Path -LiteralPath $manifest)) {
        [IO.File]::WriteAllText($manifest,($line + [char]10),[Text.Encoding]::ASCII)
    }
    Write-Output "PASS $line"
} finally {
    if ($memory) { $memory.Dispose() }
    Pop-Location
}
