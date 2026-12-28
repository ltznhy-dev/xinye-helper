"""新叶助手-交子不烧心 核心模块自动化单元测试（v2.1）。"""

from __future__ import annotations

import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path

from core.config import SPEED_PRESETS, AppConfig
from core.paths import APP_NAME, GITHUB_REPO, assets_dir, templates_dir
from core.updater import (
    ReleaseInfo,
    _extract_release_info,
    is_newer_version,
    parse_version,
    target_exe_path_for_release,
    validate_downloaded_exe,
)
from core.vision import (
    DEFAULT_TEMPLATE_BASELINES,
    Match,
    clean_ocr_player_name,
    hand_box_px,
    hand_region_problem,
    is_in_share_button_zone,
    is_valid_again,
    np,
    pick_hand_point,
)
from core.win32 import _is_self_title, _title_score
from core.worker import is_in_monthly_rush_window, write_stuck_record


class TestConfigAndPaths(unittest.TestCase):
    def test_brand_and_assets_exist(self) -> None:
        self.assertEqual(APP_NAME, "新叶助手-交子不烧心")
        ad = assets_dir()
        self.assertTrue((ad / "app.ico").exists(), "缺少 app.ico")
        self.assertTrue((ad / "icon_256.png").exists(), "缺少 icon_256.png")
        td = templates_dir()
        for name in (
            "再来一局.png", "视角.png", "出牌.png", "月卡领取.png",
            "月卡标题.png", "月卡奖励.png", "分享关闭.png", "分享界面.png",
        ):
            self.assertTrue((td / name).exists(), f"缺少模板: {name}")

    def test_baselines_calibrated(self) -> None:
        # 游戏原模板基准为 821p，月卡模板归一化为 1080p
        self.assertEqual(DEFAULT_TEMPLATE_BASELINES["again"], 821.0)
        self.assertEqual(DEFAULT_TEMPLATE_BASELINES["perspective"], 821.0)
        self.assertEqual(DEFAULT_TEMPLATE_BASELINES["play"], 821.0)
        self.assertEqual(DEFAULT_TEMPLATE_BASELINES["monthly_claim"], 1080.0)

    def test_config_roundtrip_v21(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "settings.json"
            cfg = AppConfig(
                background_mode=True,
                bg_click_hold_sec=0.11,
                auto_claim_monthly=True,
                auto_detect_player_id=True,
                auto_close_stuck_window=True,
                stuck_timeout_minutes=8,
                show_guide_on_start=False,
            )
            prof = cfg.get_profile("slot_0")
            prof.alias = "神不欢笑"
            prof.manual_alias = True
            prof.hand_slots = 4
            prof.hand_region = [0.35, 0.72, 0.62, 0.93]
            cfg.save(p)

            loaded = AppConfig.load(p)
            self.assertEqual(loaded.bg_click_hold_sec, 0.11)
            self.assertEqual(loaded.stuck_timeout_minutes, 8)
            self.assertFalse(loaded.show_guide_on_start)
            self.assertTrue(loaded.auto_detect_player_id)
            self.assertEqual(loaded.custom_update_base_url, "https://pika-pokemon.com")
            self.assertEqual(loaded.get_profile("slot_0").alias, "神不欢笑")
            self.assertTrue(loaded.get_profile("slot_0").manual_alias)

            # 旧版本保存了空字符串 custom_update_base_url 时，自动升级为默认 pika 极速源
            raw = json.loads(p.read_text(encoding="utf-8"))
            raw["custom_update_base_url"] = ""
            p.write_text(json.dumps(raw), encoding="utf-8")
            migrated = AppConfig.load(p)
            self.assertEqual(migrated.custom_update_base_url, "https://pika-pokemon.com")


class TestRulesOCRAndStuckRecord(unittest.TestCase):
    def test_self_window_never_matched(self) -> None:
        self.assertTrue(_is_self_title("新叶助手-交子不烧心 v2.1.0"))
        self.assertEqual(_title_score("新叶助手-交子不烧心 v2.1.0", ["逆水寒手游桌面版"]), -1)
        self.assertGreater(_title_score("逆水寒手游桌面版", ["逆水寒手游桌面版"]), 500)

    def test_clean_ocr_player_name(self) -> None:
        # 帮会单字 + 空格 + 号主名 -> 自动剥离帮会单字
        self.assertEqual(clean_ocr_player_name(["小 神不欢笑"]), "神不欢笑")
        self.assertEqual(clean_ocr_player_name(["[小] 神不欢笑"]), "神不欢笑")
        self.assertEqual(clean_ocr_player_name(["醒面"]), "醒面")
        # 过滤已知侠友 NPC 与界面文字
        self.assertEqual(clean_ocr_player_name(["方承意", "小 神不欢笑"]), "神不欢笑")
        self.assertIsNone(clean_ocr_player_name(["方承意", "本轮叫牌", "视角"]))

    def test_write_stuck_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rec_dir = Path(tmp) / "records"
            txt_p, img_p = write_stuck_record(
                rec_dir=rec_dir,
                alias="神不欢笑",
                window_title="逆水寒手游桌面版",
                size_text="1460×821",
                rounds=19,
                elapsed_sec=3725,
                timeout_minutes=5,
                closed_ok=True,
                frame_rgb=None,
                now_dt=datetime.datetime(2026, 12, 23, 4, 30, 15),
            )
            self.assertIsNone(img_p)
            self.assertTrue(txt_p.exists())
            content = txt_p.read_text(encoding="utf-8")
            self.assertIn("2026-12-23 04:30:15", content)
            self.assertIn("神不欢笑", content)
            self.assertIn("19 局", content)
            self.assertIn("1小时2分5秒", content)

            data = json.loads((rec_dir / "records.json").read_text(encoding="utf-8"))
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["rounds"], 19)
            self.assertTrue(data[0]["window_closed"])

    def test_hand_region_validation_and_avoidance(self) -> None:
        self.assertIsNone(hand_region_problem(0.38, 0.71, 0.60, 0.92))
        self.assertIsNotNone(hand_region_problem(0.10, 0.80, 0.15, 0.90))
        self.assertIn("偏右", hand_region_problem(0.70, 0.80, 0.92, 0.95) or "")

        box = hand_box_px(1000, 500, [0.4, 0.7, 0.6, 0.9])
        self.assertEqual(box, (400, 350, 600, 450))

        avoid = [Match("play", 520, 340, 80, 80, 0.95)]
        for _ in range(30):
            x, y, _slot = pick_hand_point(1000, 500, [0.35, 0.70, 0.65, 0.95], 3, avoid=avoid)
            self.assertTrue(x <= 650)
            # 即使绿框拉到覆盖分享按钮区域，选牌点也必须硬避开分享禁区
            self.assertFalse(is_in_share_button_zone(x, y, 1000, 500))

    def test_again_validation(self) -> None:
        self.assertTrue(is_valid_again(800, 450, Match("again", 350, 340, 120, 40, 0.85), 0.75))
        self.assertFalse(is_valid_again(800, 450, Match("again", 350, 340, 120, 40, 0.62), 0.75))
        self.assertFalse(is_valid_again(800, 450, Match("again", 760, 420, 20, 20, 0.85), 0.75))

    def test_monthly_rush_window(self) -> None:
        self.assertTrue(is_in_monthly_rush_window(datetime.datetime(2026, 12, 23, 5, 0)))
        self.assertTrue(is_in_monthly_rush_window(datetime.datetime(2026, 12, 23, 4, 55)))
        self.assertTrue(is_in_monthly_rush_window(datetime.datetime(2026, 12, 23, 5, 25)))
        self.assertFalse(is_in_monthly_rush_window(datetime.datetime(2026, 12, 23, 5, 26)))

    def test_updater_version_and_validation(self) -> None:
        self.assertEqual(GITHUB_REPO, "ltznhy-dev/xinye-helper")
        self.assertEqual(parse_version("v2.3.0"), (2, 3, 0))
        self.assertTrue(is_newer_version("v2.3.1", "2.3.0"))
        self.assertTrue(is_newer_version("v2.10.0", "2.3.0"))
        self.assertFalse(is_newer_version("v2.3.0", "2.3.0"))
        self.assertFalse(is_newer_version("v2.2.9", "2.3.0"))

        # 确认极速档位严格快于标准档位
        self.assertLess(SPEED_PRESETS["fast"].persp_delay_after_again, SPEED_PRESETS["standard"].persp_delay_after_again)
        self.assertLess(SPEED_PRESETS["fast"].again_verify_wait, SPEED_PRESETS["standard"].again_verify_wait)

        # 确认更新目标文件始终是干净可直接运行的 .exe，绝不生成 .exe.new
        rel_t = ReleaseInfo("v2.3.1", "2.3.1", "新版", "", "https://example.com", "XinyeHelper-v2.3.1.exe")
        dest = target_exe_path_for_release(rel_t)
        self.assertTrue(dest.name.endswith(".exe"))
        self.assertFalse(dest.name.endswith(".new"))

        rel = _extract_release_info(
            {
                "tag_name": "v2.3.1",
                "name": "新叶助手 v2.3.1",
                "body": "接入 pika-pokemon.com 极速源",
                "html_url": "https://pika-pokemon.com/xinye/",
                "asset_name": "XinyeHelper-v2.3.1.exe",
                "asset_url": "https://pika-pokemon.com/api/xinye/download",
                "fallback_asset_url": "https://github.com/ltznhy-dev/xinye-helper/releases/download/v2.3.1/XinyeHelper-v2.3.1.exe",
                "asset_size": 29200000,
            },
            GITHUB_REPO,
        )
        self.assertEqual(rel.version, "2.3.1")
        self.assertEqual(rel.asset_name, "XinyeHelper-v2.3.1.exe")
        self.assertEqual(rel.asset_url, "https://pika-pokemon.com/api/xinye/download")
        self.assertIn("github.com", rel.fallback_asset_url)
        self.assertEqual(rel.asset_size, 29200000)

        with tempfile.TemporaryDirectory() as tmp:
            bad_html = Path(tmp) / "bad.exe"
            bad_html.write_bytes(b"<html>error</html>" * 100)
            ok, _ = validate_downloaded_exe(bad_html, min_bytes=100)
            self.assertFalse(ok)

            good_pe = Path(tmp) / "good.exe"
            good_pe.write_bytes(b"MZ" + b"\x00" * 512)
            ok2, _ = validate_downloaded_exe(good_pe, min_bytes=100)
            self.assertTrue(ok2)


