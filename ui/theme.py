"""新叶助手-交子不烧心 · v2.3 现代抗锯齿圆角 & 60FPS 微动效设计系统。

基于 Pillow 3x 超采样抗锯齿圆角渲染 + Canvas 平滑缓动动画（零额外重型 UI 依赖）：
- PillButton: 真抗锯齿圆角胶囊按钮 + 120ms 悬停色阶渐变 + 按压微弹动效
- Badge: 真抗锯齿圆角胶囊徽章
- SegmentedControl: 真圆角底槽 + 60FPS 丝滑滑动胶囊滑块（cubic ease-out）
- ToggleSwitch: 平滑缓动拨动开关（滑块位移 + 色彩渐变插值）
- PulseDot: 运行中翡翠呼吸脉冲状态灯
- RoundedPanel: 抗锯齿圆角玻璃感卡片容器（告别 90° 生硬直角框）
"""

from __future__ import annotations

import math
import sys
import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, Optional

from PIL import Image, ImageDraw, ImageTk

FONT_FAMILY = "Microsoft YaHei UI" if sys.platform == "win32" else "PingFang SC"
MONO_FONT = "Consolas" if sys.platform == "win32" else "Menlo"

PALETTE = {
    "bg": "#090F0D",            # 深邃午夜翡翠黑
    "surface": "#101916",       # 顶栏与主面板底
    "card": "#16231E",          # 玻璃卡片底
    "card_hi": "#1D2F28",       # 悬停/次级控件底
    "border": "#22362E",        # 柔和翡翠描边
    "border_hi": "#34574A",     # 激活高亮边框
    "input": "#0C1411",         # 凹槽/日志底
    "text": "#F0FAF5",          # 主文字
    "text_sub": "#B4CBC0",      # 次级正文
    "muted": "#728E81",         # 弱提示
    "mint": "#3EE08F",          # 新叶喵主薄荷绿
    "mint_hi": "#63EBAA",       # 亮薄荷绿
    "mint_bg": "#143726",       # 翡翠浅底
    "gold": "#F6C868",          # 交子不烧心暖金
    "gold_bg": "#322816",       # 暖金浅底
    "danger": "#F06A6A",        # 珊瑚红
    "danger_hi": "#F78888",
    "danger_bg": "#371C1E",
    "ink": "#07140E",           # 亮色按钮深字
}


def font(size: int = 10, bold: bool = False) -> tuple:
    return (FONT_FAMILY, size, "bold") if bold else (FONT_FAMILY, size)


def mono(size: int = 9) -> tuple:
    return (MONO_FONT, size)


def _hex_to_rgb(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def lerp_color(c1: str, c2: str, t: float) -> str:
    t = max(0.0, min(1.0, float(t)))
    r1, g1, b1 = _hex_to_rgb(c1)
    r2, g2, b2 = _hex_to_rgb(c2)
    return _rgb_to_hex((
        int(round(r1 + (r2 - r1) * t)),
        int(round(g1 + (g2 - g1) * t)),
        int(round(b1 + (b2 - b1) * t)),
    ))


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - t) ** 3


# 3x 超采样抗锯齿圆角纹理缓存（防止重复渲染与内存上涨）
_RR_CACHE: dict[tuple, ImageTk.PhotoImage] = {}


