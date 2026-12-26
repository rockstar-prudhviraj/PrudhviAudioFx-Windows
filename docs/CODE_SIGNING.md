# Code Signing & Verification Guide

Both `PrudhviAudioFx-Windows-v1.3.exe` and the bundled `native/prudhvi_dsp.dll` are **Authenticode-signed (SHA-256 + RFC 3161 timestamp)**.

## Important Notice: Self-Signed vs. Public CA

This public GitHub release is signed with a **self-signed 3072-bit RSA Authenticode certificate** (`PrudhviAudioFx-CodeSigning.cer` — public key only; the private key is never committed or published).

- **What it DOES give you:**
  - Cryptographic publisher identity and tamper-detection (any modified byte breaks the signature with `HashMismatch`).
  - Timestamped signature proof that the binary was built and signed at release time.
- **What it does NOT give you:**
  - Automatic trust / SmartScreen bypass on brand-new Windows PCs. Windows only removes SmartScreen warnings globally for certificates issued by a publicly trusted Certificate Authority (such as **Azure Trusted Signing**, DigiCert, Sectigo, SSL.com, etc. — which require paid identity verification).

## Verify the Downloaded EXE (PowerShell)

```powershell
# 1. Verify SHA-256 matches the release notes
Get-FileHash .\PrudhviAudioFx-Windows-v1.3.exe -Algorithm SHA256

# 2. Inspect the Authenticode signature & timestamp
Get-AuthenticodeSignature .\PrudhviAudioFx-Windows-v1.3.exe | Format-List
```

For a self-signed certificate on a PC that has not imported the public `.cer`, PowerShell shows `Status: UnknownError` (*"A certificate chain processed, but terminated in a root certificate which is not trusted by the trust provider"*). Confirm that:
- `SignerCertificate.Subject` is `CN=Prudhviraj (PrudhviAudioFx Self-Signed), O=Prudhviraj, C=IN`
- `SignerCertificate.Thumbprint` matches the release notes
- `TimeStamperCertificate` is present (DigiCert / Sectigo)

## Optional: Trust the Public Certificate Locally

If you want Windows on **your own PC** to show `Status: Valid` for this signer:

```powershell
# Import into Current User Trusted Root & Trusted Publisher (public .cer only)
Import-Certificate -FilePath .\PrudhviAudioFx-CodeSigning.cer -CertStoreLocation Cert:\CurrentUser\Root
Import-Certificate -FilePath .\PrudhviAudioFx-CodeSigning.cer -CertStoreLocation Cert:\CurrentUser\TrustedPublisher
```

*(Only do this if you trust the publisher and downloaded the file directly from this GitHub repository.)*

## Signing with a Paid CA Certificate (Developers)

`build_windows.ps1` and `sign_windows.ps1` support plugging in a real OV/EV `.pfx` certificate with zero code changes:

```powershell
# Option A: pass PFX path directly (password via prompt or env var CODE_SIGN_PFX_PASSWORD)
.\build_windows.ps1 -PfxPath C:\path\to\codesign.pfx

# Option B: use an installed cert thumbprint in Cert:\CurrentUser\My
.\build_windows.ps1 -Thumbprint YOUR_CERT_THUMBPRINT
```

> **Security:** `.pfx`, `.p12`, `.key`, `.pem`, and `signing/` are all listed in `.gitignore`. Never commit private signing keys to Git.
