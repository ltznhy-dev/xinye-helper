"""零 OpenCV 全分辨率自适应视觉引擎（仅依赖 numpy + Pillow）。

核心升级（v2.1）：
1. 按每个模板的真实采集基准高度换算比例（原游戏模板基准 821p，月卡/新截模板基准 1080p），
   彻底解决「必须拉到 800 宽窗口才能识别」的问题，从 640×360 到 4K 任意分辨率均可精准匹配！
2. 宽域多尺度自动标定（0.58x ~ 1.60x）：即使玩家把窗口拉成非常规比例，首次命中后自动记住该窗口最佳比例。
3. 带掩码 ZNCC（视角.png 自动剥离蓝棋盘背景）+ 固定 ROI 区域加速。
4. 号主 ID 牌桌顶栏裁剪与青绿文字增强（配合 Windows 原生中文 OCR 零依赖自动提取号主名）。
"""

from __future__ import annotations

import json
import math
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PIL import Image

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore[assignment]


LogFn = Callable[[str], None]

# 各内置模板的真实基准窗口高度（原游戏模板采自 1460×821，月卡模板归一化为 1080p）
DEFAULT_TEMPLATE_BASELINES: dict[str, float] = {
    "again": 821.0,
    "perspective": 821.0,
    "play": 821.0,
    "challenge": 821.0,
    "force_open": 821.0,
    "confirm": 821.0,
    "your_turn": 821.0,
    "monthly_title": 1080.0,
    "monthly_claim": 1080.0,
    "monthly_reward": 1080.0,
    "share_close": 1080.0,
    "share_bar": 1080.0,
}

# 宽域多尺度兜底档位（覆盖非 16:9 拉伸窗口与系统不同 UI 缩放档位）
WIDE_SCALE_MULTIPLIERS: tuple[float, ...] = (1.0, 0.90, 1.11, 0.80, 1.25, 0.70, 1.42, 0.58, 1.60)
FAST_SCALE_MULTIPLIERS: tuple[float, ...] = (1.0, 0.91, 1.10, 0.82, 1.22)

# 常见侠友 / NPC 名称黑名单，防止把对面的侠友名误当成号主 ID
KNOWN_NPC_NAMES = {
    "方承意", "无情", "叶问舟", "叶雪青", "燕无归", "花将离",
    "冷血", "铁手", "追命", "姬蜜儿", "阮归真", "李师师",
    "顾惜朝", "戚少商", "息红泪", "赫连春水", "柳沧海", "杨未雪",
}


@dataclass
class Match:
    name: str
    x: int
    y: int
    w: int
    h: int
    score: float

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2


TEMPLATE_ROIS: dict[str, tuple[float, float, float, float]] = {
    "again": (0.20, 0.50, 0.99, 0.99),
    "perspective": (0.50, 0.02, 1.00, 0.99),
    "play": (0.42, 0.45, 1.00, 1.00),
    "challenge": (0.42, 0.45, 1.00, 1.00),
    "force_open": (0.42, 0.45, 1.00, 1.00),
    "confirm": (0.16, 0.28, 0.86, 0.88),
    "your_turn": (0.18, 0.08, 0.82, 0.86),
    "monthly_title": (0.08, 0.10, 0.46, 0.38),
    "monthly_claim": (0.60, 0.76, 0.99, 0.99),
    "monthly_reward": (0.35, 0.32, 0.65, 0.58),
    "share_close": (0.82, 0.03, 0.98, 0.22),
    "share_bar": (0.04, 0.86, 0.36, 0.99),
}

TEMPLATE_ALIASES: dict[str, tuple[str, ...]] = {
    "again": ("再来一局", "again"),
    "perspective": ("视角", "perspective"),
    "play": ("出牌", "play"),
    "challenge": ("质疑", "challenge"),
    "force_open": ("强开", "force_open"),
    "confirm": ("确认", "confirm"),
    "your_turn": ("轮到你了", "your_turn"),
    "monthly_title": ("月卡标题", "monthly_title"),
    "monthly_claim": ("月卡领取", "monthly_claim"),
    "monthly_reward": ("月卡奖励", "monthly_reward"),
    "share_close": ("分享关闭", "share_close"),
    "share_bar": ("分享界面", "share_bar"),
}


