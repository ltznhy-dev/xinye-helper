"""新叶助手-交子不烧心 · 主界面（DPI 全适配 / 现代组件 / 无裁切迷你条 / 首次引导）。"""

from __future__ import annotations

import datetime
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog
from typing import Optional

from PIL import Image, ImageTk

from core.manager import BotManager
from core.paths import (
    APP_NAME,
    APP_SHORT_NAME,
    APP_SPONSOR,
    APP_VERSION,
    GITHUB_REPO,
    assets_dir,
    records_dir,
    templates_dir,
)
from core.updater import ReleaseInfo, UpdateCheckResult, check_latest_release
from core.win32 import GlobalHotkey, get_system_dpi_scale, is_admin
from core.worker import WorkerSnapshot
from ui.calibrate import CalibrateDialog
from ui.guide import GuideDialog
from ui.updater_dialog import UpdateDialog
from ui.theme import (
    PALETTE,
    Badge,
    PillButton,
    SegmentedControl,
    build_toggle_row,
    font,
    mono,
)


class XinyeApp(tk.Tk):
    """新叶助手-交子不烧心 · 高颜值多窗口挂机主控台。"""

    def __init__(self) -> None:
        super().__init__()
        self._dpi = get_system_dpi_scale()
        self.title(f"{APP_NAME}  v{APP_VERSION}")
        self.configure(bg=PALETTE["bg"])

        self.manager = BotManager()
        self._icon_photo = None
        self._mini_icon_photo = None
        self._mini_mode = False
        self._saved_geometry = ""
        self._active_tab = "settings"
        self._cards: dict[int, dict] = {}
        self._card_order: list[int] = []
        self._hotkey: Optional[GlobalHotkey] = None
        self._latest_release: Optional[ReleaseInfo] = None
        self._checking_update = False

        self._load_icons()

        cfg = self.manager.cfg
        self.var_hold_ms = tk.IntVar(value=int(round(cfg.bg_click_hold_sec * 1000)))
        self.var_threshold = tk.DoubleVar(value=round(cfg.match_threshold, 2))

        self._build_ui()
        self._build_mini_bar()
        self._fit_main_window()
        self._register_hotkey()

        self.manager.emit_log(f"{APP_NAME} v{APP_VERSION} 已就绪（全分辨率自适应引擎）")
        if self.manager.bank.has_monthly_templates():
            self.manager.emit_log("早 5:00 小月卡「月卡嘉赠」自动领取已就绪")
        self.refresh_windows()

        if self.manager.cfg.show_guide_on_start:
            self.after(320, self.open_guide)
        if self.manager.cfg.auto_check_update:
            self.after(2200, lambda: self.check_updates(silent=True))

        self.after(300, self._ui_tick)
        self.after(3500, self._auto_scan_loop)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _s(self, px: int) -> int:
        return max(1, int(round(px * self._dpi)))

    def _load_icons(self) -> None:
        ad = assets_dir()
        ico = ad / "app.ico"
        if sys.platform == "win32" and ico.exists():
            try:
                self.iconbitmap(default=str(ico))
            except Exception:
                pass
        png256 = ad / "icon_256.png"
        src = png256 if png256.exists() else (ad / "icon_64.png")
        if src.exists():
            try:
                raw = Image.open(src).convert("RGBA")
                sz_main = self._s(40)
                sz_mini = self._s(30)
                self._icon_photo = ImageTk.PhotoImage(raw.resize((sz_main, sz_main), Image.Resampling.LANCZOS))
                self._mini_icon_photo = ImageTk.PhotoImage(raw.resize((sz_mini, sz_mini), Image.Resampling.LANCZOS))
                if sys.platform != "win32":
                    self._wm_icon = ImageTk.PhotoImage(raw.resize((128, 128), Image.Resampling.LANCZOS))
                    self.iconphoto(True, self._wm_icon)
            except Exception:
                pass

    def _fit_main_window(self) -> None:
        self.update_idletasks()
        req_w = self.main_wrap.winfo_reqwidth() + self._s(16)
        req_h = self.main_wrap.winfo_reqheight() + self._s(16)
        w = max(self._s(510), req_w)
        h = max(self._s(660), min(req_h + self._s(60), self._s(780)))
        self.minsize(max(self._s(480), req_w), self._s(560))
        self.geometry(f"{w}x{h}")
        self._saved_geometry = f"{w}x{h}"

    def _register_hotkey(self) -> None:
        key = self.manager.cfg.hotkey_stop or "F8"
        hk = GlobalHotkey(key, lambda: self.after(0, self.stop_all))
        if hk.start():
            self._hotkey = hk
            self.manager.emit_log(f"全局急停热键 {key} 已注册（Win32 原生）")

    # ---- 主界面构建 ----

    def _build_ui(self) -> None:
        c = PALETTE
        self.main_wrap = tk.Frame(self, bg=c["bg"])
        self.main_wrap.pack(fill=tk.BOTH, expand=True)

        # 1. 顶部品牌栏
        header = tk.Frame(self.main_wrap, bg=c["surface"], padx=16, pady=13)
        header.pack(fill=tk.X)

        brand = tk.Frame(header, bg=c["surface"])
        brand.pack(side=tk.LEFT)
        if self._icon_photo is not None:
            tk.Label(brand, image=self._icon_photo, bg=c["surface"]).pack(side=tk.LEFT, padx=(0, 11))

        title_col = tk.Frame(brand, bg=c["surface"])
        title_col.pack(side=tk.LEFT)

        row_t = tk.Frame(title_col, bg=c["surface"])
        row_t.pack(anchor="w")
        tk.Label(row_t, text=APP_SHORT_NAME, font=font(14, True), bg=c["surface"], fg=c["text"]).pack(side=tk.LEFT)
        Badge(
            row_t, f"✦ {APP_SPONSOR}", bg=c["gold_bg"], fg=c["gold"], size=8, bold=True, padx=7, pady=2
        ).pack(side=tk.LEFT, padx=(7, 0))

        row_sub = tk.Frame(title_col, bg=c["surface"])
        row_sub.pack(anchor="w", pady=(2, 0))
        admin_ok = is_admin()
        tk.Label(
            row_sub,
            text=("管理员 ✓" if admin_ok else "⚠ 非管理员"),
            font=font(8, True),
            bg=c["surface"],
            fg=c["mint"] if admin_ok else c["danger"],
        ).pack(side=tk.LEFT)
        tk.Label(
            row_sub,
            text="  ·  全分辨率多窗  ·  F8 急停",
            font=font(8),
            bg=c["surface"],
            fg=c["muted"],
        ).pack(side=tk.LEFT)

        # 右侧控制按钮
        ctrl = tk.Frame(header, bg=c["surface"])
        ctrl.pack(side=tk.RIGHT)
        self.btn_master = PillButton(
            ctrl,
            "全部开始",
            self.toggle_all,
            bg=c["mint"],
            hover_bg=c["mint_hi"],
            fg=c["ink"],
            bold=True,
            size=9,
            padx=14,
            pady=7,
        )
        self.btn_master.pack(side=tk.LEFT, padx=(0, 6))

        PillButton(
            ctrl, "迷你", self.toggle_mini_mode, bg=c["card_hi"], hover_bg=c["border_hi"], fg=c["text_sub"], size=9, padx=9, pady=7
        ).pack(side=tk.LEFT, padx=(0, 6))

        PillButton(
            ctrl, "说明", self.open_guide, bg=c["card_hi"], hover_bg=c["border_hi"], fg=c["gold"], size=9, padx=9, pady=7
        ).pack(side=tk.LEFT)

        # 顶栏翡翠微光分割线
        tk.Frame(self.main_wrap, bg=c["border"], height=1).pack(fill=tk.X)

        # 2. 状态摘要条
        strip = tk.Frame(self.main_wrap, bg=c["bg"], padx=16, pady=10)
        strip.pack(fill=tk.X)
        self.badge_running = Badge(strip, "运行 0/0", bg=c["card"], fg=c["muted"], size=9)
        self.badge_running.pack(side=tk.LEFT, padx=(0, 6))

        self.badge_rounds = Badge(strip, "总计 0 局", bg=c["card"], fg=c["text"], size=9)
        self.badge_rounds.pack(side=tk.LEFT, padx=(0, 6))

        self.badge_monthly = Badge(strip, "早5点月卡 · 监听中", bg=c["gold_bg"], fg=c["gold"], size=9)
        self.badge_monthly.pack(side=tk.LEFT)

        self.btn_update_pill = PillButton(
            strip,
            "发现新版",
            self._open_pending_update,
            bg=c["gold"],
            hover_bg=c["mint_hi"],
            fg=c["ink"],
            bold=True,
            size=8,
            padx=9,
            pady=3,
        )
        # 有新版本时再动态 pack 显示

        # 3. 多窗口列表区
        sec_head = tk.Frame(self.main_wrap, bg=c["bg"], padx=16)
        sec_head.pack(fill=tk.X, pady=(0, 6))
        tk.Label(sec_head, text="游戏窗口", font=font(10, True), bg=c["bg"], fg=c["text"]).pack(side=tk.LEFT)
        tk.Label(
            sec_head, text="任意大小均可识别 · 支持多开", font=font(8), bg=c["bg"], fg=c["muted"]
        ).pack(side=tk.LEFT, padx=(8, 0))
        PillButton(
            sec_head, "刷新检测", self.refresh_windows, bg=c["card"], hover_bg=c["card_hi"], fg=c["mint"], size=8, padx=10, pady=4
        ).pack(side=tk.RIGHT)

        list_outer = tk.Frame(self.main_wrap, bg=c["bg"], padx=16)
        list_outer.pack(fill=tk.BOTH, expand=True)

        self.win_canvas = tk.Canvas(list_outer, bg=c["bg"], highlightthickness=0, bd=0, height=self._s(150))
        self.win_scroll = tk.Scrollbar(list_outer, orient="vertical", command=self.win_canvas.yview)
        self.win_inner = tk.Frame(self.win_canvas, bg=c["bg"])
        self.win_inner.bind(
            "<Configure>", lambda _e: self.win_canvas.configure(scrollregion=self.win_canvas.bbox("all"))
        )
        self._win_canvas_id = self.win_canvas.create_window((0, 0), window=self.win_inner, anchor="nw")
        self.win_canvas.configure(yscrollcommand=self.win_scroll.set)
        self.win_canvas.bind(
            "<Configure>", lambda e: self.win_canvas.itemconfigure(self._win_canvas_id, width=e.width)
        )
        self.win_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.empty_card = tk.Frame(
            self.win_inner, bg=c["card"], highlightbackground=c["border"], highlightthickness=1, padx=18, pady=20
        )
        tk.Label(
            self.empty_card, text="尚未检测到「逆水寒手游桌面版」窗口", font=font(10, True), bg=c["card"], fg=c["text"]
        ).pack(anchor="center")
        tk.Label(
            self.empty_card,
            text="请先打开 1~2 个游戏窗口（任意分辨率，不要最小化），会自动出现在这里。\n点击右上角「说明」可查看完整挂机步骤。",
            font=font(9),
            bg=c["card"],
            fg=c["muted"],
            justify="center",
        ).pack(anchor="center", pady=(6, 0))

        # 4. 底部卡片抽屉（快捷设置 / 运行日志 / 安全与调优）
        drawer = tk.Frame(self.main_wrap, bg=c["surface"], highlightbackground=c["border"], highlightthickness=1)
        drawer.pack(fill=tk.X, padx=16, pady=(8, 14))

        tab_bar = tk.Frame(drawer, bg=c["surface"], padx=10, pady=8)
        tab_bar.pack(fill=tk.X)
        self._tab_btns: dict[str, PillButton] = {}
        for key, label in (("settings", "快捷设置"), ("logs", "运行日志"), ("advanced", "安全与调优")):
            btn = PillButton(
                tab_bar,
                label,
                lambda k=key: self._switch_tab(k),
                bg=c["surface"],
                hover_bg=c["card_hi"],
                fg=c["muted"],
                size=9,
                bold=True,
                padx=12,
                pady=5,
            )
            btn.pack(side=tk.LEFT, padx=(0, 6))
            self._tab_btns[key] = btn

        tk.Frame(drawer, bg=c["border"], height=1).pack(fill=tk.X)
        self.tab_body = tk.Frame(drawer, bg=c["surface"], padx=14, pady=10)
        self.tab_body.pack(fill=tk.X)

        self._tab_frames: dict[str, tk.Frame] = {
            "settings": self._build_tab_settings(self.tab_body),
            "logs": self._build_tab_logs(self.tab_body),
            "advanced": self._build_tab_advanced(self.tab_body),
        }
        self._switch_tab("settings")

    def _build_tab_settings(self, parent: tk.Frame) -> tk.Frame:
        c = PALETTE
        cfg = self.manager.cfg
        f = tk.Frame(parent, bg=c["surface"])

        # 点击方式分段选择器
        r1 = tk.Frame(f, bg=c["surface"])
        r1.pack(fill=tk.X, pady=(0, 8))
        tk.Label(r1, text="点击方式", font=font(9, True), bg=c["surface"], fg=c["text"], width=8, anchor="w").pack(side=tk.LEFT)
        self.seg_click = SegmentedControl(
            r1,
            [(True, "后台消息 · 不抢鼠标"), (False, "前台真实鼠标")],
            initial=bool(cfg.background_mode),
            on_change=lambda v: self._set_cfg("background_mode", bool(v)),
            size=9,
        )
        self.seg_click.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # 画面捕获分段选择器（紧凑短文，任何 DPI 下绝不溢出！）
        r2 = tk.Frame(f, bg=c["surface"])
        r2.pack(fill=tk.X, pady=(0, 8))
        tk.Label(r2, text="画面捕获", font=font(9, True), bg=c["surface"], fg=c["text"], width=8, anchor="w").pack(side=tk.LEFT)
        self.seg_cap = SegmentedControl(
            r2,
            [("auto", "穿透遮挡"), ("printwindow", "纯后台"), ("screen", "桌面截图")],
            initial=cfg.capture_mode if cfg.capture_mode in ("auto", "printwindow", "screen") else "auto",
            on_change=lambda v: self._set_cfg("capture_mode", str(v)),
            size=9,
        )
        self.seg_cap.pack(side=tk.LEFT, fill=tk.X, expand=True)

        tk.Frame(f, bg=c["border"], height=1).pack(fill=tk.X, pady=(2, 6))

        # 精致拨动开关行
        row_m, _ = build_toggle_row(
            f,
            "早 5:00 自动领取小月卡",
            "自动识别「月卡嘉赠」领取并关闭奖励浮层",
            cfg.auto_claim_monthly,
            lambda v: self._set_cfg("auto_claim_monthly", v),
            on_color=c["gold"],
            scale=self._dpi,
        )
        row_m.pack(fill=tk.X)

        row_id, _ = build_toggle_row(
            f,
            "开局自动识别号主 ID 做备注",
            "调用系统中文 OCR 识别牌桌帮会标旁青色角色名",
            cfg.auto_detect_player_id,
            lambda v: self._set_cfg("auto_detect_player_id", v),
            scale=self._dpi,
        )
        row_id.pack(fill=tk.X)

        row_stuck, _ = build_toggle_row(
            f,
            f"顶号 / 卡死 {cfg.stuck_timeout_minutes} 分钟自动记账并关窗",
            "截图保存时间与局数到 records/ 并关闭异常窗口释放占用",
            cfg.auto_close_stuck_window,
            lambda v: self._set_cfg("auto_close_stuck_window", v),
            scale=self._dpi,
        )
        self._lbl_stuck_title = row_stuck.winfo_children()[0].winfo_children()[0]  # type: ignore[assignment]
        row_stuck.pack(fill=tk.X)

        return f

    def _build_tab_logs(self, parent: tk.Frame) -> tk.Frame:
        c = PALETTE
        f = tk.Frame(parent, bg=c["surface"])
        self.log_text = tk.Text(
            f,
            height=9,
            bg=c["input"],
            fg=c["text_sub"],
            font=mono(8),
            bd=0,
            highlightthickness=1,
            highlightbackground=c["border"],
            wrap="word",
            state="disabled",
            padx=8,
            pady=6,
        )
        self.log_text.pack(fill=tk.X)
        bot = tk.Frame(f, bg=c["surface"])
        bot.pack(fill=tk.X, pady=(6, 0))
        PillButton(
            bot, "查看异常记录", self._open_records_dir, bg=c["card_hi"], hover_bg=c["border_hi"], fg=c["gold"], size=8, padx=10, pady=4
        ).pack(side=tk.LEFT)
        PillButton(
            bot, "清空日志", self._clear_log, bg=c["card"], hover_bg=c["card_hi"], fg=c["muted"], size=8, padx=10, pady=4
        ).pack(side=tk.RIGHT)
        return f

    def _build_tab_advanced(self, parent: tk.Frame) -> tk.Frame:
        c = PALETTE
        cfg = self.manager.cfg
        f = tk.Frame(parent, bg=c["surface"])

        # 顶号超时时间档位
        r0 = tk.Frame(f, bg=c["surface"])
        r0.pack(fill=tk.X, pady=(0, 8))
        tk.Label(r0, text="顶号超时", font=font(9, True), bg=c["surface"], fg=c["text"], width=9, anchor="w").pack(side=tk.LEFT)
        self.seg_timeout = SegmentedControl(
            r0,
            [(3, "3分"), (5, "5分"), (8, "8分"), (10, "10分"), (15, "15分")],
            initial=cfg.stuck_timeout_minutes if cfg.stuck_timeout_minutes in (3, 5, 8, 10, 15) else 5,
            on_change=self._on_timeout_change,
            size=8,
        )
        self.seg_timeout.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # 后台按住时长
        r1 = tk.Frame(f, bg=c["surface"])
        r1.pack(fill=tk.X, pady=3)
        tk.Label(r1, text="后台按住", font=font(9), bg=c["surface"], fg=c["text"], width=9, anchor="w").pack(side=tk.LEFT)
        self.lbl_hold = tk.Label(r1, text=f"{self.var_hold_ms.get()} ms", font=mono(9), bg=c["surface"], fg=c["mint"], width=7)
        self.lbl_hold.pack(side=tk.RIGHT)
        tk.Scale(
            r1, from_=70, to=150, orient=tk.HORIZONTAL, variable=self.var_hold_ms, showvalue=False,
            command=lambda _v: self._on_adv_change(),
            bg=c["surface"], fg=c["mint"], troughcolor=c["card_hi"], highlightthickness=0, bd=0, sliderrelief="flat",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)

        # 匹配阈值
        r2 = tk.Frame(f, bg=c["surface"])
        r2.pack(fill=tk.X, pady=3)
        tk.Label(r2, text="匹配阈值", font=font(9), bg=c["surface"], fg=c["text"], width=9, anchor="w").pack(side=tk.LEFT)
        self.lbl_th = tk.Label(r2, text=f"{self.var_threshold.get():.2f}", font=mono(9), bg=c["surface"], fg=c["mint"], width=7)
        self.lbl_th.pack(side=tk.RIGHT)
        tk.Scale(
            r2, from_=0.66, to=0.85, resolution=0.01, orient=tk.HORIZONTAL, variable=self.var_threshold, showvalue=False,
            command=lambda _v: self._on_adv_change(),
            bg=c["surface"], fg=c["mint"], troughcolor=c["card_hi"], highlightthickness=0, bd=0, sliderrelief="flat",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)

        row_p, _ = build_toggle_row(
            f,
            "仅开局切换一次视角",
            "关闭后对局中每 25 秒可补切视角",
            cfg.perspective_only_after_again,
            lambda v: self._set_cfg("perspective_only_after_again", v),
            scale=self._dpi,
        )
        row_p.pack(fill=tk.X, pady=(2, 2))

        row_u, _ = build_toggle_row(
            f,
            "启动时自动检查 GitHub 版本更新",
            f"仓库: {GITHUB_REPO}（当前 v{APP_VERSION}）",
            cfg.auto_check_update,
            lambda v: self._set_cfg("auto_check_update", v),
            scale=self._dpi,
        )
        row_u.pack(fill=tk.X, pady=(0, 6))

        r3 = tk.Frame(f, bg=c["surface"])
        r3.pack(fill=tk.X, pady=(2, 0))
        PillButton(
            r3, "检查更新", lambda: self.check_updates(silent=False), bg=c["mint_bg"], hover_bg=c["border_hi"], fg=c["mint"], bold=True, size=8, padx=10, pady=5
        ).pack(side=tk.LEFT, padx=(0, 6))
        PillButton(
            r3, "异常记录", self._open_records_dir, bg=c["gold_bg"], hover_bg=c["border_hi"], fg=c["gold"], size=8, padx=10, pady=5
        ).pack(side=tk.LEFT, padx=(0, 6))
        PillButton(
            r3, "模板目录", self._open_templates_dir, bg=c["card_hi"], hover_bg=c["border_hi"], fg=c["text"], size=8, padx=10, pady=5
        ).pack(side=tk.LEFT, padx=(0, 6))
        PillButton(
            r3, "重载模板", self._reload_templates, bg=c["card_hi"], hover_bg=c["border_hi"], fg=c["text_sub"], size=8, padx=10, pady=5
        ).pack(side=tk.LEFT)
        return f

    def _switch_tab(self, key: str) -> None:
        self._active_tab = key
        for k, fr in self._tab_frames.items():
            if k == key:
                fr.pack(fill=tk.X)
            else:
                fr.pack_forget()
        for k, btn in self._tab_btns.items():
            if k == key:
                btn.set_style(bg=PALETTE["mint_bg"], hover_bg=PALETTE["mint_bg"], fg=PALETTE["mint"])
            else:
                btn.set_style(bg=PALETTE["surface"], hover_bg=PALETTE["card_hi"], fg=PALETTE["muted"])

    # ---- DPI 自适应迷你悬浮条（彻底解决裁切与挤出问题）----

    def _build_mini_bar(self) -> None:
        c = PALETTE
        self.mini_bar = tk.Frame(self, bg=c["surface"], padx=12, pady=10)

        if self._mini_icon_photo is not None:
            tk.Label(self.mini_bar, image=self._mini_icon_photo, bg=c["surface"]).pack(side=tk.LEFT, padx=(0, 10))

        info = tk.Frame(self.mini_bar, bg=c["surface"])
        info.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 12))
        self.mini_title = tk.Label(
            info, text=f"{APP_SHORT_NAME} · 待机", font=font(10, True), bg=c["surface"], fg=c["text"], anchor="w"
        )
        self.mini_title.pack(fill=tk.X)
        self.mini_sub = tk.Label(
            info, text="总计 0 局 · F8 急停", font=font(8), bg=c["surface"], fg=c["muted"], anchor="w"
        )
        self.mini_sub.pack(fill=tk.X, pady=(2, 0))

        btns = tk.Frame(self.mini_bar, bg=c["surface"])
        btns.pack(side=tk.RIGHT)
        self.btn_mini_toggle = PillButton(
            btns, "开始", self.toggle_all, bg=c["mint"], hover_bg=c["mint_hi"], fg=c["ink"], bold=True, size=9, padx=12, pady=6
        )
        self.btn_mini_toggle.pack(side=tk.LEFT, padx=(0, 6))
        PillButton(
            btns, "展开", self.toggle_mini_mode, bg=c["card_hi"], hover_bg=c["border_hi"], fg=c["text"], size=9, padx=11, pady=6
        ).pack(side=tk.LEFT)

    def toggle_mini_mode(self) -> None:
        self._mini_mode = not self._mini_mode
        if self._mini_mode:
            self._saved_geometry = self.geometry()
            self.main_wrap.pack_forget()
            self.mini_bar.pack(fill=tk.BOTH, expand=True)
            self.update_idletasks()
            # 按实际文字+按钮需求动态计算尺寸，任何 DPI 下绝不截断
            w = max(self._s(390), self.mini_bar.winfo_reqwidth() + self._s(24))
            h = max(self._s(66), self.mini_bar.winfo_reqheight() + self._s(10))
            self.minsize(w, h)
            self.geometry(f"{w}x{h}")
            self.attributes("-topmost", True)
        else:
            self.attributes("-topmost", False)
            self.mini_bar.pack_forget()
            self.main_wrap.pack(fill=tk.BOTH, expand=True)
            self.update_idletasks()
            req_w = self.main_wrap.winfo_reqwidth() + self._s(16)
            self.minsize(max(self._s(480), req_w), self._s(560))
            if self._saved_geometry:
                self.geometry(self._saved_geometry)

    # ---- 多窗口卡片渲染（带左侧状态色条 + 识别ID按钮）----

    def _create_window_card(self, snap: WorkerSnapshot) -> dict:
        c = PALETTE
        hwnd = snap.hwnd

        outer = tk.Frame(self.win_inner, bg=c["card"], highlightbackground=c["border"], highlightthickness=1)
        accent_bar = tk.Frame(outer, bg=c["border"], width=4)
        accent_bar.pack(side=tk.LEFT, fill=tk.Y)

        inner = tk.Frame(outer, bg=c["card"], padx=12, pady=10)
        inner.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        top = tk.Frame(inner, bg=c["card"])
        top.pack(fill=tk.X)

        dot = tk.Label(top, text="●", font=font(9), bg=c["card"], fg=c["muted"])
        dot.pack(side=tk.LEFT, padx=(0, 6))

        name_lbl = tk.Label(top, text=snap.alias, font=font(11, True), bg=c["card"], fg=c["text"])
        name_lbl.pack(side=tk.LEFT)

        meta_lbl = Badge(top, snap.size_text, bg=c["surface"], fg=c["muted"], size=8, padx=6, pady=1)
        meta_lbl.pack(side=tk.LEFT, padx=(8, 0))

        btn_run = PillButton(
            top,
            "启动",
            lambda h=hwnd: self._toggle_single(h),
            bg=c["mint_bg"],
            hover_bg=c["border_hi"],
            fg=c["mint"],
            bold=True,
            size=9,
            padx=12,
            pady=4,
        )
        btn_run.pack(side=tk.RIGHT)

        mid = tk.Frame(inner, bg=c["card"])
        mid.pack(fill=tk.X, pady=(6, 0))

        state_lbl = tk.Label(mid, text="已停止 · 就绪", font=font(9), bg=c["card"], fg=c["muted"], anchor="w")
        state_lbl.pack(side=tk.LEFT)

        rounds_lbl = tk.Label(mid, text="0 局", font=font(10, True), bg=c["card"], fg=c["gold"])
        rounds_lbl.pack(side=tk.RIGHT)

        foot = tk.Frame(inner, bg=c["card"])
        foot.pack(fill=tk.X, pady=(8, 0))

        cap_lbl = tk.Label(foot, text="画面: 待捕获", font=font(8), bg=c["card"], fg=c["muted"])
        cap_lbl.pack(side=tk.LEFT)

        PillButton(
            foot, "备注", lambda h=hwnd: self._rename_window(h), bg=c["surface"], hover_bg=c["card_hi"], fg=c["muted"], size=8, padx=8, pady=3
        ).pack(side=tk.RIGHT, padx=(5, 0))
        PillButton(
            foot, "识别ID", lambda h=hwnd: self._detect_id_single(h), bg=c["surface"], hover_bg=c["card_hi"], fg=c["gold"], size=8, padx=8, pady=3
        ).pack(side=tk.RIGHT, padx=(5, 0))
        PillButton(
            foot, "校准手牌", lambda h=hwnd: self._open_calibrate(h), bg=c["surface"], hover_bg=c["card_hi"], fg=c["mint"], size=8, padx=9, pady=3
        ).pack(side=tk.RIGHT)

        return {
            "frame": outer,
            "accent": accent_bar,
            "dot": dot,
            "name": name_lbl,
            "meta": meta_lbl,
            "btn_run": btn_run,
            "state": state_lbl,
            "rounds": rounds_lbl,
            "cap": cap_lbl,
        }

    def _sync_cards(self, snaps: list[WorkerSnapshot]) -> None:
        c = PALETTE
        hwnds = [s.hwnd for s in snaps]

        if not snaps:
            for card in self._cards.values():
                card["frame"].destroy()
            self._cards.clear()
            self._card_order.clear()
            if not self.empty_card.winfo_ismapped():
                self.empty_card.pack(fill=tk.X, pady=4)
            return

        if self.empty_card.winfo_ismapped():
            self.empty_card.pack_forget()

        for old_h in list(self._cards.keys()):
            if old_h not in hwnds:
                self._cards[old_h]["frame"].destroy()
                del self._cards[old_h]

        need_repack = hwnds != self._card_order
        for s in snaps:
            if s.hwnd not in self._cards:
                self._cards[s.hwnd] = self._create_window_card(s)
                need_repack = True

        if need_repack:
            for card in self._cards.values():
                card["frame"].pack_forget()
            for h in hwnds:
                self._cards[h]["frame"].pack(fill=tk.X, pady=(0, 8))
            self._card_order = list(hwnds)

        cap_map = {
            "printwindow": "后台穿透 ✓",
            "printwindow-root": "后台穿透 ✓",
            "screen": "桌面捕获",
            "—": "待捕获",
        }
        for s in snaps:
            card = self._cards[s.hwnd]
            card["name"].configure(text=s.alias)
            card["meta"].configure(text=s.size_text)
            if s.running:
                card["accent"].configure(bg=c["mint"])
                card["dot"].configure(fg=c["mint"])
                card["frame"].configure(highlightbackground=c["border_hi"])
                card["btn_run"].set_style(text="停止", bg=c["danger_bg"], hover_bg=c["border_hi"], fg=c["danger"])
                idle_tip = f"  (无动作 {s.idle_seconds}s)" if s.idle_seconds >= 90 else ""
                card["state"].configure(text=f"{s.state} · {s.action}{idle_tip}", fg=c["text_sub"])
            else:
                has_err = bool(s.last_error)
                card["accent"].configure(bg=c["danger"] if has_err else c["border"])
                card["dot"].configure(fg=c["danger"] if has_err else c["muted"])
                card["frame"].configure(highlightbackground=c["border"])
                card["btn_run"].set_style(text="启动", bg=c["mint_bg"], hover_bg=c["border_hi"], fg=c["mint"])
                err = f" · {s.last_error}" if has_err else " · 就绪"
                card["state"].configure(text=f"已停止{err}", fg=c["danger"] if has_err else c["muted"])
            card["rounds"].configure(text=f"{s.rounds} 局")
            card["cap"].configure(text=f"画面: {cap_map.get(s.capture_method, s.capture_method)}")

    # ---- 交互事件 ----

    def open_guide(self) -> None:
        GuideDialog(
            self,
            show_on_start=self.manager.cfg.show_guide_on_start,
            on_toggle_show_on_start=lambda show: self._set_cfg("show_guide_on_start", show),
            dpi_scale=self._dpi,
        )

    def check_updates(self, silent: bool = False) -> None:
        if self._checking_update:
            return
        self._checking_update = True
        if not silent:
            self.manager.emit_log("正在检查 GitHub 最新版本…")

        def run() -> None:
            res = check_latest_release(APP_VERSION, GITHUB_REPO)
            self.after(0, lambda: self._on_update_checked(res, silent))

        threading.Thread(target=run, name="check-update", daemon=True).start()

    def _on_update_checked(self, res: UpdateCheckResult, silent: bool) -> None:
        self._checking_update = False
        if not self.winfo_exists():
            return
        if not res.ok:
            if not silent:
                self.manager.emit_log(f"检查更新失败: {res.error}")
                messagebox.showwarning("检查更新失败", res.error, parent=self)
            return

        if res.has_update and res.release is not None:
            self._latest_release = res.release
            self.manager.emit_log(f"发现新版本 v{res.release.version}（当前 v{APP_VERSION}），可点击顶部「发现新版」一键更新")
            self.btn_update_pill.set_style(text=f"✦ 新版 v{res.release.version}")
            if not self.btn_update_pill.winfo_ismapped():
                self.btn_update_pill.pack(side=tk.RIGHT)
            if not silent:
                self._open_pending_update()
            return

        if not silent:
            note = f"\n({res.error})" if res.error else ""
            self.manager.emit_log(f"当前已是最新版本 v{APP_VERSION}")
            messagebox.showinfo("已是最新", f"当前已是最新版本 v{APP_VERSION}！{note}", parent=self)

    def _open_pending_update(self) -> None:
        if self._latest_release is None:
            self.check_updates(silent=False)
            return
        UpdateDialog(
            self,
            APP_VERSION,
            self._latest_release,
            on_restart_requested=self._on_close,
            dpi_scale=self._dpi,
        )

    def refresh_windows(self) -> None:
        snaps = self.manager.refresh_windows()
        self._sync_cards(snaps)
        self._update_header_badges(snaps)

    def _auto_scan_loop(self) -> None:
        try:
            snaps = self.manager.refresh_windows()
            self._sync_cards(snaps)
            self._update_header_badges(snaps)
        finally:
            self.after(3500, self._auto_scan_loop)

    def _ui_tick(self) -> None:
        batch = []
        for _ in range(30):
            try:
                batch.append(self.manager.log_q.get_nowait())
            except queue.Empty:
                break
        if batch:
            self._append_logs(batch)

        snaps = self.manager.snapshots()
        self._sync_cards(snaps)
        self._update_header_badges(snaps)
        self.after(350, self._ui_tick)

    def _update_header_badges(self, snaps: list[WorkerSnapshot]) -> None:
        c = PALETTE
        total = len(snaps)
        running_n = sum(1 for s in snaps if s.running)
        rounds = sum(s.rounds for s in snaps)

        self.badge_running.configure(
            text=f"运行 {running_n}/{total}",
            bg=c["mint_bg"] if running_n else c["card"],
            fg=c["mint"] if running_n else c["muted"],
        )
        self.badge_rounds.configure(text=f"总计 {rounds} 局")

        today = datetime.date.today().isoformat()
        claimed = any(s.monthly_claimed_date == today for s in snaps)
        if not self.manager.cfg.auto_claim_monthly:
            self.badge_monthly.configure(text="早5点月卡 · 已关闭", bg=c["card"], fg=c["muted"])
        elif claimed:
            self.badge_monthly.configure(text="今日月卡 · 已领取 ✓", bg=c["mint_bg"], fg=c["mint"])
        else:
            self.badge_monthly.configure(text="早5点月卡 · 监听中", bg=c["gold_bg"], fg=c["gold"])

        if running_n > 0:
            self.btn_master.set_style(text="全部停止", bg=c["danger"], hover_bg=c["danger_hi"], fg="#ffffff")
            self.btn_mini_toggle.set_style(text="停止", bg=c["danger"], hover_bg=c["danger_hi"], fg="#ffffff")
            self.mini_title.configure(text=f"{APP_SHORT_NAME} · 运行中 ({running_n}窗)", fg=c["mint"])
        else:
            self.btn_master.set_style(text="全部开始", bg=c["mint"], hover_bg=c["mint_hi"], fg=c["ink"])
            self.btn_mini_toggle.set_style(text="开始", bg=c["mint"], hover_bg=c["mint_hi"], fg=c["ink"])
            self.mini_title.configure(text=f"{APP_SHORT_NAME} · 待机", fg=c["text"])
        self.mini_sub.configure(text=f"总计 {rounds} 局 · F8 急停")

    def toggle_all(self) -> None:
        if self.manager.any_running():
            self.stop_all()
        else:
            missing = self.manager.missing_templates()
            if missing:
                messagebox.showerror("缺少必要模板", f"templates 目录缺少: {', '.join(missing)}")
                return
            n = self.manager.start_all_enabled()
            if n == 0:
                messagebox.showinfo("提示", "未检测到可挂机的逆水寒窗口。\n请先打开「逆水寒手游桌面版」（不要最小化）。")

    def stop_all(self) -> None:
        self.manager.stop_all()

    def _toggle_single(self, hwnd: int) -> None:
        wk = self.manager.get_worker(hwnd)
        if not wk:
            return
        if wk.running:
            self.manager.stop_window(hwnd)
        else:
            missing = self.manager.missing_templates()
            if missing:
                messagebox.showerror("缺少必要模板", f"templates 目录缺少: {', '.join(missing)}")
                return
            self.manager.start_window(hwnd)

    def _rename_window(self, hwnd: int) -> None:
        wk = self.manager.get_worker(hwnd)
        if not wk:
            return
        name = simpledialog.askstring(
            "设置窗口备注", "输入备注名（留空则恢复自动识别号主 ID）：", initialvalue=wk.display_name, parent=self
        )
        if name is not None:
            self.manager.set_window_alias(hwnd, name, manual=bool(name.strip()))

    def _detect_id_single(self, hwnd: int) -> None:
        wk = self.manager.get_worker(hwnd)
        if not wk:
            return

        def run() -> None:
            ok, msg = wk.detect_owner_id_now()
            self.after(
                0,
                lambda: messagebox.showinfo("识别号主 ID", msg, parent=self)
                if ok
                else messagebox.showwarning("未能识别", msg, parent=self),
            )

        threading.Thread(target=run, daemon=True).start()

    def _open_calibrate(self, hwnd: int) -> None:
        wk = self.manager.get_worker(hwnd)
        if not wk:
            return
        if wk.running:
            messagebox.showinfo("提示", "请先停止该窗口挂机，再打开手牌校准。", parent=self)
            return

        def apply_all(region: list[float], slots: int) -> None:
            self.manager.cfg.default_hand_region = list(region)
            self.manager.cfg.default_hand_slots = int(slots)
            for s in self.manager.snapshots():
                w = self.manager.get_worker(s.hwnd)
                if w:
                    w.profile.hand_region = list(region)
                    w.profile.hand_slots = int(slots)
            self.manager.save_config()

        def on_tpl_updated(key: str, base_h: float) -> None:
            self.manager.bank.save_custom_baseline(key, base_h)
            self.manager.reload_templates()

        CalibrateDialog(
            self,
            wk,
            on_saved=self.manager.save_config,
            on_apply_all=apply_all,
            on_template_updated=on_tpl_updated,
        )

    def _set_cfg(self, field_name: str, value: object) -> None:
        setattr(self.manager.cfg, field_name, value)
        self.manager.save_config()

    def _on_timeout_change(self, mins: object) -> None:
        m = int(mins)  # type: ignore[arg-type]
        self.manager.cfg.stuck_timeout_minutes = m
        self._lbl_stuck_title.configure(text=f"顶号 / 卡死 {m} 分钟自动记账并关窗")
        self.manager.save_config()

    def _on_adv_change(self) -> None:
        ms = int(self.var_hold_ms.get())
        th = round(float(self.var_threshold.get()), 2)
        self.lbl_hold.configure(text=f"{ms} ms")
        self.lbl_th.configure(text=f"{th:.2f}")
        self.manager.cfg.bg_click_hold_sec = ms / 1000.0
        self.manager.cfg.match_threshold = th
        self.manager.save_config()

    def _open_dir(self, path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(path))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])

    def _open_templates_dir(self) -> None:
        self._open_dir(templates_dir())

    def _open_records_dir(self) -> None:
        self._open_dir(records_dir())

    def _reload_templates(self) -> None:
        loaded = self.manager.reload_templates()
        messagebox.showinfo("已重载", f"已加载 {len(loaded)} 个模板。")

    def _append_logs(self, lines: list[str]) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", "\n".join(lines) + "\n")
        total_lines = int(str(self.log_text.index("end-1c")).split(".")[0])
        if total_lines > 220:
            self.log_text.delete("1.0", f"{total_lines - 150}.0")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _on_close(self) -> None:
        if self._hotkey:
            self._hotkey.stop()
        self.manager.shutdown()
        self.destroy()
