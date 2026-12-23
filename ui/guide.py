"""首次启动自动展示的「新手使用指南」弹窗（主界面顶部也可随时打开）。"""

from __future__ import annotations

import tkinter as tk
from typing import Callable

from core.paths import APP_NAME, APP_SPONSOR, APP_VERSION
from ui.theme import PALETTE, Badge, PillButton, ToggleSwitch, font


GUIDE_STEPS: list[tuple[str, str, str]] = [
    (
        "1",
        "管理员运行并打开游戏",
        "双击运行软件（默认自动以管理员身份启动）。打开 1~2 个「逆水寒手游桌面版」窗口，任意分辨率大小均可，后台挂机请保持窗口不要最小化。",
    ),
    (
        "2",
        "进入心机牌大乱斗房间",
        "在游戏内前往：星梦乐园 → 心机牌（大乱斗）→ 创建房间 → 邀请 1 位侠友 → 点击「开始游戏」。",
    ),
    (
        "3",
        "仅第一局手动点一次「视角」",
        "进入第一局后，手动点一下右侧「视角」按钮切好视角；从第二局开始，软件会自动点「再来一局」并自动帮你切换视角，还会自动识别号主 ID 作备注。",
    ),
    (
        "4",
        "检测窗口并校准手牌区",
        "回到软件点「刷新检测」，首次使用点窗口卡片上的「校准手牌」，把绿框对准底部手牌并点「测试选牌」确认，多开可一键同步到全部窗口。",
    ),
    (
        "5",
        "开始挂机 · 前后台贴士",
        "点击「全部开始」即可自动挂机！推荐「后台消息 + 穿透遮挡」模式（不抢鼠标，玩无边框全屏游戏也可挂机）；若使用「前台鼠标」模式，家里有猫记得把鼠标键盘盖好/关掉哦 🐱。",
    ),
    (
        "6",
        "急停、早 5 点月卡与顶号保护",
        "随时按 F8 一键停止；每天早 5:00 自动领取小月卡；若被顶号或长时间卡死无进展，会自动截图记录时间与局数到 records 文件夹并关闭异常窗口。",
    ),
]


class GuideDialog(tk.Toplevel):
    """精美的步骤式上手指南弹窗。"""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        show_on_start: bool,
        on_toggle_show_on_start: Callable[[bool], None],
        dpi_scale: float = 1.0,
    ) -> None:
        super().__init__(parent)
        self.title(f"使用指南 · {APP_NAME}")
        self.configure(bg=PALETTE["bg"])
        self.transient(parent)
        self.resizable(False, False)

        c = PALETTE
        # 顶栏
        head = tk.Frame(self, bg=c["surface"], padx=18, pady=14)
        head.pack(fill=tk.X)

        row = tk.Frame(head, bg=c["surface"])
        row.pack(fill=tk.X)
        tk.Label(row, text="快速上手指南", font=font(13, True), bg=c["surface"], fg=c["text"]).pack(side=tk.LEFT)
        Badge(row, f"✦ {APP_SPONSOR} 赞助", bg=c["gold_bg"], fg=c["gold"], size=8, bold=True).pack(side=tk.RIGHT)

        tk.Label(
            head,
            text=f"{APP_NAME} v{APP_VERSION} · 只需 1 分钟完成首次配置",
            font=font(9),
            bg=c["surface"],
            fg=c["muted"],
        ).pack(anchor="w", pady=(3, 0))

        # 步骤卡片区
        body = tk.Frame(self, bg=c["bg"], padx=16, pady=12)
        body.pack(fill=tk.BOTH, expand=True)
        wrap_px = int(430 * dpi_scale)

        for num, title, desc in GUIDE_STEPS:
            card = tk.Frame(
                body,
                bg=c["card"],
                highlightbackground=c["border"],
                highlightthickness=1,
                padx=12,
                pady=9,
            )
            card.pack(fill=tk.X, pady=(0, 7))

            Badge(card, num, bg=c["mint_bg"], fg=c["mint"], size=9, bold=True, padx=7, pady=2).pack(
                side=tk.LEFT, anchor="n", padx=(0, 10), pady=(1, 0)
            )
            col = tk.Frame(card, bg=c["card"])
            col.pack(side=tk.LEFT, fill=tk.X, expand=True)
            tk.Label(col, text=title, font=font(10, True), bg=c["card"], fg=c["text"], anchor="w").pack(fill=tk.X)
            tk.Label(
                col,
                text=desc,
                font=font(9),
                bg=c["card"],
                fg=c["text_sub"],
                anchor="w",
                justify="left",
                wraplength=wrap_px,
            ).pack(fill=tk.X, pady=(2, 0))

        # 底栏
        foot = tk.Frame(self, bg=c["surface"], padx=18, pady=12)
        foot.pack(fill=tk.X)

        left = tk.Frame(foot, bg=c["surface"])
        left.pack(side=tk.LEFT)
        sw = ToggleSwitch(
            left,
            initial=not show_on_start,
            on_change=lambda v: on_toggle_show_on_start(not v),
            bg=c["surface"],
            scale=dpi_scale,
        )
        sw.pack(side=tk.LEFT)
        tk.Label(left, text="下次启动不再自动弹出", font=font(9), bg=c["surface"], fg=c["muted"]).pack(
            side=tk.LEFT, padx=(8, 0)
        )

        PillButton(
            foot,
            "我知道了，开始使用",
            self.destroy,
            bg=c["mint"],
            hover_bg=c["mint_hi"],
            fg=c["ink"],
            bold=True,
            size=9,
            padx=16,
            pady=7,
        ).pack(side=tk.RIGHT)

        # 按内容自然高度适配，绝不裁切
        self.update_idletasks()
        w = max(int(520 * dpi_scale), self.winfo_reqwidth() + 8)
        h = self.winfo_reqheight() + 6
        self.geometry(f"{w}x{h}")
        self.after(60, self.lift)
