"""零第三方依赖的 Win32 API 封装：DPI感知与缩放查询 / 窗口发现 / 穿透截屏 / 后台点击 / 关闭窗口 / 原生热键 / 系统内置中文OCR。"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PIL import Image

IS_WINDOWS = sys.platform == "win32"

_SELF_TITLE_BLOCKLIST = (
    "新叶助手",
    "交子不烧心",
    "心机牌挂机",
    "心机牌（大乱斗）",
    "挂机助手",
    "xinji",
    "xinye",
)

_PREFERRED_GAME_TITLES = (
    "逆水寒手游桌面版",
    "逆水寒手游",
    "Justice Online",
)


@dataclass
class GameWindow:
    hwnd: int
    click_hwnd: int
    title: str
    left: int
    top: int
    width: int
    height: int
    pid: int = 0

    @property
    def label(self) -> str:
        return f"{self.title} ({self.width}×{self.height})"


_dpi_done = False

if IS_WINDOWS:
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    HWND = wintypes.HWND
    LPARAM = wintypes.LPARAM
    WPARAM = wintypes.WPARAM

    WM_CLOSE = 0x0010
    WM_QUIT = 0x0012
    WM_MOUSEMOVE = 0x0200
    WM_LBUTTONDOWN = 0x0201
    WM_LBUTTONUP = 0x0202
    WM_HOTKEY = 0x0312
    MK_LBUTTON = 0x0001
    SMTO_ABORTIFHUNG = 0x0002

    PW_CLIENTONLY = 0x00000001
    PW_RENDERFULLCONTENT = 0x00000002
    SRCCOPY = 0x00CC0020
    PROCESS_TERMINATE = 0x0001

    INPUT_MOUSE = 0
    MOUSEEVENTF_LEFTDOWN = 0x0002
    MOUSEEVENTF_LEFTUP = 0x0004
    ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = (
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        )

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = (
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        )

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = (
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        )

    class INPUT_UNION(ctypes.Union):
        _fields_ = (("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT))

    class INPUT(ctypes.Structure):
        _fields_ = (("type", wintypes.DWORD), ("union", INPUT_UNION))

    # API signatures
    user32.EnumWindows.argtypes = [ctypes.WINFUNCTYPE(wintypes.BOOL, HWND, LPARAM), LPARAM]
    user32.EnumChildWindows.argtypes = [HWND, ctypes.WINFUNCTYPE(wintypes.BOOL, HWND, LPARAM), LPARAM]
    user32.IsWindow.argtypes = [HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [HWND]
    user32.GetWindowTextW.argtypes = [HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClientRect.argtypes = [HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.argtypes = [HWND, ctypes.POINTER(wintypes.RECT)]
    user32.MapWindowPoints.argtypes = [HWND, HWND, ctypes.POINTER(wintypes.POINT), wintypes.UINT]
    user32.ScreenToClient.argtypes = [HWND, ctypes.POINTER(wintypes.POINT)]
    user32.ScreenToClient.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetDC.argtypes = [HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [HWND, wintypes.HDC]
    user32.PrintWindow.argtypes = [HWND, wintypes.HDC, wintypes.UINT]
    user32.PrintWindow.restype = wintypes.BOOL
    user32.SendMessageTimeoutW.argtypes = [
        HWND,
        wintypes.UINT,
        WPARAM,
        LPARAM,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    user32.SendMessageTimeoutW.restype = ctypes.c_void_p
    user32.PostMessageW.argtypes = [HWND, wintypes.UINT, WPARAM, LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.SetCursorPos.restype = wintypes.BOOL
    user32.GetForegroundWindow.restype = HWND
    user32.SetForegroundWindow.argtypes = [HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.RegisterHotKey.argtypes = [HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.RegisterHotKey.restype = wintypes.BOOL
    user32.UnregisterHotKey.argtypes = [HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, WPARAM, LPARAM]
    user32.PostThreadMessageW.restype = wintypes.BOOL

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.BitBlt.argtypes = [
        wintypes.HDC,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HDC,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.DWORD,
    ]
    gdi32.BitBlt.restype = wintypes.BOOL
    gdi32.GetDIBits.argtypes = [
        wintypes.HDC,
        wintypes.HBITMAP,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.UINT,
    ]
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]


def ensure_dpi_aware() -> None:
    """进程级 Per-Monitor V2 DPI 感知，确保截屏与点击使用统一物理像素。"""
    global _dpi_done
    if _dpi_done or not IS_WINDOWS:
        return
    _dpi_done = True
    try:
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


def get_system_dpi_scale() -> float:
    """返回系统 DPI 缩放倍率（1.0 / 1.25 / 1.5 / 2.0），确保高分屏 UI 绝不裁切或溢出。"""
    if not IS_WINDOWS:
        return 1.0
    try:
        user32.GetDpiForSystem.restype = wintypes.UINT
        dpi = int(user32.GetDpiForSystem())
        if dpi >= 96:
            return max(1.0, min(2.5, dpi / 96.0))
    except Exception:
        pass
    try:
        hdc = user32.GetDC(None)
        if hdc:
            # LOGPIXELSX = 88
            dpi = int(gdi32.GetDeviceCaps(hdc, 88))
            user32.ReleaseDC(None, hdc)
            if dpi >= 96:
                return max(1.0, min(2.5, dpi / 96.0))
    except Exception:
        pass
    return 1.0


def is_admin() -> bool:
    if not IS_WINDOWS:
        return True
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


def _make_lparam(x: int, y: int) -> int:
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def _is_self_title(title: str) -> bool:
    low = title.lower()
    return any(b.lower() in low for b in _SELF_TITLE_BLOCKLIST)


def _title_score(title: str, keywords: list[str]) -> int:
    if _is_self_title(title):
        return -1
    low = title.lower()
    score = 0
    for i, pref in enumerate(_PREFERRED_GAME_TITLES):
        if pref.lower() in low:
            score = max(score, 1000 - i * 10)
    for i, kw in enumerate(keywords):
        if kw and kw.lower() in low:
            score = max(score, 100 - i)
    return score


def window_title(hwnd: int) -> str:
    if not IS_WINDOWS or not hwnd:
        return ""
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


def window_pid(hwnd: int) -> int:
    if not IS_WINDOWS or not hwnd:
        return 0
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def window_alive(hwnd: int) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        return bool(user32.IsWindow(hwnd)) and bool(user32.IsWindowVisible(hwnd))
    except Exception:
        return False


def window_minimized(hwnd: int) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        return bool(user32.IsIconic(hwnd))
    except Exception:
        return False


def close_game_window(hwnd: int, force_terminate: bool = True) -> bool:
    """优雅关闭指定游戏窗口；若 2 秒后仍存活且允许强关，则仅终止该窗口进程（不影响其他多开窗口）。"""
    if not IS_WINDOWS or not hwnd:
        return False
    pid = window_pid(hwnd)
    try:
        user32.PostMessageW(int(hwnd), WM_CLOSE, 0, 0)
    except Exception:
        pass

    for _ in range(10):
        time.sleep(0.2)
        if not window_alive(hwnd):
            return True

    if force_terminate and pid and pid != os.getpid():
        try:
            hproc = kernel32.OpenProcess(PROCESS_TERMINATE, False, int(pid))
            if hproc:
                try:
                    kernel32.TerminateProcess(hproc, 0)
                    return True
                finally:
                    kernel32.CloseHandle(hproc)
        except Exception:
            pass
    return not window_alive(hwnd)


def get_client_screen_rect(hwnd: int) -> Optional[tuple[int, int, int, int]]:
    if not IS_WINDOWS or not hwnd:
        return None
    rect = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return None
    pts = (wintypes.POINT * 2)()
    pts[0].x, pts[0].y = 0, 0
    pts[1].x, pts[1].y = int(rect.right), int(rect.bottom)
    user32.MapWindowPoints(hwnd, None, pts, 2)
    left, top = int(pts[0].x), int(pts[0].y)
    width = max(0, int(pts[1].x) - left)
    height = max(0, int(pts[1].y) - top)
    if width < 2 or height < 2:
        return None
    return left, top, width, height


def find_best_render_hwnd(root_hwnd: int) -> int:
    if not IS_WINDOWS:
        return root_hwnd
    best = int(root_hwnd)
    best_area = 0
    root_rect = get_client_screen_rect(root_hwnd)
    root_area = (root_rect[2] * root_rect[3]) if root_rect else 0

    @ctypes.WINFUNCTYPE(wintypes.BOOL, HWND, LPARAM)
    def callback(child, _lp):
        nonlocal best, best_area
        if not user32.IsWindowVisible(child):
            return True
        info = get_client_screen_rect(int(child))
        if not info:
            return True
        _, _, w, h = info
        area = w * h
        if w < 300 or h < 180:
            return True
        if root_area and area < root_area * 0.45:
            return True
        if area > best_area:
            best_area = area
            best = int(child)
        return True

    user32.EnumChildWindows(root_hwnd, callback, 0)
    return best


def resolve_window_geometry(hwnd: int) -> Optional[tuple[int, int, int, int, int]]:
    if not IS_WINDOWS or not hwnd:
        return None
    if window_minimized(hwnd):
        return None
    render = find_best_render_hwnd(hwnd)
    rect = get_client_screen_rect(render) or get_client_screen_rect(hwnd)
    if not rect:
        return None
    left, top, width, height = rect
    if width < 300 or height < 180 or left <= -10000 or top <= -10000:
        return None
    return render, left, top, width, height


def list_game_windows(keywords: list[str]) -> list[GameWindow]:
    """枚举当前所有可见的逆水寒/模拟器游戏窗口（支持任意大小，最小 320×200）。"""
    if not IS_WINDOWS:
        return []
    self_pid = os.getpid()
    found: list[GameWindow] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, HWND, LPARAM)
    def callback(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = window_pid(int(hwnd))
        if pid == self_pid:
            return True
        title = window_title(int(hwnd))
        if not title:
            return True
        score = _title_score(title, keywords)
        if score <= 0:
            return True
        if user32.IsIconic(hwnd):
            return True
        geo = resolve_window_geometry(int(hwnd))
        if not geo:
            return True
        render_hwnd, left, top, w, h = geo
        if w < 320 or h < 200:
            return True
        found.append(
            GameWindow(
                hwnd=int(hwnd),
                click_hwnd=int(render_hwnd),
                title=title,
                left=left,
                top=top,
                width=w,
                height=h,
                pid=pid,
            )
        )
        return True

    user32.EnumWindows(callback, 0)
    found.sort(key=lambda w: (w.left, w.top, w.hwnd))
    return found


def _read_bitmap_rgb(mem_dc, bmp, width: int, height: int):
    import numpy as np

    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = width
    bmi.bmiHeader.biHeight = -height
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = 0

    buf = np.empty((height, width, 4), dtype=np.uint8)
    lines = gdi32.GetDIBits(
        mem_dc, bmp, 0, height, ctypes.c_void_p(buf.ctypes.data), ctypes.byref(bmi), 0
    )
    if lines == 0:
        return None
    return buf[:, :, 2::-1].copy()


def _is_valid_frame(rgb) -> bool:
    if rgb is None or rgb.size == 0:
        return False
    sample = rgb[:: max(1, rgb.shape[0] // 8), :: max(1, rgb.shape[1] // 8)]
    return float(sample.mean()) >= 3.5


def capture_printwindow_rgb(hwnd: int, width: int, height: int):
    if not IS_WINDOWS or width < 2 or height < 2:
        return None
    hdc_win = user32.GetDC(hwnd)
    if not hdc_win:
        return None
    mem_dc = None
    bmp = None
    old = None
    try:
        mem_dc = gdi32.CreateCompatibleDC(hdc_win)
        bmp = gdi32.CreateCompatibleBitmap(hdc_win, width, height)
        old = gdi32.SelectObject(mem_dc, bmp)
        for flags in (PW_RENDERFULLCONTENT | PW_CLIENTONLY, PW_RENDERFULLCONTENT, PW_CLIENTONLY):
            if user32.PrintWindow(hwnd, mem_dc, flags):
                rgb = _read_bitmap_rgb(mem_dc, bmp, width, height)
                if _is_valid_frame(rgb):
                    return rgb
        return None
    finally:
        if old and mem_dc:
            gdi32.SelectObject(mem_dc, old)
        if bmp:
            gdi32.DeleteObject(bmp)
        if mem_dc:
            gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hdc_win)


def capture_screen_bitblt_rgb(left: int, top: int, width: int, height: int):
    if not IS_WINDOWS or width < 2 or height < 2:
        return None
    hdc_screen = user32.GetDC(None)
    if not hdc_screen:
        return None
    mem_dc = None
    bmp = None
    old = None
    try:
        mem_dc = gdi32.CreateCompatibleDC(hdc_screen)
        bmp = gdi32.CreateCompatibleBitmap(hdc_screen, width, height)
        old = gdi32.SelectObject(mem_dc, bmp)
        ok = bool(gdi32.BitBlt(mem_dc, 0, 0, width, height, hdc_screen, int(left), int(top), SRCCOPY))
        if not ok:
            return None
        rgb = _read_bitmap_rgb(mem_dc, bmp, width, height)
        return rgb if _is_valid_frame(rgb) else None
    finally:
        if old and mem_dc:
            gdi32.SelectObject(mem_dc, old)
        if bmp:
            gdi32.DeleteObject(bmp)
        if mem_dc:
            gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(None, hdc_screen)


def capture_window_rgb(win: GameWindow, mode: str = "auto"):
    if not IS_WINDOWS:
        return None, "non_windows"
    if window_minimized(win.hwnd):
        return None, "minimized"

    m = (mode or "auto").lower()
    if m in ("auto", "printwindow"):
        rgb = capture_printwindow_rgb(win.click_hwnd, win.width, win.height)
        if rgb is not None:
            return rgb, "printwindow"
        if win.click_hwnd != win.hwnd:
            rgb = capture_printwindow_rgb(win.hwnd, win.width, win.height)
            if rgb is not None:
                return rgb, "printwindow-root"
        if m == "printwindow":
            return None, "printwindow_black"

    rgb = capture_screen_bitblt_rgb(win.left, win.top, win.width, win.height)
    if rgb is not None:
        return rgb, "screen"
    return None, "capture_failed"


def screen_to_client(hwnd: int, sx: int, sy: int) -> tuple[int, int]:
    if not IS_WINDOWS:
        return int(sx), int(sy)
    pt = wintypes.POINT(int(sx), int(sy))
    user32.ScreenToClient(hwnd, ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def click_window_background(
    hwnd: int,
    client_x: int,
    client_y: int,
    hold_sec: float = 0.095,
) -> None:
    if not IS_WINDOWS:
        return
    if not hwnd or not user32.IsWindow(hwnd):
        raise OSError("目标游戏窗口已关闭")
    packed = _make_lparam(int(client_x), int(client_y))
    res = ctypes.c_size_t()
    user32.SendMessageTimeoutW(hwnd, WM_MOUSEMOVE, 0, packed, SMTO_ABORTIFHUNG, 250, ctypes.byref(res))
    time.sleep(0.025)
    user32.SendMessageTimeoutW(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, packed, SMTO_ABORTIFHUNG, 250, ctypes.byref(res))
    time.sleep(max(0.06, float(hold_sec)))
    user32.SendMessageTimeoutW(hwnd, WM_LBUTTONUP, 0, packed, SMTO_ABORTIFHUNG, 250, ctypes.byref(res))


def focus_window(hwnd: int) -> None:
    if not IS_WINDOWS or not hwnd or not user32.IsWindow(hwnd):
        return
    fg = int(user32.GetForegroundWindow() or 0)
    if fg == int(hwnd):
        return
    cur = int(kernel32.GetCurrentThreadId())
    fg_tid = int(user32.GetWindowThreadProcessId(fg, None)) if fg else 0
    tgt_tid = int(user32.GetWindowThreadProcessId(hwnd, None))
    if fg_tid:
        user32.AttachThreadInput(cur, fg_tid, True)
    if tgt_tid and tgt_tid != fg_tid:
        user32.AttachThreadInput(cur, tgt_tid, True)
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)
        user32.ShowWindow(hwnd, 5)
        user32.SetForegroundWindow(hwnd)
    finally:
        if tgt_tid and tgt_tid != fg_tid:
            user32.AttachThreadInput(cur, tgt_tid, False)
        if fg_tid:
            user32.AttachThreadInput(cur, fg_tid, False)


def _send_mouse_event(flags: int) -> None:
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.union.mi = MOUSEINPUT(0, 0, 0, flags, 0, 0)
    sent = user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
    if sent != 1:
        raise ctypes.WinError(ctypes.get_last_error())


def click_screen_foreground(hwnd: int, screen_x: int, screen_y: int, hold_sec: float = 0.085) -> None:
    if not IS_WINDOWS:
        return
    focus_window(hwnd)
    time.sleep(0.06)
    user32.SetCursorPos(int(screen_x), int(screen_y))
    time.sleep(0.035)
    _send_mouse_event(MOUSEEVENTF_LEFTDOWN)
    time.sleep(max(0.04, float(hold_sec)))
    _send_mouse_event(MOUSEEVENTF_LEFTUP)


# ---- Windows 10/11 原生内置中文 OCR（零额外体积，按需瞬时调用）----

_WINRT_OCR_PS = r"""
$ErrorActionPreference = 'Stop'
$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ImgPath = $env:XINYE_OCR_IMG
if (-not $ImgPath -or -not (Test-Path -LiteralPath $ImgPath)) { exit 3 }

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
Function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}
[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
[Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime] | Out-Null

$engine = $null
try {
    $lang = [Windows.Globalization.Language]::new('zh-Hans-CN')
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
} catch {}
if (-not $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if (-not $engine) { exit 2 }

$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImgPath)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
try {
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $res = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
    foreach ($line in $res.Lines) { Write-Output $line.Text }
} finally {
    if ($stream) { $stream.Dispose() }
}
"""


def windows_ocr_lines(image: Image.Image, timeout: float = 8.0) -> tuple[list[str], str]:
    """调用 Windows 10/11 系统自带 WinRT 中文 OCR。

    通过 -EncodedCommand + 环境变量 XINYE_OCR_IMG 传参，绝不会把图片路径当命令打开照片应用！
    返回: (lines, error_msg)
    """
    if not IS_WINDOWS:
        return [], "非 Windows 环境"
    import base64

    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tmp_path = Path(tf.name)
        image.save(tmp_path, format="PNG")
        encoded_ps = base64.b64encode(_WINRT_OCR_PS.encode("utf-16-le")).decode("ascii")
        env = dict(os.environ)
        env["XINYE_OCR_IMG"] = str(tmp_path)
        creation_flags = 0x08000000  # CREATE_NO_WINDOW
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-EncodedCommand",
                encoded_ps,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=timeout,
            env=env,
            creationflags=creation_flags,
        )
        if proc.returncode == 2:
            return [], "系统未安装中文 OCR 语言包"
        if proc.returncode != 0:
            err = (proc.stderr or "").strip().splitlines()
            return [], (err[-1][:120] if err else f"OCR 退出码 {proc.returncode}")
        lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        return lines, ""
    except subprocess.TimeoutExpired:
        return [], "系统 OCR 超时"
    except Exception as exc:
        return [], str(exc)
    finally:
        if tmp_path and tmp_path.exists():
            try:
                tmp_path.unlink()
            except Exception:
                pass


# ---- 原生全局热键（RegisterHotKey）----

_VK_MAP = {
    "F1": 0x70, "F2": 0x71, "F3": 0x72, "F4": 0x73,
    "F5": 0x74, "F6": 0x75, "F7": 0x76, "F8": 0x77,
    "F9": 0x78, "F10": 0x79, "F11": 0x7A, "F12": 0x7B,
}


class GlobalHotkey:
    """使用 Win32 RegisterHotKey 监听全局停止键（默认 F8）。"""

    def __init__(self, key_name: str, callback: Callable[[], None]) -> None:
        self.key_name = key_name.upper().strip()
        self.callback = callback
        self._thread: Optional[threading.Thread] = None
        self._tid: int = 0
        self._stop = threading.Event()

    def start(self) -> bool:
        if not IS_WINDOWS:
            return False
        vk = _VK_MAP.get(self.key_name)
        if not vk:
            return False
        ready = threading.Event()
        ok_box = [False]

        def run() -> None:
            self._tid = int(kernel32.GetCurrentThreadId())
            registered = bool(user32.RegisterHotKey(None, 1, 0, vk))
            ok_box[0] = registered
            ready.set()
            if not registered:
                return
            msg = wintypes.MSG()
            try:
                while not self._stop.is_set():
                    ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                    if ret <= 0:
                        break
                    if msg.message == WM_HOTKEY and msg.wParam == 1:
                        try:
                            self.callback()
                        except Exception:
                            pass
            finally:
                user32.UnregisterHotKey(None, 1)

        self._thread = threading.Thread(target=run, name="hotkey", daemon=True)
        self._thread.start()
        ready.wait(timeout=1.0)
        return ok_box[0]

    def stop(self) -> None:
        self._stop.set()
        if IS_WINDOWS and self._tid:
            try:
                user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            except Exception:
                pass
