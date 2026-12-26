$ErrorActionPreference = "Stop"

Write-Host "=== Compiling native C DSP + Core Audio routing DLL (prudhvi_dsp.dll) ===" -ForegroundColor Cyan
gcc -O3 -shared -Wall -Wextra -Werror -o native/prudhvi_dsp.dll native/prudhvi_dsp.c native/prudhvi_route.c -lm -lole32 -luuid
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== Generating app icons ===" -ForegroundColor Cyan
python -c "from pathlib import Path; from prudhvi_audiofx.assets import ensure_icon_files; ensure_icon_files(Path('assets'))"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== Running unit, routing & DSP stress tests ===" -ForegroundColor Cyan
python -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== Building standalone executable via PyInstaller ===" -ForegroundColor Cyan
python -m PyInstaller --noconfirm --clean PrudhviAudioFx.spec
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Get-Item "dist/PrudhviAudioFx-Windows-v1.2.exe" | Select-Object Name, Length, LastWriteTime
