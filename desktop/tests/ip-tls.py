"""Run the Windows IP TLS tests with temporary, untrusted local fixtures.

Requires PowerShell 7, the offline Cargo cache and a built desktop UI.
No certificate is imported into Windows. Set --installed for the installed
feature flag. Pass --gateway with --bundle (the prepared bundle root)
or --core (a legacy official executable) to test through Orbit.
"""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

def fixtures(directory: Path) -> dict[str, str]:
    # Reissue for the SAME key. An SPKI-only pin would incorrectly trust
    # this renewal. Use .NET's ephemeral keys with no cert store or downloads.
    script = r"""
using namespace System.Security.Cryptography
using namespace System.Security.Cryptography.X509Certificates
$ErrorActionPreference = 'Stop'
$key = [ECDsa]::Create([ECCurve+NamedCurves]::nistP256)
try {
    $req = [CertificateRequest]::new('CN=localhost', $key, [HashAlgorithmName]::SHA256)
    $req.CertificateExtensions.Add([X509BasicConstraintsExtension]::new($false,$false,0,$true))
    $san = [SubjectAlternativeNameBuilder]::new()
    $san.AddDnsName('localhost')
    $req.CertificateExtensions.Add($san.Build())
    $now = [DateTimeOffset]::UtcNow
    [IO.File]::WriteAllBytes('key.der', $key.ExportPkcs8PrivateKey())
    foreach ($name in 'cert','other','expired') {
        $days = if ($name -eq 'expired') { -1 } else { 1 }
        $cert = $req.CreateSelfSigned($now.AddDays(-2), $now.AddDays($days))
        try { [IO.File]::WriteAllBytes("$name.der", $cert.RawData) }
        finally { $cert.Dispose() }
    }
} finally { $key.Dispose() }
"""
    subprocess.run(["pwsh.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                   cwd=directory, check=True, timeout=30)
    return {f"ORBIT_TEST_{name.upper()}_DER": str(directory / f"{name}.der")
            for name in ("key", "cert", "other", "expired")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--release", action="store_true")
    runtime = parser.add_mutually_exclusive_group()
    runtime.add_argument("--core", type=Path)
    runtime.add_argument("--bundle", type=Path)
    parser.add_argument("--gateway", type=Path)
    args = parser.parse_args()
    if bool(args.core or args.bundle) != bool(args.gateway):
        parser.error("--gateway requires either --core or --bundle and vice versa")
    crate = Path(__file__).resolve().parents[1] / "src-tauri"
    command = ["cargo", "test", "--offline", "--locked"]
    if args.release:
        command.append("--release")
    if args.installed:
        command.extend(["--features", "installed"])
    tests = [
        "service::certificate::loopback::ip_certificate_live_no_auth_until_trusted_and_no_bearer_after_rotation",
        "engine::bridge::tests::pinned_ws_tls",
    ]
    with tempfile.TemporaryDirectory(prefix="orbit-ip-") as tmp:
        env = {**os.environ, **fixtures(Path(tmp))}
        if args.gateway:
            env["ORBIT_TEST_GATEWAY"] = str(args.gateway.resolve(strict=True))
        if args.bundle:
            env["ORBIT_CORE_BUNDLE_DIR"] = str(args.bundle.resolve(strict=True))
            tests.append("engine::bridge::tests::bundled_core_ws")
        elif args.core:
            env["ORBIT_TEST_CORE"] = str(args.core.resolve(strict=True))
            tests.append("engine::bridge::tests::official_core_ws")
        result = subprocess.run(
            [*command, "--", "--ignored", "--exact", "--test-threads=1", *tests],
            env=env, cwd=crate, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace"
        )
        print(result.stdout, end="")
        if result.returncode or f"test result: ok. {len(tests)} passed;" not in result.stdout:
            raise SystemExit("IP TLS tests failed or missing")


if __name__ == "__main__":
    main()
