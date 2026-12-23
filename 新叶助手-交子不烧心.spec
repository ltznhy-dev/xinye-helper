# -*- mode: python ; coding: utf-8 -*-
"""新叶助手-交子不烧心 · 极致精简单文件打包配置（默认管理员 UAC + 新叶喵图标）。"""

datas = [
    ("templates", "templates"),
    ("assets", "assets"),
]

excludes = [
    "cv2",
    "customtkinter",
    "pyautogui",
    "pyscreeze",
    "pytweening",
    "pygetwindow",
    "pymsgbox",
    "keyboard",
    "mss",
    "yaml",
    "scipy",
    "matplotlib",
    "pandas",
    "pytest",
    "unittest",
    "pydoc",
    "doctest",
    "pdb",
    "sqlite3",
    "xmlrpc",
    "ftplib",
    "imaplib",
    "poplib",
    "smtplib",
    "telnetlib",
    "lib2to3",
    "distutils",
    "setuptools",
    "pkg_resources",
    "ensurepip",
    "venv",
    "idlelib",
    "turtledemo",
    "turtle",
    "numpy.testing",
    "numpy.f2py",
    "numpy.distutils",
    "PIL.ImageQt",
    "PIL.ImageCms",
]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=2,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="新叶助手-交子不烧心",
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
    icon="assets/app.ico",
    uac_admin=True,  # Windows 双击默认请求管理员权限
)
