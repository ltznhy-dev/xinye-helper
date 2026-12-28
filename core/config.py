"""统一 JSON 配置管理（支持刷牌速度档位、多窗口独立配置、顶号超时与自定义更新源）。"""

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


@dataclass(frozen=True)
class SpeedTiming:
    loop_min: float
    loop_max: float
    after_click_min: float
    after_click_max: float
    post_select_min: float
    post_select_max: float
    again_verify_wait: float
    persp_delay_after_again: float
    persp_poll: float
    persp_verify_wait: float
    play_retry_wait: float


SPEED_PRESETS: dict[str, SpeedTiming] = {
    "fast": SpeedTiming(
        loop_min=0.40,
        loop_max=0.62,
        after_click_min=0.18,
        after_click_max=0.32,
        post_select_min=0.60,
        post_select_max=0.80,
        again_verify_wait=0.78,
        persp_delay_after_again=1.20,
        persp_poll=0.26,
        persp_verify_wait=0.68,
        play_retry_wait=0.45,
    ),
    "standard": SpeedTiming(
        loop_min=0.70,
        loop_max=1.10,
        after_click_min=0.32,
        after_click_max=0.55,
        post_select_min=0.92,
        post_select_max=1.22,
        again_verify_wait=1.15,
        persp_delay_after_again=2.40,
        persp_poll=0.38,
        persp_verify_wait=0.85,
        play_retry_wait=0.75,
    ),
}


@dataclass
class WindowProfile:
    """单个窗口的个性配置（按窗口序号持久化）。"""

    alias: str = ""
    manual_alias: bool = False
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
    fg_click_hold_sec: float = 0.080

    # 刷牌速度档位：fast（极速，推荐）| standard（标准）
    speed_mode: str = "fast"

    # 识别参数
    match_threshold: float = 0.75
    perspective_threshold: float = 0.60
    monthly_threshold: float = 0.75
    work_height: int = 486

    # 视角控制
    perspective_wait_timeout: float = 38.0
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
    # 首选 pika-pokemon.com 极速分发站（不可达时自动回退国内镜像与 GitHub）
    custom_update_base_url: str = "https://pika-pokemon.com"

    # 默认手牌区（新窗口继承）
    default_hand_region: list[float] = field(default_factory=lambda: list(DEFAULT_HAND_REGION))
    default_hand_slots: int = 3

    # 策略
    enable_challenge: bool = False
    hotkey_stop: str = "F8"
    window_keywords: list[str] = field(default_factory=lambda: list(DEFAULT_WINDOW_KEYWORDS))

    # 多窗口配置槽位
    profiles: dict[str, WindowProfile] = field(default_factory=dict)

    def timing(self) -> SpeedTiming:
        return SPEED_PRESETS.get(self.speed_mode, SPEED_PRESETS["fast"])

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
            "speed_mode",
            "match_threshold",
            "perspective_threshold",
            "monthly_threshold",
            "work_height",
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
            "custom_update_base_url",
            "default_hand_slots",
            "enable_challenge",
            "hotkey_stop",
        ):
            if key in raw:
                if key == "custom_update_base_url" and not str(raw[key] or "").strip():
                    continue
                setattr(cfg, key, raw[key])

        if cfg.speed_mode not in SPEED_PRESETS:
            cfg.speed_mode = "fast"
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
