"""按需弹出的手牌区可视化校准 & 一键重截模板对话框（全分辨率基准自适应）。"""

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox
from typing import Callable, Optional

from PIL import Image, ImageTk

from core.paths import templates_dir
from core.vision import hand_region_problem
from core.win32 import get_system_dpi_scale
from core.worker import WindowWorker
from ui.theme import PALETTE, PillButton, SegmentedControl, font

HANDLE = 8

TEMPLATE_CHOICES = [
    ("再来一局", "again"),
    ("视角", "perspective"),
    ("出牌", "play"),
    ("月卡领取", "monthly_claim"),
    ("月卡标题", "monthly_title"),
    ("月卡奖励", "monthly_reward"),
    ("分享关闭", "share_close"),
    ("分享界面", "share_bar"),
    ("确认", "confirm"),
    ("质疑", "challenge"),
]


class CalibrateDialog(tk.Toplevel):
    """单窗口手牌区拖拽校准 + 测试选牌 + 框选重截模板。"""

    def __init__(
        self,
        parent: tk.Misc,
        worker: WindowWorker,
        *,
        on_saved: Callable[[], None],
        on_apply_all: Callable[[list[float], int], None],
        on_template_updated: Callable[[str, float], None],
    ) -> None:
        super().__init__(parent)
        self.worker = worker
        self.on_saved = on_saved
        self.on_apply_all = on_apply_all
        self.on_template_updated = on_template_updated

        scale = get_system_dpi_scale()
        self.title(f"校准手牌区 · {worker.display_name}")
        self.geometry(f"{int(880 * scale)}x{int(610 * scale)}")
        self.minsize(int(720 * scale), int(500 * scale))
        self.configure(bg=PALETTE["bg"])
        self.transient(parent)

        self._raw_rgb = None
        self._photo = None
        self._img_x = 0
        self._img_y = 0
        self._img_w = 1
        self._img_h = 1

        self._region = list(worker.profile.hand_region)
        self._slots = int(worker.profile.hand_slots)

        self._mode = "hand"
        self._capture_target = tk.StringVar(value="再来一局")
        self._drag_mode: Optional[str] = None
        self._drag_start = (0, 0)
        self._drag_region0 = list(self._region)
        self._cap_rect: Optional[tuple[int, int, int, int]] = None

        self._build_ui()
        self.after(100, self.refresh_snapshot)

    def _build_ui(self) -> None:
        c = PALETTE
        top = tk.Frame(self, bg=c["surface"], padx=14, pady=10)
        top.pack(fill=tk.X)

        tk.Label(
            top,
            text=f"校准窗口：{self.worker.display_name}  ({self.worker.window.width}×{self.worker.window.height})",
            font=font(11, True),
            bg=c["surface"],
            fg=c["text"],
        ).pack(side=tk.LEFT)

        self.lbl_hint = tk.Label(
            top,
            text="拖动绿框对准底部手牌，松手自动保存",
            font=font(9),
            bg=c["surface"],
            fg=c["mint"],
        )
        self.lbl_hint.pack(side=tk.LEFT, padx=(14, 0))

        PillButton(
            top, "刷新画面", self.refresh_snapshot, bg=c["card_hi"], hover_bg=c["border_hi"], size=9, padx=10, pady=4
        ).pack(side=tk.RIGHT)

        wrap = tk.Frame(self, bg=c["input"], highlightbackground=c["border"], highlightthickness=1)
        wrap.pack(fill=tk.BOTH, expand=True, padx=14, pady=(10, 8))
        self.canvas = tk.Canvas(wrap, bg=c["input"], highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)
        self.canvas.create_text(
            24, 24, text="正在截取游戏画面…", fill=c["muted"], font=font(11), anchor=tk.NW, tags=("hint",)
        )
        self.canvas.bind("<ButtonPress-1>", self._on_down)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_up)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Configure>", lambda _e: self._render_image())

        bar = tk.Frame(self, bg=c["surface"], padx=14, pady=10)
        bar.pack(fill=tk.X)

        left = tk.Frame(bar, bg=c["surface"])
        left.pack(side=tk.LEFT)

        tk.Label(left, text="手牌槽位", font=font(9), bg=c["surface"], fg=c["muted"]).pack(side=tk.LEFT, padx=(0, 6))
        self.seg_slots = SegmentedControl(
            left,
            [(2, "2"), (3, "3"), (4, "4"), (5, "5")],
            initial=self._slots if self._slots in (2, 3, 4, 5) else 3,
            on_change=self._on_slots_change,
            size=9,
        )
        self.seg_slots.pack(side=tk.LEFT)

        PillButton(
            left, "测试选牌", self._test_click, bg=c["mint"], hover_bg=c["mint_hi"], fg=c["ink"], bold=True, size=9, padx=12, pady=6
        ).pack(side=tk.LEFT, padx=(12, 6))

        PillButton(
            left, "同步到全部窗口", self._apply_all, bg=c["card_hi"], hover_bg=c["border_hi"], size=9, padx=10, pady=6
        ).pack(side=tk.LEFT, padx=4)

        right = tk.Frame(bar, bg=c["surface"])
        right.pack(side=tk.RIGHT)

        tk.Label(right, text="重截模板", font=font(9), bg=c["surface"], fg=c["muted"]).pack(side=tk.LEFT, padx=(0, 6))
        opt = tk.OptionMenu(right, self._capture_target, *[name for name, _ in TEMPLATE_CHOICES])
        opt.configure(
            bg=c["card"], fg=c["text"], activebackground=c["card_hi"], activeforeground=c["text"],
            highlightthickness=0, bd=0, font=font(9),
        )
        opt["menu"].configure(bg=c["card"], fg=c["text"], font=font(9))
        opt.pack(side=tk.LEFT, padx=(0, 6))

        self.btn_cap = PillButton(
            right, "框选截取", self._toggle_capture_mode, bg=c["gold_bg"], hover_bg=c["border_hi"], fg=c["gold"], size=9, padx=10, pady=6
        )
        self.btn_cap.pack(side=tk.LEFT)

        self.lbl_info = tk.Label(
            self, text="", font=font(9), bg=c["bg"], fg=c["muted"], anchor="w", padx=16, pady=4
        )
        self.lbl_info.pack(fill=tk.X)
        self._update_info()

    def _update_info(self) -> None:
        x0, y0, x1, y1 = self._region
        warn = hand_region_problem(x0, y0, x1, y1)
        txt = f"手牌区比例: [{x0:.3f}, {y0:.3f}, {x1:.3f}, {y1:.3f}]   槽位: {self._slots}"
        if warn:
            txt += f"   ⚠ {warn}"
            self.lbl_info.configure(text=txt, fg=PALETTE["danger"])
        else:
            self.lbl_info.configure(text=txt, fg=PALETTE["muted"])

    def refresh_snapshot(self) -> None:
        def work() -> None:
            rgb = self.worker.grab_full_rgb()
            self.after(0, lambda: self._on_snapshot(rgb))

        threading.Thread(target=work, daemon=True).start()

    def _on_snapshot(self, rgb) -> None:
        if not self.winfo_exists():
            return
        if rgb is None:
            self.canvas.delete("all")
            self.canvas.create_text(
                24, 24,
                text="截屏失败：请确保游戏窗口未最小化后点「刷新画面」",
                fill=PALETTE["danger"], font=font(11), anchor=tk.NW,
            )
            return
        self._raw_rgb = rgb
        self._render_image()

    def _render_image(self) -> None:
        if self._raw_rgb is None:
            return
        H, W = self._raw_rgb.shape[:2]
        cw = max(self.canvas.winfo_width(), 640)
        ch = max(self.canvas.winfo_height(), 360)
        scale = min(cw / W, ch / H, 1.0)
        nw, nh = max(1, int(W * scale)), max(1, int(H * scale))

        im = Image.fromarray(self._raw_rgb, mode="RGB").resize((nw, nh), Image.Resampling.BILINEAR)
        self._photo = ImageTk.PhotoImage(im)
        self._img_w, self._img_h = nw, nh
        self._img_x = max(0, (cw - nw) // 2)
        self._img_y = max(0, (ch - nh) // 2)

        self.canvas.delete("bg")
        self.canvas.delete("hint")
        self.canvas.create_image(self._img_x, self._img_y, image=self._photo, anchor=tk.NW, tags=("bg",))
        self.canvas.tag_lower("bg")
        self._draw_overlay()

    def _box_px(self) -> tuple[int, int, int, int]:
        x0, y0, x1, y1 = self._region
        return (
            int(self._img_x + x0 * self._img_w),
            int(self._img_y + y0 * self._img_h),
            int(self._img_x + x1 * self._img_w),
            int(self._img_y + y1 * self._img_h),
        )

    def _draw_overlay(self) -> None:
        self.canvas.delete("hand")
        if self._img_w < 10:
            return
        x0, y0, x1, y1 = self._box_px()
        col = PALETTE["mint"] if self._mode == "hand" else PALETTE["muted"]
        self.canvas.create_rectangle(x0, y0, x1, y1, outline=col, width=2, tags=("hand",))
        slots = max(1, self._slots)
        for i in range(1, slots):
            x = x0 + (x1 - x0) * i / slots
            self.canvas.create_line(x, y0, x, y1, fill=col, dash=(4, 3), tags=("hand",))
        self.canvas.create_text(
            x0 + 4, max(12, y0 - 12), text="手牌区", fill=col, font=font(9, True), anchor=tk.W, tags=("hand",)
        )
        if self._mode == "hand":
            for hx, hy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
                self.canvas.create_rectangle(
                    hx - 4, hy - 4, hx + 4, hy + 4, fill=PALETTE["mint"], outline="#ffffff", tags=("hand",)
                )

    def _hit_test(self, x: int, y: int) -> Optional[str]:
        x0, y0, x1, y1 = self._box_px()
        near_l, near_r = abs(x - x0) <= HANDLE, abs(x - x1) <= HANDLE
        near_t, near_b = abs(y - y0) <= HANDLE, abs(y - y1) <= HANDLE
        if not (x0 - HANDLE <= x <= x1 + HANDLE and y0 - HANDLE <= y <= y1 + HANDLE):
            return None
        if near_t and near_l:
            return "nw"
        if near_t and near_r:
            return "ne"
        if near_b and near_l:
            return "sw"
        if near_b and near_r:
            return "se"
        if near_t:
            return "n"
        if near_b:
            return "s"
        if near_l:
            return "w"
        if near_r:
            return "e"
        return "move"

    def _on_motion(self, event) -> None:
        if self._mode == "capture":
            self.canvas.configure(cursor="crosshair")
            return
        if self._drag_mode:
            return
        hit = self._hit_test(event.x, event.y)
        cursor = {
            "move": "fleur", "n": "sb_v_double_arrow", "s": "sb_v_double_arrow",
            "e": "sb_h_double_arrow", "w": "sb_h_double_arrow",
            "nw": "size_nw_se", "se": "size_nw_se", "ne": "size_ne_sw", "sw": "size_ne_sw",
        }.get(hit or "", "arrow")
        self.canvas.configure(cursor=cursor)

    def _on_down(self, event) -> None:
        if self._mode == "capture":
            self._drag_start = (event.x, event.y)
            self._cap_rect = (event.x, event.y, event.x, event.y)
            return
        hit = self._hit_test(event.x, event.y)
        if not hit:
            return
        self._drag_mode = hit
        self._drag_start = (event.x, event.y)
        self._drag_region0 = list(self._region)

    def _on_drag(self, event) -> None:
        if self._mode == "capture" and self._cap_rect is not None:
            sx, sy = self._drag_start
            self._cap_rect = (sx, sy, event.x, event.y)
            self.canvas.delete("cap")
            self.canvas.create_rectangle(
                sx, sy, event.x, event.y, outline=PALETTE["gold"], width=2, dash=(5, 3), tags=("cap",)
            )
            return

        if not self._drag_mode or self._img_w < 2:
            return
        dx = (event.x - self._drag_start[0]) / float(self._img_w)
        dy = (event.y - self._drag_start[1]) / float(self._img_h)
        x0, y0, x1, y1 = self._drag_region0
        m = self._drag_mode
        if m == "move":
            w, h = x1 - x0, y1 - y0
            x0 = max(0.0, min(1.0 - w, x0 + dx))
            y0 = max(0.0, min(1.0 - h, y0 + dy))
            x1, y1 = x0 + w, y0 + h
        else:
            if "n" in m:
                y0 += dy
            if "s" in m:
                y1 += dy
            if "w" in m:
                x0 += dx
            if "e" in m:
                x1 += dx
        x0, x1 = sorted((max(0.0, min(1.0, x0)), max(0.0, min(1.0, x1))))
        y0, y1 = sorted((max(0.0, min(1.0, y0)), max(0.0, min(1.0, y1))))
        if x1 - x0 < 0.05:
            x1 = min(1.0, x0 + 0.05)
        if y1 - y0 < 0.04:
            y1 = min(1.0, y0 + 0.04)
        self._region = [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]
        self._draw_overlay()
        self._update_info()

    def _on_up(self, _event) -> None:
        if self._mode == "capture" and self._cap_rect is not None:
            self._finish_template_capture()
            return
        if self._drag_mode:
            self._drag_mode = None
            self._commit_hand()

    def _on_slots_change(self, val: object) -> None:
        self._slots = int(val)  # type: ignore[arg-type]
        self._draw_overlay()
        self._update_info()
        self._commit_hand()

    def _commit_hand(self) -> None:
        self.worker.profile.hand_region = list(self._region)
        self.worker.profile.hand_slots = int(self._slots)
        self.on_saved()

    def _apply_all(self) -> None:
        self._commit_hand()
        self.on_apply_all(list(self._region), int(self._slots))
        messagebox.showinfo("已同步", "当前手牌区设置已同步至全部游戏窗口（并设为新窗口默认值）。", parent=self)

    def _test_click(self) -> None:
        self._commit_hand()
        warn = hand_region_problem(*self._region)
        if warn:
            messagebox.showwarning("手牌区偏位", warn, parent=self)
            return

        def work() -> None:
            ok, msg = self.worker.test_hand_click()

            def show() -> None:
                if not self.winfo_exists():
                    return
                if ok:
                    messagebox.showinfo("测试选牌", msg, parent=self)
                else:
                    messagebox.showerror("测试失败", msg, parent=self)

            self.after(0, show)

        threading.Thread(target=work, daemon=True).start()

    def _toggle_capture_mode(self) -> None:
        if self._mode == "hand":
            self._mode = "capture"
            self.btn_cap.set_style(text="取消框选", bg=PALETTE["danger_bg"], fg=PALETTE["danger"])
            self.lbl_hint.configure(
                text=f"请在画面上直接框选「{self._capture_target.get()}」按钮并松手保存",
                fg=PALETTE["gold"],
            )
        else:
            self._mode = "hand"
            self._cap_rect = None
            self.canvas.delete("cap")
            self.btn_cap.set_style(text="框选截取", bg=PALETTE["gold_bg"], fg=PALETTE["gold"])
            self.lbl_hint.configure(text="拖动绿框对准底部手牌，松手自动保存", fg=PALETTE["mint"])
        self._draw_overlay()

    def _finish_template_capture(self) -> None:
        rect = self._cap_rect
        self._cap_rect = None
        self.canvas.delete("cap")
        if rect is None or self._raw_rgb is None:
            self._toggle_capture_mode()
            return

        H, W = self._raw_rgb.shape[:2]
        rx0, ry0, rx1, ry1 = rect
        x0, x1 = sorted((rx0, rx1))
        y0, y1 = sorted((ry0, ry1))
        fx0 = max(0, min(W, int((x0 - self._img_x) * W / float(max(1, self._img_w)))))
        fx1 = max(0, min(W, int((x1 - self._img_x) * W / float(max(1, self._img_w)))))
        fy0 = max(0, min(H, int((y0 - self._img_y) * H / float(max(1, self._img_h)))))
        fy1 = max(0, min(H, int((y1 - self._img_y) * H / float(max(1, self._img_h)))))

        if fx1 - fx0 < 12 or fy1 - fy0 < 12:
            messagebox.showwarning("选区太小", "框选区域过小，请重新拖拽框选按钮文字区域。", parent=self)
            return

        crop = self._raw_rgb[fy0:fy1, fx0:fx1]
        im = Image.fromarray(crop, mode="RGB")
        # 统一归一化到 1080p 基准分辨率保存，并记录基准元数据
        scale = 1080.0 / float(H)
        if abs(scale - 1.0) > 0.02:
            im = im.resize(
                (max(8, int(round(im.width * scale))), max(8, int(round(im.height * scale)))),
                Image.Resampling.LANCZOS,
            )
        name = self._capture_target.get()
        key = dict(TEMPLATE_CHOICES).get(name, name)
        out = templates_dir() / f"{name}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        im.save(out)
        self.on_template_updated(key, 1080.0)
        self._toggle_capture_mode()
        messagebox.showinfo("模板已更新", f"已保存模板「{name}.png」({im.width}×{im.height}) 并热重载生效！", parent=self)
