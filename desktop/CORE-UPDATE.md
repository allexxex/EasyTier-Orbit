# Core update mirror (maintainer)

This feature is independent of the room-management server. Use a project-controlled HTTPS static origin, not credentials or a user-configured download URL. The client pins an Ed25519 public key at build time and accepts signed metadata only. No production endpoint or key ships in this local candidate.

1. Create and secure an offline Ed25519 signing key (PEM). Never distribute or commit the private key.
2. Obtain an official compatible stable Windows x86_64 release newer than 2.7.2, verify upstream SHA-256, test the actual archive and redistribution rights, and ensure the archive contains the required easytier-core.exe and wintun.dll, without Packet.dll. Record the exact lowercase SHA-256 and archive byte size from the official source. The archive filename must be easytier-windows-x86_64-vVERSION.zip.
3. Create a JSON array of verified {version,digest,size} records (or [] while there are no safe updates). Run node desktop/installer/core-feed.mjs PRIVATE_PEM VERIFIED_MANIFEST.json latest.json. It signs the exact JSON payload with a seven-day expiry and prints the public key in hex. Do not sign the illustrated fields until actual upstream verification.
4. Serve latest.json and matching archives in the same directory on the HTTPS origin; no redirects. Renew the signed manifest before expiry. Set ORBIT_CORE_FEED to the full HTTPS URL ending /latest.json and ORBIT_CORE_KEY to the printed lowercase public key before building. Never set these to untrusted endpoints or production private keys. Both variables are required together.
5. Use ORBIT_CORE_BUNDLE_DIR to point at the eight audited candidate files; package.ps1 enforces fixed SHA-256 values. Recheck source/licensing on every new bundled build.

Network failures may fall back to GitHub. Invalid signature, invalid expiration, or mismatched data is rejected; updates never replace an active connection. No GitHub access is required for initial startup. Automatic stable replacement is user opt-in. A mirror is needed for reliable independent future updates when GitHub is unavailable.
