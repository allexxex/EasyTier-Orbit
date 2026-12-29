# Requires Windows PowerShell 5.1+ or PowerShell 7 on Windows.
# Copy only the three pinned runtime files. No download, installer or launch.
[CmdletBinding()]
param([Parameter(Mandatory=$true,Position=0)][ValidateNotNullOrEmpty()][string]$Source)
$ErrorActionPreference = 'Stop'

$runtime = [ordered]@{
    'easytier-core.exe' = 'e0b4c1fdb1041e179235451ad6433d691e4b2978e87e8c762db48cb7baa747a9'
    'Packet.dll' = 'c7c03a87eac7243ccbe331554624b18803010b740e311fc8cfddb573096eacac'
    'wintun.dll' = 'e5da8447dc2c320edc0fc52fa01885c103de8c118481f683643cacc3220dafce'
}

function Assert-OrbitLocalDirectory([string]$Directory) {
    if ($Directory -notmatch '^[a-zA-Z]:[\\/]') { throw 'Provide an absolute, local Windows directory.' }
    $full = [IO.Path]::GetFullPath($Directory)
    $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($full))
    if ($drive.DriveType -notin 'Fixed','Removable') { throw 'A local disk is required.' }
    $dir = [IO.DirectoryInfo]::new($full)
    while ($null -ne $dir) {
        if (!$dir.Exists -or ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Expected a local directory without links or junctions.'
        }
        $dir = $dir.Parent
    }
    return $full
}

function Test-OrbitRuntime([string]$Directory) {
    $folder = Assert-OrbitLocalDirectory $Directory
    foreach ($name in $runtime.Keys) {
        $file = [IO.FileInfo]::new([IO.Path]::Combine($folder,$name))
        if (!$file.Exists -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Missing or linked file: $name. Use the extracted EasyTier 2.7.2 Windows x86_64 directory."
        }
        if ((Get-FileHash -Algorithm SHA256 -LiteralPath $file.FullName).Hash -ne $runtime[$name]) {
            throw "SHA-256 mismatch for $name. Use EasyTier 2.7.2 Windows x86_64."
        }
    }
}

$root = Assert-OrbitLocalDirectory $PSScriptRoot
$target = [IO.Path]::Combine($root,'core')
$inputDir = Assert-OrbitLocalDirectory $Source
Test-OrbitRuntime $inputDir
if (Test-Path -LiteralPath $target) {
    try { Test-OrbitRuntime $target }
    catch { throw 'Existing core is invalid. Extract Orbit into a new directory. No files replaced.' }
    Write-Output 'PASS Existing EasyTier 2.7.2 runtime verified. No changes.'
    return
}
# The staging directory shares a volume with core. Move only after checking
# the copied bytes. Directory.Move never replaces an existing destination.
$stage = [IO.Path]::Combine($root,'.orbit-import-' + [Guid]::NewGuid().ToString('N'))
$null = [IO.Directory]::CreateDirectory($stage)
try {
    foreach ($name in $runtime.Keys) {
        [IO.File]::Copy([IO.Path]::Combine($inputDir,$name),[IO.Path]::Combine($stage,$name),$false)
    }
    Test-OrbitRuntime $stage
    [IO.Directory]::Move($stage,$target)
} finally {
    if ([IO.Directory]::Exists($stage)) {
        $null = Assert-OrbitLocalDirectory $stage
        foreach ($name in $runtime.Keys) { [IO.File]::Delete([IO.Path]::Combine($stage,$name)) }
        [IO.Directory]::Delete($stage,$false)
    }
}
Write-Output 'PASS EasyTier 2.7.2 runtime copied and verified. Start easytier-orbit.exe when ready.'