@unittest.skipIf(np is None, "当前环境未安装 numpy，跳过像素矩阵单测")
class TestNumpyVision(unittest.TestCase):
    def test_zncc_masked_and_yellow_play(self) -> None:
        from core.vision import (
            TemplateBank,
            find_yellow_play_button,
            frame_center_mad,
            is_yellow_play_button,
            match_template_masked,
            match_template_zncc,
        )

        rng = np.random.default_rng(42)
        search = rng.integers(10, 40, size=(120, 160), dtype=np.uint8).astype(np.float64)
        tpl = np.tile(np.array([[20, 90, 180, 240]], dtype=np.float64), (16, 6))
        search[35:51, 70:94] = tpl
        m, sc = match_template_zncc(search, tpl, 0.9, "test")
        self.assertIsNotNone(m)
        assert m is not None
        self.assertEqual((m.x, m.y), (70, 35))
        self.assertGreater(sc, 0.99)

        bg_changed = rng.integers(150, 240, size=(120, 160), dtype=np.uint8).astype(np.float64)
        mask = np.zeros((20, 20), dtype=np.float64)
        mask[5:15, 5:15] = 1.0
        tpl2 = np.zeros((20, 20), dtype=np.float64)
        tpl2[7:13, 7:13] = 240.0
        patch = bg_changed[40:60, 80:100]
        patch[mask > 0.5] = tpl2[mask > 0.5]
        m2, sc2 = match_template_masked(bg_changed, tpl2, mask, 0.9, "persp")
        self.assertIsNotNone(m2)
        assert m2 is not None
        self.assertEqual((m2.x, m2.y), (80, 40))
        self.assertGreater(sc2, 0.98)

        rgb = np.zeros((200, 300, 3), dtype=np.uint8)
        yy, xx = np.ogrid[:200, :300]
        circle = (xx - 235) ** 2 + (yy - 150) ** 2 <= 22 ** 2
        rgb[circle] = (245, 215, 70)
        yellow = find_yellow_play_button(rgb, work_height=200)
        self.assertIsNotNone(yellow)
        assert yellow is not None
        self.assertTrue(is_yellow_play_button(rgb, yellow))

        self.assertAlmostEqual(frame_center_mad(rgb, rgb), 0.0, places=3)
        bank = TemplateBank(templates_dir())
        self.assertEqual(bank.missing_core(), [])
        self.assertTrue(bank.has_monthly_templates())
        self.assertTrue(bank.has_monthly_reward_template())
        self.assertTrue(bank.has_share_templates())