def _next_fft_size(n: int) -> int:
    if n <= 16:
        return 16
    p = 1 << (n - 1).bit_length()
    cand = p
    for factor in (3, 5, 9, 15):
        v = factor
        while v < n:
            v <<= 1
        if v < cand:
            cand = v
    return cand


def rgb_to_gray(rgb: "np.ndarray") -> "np.ndarray":
    return (
        0.299 * rgb[:, :, 0].astype(np.float64)
        + 0.587 * rgb[:, :, 1].astype(np.float64)
        + 0.114 * rgb[:, :, 2].astype(np.float64)
    )


def rgb_to_hsv_cv(rgb: "np.ndarray") -> tuple["np.ndarray", "np.ndarray", "np.ndarray"]:
    """纯 NumPy RGB -> OpenCV 标度 HSV：H∈[0,180), S∈[0,255], V∈[0,255]。"""
    f = rgb.astype(np.float32)
    r, g, b = f[:, :, 0], f[:, :, 1], f[:, :, 2]
    cmax = np.maximum(np.maximum(r, g), b)
    cmin = np.minimum(np.minimum(r, g), b)
    delta = cmax - cmin

    h = np.zeros_like(cmax)
    nz = delta > 1e-5
    r_m = nz & (cmax == r)
    g_m = nz & (cmax == g) & (~r_m)
    b_m = nz & (~r_m) & (~g_m)

    h[r_m] = 30.0 * (((g[r_m] - b[r_m]) / delta[r_m]) % 6.0)
    h[g_m] = 30.0 * (((b[g_m] - r[g_m]) / delta[g_m]) + 2.0)
    h[b_m] = 30.0 * (((r[b_m] - g[b_m]) / delta[b_m]) + 4.0)
    h = np.mod(h, 180.0)

    s = np.where(cmax > 1e-5, (delta / np.where(cmax > 1e-5, cmax, 1.0)) * 255.0, 0.0)
    v = cmax
    return h, s, v


def resize_rgb(rgb: "np.ndarray", target_w: int, target_h: int) -> "np.ndarray":
    h, w = rgb.shape[:2]
    if w == target_w and h == target_h:
        return rgb
    im = Image.fromarray(rgb, mode="RGB")
    resampling = Image.Resampling.BILINEAR if target_w < w else Image.Resampling.BICUBIC
    out = im.resize((max(1, target_w), max(1, target_h)), resampling)
    return np.asarray(out, dtype=np.uint8)


def _box_sum(arr: "np.ndarray", h: int, w: int) -> "np.ndarray":
    H, W = arr.shape
    sat = np.zeros((H + 1, W + 1), dtype=np.float64)
    np.cumsum(arr, axis=0, out=sat[1:, 1:])
    np.cumsum(sat[1:, 1:], axis=1, out=sat[1:, 1:])
    return sat[h:, w:] - sat[:-h, w:] - sat[h:, :-w] + sat[:-h, :-w]


def _fft_correlate_valid(img: "np.ndarray", kernel: "np.ndarray") -> "np.ndarray":
    H, W = img.shape
    h, w = kernel.shape
    fh = _next_fft_size(H + h - 1)
    fw = _next_fft_size(W + w - 1)
    k_rev = kernel[::-1, ::-1]
    fi = np.fft.rfft2(img, s=(fh, fw))
    fk = np.fft.rfft2(k_rev, s=(fh, fw))
    conv = np.fft.irfft2(fi * fk, s=(fh, fw))
    return conv[h - 1 : H, w - 1 : W]


def match_template_zncc(
    search_gray: "np.ndarray",
    tpl_gray: "np.ndarray",
    threshold: float,
    name: str,
    offset: tuple[int, int] = (0, 0),
) -> tuple[Optional[Match], float]:
    H, W = search_gray.shape
    h, w = tpl_gray.shape
    if H < h or W < w or h < 3 or w < 3:
        return None, 0.0

    t_zm = tpl_gray - float(tpl_gray.mean())
    t_ss = float(np.sum(t_zm * t_zm))
    if t_ss < 1e-6:
        return None, 0.0

    num = _fft_correlate_valid(search_gray, t_zm)
    s1 = _box_sum(search_gray, h, w)
    s2 = _box_sum(search_gray * search_gray, h, w)
    var_i = np.maximum(s2 - (s1 * s1) / float(h * w), 0.0)
    denom = np.sqrt(var_i * t_ss)

    valid = denom > 1e-4
    scores = np.zeros_like(num)
    scores[valid] = num[valid] / denom[valid]

    flat_idx = int(np.argmax(scores))
    my, mx = divmod(flat_idx, scores.shape[1])
    score = float(np.clip(scores[my, mx], -1.0, 1.0))
    if score < threshold:
        return None, score
    return Match(name, int(mx + offset[0]), int(my + offset[1]), w, h, score), score


