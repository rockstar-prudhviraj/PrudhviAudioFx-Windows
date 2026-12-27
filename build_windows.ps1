param(
    [string]$PfxPath = "",
    [string]$PfxPassword = "",
    [string]$Thumbprint = "",
    [switch]$SkipSign
)

$ErrorActionPreference = "Stop"

Write-Host "=== Compiling native C DSP + Core Audio routing DLL (prudhvi_dsp.dll) ===" -ForegroundColor Cyan
gcc -O3 -shared -Wall -Wextra -Werror -o native/prudhvi_dsp.dll native/prudhvi_dsp.c native/prudhvi_route.c -lm -lole32 -luuid
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if (-not $SkipSign) {
    Write-Host "=== Authenticode-signing native/prudhvi_dsp.dll ===" -ForegroundColor Cyan
    & "$PSScriptRoot\sign_windows.ps1" -TargetPath "native/prudhvi_dsp.dll" -PfxPath $PfxPath -PfxPassword $PfxPassword -Thumbprint $Thumbprint
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "=== Generating app icons ===" -ForegroundColor Cyan
python -c "from pathlib import Path; from prudhvi_audiofx.assets import ensure_icon_files; ensure_icon_files(Path('assets'))"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== Running unit, routing & DSP stress tests ===" -ForegroundColor Cyan
python -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== Building standalone executable via PyInstaller ===" -ForegroundColor Cyan
python -m PyInstaller --noconfirm --clean PrudhviAudioFx.spec
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$exePath = "dist/PrudhviAudioFx-Windows-v1.3.1.exe"
if (-not $SkipSign) {
    Write-Host "=== Authenticode-signing $exePath ===" -ForegroundColor Cyan
    & "$PSScriptRoot\sign_windows.ps1" -TargetPath $exePath -PfxPath $PfxPath -PfxPassword $PfxPassword -Thumbprint $Thumbprint
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

$item = Get-Item -LiteralPath $exePath
$sha = (Get-FileHash -LiteralPath $exePath -Algorithm SHA256).Hash
Write-Host "=== Build Complete ===" -ForegroundColor Green
Write-Host "File   : $($item.Name) ($($item.Length) bytes)"
Write-Host "SHA256 : $sha"
Write-Host "Time   : $($item.LastWriteTime)"
