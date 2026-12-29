# Fetch the exact audited upstream build for the public candidate.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Destination)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
if(Test-Path -LiteralPath $Destination){throw 'Choose a fresh bundle staging directory'}
$base=New-Item -ItemType Directory -Path $Destination
$base=$base.FullName
$zip=Join-Path $base 'official.zip'
$headers=@{'Accept'='application/octet-stream';'User-Agent'='EasyTier-Orbit-release'}
if($env:GITHUB_TOKEN){$headers.Authorization='Bearer '+$env:GITHUB_TOKEN}
Invoke-WebRequest -Uri 'https://api.github.com/repos/EasyTier/EasyTier/releases/assets/960742896' -Headers $headers -OutFile $zip -MaximumRetryCount 3
if((Get-FileHash -LiteralPath $zip).Hash -ne '12cee978b39c40d2b57f6754b0a8fdbf70e54fb36542d7a37f91cea03ea0cd9f'){throw 'Unexpected upstream development archive'}
Add-Type -AssemblyName System.IO.Compression.FileSystem
$bundle=New-Item -ItemType Directory -Path (Join-Path $base 'bundle')
$core=New-Item -ItemType Directory -Path (Join-Path $bundle.FullName 'bundled-core')
$notices=New-Item -ItemType Directory -Path (Join-Path $bundle.FullName 'notices')
$archive=[IO.Compression.ZipFile]::OpenRead($zip)
try {
    foreach($name in 'easytier-core.exe','wintun.dll'){
        $entries=@($archive.Entries | Where-Object {$_.FullName -ceq "easytier-windows-x86_64/$name"})
        if($entries.Count -ne 1){throw "Missing upstream file: $name"}
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entries[0],(Join-Path $core.FullName $name))
    }
} finally {$archive.Dispose()}
foreach($file in Get-ChildItem -LiteralPath (Join-Path $root 'bundled-notices') -File){
    Copy-Item -LiteralPath $file.FullName -Destination $notices.FullName
}
$src=Join-Path $notices.FullName 'EasyTier-2a1d058-source.tar.gz'
Invoke-WebRequest -Uri 'https://codeload.github.com/EasyTier/EasyTier/tar.gz/2a1d058095a2dc265343efb611beaace529c5f2d' -OutFile $src -MaximumRetryCount 3
if((Get-FileHash -LiteralPath $src).Hash -ne '10908a8a5095a19ef47f252a1aed036a252c7632422c4c7a49dbb96882ffaea6'){throw 'Source archive digest mismatch'}
# package.ps1 independently verifies every file against fixed pins.
Write-Output $bundle.FullName
