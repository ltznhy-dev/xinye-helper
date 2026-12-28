"""运行路径与资源释放（兼容源码运行与 PyInstaller 单文件打包）。"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

APP_NAME = "新叶助手-交子不烧心"
APP_SHORT_NAME = "新叶助手"
APP_SPONSOR = "交子不烧心"
APP_SUBTITLE = "逆水寒心机牌 · 全分辨率多窗挂机"
APP_VERSION = "2.3.1"
GITHUB_REPO = "ltznhy-dev/xinye-helper"
PORTAL_BASE_URL = "https://pika-pokemon.com"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    """可写数据目录：打包后在 exe 同级目录，源码运行时在项目根目录。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def bundle_dir() -> Path:
    """只读内嵌资源目录：PyInstaller 解压目录或项目根目录。"""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent.parent


def templates_dir() -> Path:
    """优先读取 exe 旁可自定义的 templates/，不存在则回退到内嵌目录。"""
    ext = app_dir() / "templates"
    if ext.is_dir():
        return ext
    return bundle_dir() / "templates"


def assets_dir() -> Path:
    """图标等静态界面资源目录。"""
    b = bundle_dir() / "assets"
    if b.is_dir():
        return b
    return app_dir() / "assets"


def records_dir() -> Path:
    """异常/顶号超时截图与局数记录目录。"""
    d = app_dir() / "records"
    d.mkdir(parents=True, exist_ok=True)
    return d


def settings_path() -> Path:
    return app_dir() / "settings.json"


def cleanup_stale_update_files() -> None:
    """启动时清理旧版本自动更新残留的 *.exe.new / *.dl.tmp 文件。"""
    adir = app_dir()
    if not adir.is_dir():
        return
    for pattern in ("*.exe.new", "*.dl.tmp"):
        for f in adir.glob(pattern):
            try:
                f.unlink()
            except Exception:
                pass


def ensure_runtime_files() -> None:
    """打包版首次运行时，释放缺失的模板文件，并清理历史残留临时文件。"""
    bdir = bundle_dir()
    adir = app_dir()
    adir.mkdir(parents=True, exist_ok=True)
    cleanup_stale_update_files()
    src_tpl = bdir / "templates"
    dst_tpl = adir / "templates"
    if src_tpl.is_dir() and src_tpl.resolve() != dst_tpl.resolve():
        dst_tpl.mkdir(parents=True, exist_ok=True)
        for f in src_tpl.glob("*.png"):
            target = dst_tpl / f.name
            if not target.exists():
                shutil.copy2(f, target)