def match_template_masked(
    search_gray: "np.ndarray",
    tpl_gray: "np.ndarray",
    mask: "np.ndarray",
    threshold: float,
    name: str,
    offset: tuple[int, int] = (0, 0),
) -> tuple[Optional[Match], float]:
    H, W = search_gray.shape
    h, w = tpl_gray.shape
    if H < h or W < w or h < 3 or w < 3:
        return None, 0.0

    m_sum = float(np.sum(mask))
    if m_sum < 12.0:
        return match_template_zncc(search_gray, tpl_gray, threshold, name, offset)

    t_mean = float(np.sum(mask * tpl_gray)) / m_sum
    t_m = mask * (tpl_gray - t_mean)
    t_ss = float(np.sum(t_m * t_m))
    if t_ss < 1e-6:
        return None, 0.0

    fh = _next_fft_size(H + h - 1)
    fw = _next_fft_size(W + w - 1)

    fi = np.fft.rfft2(search_gray, s=(fh, fw))
    fi2 = np.fft.rfft2(search_gray * search_gray, s=(fh, fw))
    ft = np.fft.rfft2(t_m[::-1, ::-1], s=(fh, fw))
    fm = np.fft.rfft2(mask[::-1, ::-1], s=(fh, fw))

    num = np.fft.irfft2(fi * ft, s=(fh, fw))[h - 1 : H, w - 1 : W]
    s1 = np.fft.irfft2(fi * fm, s=(fh, fw))[h - 1 : H, w - 1 : W]
    s2 = np.fft.irfft2(fi2 * fm, s=(fh, fw))[h - 1 : H, w - 1 : W]

    var_i = np.maximum(s2 - (s1 * s1) / m_sum, 0.0)
    denom = np.sqrt(var_i * t_ss)

    valid = denom > 1e-4
    scores = np.zeros_like(num)
    scores[valid] = num[valid] / denom[valid]

    flat_idx = int(np.argmax(scores))
    my, mx = divmod(flat_idx, scores.shape[1])
    score = float(np.clip(scores[my, mx], -1.0, 1.0))
    if score < threshold:
        return None, score
    return Match(name, int(mx + offset[0]), int(my + offset[1]), w, h, score), score


def build_perspective_mask(rgb: "np.ndarray") -> "np.ndarray":
    r = rgb[:, :, 0].astype(np.float32)
    g = rgb[:, :, 1].astype(np.float32)
    b = rgb[:, :, 2].astype(np.float32)
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    sat = np.where(mx > 1.0, (mx - mn) / np.where(mx > 1.0, mx, 1.0), 0.0)
    core = ~((b - r > 28.0) & (sat > 0.35))
    return _binary_dilate(core, radius=2).astype(np.float64)


def _binary_dilate(mask: "np.ndarray", radius: int = 2) -> "np.ndarray":
    h, w = mask.shape
    pad = np.pad(mask.astype(np.uint8), radius, mode="constant", constant_values=0)
    out = np.zeros((h, w), dtype=np.uint8)
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx * dx + dy * dy <= radius * radius + 1:
                y0 = radius + dy
                x0 = radius + dx
                out |= pad[y0 : y0 + h, x0 : x0 + w]
    return out.astype(bool)


def _binary_erode_3x3(mask: "np.ndarray") -> "np.ndarray":
    h, w = mask.shape
    if h < 3 or w < 3:
        return mask
    pad = np.pad(mask.astype(np.uint8), 1, mode="constant", constant_values=0)
    acc = (
        pad[0:h, 0:w] + pad[0:h, 1 : w + 1] + pad[0:h, 2 : w + 2]
        + pad[1 : h + 1, 0:w] + pad[1 : h + 1, 1 : w + 1] + pad[1 : h + 1, 2 : w + 2]
        + pad[2 : h + 2, 0:w] + pad[2 : h + 2, 1 : w + 1] + pad[2 : h + 2, 2 : w + 2]
    )
    return acc >= 7


