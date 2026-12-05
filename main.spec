# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[('C:\\Users\\Administrator\\AppData\\Local\\Python\\pythoncore-3.14-64\\DLLs\\tcl86t.dll', '.'), ('C:\\Users\\Administrator\\AppData\\Local\\Python\\pythoncore-3.14-64\\DLLs\\tk86t.dll', '.'), ('C:\\Users\\Administrator\\AppData\\Local\\Python\\pythoncore-3.14-64\\DLLs\\_tkinter.pyd', '.')],
    datas=[
        ('C:\\Users\\Administrator\\AppData\\Local\\Python\\pythoncore-3.14-64\\tcl\\tcl8.6', '_tcl_data'),
        ('C:\\Users\\Administrator\\AppData\\Local\\Python\\pythoncore-3.14-64\\tcl\\tk8.6', '_tk_data'),
        ('zhandie.ico', '.'),
    ],
    hiddenimports=['tkinter', 'sqlite3', 'PIL.ImageTk', 'PIL.PngImagePlugin', 'PIL.BmpImagePlugin', 'PIL.JpegImagePlugin', 'PIL.GifImagePlugin', 'PIL.TiffImagePlugin', 'PIL.WebPImagePlugin'],
    hookspath=['.tools\\pyinstaller_hooks'],
    hooksconfig={},
    runtime_hooks=['.tools\\pyinstaller_hooks\\rthook_tk_paths.py'],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='main',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['zhandie.ico'],
)
