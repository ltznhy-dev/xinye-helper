"""新叶助手-交子不烧心 · 现代深森翡翠 × 暖金设计系统与无依赖精致控件。

彻底告别原生 tk.Radiobutton / tk.Checkbutton 的灰白像素风：
- PillButton: 现代扁平圆感按钮
- SegmentedControl: 分段胶囊选择器（零溢出、高颜值）
- ToggleSwitch: Canvas 绘制流畅圆角拨动开关
- Badge: 精致语义胶囊标签
"""

from __future__ import annotations

import sys
import tkinter as tk
from typing import Callable, Optional

FONT_FAMILY = "Microsoft YaHei UI" if sys.platform == "win32" else "PingFang SC"
MONO_FONT = "Consolas" if sys.platform == "win32" else "Menlo"

PALETTE = {
    "bg": "#0B110F",            # 深邃曜石森底
    "surface": "#121C18",       # 顶栏与抽屉底层
    "card": "#17241F",          # 卡片表面
    "card_hi": "#1E2E28",       # 卡片悬停 / 次级控件底
    "border": "#243830",        # 细腻翡翠描边
    "border_hi": "#345246",     # 激活边框
    "input": "#0E1613",         # 日志 / 凹槽底
    "text": "#EFF8F3",          # 高可读主文字
    "text_sub": "#B8CDC2",      # 正文次级文字
    "muted": "#7A9488",         # 弱提示文字
    "mint": "#45D488",          # 新叶喵主薄荷绿
    "mint_hi": "#64E3A0",       # 悬停亮绿
    "mint_bg": "#153626",       # 翡翠浅底
    "gold": "#F4C567",          # 交子不烧心 / 暖金点缀
    "gold_bg": "#312817",       # 暖金浅底
    "danger": "#F06A6A",        # 珊瑚红
    "danger_hi": "#F78787",
    "danger_bg": "#361C1E",
    "ink": "#07140E",           # 亮色按钮深字
}


def font(size: int = 10, bold: bool = False) -> tuple:
    return (FONT_FAMILY, size, "bold") if bold else (FONT_FAMILY, size)


def mono(size: int = 9) -> tuple:
    return (MONO_FONT, size)


class PillButton(tk.Label):
    """现代无边框平滑按钮。"""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        command: Optional[Callable[[], None]] = None,
        *,
        bg: str = PALETTE["card_hi"],
        hover_bg: str = PALETTE["border_hi"],
        fg: str = PALETTE["text"],
        size: int = 9,
        bold: bool = False,
        padx: int = 12,
        pady: int = 6,
        width: int = 0,
    ) -> None:
        kw: dict = {
            "text": text,
            "font": font(size, bold),
            "bg": bg,
            "fg": fg,
            "padx": padx,
            "pady": pady,
            "cursor": "hand2",
        }
        if width > 0:
            kw["width"] = width
        super().__init__(parent, **kw)
        self._bg = bg
        self._hover_bg = hover_bg
        self._fg = fg
        self._cmd = command
        self._enabled = True

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonRelease-1>", self._on_click)

    def _on_enter(self, _e=None) -> None:
        if self._enabled:
            super().configure(bg=self._hover_bg)

    def _on_leave(self, _e=None) -> None:
        if self._enabled:
            super().configure(bg=self._bg)

    def _on_click(self, _e=None) -> None:
        if self._enabled and self._cmd:
            self._cmd()

    def set_style(
        self,
        *,
        text: Optional[str] = None,
        bg: Optional[str] = None,
        hover_bg: Optional[str] = None,
        fg: Optional[str] = None,
    ) -> None:
        if bg is not None:
            self._bg = bg
        if hover_bg is not None:
            self._hover_bg = hover_bg
        if fg is not None:
            self._fg = fg
        kw: dict = {"bg": self._bg, "fg": self._fg}
        if text is not None:
            kw["text"] = text
        super().configure(**kw)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if enabled:
            super().configure(bg=self._bg, fg=self._fg, cursor="hand2")
        else:
            super().configure(bg=PALETTE["surface"], fg=PALETTE["muted"], cursor="arrow")


class Badge(tk.Label):
    """精致胶囊徽章。"""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        *,
        bg: str = PALETTE["card"],
        fg: str = PALETTE["muted"],
        size: int = 8,
        bold: bool = False,
        padx: int = 8,
        pady: int = 3,
    ) -> None:
        super().__init__(
            parent,
            text=text,
            font=font(size, bold),
            bg=bg,
            fg=fg,
            padx=padx,
            pady=pady,
        )


