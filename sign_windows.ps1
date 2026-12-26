param(
    [Parameter(Mandatory = $true)]
    [string]$TargetPath,

    [string]$PfxPath = "",
    [string]$PfxPassword = "",
    [string]$Thumbprint = "",
    [string]$CertSubject = "CN=Prudhviraj (PrudhviAudioFx Self-Signed), O=Prudhviraj, C=IN",
    [string]$ExportCerPath = "docs/PrudhviAudioFx-CodeSigning.cer",
    [string[]]$TimestampServers = @(
        "http://timestamp.digicert.com",
        "http://timestamp.sectigo.com"
    ),
    [switch]$SkipTimestamp
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $TargetPath)) {
    throw "Target file not found: $TargetPath"
}

$resolvedTarget = (Resolve-Path -LiteralPath $TargetPath).Path
$cert = $null
$isSelfSigned = $false

if (-not [string]::IsNullOrWhiteSpace($PfxPath)) {
    if (-not (Test-Path -LiteralPath $PfxPath)) {
        throw "PFX file not found: $PfxPath"
    }
    $pw = $PfxPassword
    if ([string]::IsNullOrEmpty($pw) -and -not [string]::IsNullOrEmpty($env:CODE_SIGN_PFX_PASSWORD)) {
        $pw = $env:CODE_SIGN_PFX_PASSWORD
    }
    if ([string]::IsNullOrEmpty($pw)) {
        $secPw = Read-Host "Enter password for $PfxPath" -AsSecureString
        $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2(
            (Resolve-Path -LiteralPath $PfxPath).Path,
            $secPw
        )
    } else {
        $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2(
            (Resolve-Path -LiteralPath $PfxPath).Path,
            $pw
        )
    }
    Write-Host "Using PFX certificate: $($cert.Subject) [$($cert.Thumbprint)]" -ForegroundColor Cyan
} elseif (-not [string]::IsNullOrWhiteSpace($Thumbprint)) {
    $cleanThumb = ($Thumbprint -replace "\s+", "").ToUpperInvariant()
    $cert = Get-ChildItem -Path "Cert:\CurrentUser\My" |
        Where-Object { $_.Thumbprint -eq $cleanThumb } |
        Select-Object -First 1
    if (-not $cert) {
        throw "Certificate with thumbprint '$cleanThumb' not found in Cert:\CurrentUser\My"
    }
    $isSelfSigned = ($cert.Subject -eq $cert.Issuer)
    Write-Host "Using store certificate: $($cert.Subject) [$($cert.Thumbprint)]" -ForegroundColor Cyan
} else {
    $now = Get-Date
    $cert = Get-ChildItem -Path "Cert:\CurrentUser\My" -CodeSigningCert |
        Where-Object { $_.Subject -eq $CertSubject -and $_.HasPrivateKey -and $_.NotAfter -gt $now.AddDays(30) } |
        Sort-Object NotAfter -Descending |
        Select-Object -First 1

    if (-not $cert) {
        Write-Host "Creating new 3072-bit RSA SHA-256 self-signed code-signing certificate in Cert:\CurrentUser\My..." -ForegroundColor Yellow
        $cert = New-SelfSignedCertificate `
            -Type CodeSigningCert `
            -Subject $CertSubject `
            -KeyAlgorithm RSA `
            -KeyLength 3072 `
            -HashAlgorithm SHA256 `
            -KeyUsage DigitalSignature `
            -KeyExportPolicy Exportable `
            -CertStoreLocation "Cert:\CurrentUser\My" `
            -FriendlyName "PrudhviAudioFx Code Signing (Self-Signed)" `
            -NotAfter (Get-Date).AddYears(3)
    } else {
        Write-Host "Reusing existing self-signed certificate: $($cert.Subject) [$($cert.Thumbprint)]" -ForegroundColor Cyan
    }
    $isSelfSigned = $true
}

if (-not [string]::IsNullOrWhiteSpace($ExportCerPath)) {
    $cerDir = Split-Path -Parent $ExportCerPath
    if (-not [string]::IsNullOrWhiteSpace($cerDir) -and -not (Test-Path -LiteralPath $cerDir)) {
        New-Item -ItemType Directory -Path $cerDir -Force | Out-Null
    }
    Export-Certificate -Cert $cert -FilePath $ExportCerPath -Type CERT -Force | Out-Null
    Write-Host "Exported PUBLIC certificate (no private key) to: $ExportCerPath" -ForegroundColor Green
}

$sigResult = $null
if (-not $SkipTimestamp) {
    foreach ($tsUrl in $TimestampServers) {
        try {
            Write-Host "Signing '$resolvedTarget' with SHA-256 + RFC 3161 timestamp ($tsUrl)..." -ForegroundColor Cyan
            $attempt = Set-AuthenticodeSignature `
                -FilePath $resolvedTarget `
                -Certificate $cert `
                -HashAlgorithm SHA256 `
                -TimestampServer $tsUrl
            if ($attempt -and $attempt.SignerCertificate -and $attempt.TimeStamperCertificate) {
                $sigResult = $attempt
                Write-Host "Timestamped successfully via $tsUrl" -ForegroundColor Green
                break
            }
            Write-Warning "Timestamp attempt via $tsUrl did not return a timestamper certificate (Status=$($attempt.Status): $($attempt.StatusMessage))."
        } catch {
            Write-Warning "Timestamp server $tsUrl failed: $($_.Exception.Message)"
        }
    }
}

if (-not $sigResult) {
    Write-Host "Signing '$resolvedTarget' with SHA-256 (no timestamp)..." -ForegroundColor Yellow
    $sigResult = Set-AuthenticodeSignature `
        -FilePath $resolvedTarget `
        -Certificate $cert `
        -HashAlgorithm SHA256
}

$check = Get-AuthenticodeSignature -FilePath $resolvedTarget
Write-Host "=== Authenticode Verification ===" -ForegroundColor Cyan
Write-Host "File        : $resolvedTarget"
Write-Host "Status      : $($check.Status)"
Write-Host "Message     : $($check.StatusMessage)"
Write-Host "Signer      : $($check.SignerCertificate.Subject)"
Write-Host "Thumbprint  : $($check.SignerCertificate.Thumbprint)"
Write-Host "Valid Until : $($check.SignerCertificate.NotAfter.ToString('yyyy-MM-dd'))"
if ($check.TimeStamperCertificate) {
    Write-Host "Timestamper : $($check.TimeStamperCertificate.Subject)"
} else {
    Write-Host "Timestamper : (none)"
}

$fatalStatuses = @("NotSigned", "HashMismatch", "NotSupportedFileFormat", "NotTimeValid")
if (-not $check.SignerCertificate -or ($fatalStatuses -contains $check.Status.ToString())) {
    throw "Authenticode signing failed for '$resolvedTarget': Status=$($check.Status) ($($check.StatusMessage))"
}

if ($isSelfSigned -and $check.Status.ToString() -eq "UnknownError") {
    Write-Host "NOTE: Status 'UnknownError' is expected for a self-signed certificate on machines that have not imported docs/PrudhviAudioFx-CodeSigning.cer into Trusted Root. Tamper/integrity signature and timestamp are valid." -ForegroundColor Yellow
}
