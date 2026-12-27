# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_dynamic_libs, collect_data_files

block_cipher = None

ort_bins = collect_dynamic_libs("onnxruntime")
ort_datas = collect_data_files("onnxruntime")

a = Analysis(
    ["app.py"],
    pathex=["."],
    binaries=[
        ("native/prudhvi_dsp.dll", "native"),
    ] + ort_bins,
    datas=[
        ("assets/prudhviaudiofx.ico", "assets"),
        ("assets/prudhviaudiofx.png", "assets"),
    ] + ort_datas,
    hiddenimports=[
        "logging.handlers",
        "pyaudiowpatch",
        "onnxruntime",
        "onnxruntime.capi._pybind_state",
        "PySide6.QtMultimedia",
        "PySide6.QtNetwork",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
        "PySide6.QtWebChannel",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtSql",
        "PySide6.QtTest",
        "PySide6.QtBluetooth",
        "PySide6.QtNfc",
        "PySide6.QtSensors",
        "PySide6.QtSerialPort",
        "PySide6.QtPositioning",
        "PySide6.QtLocation",
        "tkinter",
        "pandas",
        "matplotlib",
        "scipy",
        "Flask",
        "SQLAlchemy",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="PrudhviAudioFx-Windows-v1.3.1",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/prudhviaudiofx.ico",
    version="assets/version_info.txt",
)
