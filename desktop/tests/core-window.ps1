# Offline Windows integration test. Run after building desktop/dist.
[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Runtime)
$ErrorActionPreference='Stop'
$desktop = Split-Path -Parent $PSScriptRoot
$from = Get-Item -LiteralPath $Runtime
if (!$from.PSIsContainer -or !(Test-Path -LiteralPath (Join-Path $desktop 'dist/index.html'))) {
    throw 'Provide an extracted runtime and build the production frontend first.'
}
$manifest = Join-Path $desktop 'src-tauri/Cargo.toml'
$messages = & cargo.exe test --locked --offline --release --manifest-path $manifest --no-run --message-format=json
if ($LASTEXITCODE) { throw 'Could not build native test' }
$tests = @($messages | ForEach-Object { $_ | ConvertFrom-Json -Depth 100 } |
    Where-Object { $_.reason -eq 'compiler-artifact' -and $_.target.name -eq 'easytier-orbit' -and $_.profile.test -and $_.executable })
if ($tests.Count -ne 1) { throw 'Missing or ambiguous Orbit test executable' }
$root = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
$leaf = 'orbit-core-test-' + [Guid]::NewGuid().ToString('N')
$dir = Join-Path $root $leaf
$previous = $env:ORBIT_TEST_CORE
$null = New-Item -ItemType Directory -Path $dir
try {
    $env:ORBIT_TEST_CORE = $from.FullName
    $exe = Join-Path $dir 'webview-test.exe'
    Copy-Item -LiteralPath $tests[0].executable -Destination $exe
    $out = & $exe --ignored --exact 'core_window_test::native_import' --nocapture
    $rc = $LASTEXITCODE
    $out
    if ($rc -or ($out -join ' ') -notmatch '1 passed; 0 failed') { throw 'Native UI test failed' }
} finally {
    $env:ORBIT_TEST_CORE = $previous
    $folder = Get-Item -LiteralPath $dir -Force
    if ($folder.FullName -ne [IO.Path]::GetFullPath((Join-Path $root $leaf)) -or
        $folder.Name -cne $leaf -or ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Refusing to clean an unexpected test directory'
    }
    for ($i=0; $i -lt 12; $i++) {
        try { Remove-Item -LiteralPath $folder.FullName -Recurse -Force -ErrorAction Stop; break }
        catch { if ($i -eq 11) { throw }; Start-Sleep -Milliseconds 300 }
    }
}