def _center_roi_rgb(rgb: "np.ndarray", m: Match, frac: float = 0.38) -> "np.ndarray":
    rw = max(4, int(m.w * frac))
    rh = max(4, int(m.h * frac))
    x0 = max(0, m.cx - rw // 2)
    y0 = max(0, m.cy - rh // 2)
    x1 = min(rgb.shape[1], x0 + rw)
    y1 = min(rgb.shape[0], y0 + rh)
    return rgb[y0:y1, x0:x1]


def button_hsv_means(rgb: "np.ndarray", m: Match) -> tuple[float, float, float]:
    roi = _center_roi_rgb(rgb, m)
    if roi.size < 12:
        return 0.0, 0.0, 0.0
    h, s, v = rgb_to_hsv_cv(roi)
    return float(h.mean()), float(s.mean()), float(v.mean())


def is_yellow_play_button(rgb: "np.ndarray", m: Match, log: Optional[LogFn] = None) -> bool:
    mh, ms, mv = button_hsv_means(rgb, m)
    ok = 8.0 <= mh <= 52.0 and ms >= 55.0 and mv >= 90.0
    if log:
        log(f"出牌中心色 H={mh:.0f} S={ms:.0f} V={mv:.0f} -> {'黄色' if ok else '非黄色'}")
    return ok


def is_grey_challenge_button(rgb: "np.ndarray", m: Match) -> bool:
    _mh, ms, mv = button_hsv_means(rgb, m)
    return ms < 55.0 and mv >= 70.0


def is_gold_monthly_button(rgb: "np.ndarray", m: Match) -> bool:
    roi = _center_roi_rgb(rgb, m, frac=0.65)
    if roi.size < 12:
        return False
    h, s, v = rgb_to_hsv_cv(roi)
    bright = v > 120.0
    if float(bright.mean()) < 0.45:
        return False
    mh = float(h[bright].mean())
    ms = float(s[bright].mean())
    mv = float(v[bright].mean())
    return 12.0 <= mh <= 48.0 and ms >= 28.0 and mv >= 150.0


def find_yellow_play_button(rgb: "np.ndarray", work_height: int = 486) -> Optional[Match]:
    """零 OpenCV 定位右下角金黄色「出牌」圆钮质心（自适应任意工作图尺寸）。"""
    H, W = rgb.shape[:2]
    x_off, y_off = int(W * 0.45), int(H * 0.50)
    roi = rgb[y_off:H, x_off:W]
    if roi.size < 100:
        return None

    h, s, v = rgb_to_hsv_cv(roi)
    mask = (h >= 8.0) & (h <= 52.0) & (s >= 70.0) & (v >= 100.0)
    mask = _binary_erode_3x3(mask)
    if not mask.any():
        return None

    ds = mask[::2, ::2]
    dh, dw = ds.shape
    visited = np.zeros((dh, dw), dtype=np.bool_)
    ys_all, xs_all = np.nonzero(ds)
    # 面积下限按画面面积动态缩放，无论小窗还是大窗都能准确捕获
    min_ds_area = max(12, int((work_height / 486.0) ** 2 * 22))

    best: Optional[Match] = None
    best_area = 0

    for sy, sx in zip(ys_all.tolist(), xs_all.tolist()):
        if visited[sy, sx]:
            continue
        stack = [(sy, sx)]
        visited[sy, sx] = True
        pts_y: list[int] = []
        pts_x: list[int] = []
        while stack:
            cy, cx = stack.pop()
            pts_y.append(cy)
            pts_x.append(cx)
            if cy > 0 and ds[cy - 1, cx] and not visited[cy - 1, cx]:
                visited[cy - 1, cx] = True
                stack.append((cy - 1, cx))
            if cy + 1 < dh and ds[cy + 1, cx] and not visited[cy + 1, cx]:
                visited[cy + 1, cx] = True
                stack.append((cy + 1, cx))
            if cx > 0 and ds[cy, cx - 1] and not visited[cy, cx - 1]:
                visited[cy, cx - 1] = True
                stack.append((cy, cx - 1))
            if cx + 1 < dw and ds[cy, cx + 1] and not visited[cy, cx + 1]:
                visited[cy, cx + 1] = True
                stack.append((cy, cx + 1))

        area = len(pts_x)
        if area < min_ds_area or area <= best_area:
            continue
        x0, x1 = min(pts_x) * 2, max(pts_x) * 2 + 2
        y0, y1 = min(pts_y) * 2, max(pts_y) * 2 + 2
        bw, bh = max(1, x1 - x0), max(1, y1 - y0)
        ratio = bw / float(bh)
        if ratio < 0.55 or ratio > 1.55:
            continue
        cx_full = x_off + (x0 + x1) / 2.0
        if cx_full < W * 0.55:
            continue
        best_area = area
        mx = int(sum(pts_x) * 2 / area)
        my = int(sum(pts_y) * 2 / area)
        side = max(10, min(bw, bh) // 3)
        best = Match(
            "play",
            x_off + mx - side // 2,
            y_off + my - side // 2,
            side,
            side,
            min(1.0, (area * 4) / 2500.0),
        )

    if best and is_yellow_play_button(rgb, best):
        return best
    return None


# ---- 号主 ID 裁剪增强与解析 ----

def prepare_owner_id_ocr_image(full_rgb: "np.ndarray") -> Optional[Image.Image]:
    """从牌桌正中偏上裁剪「帮会标 + 青绿色号主名」区域，生成平滑抗锯齿白底黑字大图供 Windows OCR 识别。"""
    if full_rgb is None or full_rgb.size == 0:
        return None
    H, W = full_rgb.shape[:2]
    x0, x1 = int(W * 0.35), int(W * 0.65)
    y0, y1 = int(H * 0.28), int(H * 0.58)
    crop = full_rgb[y0:y1, x0:x1]
    if crop.size < 100:
        return None

    h, s, v = rgb_to_hsv_cv(crop)
    r = crop[:, :, 0].astype(np.float32)
    g = crop[:, :, 1].astype(np.float32)
    b = crop[:, :, 2].astype(np.float32)
    is_cyan_text = (
        ((h >= 42.0) & (h <= 115.0) & (s >= 35.0) & (v >= 115.0))
        | ((g >= r + 16.0) & (g >= 140.0) & (b >= 70.0))
    )

    if int(is_cyan_text.sum()) < 20:
        return None

    # 定位青绿文字紧密行框，避开下方橙红侠友名
    ys, xs = np.nonzero(is_cyan_text)
    ty0 = max(0, int(ys.min()) - 8)
    ty1 = min(crop.shape[0], int(ys.max()) + 8)
    tx0 = max(0, int(xs.min()) - 8)
    tx1 = min(crop.shape[1], int(xs.max()) + 10)
    if ty1 - ty0 < 6 or tx1 - tx0 < 14:
        return None

    # 用平滑连续强度（而非硬二值化）保留汉字抗锯齿笔画：绿色突出度越高墨色越深，背景为纯白
    sub = crop[ty0:ty1, tx0:tx1].astype(np.float32)
    sr, sg, sb = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
    # 号主字为高绿低红亮字，计算绿青突出度并映射到平滑灰度墨迹
    green_excess = np.clip((sg - sr) * 2.2 + np.maximum(0.0, sg - 140.0) * 1.1, 0.0, 255.0)
    gray_ink = np.clip(255.0 - green_excess, 0.0, 255.0).astype(np.uint8)
    # 轻微拉大对比度但保留边缘抗锯齿
    padded = np.pad(gray_ink, ((18, 18), (24, 24)), mode="constant", constant_values=255)
    im = Image.fromarray(padded, mode="L").convert("RGB")
    scale = 4 if padded.shape[0] < 55 else 3
    return im.resize((im.width * scale, im.height * scale), Image.Resampling.BICUBIC)


def prepare_owner_id_rgb_fallback(full_rgb: "np.ndarray") -> Optional[Image.Image]:
    """备选方案：直接裁剪牌桌正中偏上原彩图放大 3 倍交由系统 OCR（自然抗锯齿，兼容不同光影）。"""
    if full_rgb is None or full_rgb.size == 0:
        return None
    H, W = full_rgb.shape[:2]
    crop = full_rgb[int(H * 0.34) : int(H * 0.50), int(W * 0.38) : int(W * 0.62)]
    if crop.size < 100:
        return None
    im = Image.fromarray(crop, mode="RGB")
    return im.resize((im.width * 3, im.height * 3), Image.Resampling.BICUBIC)


def clean_ocr_player_name(lines: list[str]) -> Optional[str]:
    """从 OCR 原始行中提取干净的号主游戏昵称，剔除帮会标残留单字、符号及已知侠友 NPC 名。"""
    for raw in lines:
        text = raw.strip()
        if not text:
            continue
        # 去除标点/括号/数字干扰与空格拆字
        # 如果前面有「帮会单字 + 空格 + 名字」（如 "小 神不欢笑"），优先取后半段
        parts = [p for p in re.split(r"[\s·•|丨/\\\[\]()（）【】]+", text) if p]
        if len(parts) >= 2 and len(parts[0]) == 1 and len("".join(parts[1:])) >= 2:
            candidate = "".join(parts[1:])
        else:
            candidate = "".join(parts)

        # 仅保留中英文与数字（游戏昵称合法字符）
        candidate = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", candidate)
        if not (2 <= len(candidate) <= 10):
            continue
        if candidate in KNOWN_NPC_NAMES:
            continue
        # 排除明显系统文案
        if any(bad in candidate for bad in ("视角", "出牌", "质疑", "再来", "本轮", "叫牌", "游戏", "目标")):
            continue
        return candidate
    return None


# ---- 纯规则/校验函数 ----

def hand_box_px(width: int, height: int, hand_region: list[float]) -> tuple[int, int, int, int]:
    x0r, y0r, x1r, y1r = hand_region
    return int(width * x0r), int(height * y0r), int(width * x1r), int(height * y1r)


def hand_region_problem(x0: float, y0: float, x1: float, y1: float) -> Optional[str]:
    if x1 - x0 < 0.12 or y1 - y0 < 0.06:
        return "绿框太小，请拖大到能盖住底部手牌"
    if x0 > 0.55 or (x0 + x1) / 2 > 0.72:
        return "绿框偏右（可能误点出牌按钮），请拖回底部中间手牌上"
    return None


def is_in_share_button_zone(x: int, y: int, width: int, height: int) -> bool:
    """结算界面「分享」圆钮位于 x∈[0.57,0.63], y∈[0.87,0.98]，选牌必须硬避开该禁区。"""
    return (width * 0.562 <= x <= width * 0.638) and (height * 0.865 <= y <= height * 0.990)


def pick_hand_point(
    width: int,
    height: int,
    hand_region: list[float],
    hand_slots: int,
    slot: Optional[int] = None,
    avoid: Optional[list[Match]] = None,
) -> tuple[int, int, int]:
    x0, y0, x1, y1 = hand_box_px(width, height, hand_region)
    x1 = min(x1, int(width * 0.65))
    if x1 <= x0 + 10:
        x0, x1 = int(width * 0.35), int(width * 0.57)

    slots_n = max(1, int(hand_slots))
    slots = [max(0, min(slots_n - 1, int(slot)))] if slot is not None else list(range(slots_n))
    if slot is None:
        random.shuffle(slots)

    avoid_list = avoid or []
    for try_slot in slots:
        slot_w = max((x1 - x0) // slots_n, 8)
        cx0 = x0 + try_slot * slot_w + int(slot_w * 0.28)
        cx1 = x0 + try_slot * slot_w + int(slot_w * 0.72)
        cy0 = y0 + int((y1 - y0) * 0.35)
        cy1 = y0 + int((y1 - y0) * 0.82)
        if cx1 <= cx0:
            cx0, cx1 = x0 + 2, max(x0 + 2, x1 - 2)
        if cy1 <= cy0:
            cy0, cy1 = y0 + 2, max(y0 + 2, y1 - 2)
        bx = random.randint(cx0, max(cx0, cx1))
        by = random.randint(cy0, max(cy0, cy1))
        # 硬避开结算界面「分享」按钮禁区（防切换结算瞬间误点出分享弹窗）
        if is_in_share_button_zone(bx, by, width, height):
            by = min(by, int(height * 0.855))
            if is_in_share_button_zone(bx, by, width, height):
                bx = min(bx, int(width * 0.555))
        hit = False
        for av in avoid_list:
            pad = 12
            if av.x - pad <= bx <= av.x + av.w + pad and av.y - pad <= by <= av.y + av.h + pad:
                hit = True
                break
        if not hit:
            return bx, by, try_slot

    fx = min((x0 + x1) // 2, int(width * 0.555))
    fy = min((y0 + y1) // 2, int(height * 0.855))
    return fx, fy, 0


def is_valid_again(width: int, height: int, again: Match, threshold: float) -> bool:
    min_score = max(0.68, threshold - 0.06)
    if again.score < min_score:
        return False
    if again.cx > width * 0.82 and again.cy > height * 0.80 and again.w < width * 0.08:
        return False
    if again.score >= 0.76:
        return True
    return (width * 0.08 <= again.cx <= width * 0.95) and (height * 0.42 <= again.cy <= height * 0.98)


def is_valid_confirm(
    rgb: "np.ndarray",
    confirm: Match,
    *,
    yellow_play: Optional[Match] = None,
    has_action: bool = False,
) -> bool:
    H, W = rgb.shape[:2]
    if is_yellow_play_button(rgb, confirm):
        return False
    if yellow_play is not None:
        dist = math.hypot(confirm.cx - yellow_play.cx, confirm.cy - yellow_play.cy)
        if dist < max(yellow_play.w, confirm.w) * 0.9:
            return False
    in_br = confirm.cx > W * 0.52 and confirm.cy > H * 0.55
    if in_br and has_action:
        return False
    if in_br and confirm.score < 0.90:
        return False
    return True


def frame_center_mad(rgb_a: "np.ndarray", rgb_b: "np.ndarray") -> float:
    if rgb_a.shape != rgb_b.shape:
        return 255.0
    H, W = rgb_a.shape[:2]
    y0, y1 = int(H * 0.20), int(H * 0.72)
    x0, x1 = int(W * 0.20), int(W * 0.80)
    a = rgb_a[y0:y1:2, x0:x1:2].astype(np.float32)
    b = rgb_b[y0:y1:2, x0:x1:2].astype(np.float32)
    return float(np.abs(a - b).mean())


class TemplateBank:
    """全分辨率自适应模板库：记录每个模板的真实基准高度 + 缓存 + 掩码支持。"""

    def __init__(self, templates_dir: Path) -> None:
        self.templates_dir = templates_dir
        self.raw_rgb: dict[str, "np.ndarray"] = {}
        self.raw_mask: dict[str, "np.ndarray"] = {}
        self.baselines: dict[str, float] = dict(DEFAULT_TEMPLATE_BASELINES)
        self._cache: dict[tuple[str, int], tuple["np.ndarray", Optional["np.ndarray"]]] = {}
        self.reload()

    def _meta_path(self) -> Path:
        return self.templates_dir / "meta.json"

    def save_custom_baseline(self, key: str, baseline_h: float) -> None:
        self.baselines[key] = float(baseline_h)
        meta: dict[str, float] = {}
        mp = self._meta_path()
        if mp.exists():
            try:
                raw = json.loads(mp.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    meta.update({str(k): float(v) for k, v in raw.items()})
            except Exception:
                pass
        meta[key] = float(baseline_h)
        try:
            mp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def reload(self) -> list[str]:
        self.raw_rgb.clear()
        self.raw_mask.clear()
        self._cache.clear()
        self.baselines = dict(DEFAULT_TEMPLATE_BASELINES)

        mp = self._meta_path()
        if mp.exists():
            try:
                raw = json.loads(mp.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        self.baselines[str(k)] = float(v)
            except Exception:
                pass

        loaded: list[str] = []
        if np is None or not self.templates_dir.is_dir():
            return loaded
        for key, aliases in TEMPLATE_ALIASES.items():
            for alias in aliases:
                path = self.templates_dir / f"{alias}.png"
                if path.exists():
                    try:
                        im = Image.open(path).convert("RGB")
                        arr = np.asarray(im, dtype=np.uint8)
                        self.raw_rgb[key] = arr
                        if key == "perspective":
                            self.raw_mask[key] = build_perspective_mask(arr)
                        loaded.append(key)
                        break
                    except Exception:
                        pass
        return loaded

    def missing_core(self) -> list[str]:
        missing: list[str] = []
        if "again" not in self.raw_rgb:
            missing.append("再来一局")
        if "perspective" not in self.raw_rgb:
            missing.append("视角")
        if "play" not in self.raw_rgb:
            missing.append("出牌")
        return missing

    def has_monthly_templates(self) -> bool:
        return "monthly_claim" in self.raw_rgb

    def has_monthly_reward_template(self) -> bool:
        return "monthly_reward" in self.raw_rgb

    def has_share_templates(self) -> bool:
        return ("share_close" in self.raw_rgb) or ("share_bar" in self.raw_rgb)

    def baseline_for(self, key: str) -> float:
        return float(self.baselines.get(key, 821.0))

    def _get_scaled(self, key: str, scale: float) -> Optional[tuple["np.ndarray", Optional["np.ndarray"]]]:
        raw = self.raw_rgb.get(key)
        if raw is None:
            return None
        bucket = max(10, int(round(scale * 1000)))
        ck = (key, bucket)
        if ck in self._cache:
            return self._cache[ck]

        real_scale = bucket / 1000.0
        nh = max(4, int(round(raw.shape[0] * real_scale)))
        nw = max(4, int(round(raw.shape[1] * real_scale)))
        resized = resize_rgb(raw, nw, nh)
        gray = rgb_to_gray(resized)

        mask_scaled: Optional["np.ndarray"] = None
        if key in self.raw_mask:
            m_im = Image.fromarray((self.raw_mask[key] * 255).astype(np.uint8), mode="L")
            m_rs = m_im.resize((nw, nh), Image.Resampling.BILINEAR)
            mask_scaled = (np.asarray(m_rs, dtype=np.float64) >= 128.0).astype(np.float64)

        # 防止缓存无限增长
        if len(self._cache) > 120:
            self._cache.clear()
        self._cache[ck] = (gray, mask_scaled)
        return gray, mask_scaled

    def match_one(
        self,
        frame_gray: "np.ndarray",
        key: str,
        threshold: float,
        work_height: int,
        *,
        scale_mul: float = 1.0,
        use_roi: bool = True,
    ) -> tuple[Optional[Match], float]:
        base_h = self.baseline_for(key)
        scale = (work_height / base_h) * scale_mul
        entry = self._get_scaled(key, scale)
        if entry is None:
            return None, 0.0
        tpl_gray, tpl_mask = entry

        H, W = frame_gray.shape
        if use_roi and key in TEMPLATE_ROIS:
            rx0, ry0, rx1, ry1 = TEMPLATE_ROIS[key]
            x0, y0 = int(W * rx0), int(H * ry0)
            x1, y1 = int(W * rx1), int(H * ry1)
            sub = frame_gray[y0:y1, x0:x1]
            offset = (x0, y0)
        else:
            sub = frame_gray
            offset = (0, 0)

        if tpl_mask is not None:
            return match_template_masked(sub, tpl_gray, tpl_mask, threshold, key, offset)
        return match_template_zncc(sub, tpl_gray, threshold, key, offset)

    def match_multiscale(
        self,
        frame_gray: "np.ndarray",
        key: str,
        threshold: float,
        work_height: int,
        *,
        hint: float = 1.0,
        wide: bool = False,
        use_roi: bool = True,
    ) -> tuple[Optional[Match], float, float]:
        """先试上次记住的最佳比例 hint，再按由近到远的多尺度搜索，实现全分辨率通吃。"""
        base_muls = WIDE_SCALE_MULTIPLIERS if wide else FAST_SCALE_MULTIPLIERS
        ordered: list[float] = []
        for m in (hint,) + base_muls:
            if not any(abs(m - ex) < 0.035 for ex in ordered):
                ordered.append(m)

        best_m: Optional[Match] = None
        best_s = 0.0
        best_mul = hint
        for mul in ordered:
            m, sc = self.match_one(
                frame_gray, key, threshold, work_height, scale_mul=mul, use_roi=use_roi
            )
            if sc > best_s:
                best_s = sc
                best_mul = mul
            if m is not None and (best_m is None or m.score > best_m.score):
                best_m = m
                if m.score >= threshold + 0.07:
                    break
        return best_m, best_s, best_mul
