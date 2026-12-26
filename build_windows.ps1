$ErrorActionPreference = "Stop"

Write-Host "=== Compiling native C DSP engine (prudhvi_dsp.dll) ===" -ForegroundColor Cyan
gcc -O3 -shared -Wall -Wextra -Werror -o native/prudhvi_dsp.dll native/prudhvi_dsp.c -lm
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== Generating app icons ===" -ForegroundColor Cyan
python -c "from pathlib import Path; from prudhvi_audiofx.assets import ensure_icon_files; ensure_icon_files(Path('assets'))"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== Running unit & DSP stress tests ===" -ForegroundColor Cyan
python -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== Building standalone executable via PyInstaller ===" -ForegroundColor Cyan
python -m PyInstaller --noconfirm --clean PrudhviAudioFx.spec
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Get-Item "dist/PrudhviAudioFx-Windows-v1.1.exe" | Select-Object Name, Length, LastWriteTime