def make_rounded_photo(
    width: int,
    height: int,
    radius: int,
    fill: str,
    *,
    border: Optional[str] = None,
    border_w: int = 1,
    outer_bg: str = PALETTE["bg"],
    top_glow: bool = False,
) -> ImageTk.PhotoImage:
    width = max(4, int(width))
    height = max(4, int(height))
    radius = max(0, min(int(radius), min(width, height) // 2))
    key = (width, height, radius, fill, border, border_w, outer_bg, top_glow)
    cached = _RR_CACHE.get(key)
    if cached is not None:
        return cached

    ss = 3
    W, H, R = width * ss, height * ss, radius * ss
    im = Image.new("RGBA", (W, H), _hex_to_rgb(outer_bg) + (255,))
    draw = ImageDraw.Draw(im)

    fill_rgba = _hex_to_rgb(fill) + (255,)
    if border and border_w > 0:
        b_rgba = _hex_to_rgb(border) + (255,)
        draw.rounded_rectangle((0, 0, W - 1, H - 1), radius=R, fill=fill_rgba, outline=b_rgba, width=border_w * ss)
    else:
        draw.rounded_rectangle((0, 0, W - 1, H - 1), radius=R, fill=fill_rgba)

    if top_glow and width > 24 and height > 20:
        # 顶部 1px 细腻玻璃高光边
        glow = _hex_to_rgb(lerp_color(fill, "#ffffff", 0.14)) + (160,)
        draw.line((R, ss, W - R, ss), fill=glow, width=ss)

    out = im.resize((width, height), Image.Resampling.LANCZOS)
    photo = ImageTk.PhotoImage(out)
    if len(_RR_CACHE) > 260:
        _RR_CACHE.clear()
    _RR_CACHE[key] = photo
    return photo


def _parent_bg(widget: tk.Widget) -> str:
    try:
        bg = str(widget.cget("bg"))
        if bg.startswith("#") and len(bg) == 7:
            return bg
    except Exception:
        pass
    return PALETTE["bg"]


class PillButton(tk.Canvas):
    """抗锯齿真圆角按钮 + 平滑悬停色彩过渡 + 按压微弹回馈。"""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        command: Optional[Callable[[], None]] = None,
        *,
        bg: str = PALETTE["card_hi"],
        hover_bg: str = PALETTE["border_hi"],
        fg: str = PALETTE["text"],
        border: Optional[str] = None,
        size: int = 9,
        bold: bool = False,
        padx: int = 12,
        pady: int = 6,
        radius: int = 10,
        width: int = 0,
    ) -> None:
        self._outer_bg = _parent_bg(parent)
        self._text = text
        self._bg = bg
        self._hover_bg = hover_bg
        self._fg = fg
        self._border = border
        self._cmd = command
        self._enabled = True
        self._font_spec = font(size, bold)
        self._padx = padx
        self._pady = pady
        self._radius = radius
        self._min_chars = width
        self._anim_t = 0.0
        self._anim_target = 0.0
        self._anim_job = None
        self._pressed = False
        self._photo = None

        bw, bh = self._measure()
        self._bw = bw
        self._bh = bh
        super().__init__(
            parent,
            width=bw,
            height=bh,
            bg=self._outer_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._render()
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)

    def _measure(self) -> tuple[int, int]:
        tf = tkfont.Font(font=self._font_spec)
        tw = tf.measure(self._text)
        if self._min_chars > 0:
            tw = max(tw, tf.measure("中" * self._min_chars))
        th = tf.metrics("linespace")
        return max(32, tw + self._padx * 2), max(24, th + self._pady * 2)

    def _render(self) -> None:
        self.delete("all")
        bw, bh = self._bw, self._bh
        if not self._enabled:
            cur_bg = PALETTE["surface"]
            cur_fg = PALETTE["muted"]
        else:
            cur_bg = lerp_color(self._bg, self._hover_bg, ease_out_cubic(self._anim_t))
            if self._pressed:
                cur_bg = lerp_color(cur_bg, "#000000", 0.14)
            cur_fg = self._fg

        r = min(self._radius, bh // 2)
        self._photo = make_rounded_photo(
            bw, bh, r, cur_bg, border=self._border, outer_bg=self._outer_bg, top_glow=self._enabled
        )
        self.create_image(0, 0, image=self._photo, anchor=tk.NW)
        dy = 1 if self._pressed else 0
        self.create_text(bw // 2, bh // 2 + dy, text=self._text, fill=cur_fg, font=self._font_spec)

    def _step_anim(self) -> None:
        self._anim_job = None
        diff = self._anim_target - self._anim_t
        if abs(diff) < 0.05:
            self._anim_t = self._anim_target
            self._render()
            return
        self._anim_t += 0.24 if diff > 0 else -0.24
        self._anim_t = max(0.0, min(1.0, self._anim_t))
        self._render()
        self._anim_job = self.after(18, self._step_anim)

    def _animate_to(self, target: float) -> None:
        self._anim_target = target
        if self._anim_job is None:
            self._anim_job = self.after(16, self._step_anim)

    def _on_enter(self, _e=None) -> None:
        if self._enabled:
            self._animate_to(1.0)

    def _on_leave(self, _e=None) -> None:
        self._pressed = False
        if self._enabled:
            self._animate_to(0.0)

    def _on_press(self, _e=None) -> None:
        if self._enabled:
            self._pressed = True
            self._render()

    def _on_release(self, _e=None) -> None:
        was_pressed = self._pressed
        self._pressed = False
        if self._enabled:
            self._render()
            if was_pressed and self._cmd:
                self._cmd()

    def set_style(
        self,
        *,
        text: Optional[str] = None,
        bg: Optional[str] = None,
        hover_bg: Optional[str] = None,
        fg: Optional[str] = None,
    ) -> None:
        changed = False
        need_resize = False
        if text is not None and text != self._text:
            self._text = text
            need_resize = True
            changed = True
        if bg is not None and bg != self._bg:
            self._bg = bg
            changed = True
        if hover_bg is not None and hover_bg != self._hover_bg:
            self._hover_bg = hover_bg
            changed = True
        if fg is not None and fg != self._fg:
            self._fg = fg
            changed = True
        if not changed:
            return
        if need_resize:
            self._bw, self._bh = self._measure()
            super().configure(width=self._bw, height=self._bh)
        self._render()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self._pressed = False
        super().configure(cursor="hand2" if enabled else "arrow")
        self._render()


class Badge(tk.Canvas):
    """抗锯齿真圆角胶囊状态徽章。"""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        *,
        bg: str = PALETTE["card"],
        fg: str = PALETTE["muted"],
        border: Optional[str] = None,
        size: int = 8,
        bold: bool = False,
        padx: int = 9,
        pady: int = 3,
    ) -> None:
        self._outer_bg = _parent_bg(parent)
        self._text = text
        self._bg = bg
        self._fg = fg
        self._border = border
        self._font_spec = font(size, bold)
        self._padx = padx
        self._pady = pady
        self._photo = None
        bw, bh = self._measure()
        self._bw, self._bh = bw, bh
        super().__init__(parent, width=bw, height=bh, bg=self._outer_bg, highlightthickness=0, bd=0)
        self._render()

    def _measure(self) -> tuple[int, int]:
        tf = tkfont.Font(font=self._font_spec)
        return max(24, tf.measure(self._text) + self._padx * 2), max(18, tf.metrics("linespace") + self._pady * 2)

    def _render(self) -> None:
        self.delete("all")
        bw, bh = self._bw, self._bh
        self._photo = make_rounded_photo(bw, bh, bh // 2, self._bg, border=self._border, outer_bg=self._outer_bg)
        self.create_image(0, 0, image=self._photo, anchor=tk.NW)
        self.create_text(bw // 2, bh // 2, text=self._text, fill=self._fg, font=self._font_spec)

    def configure(self, cnf=None, **kw):  # type: ignore[override]
        changed = False
        if "text" in kw:
            v = str(kw.pop("text"))
            if v != self._text:
                self._text = v
                changed = True
        if "bg" in kw:
            v = str(kw.pop("bg"))
            if v != self._bg:
                self._bg = v
                changed = True
        if "fg" in kw:
            v = str(kw.pop("fg"))
            if v != self._fg:
                self._fg = v
                changed = True
        if kw or cnf:
            super().configure(cnf, **kw)
        if changed:
            self._bw, self._bh = self._measure()
            super().configure(width=self._bw, height=self._bh)
            self._render()


class SegmentedControl(tk.Canvas):
    """抗锯齿圆角分段控制器 + 60FPS 丝滑滑动胶囊滑块。"""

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
        self._outer_bg = _parent_bg(parent)
        self._seg_items = list(options)
        self._values = [v for v, _ in options]
        self._labels = [lbl for _, lbl in options]
        self._value = initial if initial in self._values else self._values[0]
        self._on_change = on_change
        self._accent_bg = accent_bg
        self._accent_fg = accent_fg
        self._font_spec = font(size, False)
        self._font_bold = font(size, True)

        tf = tkfont.Font(font=self._font_bold)
        max_tw = max(tf.measure(lbl) for lbl in self._labels)
        th = tf.metrics("linespace")
        self._pad = 3
        self._cw = max(140, (max_tw + 20) * len(self._seg_items) + self._pad * 2)
        self._ch = max(28, th + 12)

        idx = self._values.index(self._value)
        self._cur_idx = float(idx)
        self._start_idx = float(idx)
        self._target_idx = float(idx)
        self._anim_progress = 1.0
        self._anim_job = None
        self._bg_photo = None
        self._thumb_photo = None

        super().__init__(
            parent,
            width=self._cw,
            height=self._ch,
            bg=self._outer_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.bind("<Configure>", self._on_resize)
        self.bind("<ButtonRelease-1>", self._on_click)
        self._render()

    def _on_resize(self, event) -> None:
        if event.width > 40 and event.width != self._cw:
            self._cw = event.width
            self._render()

    def _on_click(self, event) -> None:
        n = len(self._seg_items)
        if n <= 0 or self._cw <= 0:
            return
        idx = int(event.x / (self._cw / float(n)))
        idx = max(0, min(n - 1, idx))
        self.set(self._values[idx], notify=True)

    def get(self) -> object:
        return self._value

    def set(self, val: object, *, notify: bool = False) -> None:
        if val not in self._values:
            return
        changed = val != self._value
        self._value = val
        target = float(self._values.index(val))
        if target != self._target_idx:
            self._start_idx = self._cur_idx
            self._target_idx = target
            self._anim_progress = 0.0
            if self._anim_job is None:
                self._anim_job = self.after(16, self._step_anim)
        else:
            self._render()
        if notify and changed:
            self._on_change(val)

    def _step_anim(self) -> None:
        self._anim_job = None
        self._anim_progress = min(1.0, self._anim_progress + 0.16)
        e = ease_out_cubic(self._anim_progress)
        self._cur_idx = self._start_idx + (self._target_idx - self._start_idx) * e
        self._render()
        if self._anim_progress < 1.0:
            self._anim_job = self.after(16, self._step_anim)

    def _render(self) -> None:
        self.delete("all")
        cw, ch, pad = self._cw, self._ch, self._pad
        n = max(1, len(self._seg_items))

        self._bg_photo = make_rounded_photo(
            cw, ch, 10, PALETTE["input"], border=PALETTE["border"], outer_bg=self._outer_bg
        )
        self.create_image(0, 0, image=self._bg_photo, anchor=tk.NW)

        inner_w = max(10, cw - pad * 2)
        seg_w = inner_w / float(n)
        thumb_w = max(12, int(round(seg_w)))
        thumb_h = max(12, ch - pad * 2)
        thumb_x = int(round(pad + self._cur_idx * seg_w))

        self._thumb_photo = make_rounded_photo(
            thumb_w, thumb_h, 8, self._accent_bg, border=PALETTE["border_hi"], outer_bg=PALETTE["input"], top_glow=True
        )
        self.create_image(thumb_x, pad, image=self._thumb_photo, anchor=tk.NW)

        for i, lbl in enumerate(self._labels):
            cx = int(round(pad + (i + 0.5) * seg_w))
            active = (self._values[i] == self._value)
            self.create_text(
                cx,
                ch // 2,
                text=lbl,
                fill=self._accent_fg if active else PALETTE["muted"],
                font=self._font_bold if active else self._font_spec,
            )


class ToggleSwitch(tk.Canvas):
    """抗锯齿圆角拨动开关 + 60FPS 滑块缓动与色彩渐变插值。"""

    def __init__(
        self,
        parent: tk.Widget,
        initial: bool,
        on_change: Callable[[bool], None],
        *,
        on_color: str = PALETTE["mint"],
        off_color: str = PALETTE["border"],
        bg: Optional[str] = None,
        scale: float = 1.0,
    ) -> None:
        outer = bg or _parent_bg(parent)
        w = max(38, int(round(40 * scale)))
        h = max(22, int(round(22 * scale)))
        super().__init__(parent, width=w, height=h, bg=outer, highlightthickness=0, bd=0, cursor="hand2")
        self._outer_bg = outer
        self._sw_w = w
        self._sw_h = h
        self._value = bool(initial)
        self._on_change = on_change
        self._on_color = on_color
        self._off_color = off_color
        self._pos = 1.0 if self._value else 0.0
        self._target = self._pos
        self._anim_job = None
        self._track_photo = None
        self.bind("<ButtonRelease-1>", self._toggle)
        self._draw()

    def get(self) -> bool:
        return self._value

    def set(self, val: bool, *, notify: bool = False) -> None:
        val = bool(val)
        changed = val != self._value
        self._value = val
        self._target = 1.0 if val else 0.0
        if self._anim_job is None:
            self._anim_job = self.after(16, self._step_anim)
        if notify and changed:
            self._on_change(val)

    def _toggle(self, _e=None) -> None:
        self.set(not self._value, notify=True)

    def _step_anim(self) -> None:
        self._anim_job = None
        diff = self._target - self._pos
        if abs(diff) < 0.05:
            self._pos = self._target
            self._draw()
            return
        self._pos += 0.22 if diff > 0 else -0.22
        self._pos = max(0.0, min(1.0, self._pos))
        self._draw()
        self._anim_job = self.after(16, self._step_anim)

    def _draw(self) -> None:
        self.delete("all")
        w, h = self._sw_w, self._sw_h
        e = ease_out_cubic(self._pos)
        track = lerp_color(self._off_color, self._on_color, e)
        self._track_photo = make_rounded_photo(w, h, h // 2, track, outer_bg=self._outer_bg)
        self.create_image(0, 0, image=self._track_photo, anchor=tk.NW)
        pad = max(3, h // 6)
        d = h - pad * 2
        kx = pad + (w - pad * 2 - d) * e
        self.create_oval(kx, pad, kx + d, pad + d, fill="#ffffff", outline="#ffffff")


class PulseDot(tk.Canvas):
    """运行中柔和翡翠呼吸脉冲灯（静止时零 CPU）。"""

    def __init__(self, parent: tk.Widget, *, bg: str = PALETTE["card"], size: int = 16) -> None:
        super().__init__(parent, width=size, height=size, bg=bg, highlightthickness=0, bd=0)
        self._bg_col = bg
        self._sz = size
        self._mode = "idle"  # idle | running | error
        self._phase = 0.0
        self._job = None
        self._draw()

    def set_mode(self, mode: str) -> None:
        if mode == self._mode:
            return
        self._mode = mode
        if mode == "running":
            if self._job is None:
                self._tick()
        else:
            if self._job is not None:
                try:
                    self.after_cancel(self._job)
                except Exception:
                    pass
                self._job = None
            self._draw()

    def _tick(self) -> None:
        if self._mode != "running" or not self.winfo_exists():
            self._job = None
            return
        self._phase = (self._phase + 0.18) % (math.pi * 2)
        self._draw()
        self._job = self.after(70, self._tick)

    def _draw(self) -> None:
        self.delete("all")
        c = self._sz / 2.0
        if self._mode == "running":
            pulse = (math.sin(self._phase) + 1.0) * 0.5  # 0..1
            halo_r = 4.2 + pulse * 3.2
            halo_col = lerp_color(self._bg_col, PALETTE["mint"], 0.42 - pulse * 0.25)
            self.create_oval(c - halo_r, c - halo_r, c + halo_r, c + halo_r, fill=halo_col, outline="")
            r = 3.8
            self.create_oval(c - r, c - r, c + r, c + r, fill=PALETTE["mint"], outline="")
        elif self._mode == "error":
            r = 4.0
            self.create_oval(c - r, c - r, c + r, c + r, fill=PALETTE["danger"], outline="")
        else:
            r = 3.8
            self.create_oval(c - r, c - r, c + r, c + r, fill=PALETTE["muted"], outline="")


class RoundedPanel(tk.Frame):
    """抗锯齿圆角玻璃感容器卡片（用底层 Canvas 自动随尺寸重绘真圆角背景）。"""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        fill: str = PALETTE["card"],
        border: str = PALETTE["border"],
        radius: int = 14,
        padx: int = 14,
        pady: int = 12,
        top_glow: bool = True,
    ) -> None:
        outer = _parent_bg(parent)
        super().__init__(parent, bg=outer)
        self._outer = outer
        self._fill = fill
        self._border = border
        self._radius = radius
        self._top_glow = top_glow
        self._bg_photo = None
        self._last_wh = (0, 0)

        self._bg_canvas = tk.Canvas(self, bg=outer, highlightthickness=0, bd=0)
        self._bg_canvas.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        tk.Misc.lower(self._bg_canvas)

        self.body = tk.Frame(self, bg=fill)
        self.body.pack(fill=tk.BOTH, expand=True, padx=padx, pady=pady)
        self.bind("<Configure>", self._on_configure)

    def set_border(self, border: str) -> None:
        if border != self._border:
            self._border = border
            self._last_wh = (0, 0)
            self._redraw(self.winfo_width(), self.winfo_height())

    def _on_configure(self, event) -> None:
        self._redraw(event.width, event.height)

    def _redraw(self, w: int, h: int) -> None:
        if w < 12 or h < 12 or (w, h) == self._last_wh:
            return
        self._last_wh = (w, h)
        self._bg_photo = make_rounded_photo(
            w, h, self._radius, self._fill, border=self._border, outer_bg=self._outer, top_glow=self._top_glow
        )
        self._bg_canvas.delete("all")
        self._bg_canvas.create_image(0, 0, image=self._bg_photo, anchor=tk.NW)


def build_toggle_row(
    parent: tk.Widget,
    title: str,
    subtitle: str,
    initial: bool,
    on_change: Callable[[bool], None],
    *,
    on_color: str = PALETTE["mint"],
    bg: Optional[str] = None,
    scale: float = 1.0,
) -> tuple[tk.Frame, ToggleSwitch]:
    row_bg = bg or _parent_bg(parent)
    row = tk.Frame(parent, bg=row_bg, pady=5)
    left = tk.Frame(row, bg=row_bg)
    left.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 10))
    tk.Label(left, text=title, font=font(9, True), bg=row_bg, fg=PALETTE["text"], anchor="w").pack(fill=tk.X)
    if subtitle:
        tk.Label(left, text=subtitle, font=font(8), bg=row_bg, fg=PALETTE["muted"], anchor="w").pack(fill=tk.X)
    sw = ToggleSwitch(row, initial, on_change, on_color=on_color, bg=row_bg, scale=scale)
    sw.pack(side=tk.RIGHT)
    return row, sw
