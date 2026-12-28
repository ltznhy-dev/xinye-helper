"""软件内自动更新弹窗（v2.3）：直接下载为可运行的 .exe，无 .exe.new 残留，PowerShell 平滑切换。"""

from __future__ import annotations

import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox
from typing import Callable

from core.paths import APP_NAME, is_frozen
from core.updater import (
    ReleaseInfo,
    download_release_asset,
    launch_self_replace_and_restart,
    target_exe_path_for_release,
)
from ui.theme import PALETTE, Badge, PillButton, RoundedPanel, ToggleSwitch, font, mono


class UpdateDialog(tk.Toplevel):
    """精美的版本更新对话框（带抗锯齿进度条与国内加速开关）。"""

    def __init__(
        self,
        parent: tk.Misc,
        current_version: str,
        release: ReleaseInfo,
        *,
        on_restart_requested: Callable[[], None],
        dpi_scale: float = 1.0,
    ) -> None:
        super().__init__(parent)
        self.current_version = current_version
        self.release = release
        self.on_restart_requested = on_restart_requested
        self._dpi = dpi_scale
        self._downloading = False
        self._cancelled = False
        self._use_mirror = True

        self.title(f"发现新版本 · {APP_NAME}")
        self.configure(bg=PALETTE["bg"])
        self.transient(parent)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_ui()

    def _build_ui(self) -> None:
        c = PALETTE
        head = tk.Frame(self, bg=c["surface"], padx=18, pady=14)
        head.pack(fill=tk.X)

        row = tk.Frame(head, bg=c["surface"])
        row.pack(fill=tk.X)
        tk.Label(row, text="发现新版本", font=font(13, True), bg=c["surface"], fg=c["text"]).pack(side=tk.LEFT)
        Badge(
            row,
            f"v{self.current_version}  →  v{self.release.version}",
            bg=c["gold_bg"],
            fg=c["gold"],
            size=9,
            bold=True,
            padx=10,
            pady=3,
        ).pack(side=tk.RIGHT)

        size_mb = f"  ·  约 {self.release.asset_size / 1048576:.1f} MB" if self.release.asset_size else ""
        tk.Label(
            head,
            text=f"{self.release.title}{size_mb}",
            font=font(9),
            bg=c["surface"],
            fg=c["muted"],
        ).pack(anchor="w", pady=(4, 0))

        body = tk.Frame(self, bg=c["bg"], padx=18, pady=12)
        body.pack(fill=tk.BOTH, expand=True)

        tk.Label(body, text="本次更新内容", font=font(9, True), bg=c["bg"], fg=c["text"]).pack(anchor="w", pady=(0, 6))
        notes_card = RoundedPanel(body, fill=c["card"], border=c["border"], radius=12, padx=10, pady=8)
        notes_card.pack(fill=tk.BOTH, expand=True)

        notes_box = tk.Text(
            notes_card.body,
            height=8,
            width=48,
            bg=c["card"],
            fg=c["text_sub"],
            font=font(9),
            bd=0,
            highlightthickness=0,
            wrap="word",
        )
        notes_box.insert("1.0", self.release.notes or "优化稳定性与功能体验")
        notes_box.configure(state="disabled")
        notes_box.pack(fill=tk.BOTH, expand=True)

        opt_row = tk.Frame(body, bg=c["bg"], pady=10)
        opt_row.pack(fill=tk.X)
        sw = ToggleSwitch(
            opt_row,
            initial=True,
            on_change=lambda v: setattr(self, "_use_mirror", bool(v)),
            bg=c["bg"],
            scale=self._dpi,
        )
        sw.pack(side=tk.LEFT)
        tk.Label(
            opt_row,
            text="优先通过 pika-pokemon.com / 国内加速节点下载（完整校验后生成新版 exe）",
            font=font(8),
            bg=c["bg"],
            fg=c["muted"],
        ).pack(side=tk.LEFT, padx=(8, 0))

        self.lbl_prog = tk.Label(
            body, text="点击下方「立即更新」自动下载、启动新版并清理旧版", font=mono(8), bg=c["bg"], fg=c["muted"], anchor="w"
        )
        self.lbl_prog.pack(fill=tk.X, pady=(0, 5))

        self.prog_canvas = tk.Canvas(
            body, height=max(10, int(10 * self._dpi)), bg=c["input"], highlightthickness=0, bd=0
        )
        self.prog_canvas.pack(fill=tk.X)

        foot = tk.Frame(self, bg=c["surface"], padx=18, pady=12)
        foot.pack(fill=tk.X)

        PillButton(
            foot,
            "浏览器打开下载页",
            lambda: webbrowser.open(self.release.html_url),
            bg=c["card_hi"],
            hover_bg=c["border_hi"],
            fg=c["text_sub"],
            size=9,
            padx=12,
            pady=6,
        ).pack(side=tk.LEFT)

        self.btn_update = PillButton(
            foot,
            "立即更新" if (self.release.asset_url and is_frozen()) else "下载新版",
            self._start_download,
            bg=c["mint"],
            hover_bg=c["mint_hi"],
            fg=c["ink"],
            bold=True,
            size=9,
            padx=16,
            pady=6,
        )
        self.btn_update.pack(side=tk.RIGHT)

        if not self.release.asset_url:
            self.btn_update.set_style(text="前往下载页")

        self.update_idletasks()
        w = max(int(490 * self._dpi), self.winfo_reqwidth() + 12)
        h = self.winfo_reqheight() + 10
        self.geometry(f"{w}x{h}")
        self.after(60, self.lift)

    def _set_progress(self, downloaded: int, total: int, status: str) -> None:
        if not self.winfo_exists():
            return
        pct = (downloaded / float(total)) if total > 0 else 0.0
        pct = max(0.0, min(1.0, pct))
        mb_done = downloaded / 1048576.0
        if total > 0:
            mb_all = total / 1048576.0
            self.lbl_prog.configure(text=f"{status}  {mb_done:.1f} / {mb_all:.1f} MB ({int(pct * 100)}%)", fg=PALETTE["mint"])
        else:
            self.lbl_prog.configure(text=f"{status}  {mb_done:.1f} MB", fg=PALETTE["mint"])

        self.prog_canvas.delete("all")
        cw = max(1, self.prog_canvas.winfo_width())
        ch = max(1, self.prog_canvas.winfo_height())
        r = ch // 2
        self.prog_canvas.create_rectangle(0, 0, cw, ch, fill=PALETTE["input"], outline="")
        if pct > 0:
            fw = max(ch, int(cw * pct))
            self.prog_canvas.create_oval(0, 0, ch, ch, fill=PALETTE["mint"], outline="")
            self.prog_canvas.create_oval(fw - ch, 0, fw, ch, fill=PALETTE["mint"], outline="")
            self.prog_canvas.create_rectangle(r, 0, fw - r, ch, fill=PALETTE["mint"], outline="")

    def _start_download(self) -> None:
        if self._downloading:
            return
        if not self.release.asset_url:
            webbrowser.open(self.release.html_url)
            return

        self._downloading = True
        self._cancelled = False
        self.btn_update.set_enabled(False)
        self.btn_update.set_style(text="下载中…")

        # 始终落盘为干净正式的 XinyeHelper-vX.X.X.exe，绝不再生成 .exe.new
        dest = target_exe_path_for_release(self.release)

        def work() -> None:
            ok, msg = download_release_asset(
                self.release.asset_url,
                dest,
                expected_size=self.release.asset_size,
                fallback_url=self.release.fallback_asset_url,
                use_cn_mirror=self._use_mirror,
                on_progress=lambda d, t, s: self.after(0, lambda: self._set_progress(d, t, s)),
                cancel_check=lambda: self._cancelled,
            )
            self.after(0, lambda: self._on_download_done(ok, msg, dest))

        threading.Thread(target=work, name="updater-dl", daemon=True).start()

    def _on_download_done(self, ok: bool, msg: str, dest) -> None:
        self._downloading = False
        if not self.winfo_exists():
            return
        if not ok:
            self.btn_update.set_enabled(True)
            self.btn_update.set_style(text="重试下载")
            self.lbl_prog.configure(text=msg, fg=PALETTE["danger"])
            messagebox.showwarning("下载失败", f"{msg}\n\n可点击左侧「浏览器打开下载页」手动下载。", parent=self)
            return

        if is_frozen():
            self.lbl_prog.configure(text=f"校验通过！正在启动 {dest.name}…", fg=PALETTE["mint"])
            ok_apply, apply_msg = launch_self_replace_and_restart(dest)
            if ok_apply:
                self.destroy()
                self.on_restart_requested()
                return
            messagebox.showinfo(
                "新版已就绪",
                f"{apply_msg}\n\n新版程序已直接保存到:\n{dest}\n直接双击它即可运行。",
                parent=self,
            )
            self.btn_update.set_enabled(True)
            self.btn_update.set_style(text="立即更新")
        else:
            self.lbl_prog.configure(text=f"已保存至 {dest.name}", fg=PALETTE["mint"])
            messagebox.showinfo("下载完成", f"新版本已下载至:\n{dest}", parent=self)
            self.btn_update.set_enabled(True)
            self.btn_update.set_style(text="下载新版")

    def _on_close(self) -> None:
        self._cancelled = True
        self.destroy()
