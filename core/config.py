"""统一 JSON 配置管理（支持多窗口独立手牌区、自动备注、顶号超时策略与引导状态）。"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


DEFAULT_HAND_REGION = [0.380, 0.710, 0.575, 0.895]
DEFAULT_WINDOW_KEYWORDS = [
    "逆水寒手游桌面版",
    "逆水寒手游",
    "Justice Online",
    "MuMu",
    "雷电",
]


@dataclass
class WindowProfile:
    """单个窗口的个性配置（按窗口序号持久化）。"""

    alias: str = ""
    manual_alias: bool = False  # True 表示用户手动改过备注，自动识别不强覆盖
    enabled: bool = True
    hand_region: list[float] = field(default_factory=lambda: list(DEFAULT_HAND_REGION))
    hand_slots: int = 3

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WindowProfile":
        region = data.get("hand_region", DEFAULT_HAND_REGION)
        if not isinstance(region, list) or len(region) != 4:
            region = list(DEFAULT_HAND_REGION)
        return cls(
            alias=str(data.get("alias", "")),
            manual_alias=bool(data.get("manual_alias", False)),
            enabled=bool(data.get("enabled", True)),
            hand_region=[round(float(v), 4) for v in region],
            hand_slots=max(1, min(6, int(data.get("hand_slots", 3)))),
        )


@dataclass
class AppConfig:
    """全局配置，单一 settings.json 持久化。"""

    # 点击与截屏模式
    background_mode: bool = True
    capture_mode: str = "auto"  # auto | printwindow | screen
    bg_click_hold_sec: float = 0.095
    fg_click_hold_sec: float = 0.085

    # 识别参数
    match_threshold: float = 0.75
    perspective_threshold: float = 0.60
    monthly_threshold: float = 0.75
    work_height: int = 486

    # 节奏控制（秒）
    loop_interval_min: float = 0.75
    loop_interval_max: float = 1.25
    after_click_min: float = 0.35
    after_click_max: float = 0.65
    post_select_min: float = 1.00
    post_select_max: float = 1.35
    perspective_after_again_delay: float = 4.5
    perspective_wait_timeout: float = 40.0
    perspective_only_after_again: bool = True

    # 月卡自动领取（每日 05:00 弹出「月卡嘉赠」）
    auto_claim_monthly: bool = True
    monthly_rush_start: str = "04:55"
    monthly_rush_end: str = "05:25"

    # 开局自动识别号主 ID 作为备注
    auto_detect_player_id: bool = True

    # 被顶号 / 长时间无操作自动截图记录并关闭异常窗口
    auto_close_stuck_window: bool = True
    stuck_timeout_minutes: int = 5

    # 首次打开软件弹出新手引导 & 自动检查更新
    show_guide_on_start: bool = True
    auto_check_update: bool = True

    # 默认手牌区（新窗口继承）
    default_hand_region: list[float] = field(default_factory=lambda: list(DEFAULT_HAND_REGION))
    default_hand_slots: int = 3

    # 策略
    enable_challenge: bool = False
    hotkey_stop: str = "F8"
    window_keywords: list[str] = field(default_factory=lambda: list(DEFAULT_WINDOW_KEYWORDS))

    # 多窗口配置槽位
    profiles: dict[str, WindowProfile] = field(default_factory=dict)

    def get_profile(self, slot_key: str) -> WindowProfile:
        if slot_key not in self.profiles:
            self.profiles[slot_key] = WindowProfile(
                hand_region=list(self.default_hand_region),
                hand_slots=self.default_hand_slots,
            )
        return self.profiles[slot_key]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def load(cls, path: Path) -> "AppConfig":
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return cls()
        except Exception:
            return cls()

        cfg = cls()
        for key in (
            "background_mode",
            "capture_mode",
            "bg_click_hold_sec",
            "fg_click_hold_sec",
            "match_threshold",
            "perspective_threshold",
            "monthly_threshold",
            "work_height",
            "loop_interval_min",
            "loop_interval_max",
            "after_click_min",
            "after_click_max",
            "post_select_min",
            "post_select_max",
            "perspective_after_again_delay",
            "perspective_wait_timeout",
            "perspective_only_after_again",
            "auto_claim_monthly",
            "monthly_rush_start",
            "monthly_rush_end",
            "auto_detect_player_id",
            "auto_close_stuck_window",
            "stuck_timeout_minutes",
            "show_guide_on_start",
            "auto_check_update",
            "default_hand_slots",
            "enable_challenge",
            "hotkey_stop",
        ):
            if key in raw:
                setattr(cfg, key, raw[key])

        if isinstance(raw.get("default_hand_region"), list) and len(raw["default_hand_region"]) == 4:
            cfg.default_hand_region = [round(float(v), 4) for v in raw["default_hand_region"]]
        if isinstance(raw.get("window_keywords"), list) and raw["window_keywords"]:
            cfg.window_keywords = [str(k) for k in raw["window_keywords"] if k]

        raw_profiles = raw.get("profiles")
        if isinstance(raw_profiles, dict):
            for k, v in raw_profiles.items():
                if isinstance(v, dict):
                    cfg.profiles[str(k)] = WindowProfile.from_dict(v)
        return cfg

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(path)