class SegmentedControl(tk.Frame):
    """现代分段胶囊单选器（替代难看且易溢出的原生 Radiobutton）。"""

    def __init__(
        self,
        parent: tk.Widget,
        options: list[tuple[object, str]],
        initial: object,
        on_change: Callable[[object], None],
        *,
        accent_bg: str = PALETTE["mint_bg"],
        accent_fg: str = PALETTE["mint"],
        size: int = 9,
    ) -> None:
        super().__init__(
            parent,
            bg=PALETTE["input"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
            padx=3,
            pady=3,
        )
        self._value = initial
        self._on_change = on_change
        self._accent_bg = accent_bg
        self._accent_fg = accent_fg
        self._items: dict[object, tk.Label] = {}

        for val, label in options:
            btn = tk.Label(
                self,
                text=label,
                font=font(size, False),
                padx=10,
                pady=4,
                cursor="hand2",
            )
            btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=1)
            btn.bind("<ButtonRelease-1>", lambda _e, v=val: self.set(v, notify=True))
            self._items[val] = btn
        self._refresh()

    def get(self) -> object:
        return self._value

    def set(self, val: object, *, notify: bool = False) -> None:
        if val not in self._items:
            return
        changed = val != self._value
        self._value = val
        self._refresh()
        if notify and changed:
            self._on_change(val)

    def _refresh(self) -> None:
        for val, lbl in self._items.items():
            if val == self._value:
                lbl.configure(bg=self._accent_bg, fg=self._accent_fg)
            else:
                lbl.configure(bg=PALETTE["input"], fg=PALETTE["muted"])


class ToggleSwitch(tk.Canvas):
    """平滑矢量拨动开关（替代原生 Checkbutton）。"""

    def __init__(
        self,
        parent: tk.Widget,
        initial: bool,
        on_change: Callable[[bool], None],
        *,
        on_color: str = PALETTE["mint"],
        off_color: str = PALETTE["border"],
        bg: str = PALETTE["surface"],
        scale: float = 1.0,
    ) -> None:
        w = max(36, int(round(38 * scale)))
        h = max(20, int(round(20 * scale)))
        super().__init__(parent, width=w, height=h, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self._sw_w = w
        self._sw_h = h
        self._value = bool(initial)
        self._on_change = on_change
        self._on_color = on_color
        self._off_color = off_color
        self.bind("<ButtonRelease-1>", self._toggle)
        self._draw()

    def get(self) -> bool:
        return self._value

    def set(self, val: bool, *, notify: bool = False) -> None:
        val = bool(val)
        changed = val != self._value
        self._value = val
        self._draw()
        if notify and changed:
            self._on_change(val)

    def _toggle(self, _e=None) -> None:
        self.set(not self._value, notify=True)

    def _draw(self) -> None:
        self.delete("all")
        w, h = self._sw_w, self._sw_h
        r = h // 2
        track = self._on_color if self._value else self._off_color
        # 圆角胶囊轨道
        self.create_oval(1, 1, h - 1, h - 1, fill=track, outline=track)
        self.create_oval(w - h + 1, 1, w - 1, h - 1, fill=track, outline=track)
        self.create_rectangle(r, 1, w - r, h - 1, fill=track, outline=track)
        # 圆形滑块
        pad = max(3, h // 6)
        d = h - pad * 2
        kx = (w - pad - d) if self._value else pad
        self.create_oval(kx, pad, kx + d, pad + d, fill="#ffffff", outline="#ffffff")


def build_toggle_row(
    parent: tk.Widget,
    title: str,
    subtitle: str,
    initial: bool,
    on_change: Callable[[bool], None],
    *,
    on_color: str = PALETTE["mint"],
    bg: str = PALETTE["surface"],
    scale: float = 1.0,
) -> tuple[tk.Frame, ToggleSwitch]:
    """构建带标题、副标题与右侧滑动开关的整洁设置行。"""
    row = tk.Frame(parent, bg=bg, pady=5)
    left = tk.Frame(row, bg=bg)
    left.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 10))
    tk.Label(left, text=title, font=font(9, True), bg=bg, fg=PALETTE["text"], anchor="w").pack(fill=tk.X)
    if subtitle:
        tk.Label(left, text=subtitle, font=font(8), bg=bg, fg=PALETTE["muted"], anchor="w").pack(fill=tk.X)
    sw = ToggleSwitch(row, initial, on_change, on_color=on_color, bg=bg, scale=scale)
    sw.pack(side=tk.RIGHT)
    return row, sw