@unittest.skipUnless(sys.platform == "win32", "Windows 图形界面冒烟测试仅在 Windows 运行")
class TestUISmoke(unittest.TestCase):
    def test_custom_widgets_and_app_startup(self) -> None:
        from ui.app import XinyeApp
        from ui.guide import GuideDialog
        from ui.updater_dialog import UpdateDialog
        from core.updater import ReleaseInfo

        app = XinyeApp()
        try:
            app.withdraw()
            app.update_idletasks()
            # 测试迷你模式来回切换与各对话框实例化
            app.toggle_mini_mode()
            app.update_idletasks()
            app.toggle_mini_mode()
            app.update_idletasks()

            g = GuideDialog(app, show_on_start=False, on_toggle_show_on_start=lambda _v: None, dpi_scale=1.5)
            g.update_idletasks()
            g.destroy()

            rel = ReleaseInfo("v9.9.9", "9.9.9", "测试版本", "更新日志", "https://github.com/ltznhy-dev/xinye-helper")
            u = UpdateDialog(app, "2.2.3", rel, on_restart_requested=lambda: None, dpi_scale=1.5)
            u.update_idletasks()
            u.destroy()
        finally:
            app._on_close()

    def test_windows_ocr_pipeline(self) -> None:
        from PIL import Image, ImageDraw
        from core.win32 import windows_ocr_lines

        im = Image.new("RGB", (320, 90), (255, 255, 255))
        draw = ImageDraw.Draw(im)
        draw.text((24, 28), "XINYE 2026", fill=(0, 0, 0))
        lines, err = windows_ocr_lines(im, timeout=10.0)
        # 只要不是调用语法错误（Windows Server 跑测试机可能未装语言包返回 err='系统未安装中文 OCR 语言包'）
        if err and "未安装" not in err:
            self.fail(f"WinRT OCR 调用报错: {err}")
        if not err:
            self.assertIsInstance(lines, list)


if __name__ == "__main__":
    unittest.main()
