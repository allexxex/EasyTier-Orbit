# Build Orbit offline. The installed target includes the Windows service host.
[CmdletBinding()]
param([switch]$FrontendBuilt, [switch]$Installer, [string]$Python='python.exe')
$ErrorActionPreference='Stop'
$desktop=Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $desktop
try {
    if (Test-Path -LiteralPath '../.tools/rust-env.ps1') { . ../.tools/rust-env.ps1 }
    $env:CARGO_NET_OFFLINE='true'
    $env:COREPACK_ENABLE_NETWORK='0'
    $env:npm_config_offline='true'
    # Keep the two executable identities separate. The installer verifier must
    # still see the original installed client after a portable build.
    $target = if ($Installer) { 'orbit-release' } else { 'orbit-portable' }
    $env:CARGO_TARGET_DIR=Join-Path $desktop "src-tauri/target/$target"
    $remaps = @()
    if ($env:USERPROFILE) { $remaps += "--remap-path-prefix=$env:USERPROFILE=/build-user" }
    if ($env:CARGO_HOME) { $remaps += "--remap-path-prefix=$env:CARGO_HOME=/cargo" }
    $remaps += "--remap-path-prefix=$((Resolve-Path '..').ProviderPath)=/orbit"
    $env:CARGO_ENCODED_RUSTFLAGS=$remaps -join [char]31
    if (!$FrontendBuilt) {
        & node.exe node_modules/vue-tsc/bin/vue-tsc.js --noEmit
        if ($LASTEXITCODE) { throw 'UI type check failed' }
        & node.exe node_modules/vite/bin/vite.js build
        if ($LASTEXITCODE) { throw 'UI build failed' }
    }
    if (!(Test-Path -LiteralPath dist/index.html) -or (Test-Path -LiteralPath dist/admin)) { throw 'Expected standalone Orbit UI' }
    & node.exe scripts/check-bundle.mjs
    if ($LASTEXITCODE) { throw 'Preview assets in production UI' }
    $options = @()
    if ($Installer) { $options = @('--features','installed') }
    $previousElevation=$env:ORBIT_RELEASE_ELEVATED
    try {
        $env:ORBIT_RELEASE_ELEVATED='1'
        & cargo.exe build --release --manifest-path src-tauri/Cargo.toml --locked --offline @options
        if ($LASTEXITCODE) { throw 'Rust build failed' }
    } finally { $env:ORBIT_RELEASE_ELEVATED=$previousElevation }
    if ($Installer) {
        & $Python -IB installer/build.py
        if ($LASTEXITCODE) {throw 'Setup build failed'}
    } else {
        & ./scripts/package.ps1
    }
} finally { Pop-Location }
