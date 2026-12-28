"""单窗口非阻塞有限状态机（WindowWorker v2.1）。

核心特性：
1. 全分辨率自适应：窗口尺寸变化时自动重标定尺度，640×360 到 4K 任意分辨率通吃。
2. 开局自动识别号主 ID：异步调用 Windows 原生中文 OCR 识别牌桌带帮会标青色号主名作为备注。
3. 被顶号/长时间无操作保护：超时自动保存现场截图 + 生成时间/局数记录报告 + 自动关闭异常窗口释放占用。
4. 早 5:00 月卡自动领取 + 后台穿透截屏 + 95ms 防吞帧点击 + 掩码视角识别与帧差复核。
"""

from __future__ import annotations

import datetime
import json
import random
import re
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Optional

from PIL import Image

from core.config import AppConfig, WindowProfile
from core.paths import records_dir
from core.vision import (
    Match,
    TemplateBank,
    clean_ocr_player_name,
    find_yellow_play_button,
    frame_center_mad,
    is_gold_monthly_button,
    is_grey_challenge_button,
    is_valid_again,
    is_valid_confirm,
    is_yellow_play_button,
    pick_hand_point,
    prepare_owner_id_ocr_image,
    prepare_owner_id_rgb_fallback,
    resize_rgb,
    rgb_to_gray,
)
from core.win32 import (
    GameWindow,
    capture_window_rgb,
    click_screen_foreground,
    click_window_background,
    close_game_window,
    resolve_window_geometry,
    screen_to_client,
    window_alive,
    window_minimized,
    windows_ocr_lines,
)


class State(str, Enum):
    IDLE = "待机"
    MONTHLY_DISMISS = "月卡收尾"
    AGAIN_VERIFY = "确认开局"
    POST_AGAIN_WAIT = "等待开局"
    WAIT_PERSPECTIVE = "切换视角"
    PERSP_VERIFY = "复核视角"
    WAIT_PLAY_ACTIVE = "等待出牌"


@dataclass
class WorkerSnapshot:
    hwnd: int
    slot_key: str
    alias: str
    title: str
    size_text: str
    enabled: bool
    running: bool
    state: str
    action: str
    rounds: int
    capture_method: str
    monthly_claimed_date: str
    idle_seconds: int = 0
    elapsed_seconds: int = 0
    rounds_per_hour: float = 0.0
    scores: dict[str, float] = field(default_factory=dict)
    last_error: str = ""


def _parse_hhmm(text: str, default: tuple[int, int]) -> int:
    try:
        parts = text.strip().split(":")
        return int(parts[0]) * 60 + int(parts[1])
    except Exception:
        return default[0] * 60 + default[1]


def is_in_monthly_rush_window(
    now_dt: Optional[datetime.datetime] = None,
    start_hhmm: str = "04:55",
    end_hhmm: str = "05:25",
) -> bool:
    dt = now_dt or datetime.datetime.now()
    cur = dt.hour * 60 + dt.minute
    s = _parse_hhmm(start_hhmm, (4, 55))
    e = _parse_hhmm(end_hhmm, (5, 25))
    if s <= e:
        return s <= cur <= e
    return cur >= s or cur <= e


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", name.strip())
    return cleaned[:24] or "窗口"


def _fmt_duration(seconds: float) -> str:
    total = max(0, int(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}小时{m}分{s}秒"
    if m > 0:
        return f"{m}分{s}秒"
    return f"{s}秒"


def write_stuck_record(
    *,
    rec_dir: Path,
    alias: str,
    window_title: str,
    size_text: str,
    rounds: int,
    elapsed_sec: float,
    timeout_minutes: int,
    closed_ok: bool,
    last_action: str = "",
    frame_rgb=None,
    now_dt: Optional[datetime.datetime] = None,
) -> tuple[Path, Optional[Path]]:
    """写入异常/顶号超时报告（TXT + JSON）并保存现场截图。"""
    rec_dir.mkdir(parents=True, exist_ok=True)
    dt = now_dt or datetime.datetime.now()
    ts_file = dt.strftime("%Y%m%d_%H%M%S")
    ts_human = dt.strftime("%Y-%m-%d %H:%M:%S")
    safe_alias = _safe_filename(alias)

    img_path: Optional[Path] = None
    if frame_rgb is not None:
        img_path = rec_dir / f"异常_{ts_file}_{safe_alias}_{rounds}局.png"
        try:
            Image.fromarray(frame_rgb, mode="RGB").save(img_path, format="PNG")
        except Exception:
            img_path = None

    reason = f"连续 {timeout_minutes} 分钟未检测到可操作界面（疑似被顶号 / 掉线 / 离开牌桌）"
    action_text = "已自动停止挂机并关闭该游戏窗口" if closed_ok else "已自动停止挂机（尝试关闭窗口，请复核）"

    txt_path = rec_dir / "异常记录.txt"
    entry_txt = (
        "========================================\n"
        f"发生时间: {ts_human}\n"
        f"窗口备注: {alias} ({size_text})\n"
        f"窗口标题: {window_title}\n"
        f"挂机时长: {_fmt_duration(elapsed_sec)}  |  完成局数: {rounds} 局\n"
        + (f"最后状态: {last_action}\n" if last_action else "")
        + f"异常原因: {reason}\n"
        f"现场截图: {img_path.name if img_path else '无（窗口可能已最小化或黑屏）'}\n"
        f"处理结果: {action_text}\n"
    )
    with open(txt_path, "a", encoding="utf-8") as f:
        f.write(entry_txt)

    json_path = rec_dir / "records.json"
    items: list[dict] = []
    if json_path.exists():
        try:
            raw = json.loads(json_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                items = raw
        except Exception:
            pass
    items.append(
        {
            "time": ts_human,
            "alias": alias,
            "title": window_title,
            "size": size_text,
            "rounds": int(rounds),
            "elapsed_sec": int(elapsed_sec),
            "timeout_minutes": int(timeout_minutes),
            "reason": reason,
            "screenshot": img_path.name if img_path else "",
            "window_closed": bool(closed_ok),
        }
    )
    try:
        json_path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass

    return txt_path, img_path


class WindowWorker:
    """负责单个逆水寒窗口的独立挂机状态机。"""

    def __init__(
        self,
        window: GameWindow,
        slot_key: str,
        cfg: AppConfig,
        profile: WindowProfile,
        bank: TemplateBank,
        fg_lock: threading.Lock,
        on_log: Callable[[str], None],
        on_profile_changed: Optional[Callable[[], None]] = None,
    ) -> None:
        self.window = window
        self.slot_key = slot_key
        self.cfg = cfg
        self.profile = profile
        self.bank = bank
        self.fg_lock = fg_lock
        self._raw_log = on_log
        self._on_profile_changed = on_profile_changed

        self.running = False
        self.state = State.IDLE
        self.action = "就绪"
        self.rounds = 0
        self.capture_method = "—"
        self.monthly_claimed_date = ""
        self.last_scores: dict[str, float] = {}
        self.last_error = ""

        # 状态机内部计时与计数器
        self._started_at = 0.0
        self._last_progress_at = 0.0
        self._state_until = 0.0
        self._state_deadline = 0.0
        self._tick_count = 0
        self._again_retries = 0
        self._persp_retry_used = False
        self._persp_before_frame = None
        self._persp_match: Optional[Match] = None
        self._play_wait_retries = 0
        self._monthly_dismiss_taps = 0
        self._scale_hint = 1.0
        self._last_known_size = (window.width, window.height)
        self._last_log_text = ""
        self._last_log_at = 0.0
        self._geo_sync_at = 0.0
        self._last_free_persp_at = 0.0

        # 号主 ID 自动 OCR 状态
        self._ocr_busy = False
        self._ocr_attempts = 0
        self._ocr_last_at = 0.0
        self._owner_id_detected = bool(profile.alias.strip())

    @property
    def display_name(self) -> str:
        return self.profile.alias.strip() or f"窗口{int(self.slot_key.split('_')[-1]) + 1}"

    def log(self, msg: str) -> None:
        now = time.monotonic()
        if msg == self._last_log_text and now - self._last_log_at < 5.0:
            return
        self._last_log_text = msg
        self._last_log_at = now
        self._raw_log(f"[{self.display_name}] {msg}")

    def snapshot(self) -> WorkerSnapshot:
        now = time.monotonic()
        idle_sec = int(max(0.0, now - self._last_progress_at)) if (self.running and self._last_progress_at > 0) else 0
        elapsed_sec = int(max(0.0, now - self._started_at)) if (self.running and self._started_at > 0) else 0
        rph = round(self.rounds * 3600.0 / elapsed_sec, 1) if (elapsed_sec >= 60 and self.rounds > 0) else 0.0
        return WorkerSnapshot(
            hwnd=self.window.hwnd,
            slot_key=self.slot_key,
            alias=self.display_name,
            title=self.window.title,
            size_text=f"{self.window.width}×{self.window.height}",
            enabled=self.profile.enabled,
            running=self.running,
            state=self.state.value if self.running else "已停止",
            action=self.action,
            rounds=self.rounds,
            capture_method=self.capture_method,
            monthly_claimed_date=self.monthly_claimed_date,
            idle_seconds=idle_sec,
            elapsed_seconds=elapsed_sec,
            rounds_per_hour=rph,
            scores=dict(self.last_scores),
            last_error=self.last_error,
        )

    def reset_state(self) -> None:
        now = time.monotonic()
        self.state = State.IDLE
        self.action = "就绪"
        self.last_error = ""
        self._started_at = now
        self._last_progress_at = now
        self._state_until = 0.0
        self._state_deadline = 0.0
        self._again_retries = 0
        self._persp_retry_used = False
        self._persp_before_frame = None
        self._persp_match = None
        self._play_wait_retries = 0
        self._monthly_dismiss_taps = 0
        self._ocr_attempts = 0

    def _mark_progress(self) -> None:
        self._last_progress_at = time.monotonic()

    def sync_geometry(self, force: bool = False) -> bool:
        now = time.monotonic()
        if not force and now - self._geo_sync_at < 2.0:
            return window_alive(self.window.hwnd)
        self._geo_sync_at = now
        if not window_alive(self.window.hwnd):
            self.last_error = "窗口已关闭"
            return False
        if window_minimized(self.window.hwnd):
            self.last_error = "窗口已最小化（后台挂机请勿最小化）"
            return False
        geo = resolve_window_geometry(self.window.hwnd)
        if not geo:
            return False
        render_hwnd, left, top, w, h = geo
        if (w, h) != self._last_known_size:
            self._last_known_size = (w, h)
            # 窗口大小发生改动，自动重置尺度缓存让多尺度立即适配新分辨率
            self._scale_hint = 1.0
        self.window.click_hwnd = render_hwnd
        self.window.left = left
        self.window.top = top
        self.window.width = w
        self.window.height = h
        self.last_error = ""
        return True

    def grab_work_frame(self):
        """截取客户区并缩放到工作尺寸。返回 (work_rgb, work_gray, full_rgb, full_w, full_h)。"""
        if not self.sync_geometry():
            return None
        rgb, method = capture_window_rgb(self.window, mode=self.cfg.capture_mode)
        if rgb is None:
            self.last_error = f"截屏失败({method})"
            return None
        self.capture_method = method
        full_h, full_w = rgb.shape[:2]
        # 无论窗口多小（如 640×360）还是多大（如 4K），统一缩放到合适工作高度
        target_h = min(max(240, int(self.cfg.work_height)), max(240, full_h))
        target_w = max(1, int(round(full_w * target_h / float(max(1, full_h)))))
        work_rgb = resize_rgb(rgb, target_w, target_h)
        work_gray = rgb_to_gray(work_rgb)
        return work_rgb, work_gray, rgb, full_w, full_h

    def grab_full_rgb(self):
        if not self.sync_geometry(force=True):
            return None
        rgb, method = capture_window_rgb(self.window, mode=self.cfg.capture_mode)
        if rgb is not None:
            self.capture_method = method
        return rgb

    def _work_to_full(self, wx: int, wy: int, work_w: int, work_h: int, full_w: int, full_h: int) -> tuple[int, int]:
        fx = int(round(wx * full_w / float(max(1, work_w))))
        fy = int(round(wy * full_h / float(max(1, work_h))))
        return fx, fy

    def click_work_point(
        self,
        wx: int,
        wy: int,
        work_w: int,
        work_h: int,
        full_w: int,
        full_h: int,
        label: str,
        *,
        hold_sec: Optional[float] = None,
        prefer_root: bool = False,
    ) -> None:
        fx, fy = self._work_to_full(wx, wy, work_w, work_h, full_w, full_h)
        sx = self.window.left + fx
        sy = self.window.top + fy

        if self.cfg.background_mode:
            hold = hold_sec if hold_sec is not None else self.cfg.bg_click_hold_sec
            hold = hold + random.uniform(0.0, 0.025)
            target = self.window.hwnd if prefer_root else (self.window.click_hwnd or self.window.hwnd)
            cx, cy = screen_to_client(target, sx, sy)
            if cx < 0 or cy < 0 or cx > full_w + 50 or cy > full_h + 50:
                cx, cy = fx, fy
            click_window_background(target, cx, cy, hold_sec=hold)
            self.log(f"后台点击 [{label}] ({cx},{cy}) hold={int(hold*1000)}ms")
        else:
            hold = hold_sec if hold_sec is not None else self.cfg.fg_click_hold_sec
            with self.fg_lock:
                click_screen_foreground(self.window.hwnd, sx, sy, hold_sec=hold)
            self.log(f"前台点击 [{label}] 屏幕({sx},{sy})")

    def click_match(
        self,
        m: Match,
        work_w: int,
        work_h: int,
        full_w: int,
        full_h: int,
        label: str,
        *,
        center_only: bool = True,
        hold_sec: Optional[float] = None,
        prefer_root: bool = False,
    ) -> None:
        if center_only:
            wx, wy = m.cx, m.cy
        else:
            pad_x = max(2, int(m.w * 0.18))
            pad_y = max(2, int(m.h * 0.18))
            wx = random.randint(m.x + pad_x, max(m.x + pad_x, m.x + m.w - pad_x))
            wy = random.randint(m.y + pad_y, max(m.y + pad_y, m.y + m.h - pad_y))
        self.click_work_point(
            wx, wy, work_w, work_h, full_w, full_h, label, hold_sec=hold_sec, prefer_root=prefer_root
        )

    def test_hand_click(self) -> tuple[bool, str]:
        got = self.grab_work_frame()
        if got is None:
            return False, self.last_error or "无法截取游戏窗口"
        work_rgb, _gray, _full, full_w, full_h = got
        wh, ww = work_rgb.shape[:2]
        bx, by, slot = pick_hand_point(ww, wh, self.profile.hand_region, self.profile.hand_slots)
        try:
            self.click_work_point(bx, by, ww, wh, full_w, full_h, f"测试手牌槽{slot + 1}")
        except Exception as exc:
            return False, f"点击失败: {exc}"
        fx, fy = self._work_to_full(bx, by, ww, wh, full_w, full_h)
        return True, f"已点击手牌槽 {slot + 1}（窗口坐标 {fx},{fy}，{'后台' if self.cfg.background_mode else '前台'}）"

    # ---- 开局自动识别号主 ID 做备注（异步，不阻塞挂机）----

    def _maybe_spawn_owner_ocr(self, full_rgb, force: bool = False) -> None:
        if self._ocr_busy:
            return
        if not force:
            if not self.cfg.auto_detect_player_id:
                return
            if self.profile.manual_alias or self._owner_id_detected:
                return
            if self._ocr_attempts >= 4:
                return
            if time.monotonic() - self._ocr_last_at < 8.0:
                return

        ocr_img = prepare_owner_id_ocr_image(full_rgb)
        fb_img = prepare_owner_id_rgb_fallback(full_rgb)
        if ocr_img is None and fb_img is None:
            return

        self._ocr_busy = True
        self._ocr_attempts += 1
        self._ocr_last_at = time.monotonic()

        def run_ocr() -> None:
            try:
                name = None
                err = ""
                if ocr_img is not None:
                    lines, err = windows_ocr_lines(ocr_img, timeout=8.0)
                    name = clean_ocr_player_name(lines) if not err else None
                if not name and not err and fb_img is not None:
                    lines2, err2 = windows_ocr_lines(fb_img, timeout=8.0)
                    if not err2:
                        name = clean_ocr_player_name(lines2)
                    else:
                        err = err2
                if name:
                    self.profile.alias = name
                    if force:
                        self.profile.manual_alias = False
                    self._owner_id_detected = True
                    self.log(f"已自动识别号主 ID 并设为备注: 「{name}」")
                    if self._on_profile_changed:
                        self._on_profile_changed()
                elif err:
                    self.log(f"自动识别号主 ID 跳过: {err}")
                elif force:
                    self.log("未能从当前画面识别到号主 ID（请在对局牌桌画面中点击识别）")
            finally:
                self._ocr_busy = False

        threading.Thread(target=run_ocr, name=f"ocr-{self.window.hwnd}", daemon=True).start()

    def detect_owner_id_now(self) -> tuple[bool, str]:
        """用户手动触发一次号主 ID 识别（同步返回结果给 UI）。"""
        rgb = self.grab_full_rgb()
        if rgb is None:
            return False, "无法截取当前游戏窗口，请确认窗口未最小化"
        ocr_img = prepare_owner_id_ocr_image(rgb)
        all_lines: list[str] = []
        if ocr_img is not None:
            lines, err = windows_ocr_lines(ocr_img, timeout=8.0)
            if err:
                return False, f"系统 OCR 调用失败: {err}"
            all_lines.extend(lines)
            name = clean_ocr_player_name(lines)
        else:
            name = None

        if not name:
            fb = prepare_owner_id_rgb_fallback(rgb)
            if fb is not None:
                lines2, err2 = windows_ocr_lines(fb, timeout=8.0)
                if err2:
                    return False, f"系统 OCR 调用失败: {err2}"
                all_lines.extend(lines2)
                name = clean_ocr_player_name(lines2)

        if not name:
            return False, f"系统 OCR 未提取到有效昵称（原始识别: {' / '.join(all_lines) or '空'}）"
        self.profile.alias = name
        self.profile.manual_alias = False
        self._owner_id_detected = True
        if self._on_profile_changed:
            self._on_profile_changed()
        self.log(f"手动识别号主 ID 成功: 「{name}」")
        return True, f"已将窗口备注更新为：「{name}」"

    # ---- 被顶号 / 长时间无响应自动记录与关窗 ----

    def _check_stuck_timeout(self, now: float, full_rgb=None) -> bool:
        """若超过设定分钟数无任何游戏操作进展，则截图记录、生成报告并关闭该异常窗口。返回 True 表示已触发停机。"""
        if not self.cfg.auto_close_stuck_window:
            return False
        mins = max(1, int(self.cfg.stuck_timeout_minutes))
        timeout_sec = mins * 60.0
        if self._last_progress_at <= 0 or (now - self._last_progress_at) < timeout_sec:
            return False

        elapsed = now - (self._started_at or now)
        snap_rgb = full_rgb if full_rgb is not None else self.grab_full_rgb()
        self.log(f"已连续 {mins} 分钟无进展（疑似被顶号/掉线），正在截图记录并关闭该窗口…")

        closed_ok = close_game_window(self.window.hwnd, force_terminate=True)
        txt_path, img_path = write_stuck_record(
            rec_dir=records_dir(),
            alias=self.display_name,
            window_title=self.window.title,
            size_text=f"{self.window.width}×{self.window.height}",
            rounds=self.rounds,
            elapsed_sec=elapsed,
            timeout_minutes=mins,
            closed_ok=closed_ok,
            last_action=f"{self.state.value} · {self.action}",
            frame_rgb=snap_rgb,
        )
        self.log(
            f"已记录至 {txt_path.name}"
            + (f"（截图: {img_path.name}）" if img_path else "")
            + f"，完成 {self.rounds} 局，"
            + ("窗口已关闭" if closed_ok else "窗口关闭已发送")
        )
        self.last_error = f"超时{mins}分已记录关窗({self.rounds}局)"
        self.action = "超时自动关闭"
        self.running = False
        return True

    # ---- 误点分享弹窗自愈检测 ----

    def _detect_share_popup(self, work_gray, ww: int, wh: int) -> tuple[Optional[tuple[int, int]], float, float]:
        """检测是否误进入了战绩「分享弹窗」（左下「角色信息/游戏图标」+ 右上菱形「✕」）。

        返回: (关闭叉工作图坐标 (wx, wy), bar_score, close_score)
        """
        if not self.bank.has_share_templates():
            return None, 0.0, 0.0
        bar_m, bar_sc, _ = self.bank.match_multiscale(
            work_gray, "share_bar", threshold=0.68, work_height=wh, hint=self._scale_hint, wide=False
        )
        close_m, close_sc, _ = self.bank.match_multiscale(
            work_gray, "share_close", threshold=0.70, work_height=wh, hint=self._scale_hint, wide=False
        )
        if bar_m is not None:
            if close_m is not None:
                return (close_m.cx, close_m.cy), bar_sc, close_sc
            # 已确认在分享界面但右上叉因背景光晕分数略低，点击固定相对坐标 (0.900, 0.106)
            return (int(ww * 0.900), int(wh * 0.106)), bar_sc, close_sc
        if close_m is not None and close_m.score >= 0.84:
            return (close_m.cx, close_m.cy), bar_sc, close_sc
        return None, bar_sc, close_sc

    # ---- 月卡检测逻辑 ----

    def _detect_monthly_card(self, work_rgb, work_gray, wh: int) -> tuple[Optional[Match], float, float]:
        if not self.cfg.auto_claim_monthly or not self.bank.has_monthly_templates():
            return None, 0.0, 0.0

        th = self.cfg.monthly_threshold
        claim, claim_sc, _ = self.bank.match_multiscale(
            work_gray, "monthly_claim", threshold=max(0.68, th - 0.04), work_height=wh, hint=self._scale_hint
        )
        title_sc = 0.0
        if claim is not None and is_gold_monthly_button(work_rgb, claim):
            title_m, title_sc, _ = self.bank.match_multiscale(
                work_gray, "monthly_title", threshold=0.64, work_height=wh, hint=self._scale_hint
            )
            in_rush = is_in_monthly_rush_window(
                start_hhmm=self.cfg.monthly_rush_start, end_hhmm=self.cfg.monthly_rush_end
            )
            if title_m is not None or (in_rush and claim.score >= 0.83):
                return claim, claim_sc, title_sc
        return None, claim_sc, title_sc

    # ---- 非阻塞核心 Tick ----

    def tick(self) -> None:
        now = time.monotonic()
        if now < self._state_until:
            return

        self._tick_count += 1
        got = self.grab_work_frame()
        if got is None:
            self.action = self.last_error or "等待窗口"
            # 窗口持续不可抓图也计入超时监控（避免假死一直占着）
            if self._check_stuck_timeout(now, full_rgb=None):
                return
            self._state_until = now + 2.0
            return

        work_rgb, work_gray, full_rgb, full_w, full_h = got
        wh, ww = work_rgb.shape[:2]
        scores: dict[str, float] = {}

        # ① 顶号/长时间无进展检测
        if self._check_stuck_timeout(now, full_rgb=full_rgb):
            return

        # ①.5 最高优先级检查：若误触弹出「战绩分享」弹窗，立刻点右上角 ✕ 关闭并恢复常规流程
        if self.bank.has_share_templates() and (self._tick_count % 2 == 1 or self.state == State.WAIT_PERSPECTIVE):
            share_xy, bar_sc, close_sc = self._detect_share_popup(work_gray, ww, wh)
            scores["share"] = max(bar_sc, close_sc)
            if share_xy is not None:
                self._mark_progress()
                self.log(
                    f"检测到「分享弹窗」(栏={bar_sc:.2f}, 叉={close_sc:.2f}) -> 点击右上角 ✕ 关闭"
                )
                self.action = "关闭分享弹窗"
                self.click_work_point(
                    share_xy[0], share_xy[1], ww, wh, full_w, full_h, "关闭分享弹窗", hold_sec=0.105
                )
                self.state = State.IDLE
                self._state_until = now + 1.1
                self.last_scores = scores
                return

        # ①.6 兜底检测「月卡领后奖励展示浮层」（中央 100纹玉 + 2万交子 + 仙鹤）：点屏幕左侧安全边缘关闭
        rush = is_in_monthly_rush_window(
            start_hhmm=self.cfg.monthly_rush_start, end_hhmm=self.cfg.monthly_rush_end
        )
        if (
            self.cfg.auto_claim_monthly
            and self.bank.has_monthly_reward_template()
            and (self.state == State.MONTHLY_DISMISS or rush or (self._tick_count % 3 == 0))
        ):
            rew_m, rew_sc, _ = self.bank.match_multiscale(
                work_gray, "monthly_reward", threshold=0.68, work_height=wh, hint=self._scale_hint, wide=False
            )
            scores["monthly_reward"] = rew_sc
            if rew_m is not None:
                self._mark_progress()
                self.log(f"检测到「月卡奖励浮层」(score={rew_sc:.2f}) -> 点击屏幕左侧边缘关闭")
                self.action = "点边缘关月卡浮层"
                self.click_work_point(
                    int(ww * 0.055), int(wh * 0.50), ww, wh, full_w, full_h, "月卡浮层边缘", hold_sec=0.10
                )
                self.monthly_claimed_date = datetime.date.today().isoformat()
                self._state_until = now + 1.2
                self.last_scores = scores
                return

        # ② 优先检查早 5 点「月卡嘉赠」弹窗
        should_check_monthly = (
            self.cfg.auto_claim_monthly
            and (self.state == State.MONTHLY_DISMISS or rush or (self._tick_count % 6 == 1))
        )
        if should_check_monthly:
            claim_m, claim_sc, title_sc = self._detect_monthly_card(work_rgb, work_gray, wh)
            scores["monthly"] = claim_sc
            if claim_m is not None:
                self._mark_progress()
                self.log(f"检测到「月卡嘉赠」(领取={claim_sc:.2f}, 标题={title_sc:.2f}) -> 自动领取")
                self.action = "领取小月卡"
                self.click_match(claim_m, ww, wh, full_w, full_h, "月卡领取", hold_sec=0.11)
                self.monthly_claimed_date = datetime.date.today().isoformat()
                self.state = State.MONTHLY_DISMISS
                self._monthly_dismiss_taps = 0
                # 等 2.2s 让「100纹玉+2万交子+仙鹤」动画播完，然后必点屏幕边缘关闭
                self._state_until = now + 2.2
                self._state_deadline = now + 14.0
                self.last_scores = scores
                return

        # ③ 开局/对局中异步尝试自动识别号主 ID 作为备注
        if self.state in (State.IDLE, State.WAIT_PERSPECTIVE):
            self._maybe_spawn_owner_ocr(full_rgb, force=False)

        # ④ 按当前状态分派
        if self.state == State.MONTHLY_DISMISS:
            self._handle_monthly_dismiss(work_rgb, work_gray, ww, wh, full_w, full_h, now, scores)
        elif self.state == State.AGAIN_VERIFY:
            self._handle_again_verify(work_rgb, work_gray, ww, wh, full_w, full_h, now, scores)
        elif self.state == State.POST_AGAIN_WAIT:
            self._handle_post_again_wait(work_rgb, work_gray, ww, wh, full_w, full_h, now, scores)
        elif self.state == State.WAIT_PERSPECTIVE:
            self._handle_wait_perspective(work_rgb, work_gray, ww, wh, full_w, full_h, now, scores)
        elif self.state == State.PERSP_VERIFY:
            self._handle_persp_verify(work_rgb, work_gray, ww, wh, full_w, full_h, now, scores)
        elif self.state == State.WAIT_PLAY_ACTIVE:
            self._handle_wait_play_active(work_rgb, work_gray, ww, wh, full_w, full_h, now, scores)
        else:
            self._handle_idle(work_rgb, work_gray, ww, wh, full_w, full_h, now, scores)

        self.last_scores = scores

    def _handle_monthly_dismiss(self, work_rgb, work_gray, ww, wh, full_w, full_h, now, scores) -> None:
        """领取月卡后，游戏会立刻切走「月卡标题」并弹出「100纹玉+2万交子+仙鹤」奖励浮层，
        必须等待动画播完后明确点击屏幕左侧/右侧安全边缘才能关闭回到牌局！
        """
        conf, conf_sc = self.bank.match_one(
            work_gray, "confirm", max(0.84, self.cfg.match_threshold + 0.04), wh, scale_mul=self._scale_hint
        )
        scores["confirm"] = conf_sc
        if conf is not None and is_valid_confirm(work_rgb, conf):
            self._mark_progress()
            self.click_match(conf, ww, wh, full_w, full_h, "月卡确认")
            self._state_until = now + 1.0
            return

        # 若已经回到结算/牌局界面，提前结束收尾
        again, _ = self._find_again(work_gray, ww, wh)
        if again is not None:
            self.log("月卡奖励已关闭，直接进入下一局")
            self._trigger_again(again, ww, wh, full_w, full_h, now)
            return

        # 至少点 2 次屏幕左右中段安全边缘（绝不碰下方手牌/分享或右上关闭），最多 3 次
        if self._monthly_dismiss_taps >= 2 and now >= self._state_deadline:
            self.log("月卡领取收尾完成，恢复心机牌挂机")
            self.state = State.IDLE
            self.action = "月卡已领取"
            return

        if self._monthly_dismiss_taps >= 3:
            self.log("月卡边缘收尾完成，恢复心机牌挂机")
            self.state = State.IDLE
            self.action = "月卡已领取"
            return

        self._monthly_dismiss_taps += 1
        self._mark_progress()
        # 奇数次点左侧安全边缘 (0.055, 0.50)，偶数次点右侧安全边缘 (0.945, 0.50)
        ex = int(ww * (0.055 if self._monthly_dismiss_taps % 2 == 1 else 0.945))
        ey = int(wh * 0.50)
        self.log(f"月卡领后点击屏幕边缘关闭奖励浮层 ({self._monthly_dismiss_taps}/3)")
        self.action = f"边缘关浮层({self._monthly_dismiss_taps}/3)"
        self.click_work_point(ex, ey, ww, wh, full_w, full_h, "月卡边缘关闭", hold_sec=0.10)
        # 点完 2 次后若无奖励浮层即可快速回到常规循环
        if self._monthly_dismiss_taps >= 2:
            self.state = State.IDLE
            self._state_until = now + 0.9
        else:
            self._state_until = now + 1.35

    def _find_again(self, work_gray, ww: int, wh: int) -> tuple[Optional[Match], float]:
        th = max(0.68, self.cfg.match_threshold - 0.04)
        m, sc = self.bank.match_one(work_gray, "again", th, wh, scale_mul=self._scale_hint)
        if m is not None and is_valid_again(ww, wh, m, self.cfg.match_threshold):
            return m, sc
        # 每 3 拍或分数接近时使用宽域多尺度搜索，自动适配任意非标准窗口尺寸
        if sc >= 0.42 or (self._tick_count % 3 == 0):
            wide = (self._tick_count % 6 == 0)
            m2, sc2, best_mul = self.bank.match_multiscale(
                work_gray, "again", th, wh, hint=self._scale_hint, wide=wide
            )
            if m2 is not None and is_valid_again(ww, wh, m2, self.cfg.match_threshold):
                self._scale_hint = best_mul
                return m2, sc2
            sc = max(sc, sc2)
        return None, sc

    def _trigger_again(self, again: Match, ww: int, wh: int, full_w: int, full_h: int, now: float) -> None:
        t = self.cfg.timing()
        self._mark_progress()
        self.log(f"识别到结算「再来一局」(score={again.score:.2f}) -> 点击并快速复核")
        self.action = "点击再来一局"
        self.click_match(again, ww, wh, full_w, full_h, "再来一局", hold_sec=max(0.095, self.cfg.bg_click_hold_sec))
        self.rounds += 1
        self._again_retries = 0
        self._persp_retry_used = False
        self.state = State.AGAIN_VERIFY
        self._state_until = now + t.again_verify_wait

    def _handle_again_verify(self, work_rgb, work_gray, ww, wh, full_w, full_h, now, scores) -> None:
        t = self.cfg.timing()
        again, again_sc = self._find_again(work_gray, ww, wh)
        scores["again"] = again_sc
        if again is not None:
            if self._again_retries < 4:
                self._again_retries += 1
                self._mark_progress()
                prefer_root = (self._again_retries % 2 == 1) and (self.window.click_hwnd != self.window.hwnd)
                hold = min(0.14, self.cfg.bg_click_hold_sec + 0.015 * self._again_retries)
                self.log(f"「再来一局」仍在界面，第 {self._again_retries} 次补点 (score={again_sc:.2f})")
                self.action = f"补点再来一局({self._again_retries})"
                self.click_match(
                    again, ww, wh, full_w, full_h, "再来一局补点", hold_sec=hold, prefer_root=prefer_root
                )
                self._state_until = now + max(0.85, t.again_verify_wait)
                return
            self.log("「再来一局」补点达到上限，转入常规检测")
            self.state = State.IDLE
            return

        delay = max(0.5, float(t.persp_delay_after_again))
        self._mark_progress()
        self.log(f"已进入新局，{delay:.1f}s 后立即巡检「视角」")
        self.state = State.POST_AGAIN_WAIT
        self.action = f"准备切视角"
        self._state_deadline = now + delay
        self._state_until = now + min(0.4, delay)

    def _handle_post_again_wait(self, work_rgb, work_gray, ww, wh, full_w, full_h, now, scores) -> None:
        conf, conf_sc = self.bank.match_one(
            work_gray, "confirm", max(0.86, self.cfg.match_threshold + 0.06), wh, scale_mul=self._scale_hint
        )
        scores["confirm"] = conf_sc
        if conf is not None and is_valid_confirm(work_rgb, conf):
            self._mark_progress()
            self.log("开局等待期间出现「确认」-> 点击")
            self.click_match(conf, ww, wh, full_w, full_h, "确认")
            self._state_until = now + 0.6
            return

        if now >= self._state_deadline:
            self.state = State.WAIT_PERSPECTIVE
            self.action = "寻找视角按钮"
            self._state_deadline = now + float(self.cfg.perspective_wait_timeout)
            self._persp_retry_used = False
        else:
            rem = max(0.0, self._state_deadline - now)
            self.action = f"缓冲 {rem:.1f}s"
            self._state_until = now + min(0.3, rem)

    def _handle_wait_perspective(self, work_rgb, work_gray, ww, wh, full_w, full_h, now, scores) -> None:
        t = self.cfg.timing()
        again, again_sc = self._find_again(work_gray, ww, wh)
        scores["again"] = again_sc
        if again is not None:
            self._trigger_again(again, ww, wh, full_w, full_h, now)
            return

        th = float(self.cfg.perspective_threshold)
        persp, persp_sc, best_mul = self.bank.match_multiscale(
            work_gray, "perspective", th, wh, hint=self._scale_hint, wide=(self._tick_count % 3 == 0)
        )
        scores["perspective"] = persp_sc
        if persp is not None:
            self._scale_hint = best_mul
            self._mark_progress()
            self._persp_before_frame = work_rgb.copy()
            self._persp_match = persp
            hold = max(0.10, self.cfg.bg_click_hold_sec + 0.01)
            self.log(f"识别到「视角」(score={persp_sc:.2f}) -> 立刻切换")
            self.action = "点击切换视角"
            self.click_match(persp, ww, wh, full_w, full_h, "视角", hold_sec=hold)
            self.state = State.PERSP_VERIFY
            self._state_until = now + t.persp_verify_wait
            return

        if now >= self._state_deadline:
            self.log(f"等待「视角」超时（最高分={persp_sc:.2f}），进入常规出牌")
            self.state = State.IDLE
            self.action = "等待操作"
            return

        self.action = f"寻找视角({persp_sc:.2f})"
        self._state_until = now + t.persp_poll

    def _handle_persp_verify(self, work_rgb, work_gray, ww, wh, full_w, full_h, now, scores) -> None:
        mad = frame_center_mad(self._persp_before_frame, work_rgb) if self._persp_before_frame is not None else 99.0
        self._persp_before_frame = None

        if mad >= 8.5 or self._persp_retry_used or self._persp_match is None:
            self._mark_progress()
            self.log(f"视角切换已确认 (画面变化={mad:.1f})，本局锁定视角")
            self._persp_match = None
            self.state = State.IDLE
            self.action = "已切视角"
            return

        self._persp_retry_used = True
        self._mark_progress()
        prefer_root = self.window.click_hwnd != self.window.hwnd
        self.log(f"视角点击疑似被后台吞帧 (画面变化={mad:.1f}) -> 补点 1 次")
        self.action = "补点视角(1/1)"
        self.click_match(
            self._persp_match, ww, wh, full_w, full_h, "视角补点", hold_sec=0.13, prefer_root=prefer_root
        )
        self._persp_match = None
        self.state = State.IDLE
        self._state_until = now + 0.8

    def _handle_wait_play_active(self, work_rgb, work_gray, ww, wh, full_w, full_h, now, scores) -> None:
        again, again_sc = self._find_again(work_gray, ww, wh)
        scores["again"] = again_sc
        if again is not None:
            self._trigger_again(again, ww, wh, full_w, full_h, now)
            return

        play_m, play_sc, best_mul = self.bank.match_multiscale(
            work_gray, "play", self.cfg.match_threshold, wh, hint=self._scale_hint, wide=False
        )
        scores["play"] = play_sc
        if play_m is not None:
            self._scale_hint = best_mul
        yellow = (
            play_m
            if (play_m is not None and is_yellow_play_button(work_rgb, play_m))
            else find_yellow_play_button(work_rgb, wh)
        )

        if yellow is not None and is_yellow_play_button(work_rgb, yellow):
            t = self.cfg.timing()
            self._mark_progress()
            self.log("确认金黄色「出牌」亮起 -> 点击出牌")
            self.action = "出牌"
            self.click_match(yellow, ww, wh, full_w, full_h, "出牌")
            self.state = State.IDLE
            self._play_wait_retries = 0
            self._state_until = now + random.uniform(t.after_click_min, t.after_click_max)
            return

        if self._play_wait_retries < 2:
            t = self.cfg.timing()
            self._play_wait_retries += 1
            self.action = "等待出牌亮起"
            self._state_until = now + t.play_retry_wait
            return

        self.log("选牌后未见金色「出牌」，回到扫描（不点质疑）")
        self._play_wait_retries = 0
        self.state = State.IDLE

    def _handle_idle(self, work_rgb, work_gray, ww, wh, full_w, full_h, now, scores) -> None:
        # 1. 优先结算「再来一局」
        again, again_sc = self._find_again(work_gray, ww, wh)
        scores["again"] = again_sc
        if again is not None:
            self._trigger_again(again, ww, wh, full_w, full_h, now)
            return

        # 2. 检查是否轮到我方出牌（每 4 拍做一次宽域多尺度，确保任意窗口分辨率均可标定）
        th = self.cfg.match_threshold
        do_wide = (self._tick_count % 4 == 1)
        play_m, play_sc, play_mul = self.bank.match_multiscale(
            work_gray, "play", th, wh, hint=self._scale_hint, wide=do_wide
        )
        ch_m, ch_sc, ch_mul = self.bank.match_multiscale(
            work_gray, "challenge", th, wh, hint=self._scale_hint, wide=do_wide
        )
        fo_m, fo_sc = self.bank.match_one(work_gray, "force_open", th, wh, scale_mul=self._scale_hint)
        scores["play"] = play_sc
        scores["challenge"] = ch_sc
        scores["force_open"] = fo_sc

        if play_m is not None:
            self._scale_hint = play_mul
        elif ch_m is not None:
            self._scale_hint = ch_mul

        yellow = (
            play_m
            if (play_m is not None and is_yellow_play_button(work_rgb, play_m))
            else find_yellow_play_button(work_rgb, wh)
        )
        if play_m is not None and not is_yellow_play_button(work_rgb, play_m) and is_grey_challenge_button(work_rgb, play_m):
            if ch_m is None:
                ch_m = Match("challenge", play_m.x, play_m.y, play_m.w, play_m.h, play_m.score)
            play_m = None

        # 重要：结算界面右下角有金黄色奖励方块和再来一局，纯色块 yellow 不能单独触发选牌，
        # 必须由「出牌 / 质疑 / 强开」模板命中（或 yellow 配合 play 模板分 >= 0.56 且再来一局分 < 0.45）才确认在对局操作阶段！
        yellow_confirmed = (yellow is not None) and (play_sc >= 0.56) and (again_sc < 0.45)
        in_action = any((play_m, ch_m, fo_m)) or yellow_confirmed

        # 3. 确认弹窗
        conf_m, conf_sc = self.bank.match_one(
            work_gray, "confirm", max(0.86, th + 0.06), wh, scale_mul=self._scale_hint
        )
        scores["confirm"] = conf_sc
        if conf_m is not None and not in_action and is_valid_confirm(work_rgb, conf_m, yellow_play=yellow):
            self._mark_progress()
            self.log(f"识别到「确认」弹窗 (score={conf_sc:.2f}) -> 点击")
            self.action = "点击确认"
            self.click_match(conf_m, ww, wh, full_w, full_h, "确认")
            self._state_until = now + 0.7
            return

        if not in_action:
            if not self.cfg.perspective_only_after_again and (now - self._last_free_persp_at >= 25.0):
                persp, persp_sc, p_mul = self.bank.match_multiscale(
                    work_gray, "perspective", self.cfg.perspective_threshold, wh, hint=self._scale_hint, wide=False
                )
                scores["perspective"] = persp_sc
                if persp is not None:
                    self._scale_hint = p_mul
                    self._last_free_persp_at = now
                    self._mark_progress()
                    self.log(f"自由视角模式识别到「视角」(score={persp_sc:.2f}) -> 点击")
                    self.action = "切换视角"
                    self.click_match(persp, ww, wh, full_w, full_h, "视角", hold_sec=max(0.105, self.cfg.bg_click_hold_sec))
                    self._state_until = now + 1.0
                    return
            self.action = "等待回合"
            return

        # 4. 操作阶段：强制「先选手牌 -> 快速等出牌亮起 -> 点金色出牌」
        t = self.cfg.timing()
        self._mark_progress()
        avoid = [m for m in (yellow, play_m, ch_m, fo_m) if m is not None]
        bx, by, slot = pick_hand_point(
            ww, wh, self.profile.hand_region, self.profile.hand_slots, avoid=avoid
        )
        self.log(f"轮到操作 -> ① 选手牌槽 {slot + 1}/{self.profile.hand_slots}")
        self.action = f"选牌槽{slot + 1}"
        self.click_work_point(bx, by, ww, wh, full_w, full_h, f"手牌槽{slot + 1}")
        self.state = State.WAIT_PLAY_ACTIVE
        self._play_wait_retries = 0
        self._state_until = now + random.uniform(t.post_select_min, t.post_select_max)
