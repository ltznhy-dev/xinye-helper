"""多窗口调度管理器（BotManager v2.1）：单进程同时托管 1~N 个逆水寒窗口。"""

from __future__ import annotations

import queue
import random
import threading
import time
from typing import Optional

from core.config import AppConfig
from core.paths import settings_path, templates_dir
from core.vision import TemplateBank
from core.win32 import GameWindow, list_game_windows, window_alive
from core.worker import WindowWorker, WorkerSnapshot


class BotManager:
    """统一管理所有游戏窗口的发现、配置绑定、并发挂机线程与事件队列。"""

    def __init__(self, cfg: Optional[AppConfig] = None) -> None:
        self.cfg_path = settings_path()
        self.cfg = cfg if cfg is not None else AppConfig.load(self.cfg_path)
        self.bank = TemplateBank(templates_dir())
        self.fg_lock = threading.Lock()

        self.log_q: queue.Queue[str] = queue.Queue(maxsize=400)
        self._lock = threading.RLock()
        self._workers: dict[int, WindowWorker] = {}
        self._slot_by_hwnd: dict[int, str] = {}
        self._threads: dict[int, threading.Thread] = {}
        self._stop_events: dict[int, threading.Event] = {}

    def emit_log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        try:
            if self.log_q.full():
                self.log_q.get_nowait()
            self.log_q.put_nowait(line)
        except Exception:
            pass

    def save_config(self) -> None:
        try:
            self.cfg.save(self.cfg_path)
        except Exception as exc:
            self.emit_log(f"保存配置失败: {exc}")

    def reload_templates(self) -> list[str]:
        loaded = self.bank.reload()
        self.emit_log(f"已加载模板 {len(loaded)} 个: {', '.join(loaded)}")
        return loaded

    def missing_templates(self) -> list[str]:
        return self.bank.missing_core()

    def _allocate_slot(self, hwnd: int) -> str:
        if hwnd in self._slot_by_hwnd:
            return self._slot_by_hwnd[hwnd]
        used = set(self._slot_by_hwnd.values())
        idx = 0
        while f"slot_{idx}" in used:
            idx += 1
        slot = f"slot_{idx}"
        self._slot_by_hwnd[hwnd] = slot
        return slot

    def refresh_windows(self) -> list[WorkerSnapshot]:
        found = list_game_windows(self.cfg.window_keywords)
        found_map: dict[int, GameWindow] = {w.hwnd: w for w in found}

        with self._lock:
            dead = [h for h in list(self._workers.keys()) if h not in found_map and not window_alive(h)]
            for h in dead:
                self._stop_worker_locked(h)
                w = self._workers.pop(h, None)
                self._slot_by_hwnd.pop(h, None)
                if w:
                    self.emit_log(f"游戏窗口已关闭，已移出列表: {w.display_name}")

            for hwnd, win in found_map.items():
                if hwnd in self._workers:
                    wk = self._workers[hwnd]
                    wk.window.click_hwnd = win.click_hwnd
                    wk.window.left = win.left
                    wk.window.top = win.top
                    wk.window.width = win.width
                    wk.window.height = win.height
                    wk.window.title = win.title
                else:
                    slot = self._allocate_slot(hwnd)
                    profile = self.cfg.get_profile(slot)
                    wk = WindowWorker(
                        window=win,
                        slot_key=slot,
                        cfg=self.cfg,
                        profile=profile,
                        bank=self.bank,
                        fg_lock=self.fg_lock,
                        on_log=self.emit_log,
                        on_profile_changed=self.save_config,
                    )
                    self._workers[hwnd] = wk
                    self.emit_log(f"发现窗口 [{wk.display_name}]: {win.title} {win.width}×{win.height}")

            return [self._workers[h].snapshot() for h in sorted(self._workers, key=lambda k: self._slot_by_hwnd.get(k, ""))]

    def snapshots(self) -> list[WorkerSnapshot]:
        with self._lock:
            return [self._workers[h].snapshot() for h in sorted(self._workers, key=lambda k: self._slot_by_hwnd.get(k, ""))]

    def get_worker(self, hwnd: int) -> Optional[WindowWorker]:
        with self._lock:
            return self._workers.get(hwnd)

    def any_running(self) -> bool:
        with self._lock:
            return any(w.running for w in self._workers.values())

    def total_rounds(self) -> int:
        with self._lock:
            return sum(w.rounds for w in self._workers.values())

    def start_window(self, hwnd: int) -> bool:
        missing = self.missing_templates()
        if missing:
            self.emit_log(f"无法启动，缺少必要模板: {', '.join(missing)}")
            return False
        with self._lock:
            wk = self._workers.get(hwnd)
            if wk is None or wk.running:
                return False
            ev = threading.Event()
            self._stop_events[hwnd] = ev
            wk.reset_state()
            wk.running = True
            wk.action = "启动中"

            def loop() -> None:
                wk.log("挂机已开始")
                try:
                    while not ev.is_set() and wk.running:
                        try:
                            wk.tick()
                        except Exception as exc:
                            wk.last_error = str(exc)
                            wk.log(f"执行异常: {exc}")
                        if not wk.running:
                            break
                        t = self.cfg.timing()
                        gap = random.uniform(t.loop_min, t.loop_max)
                        if ev.wait(timeout=max(0.20, gap)):
                            break
                finally:
                    wk.running = False
                    if wk.action != "超时自动关闭":
                        wk.action = "已停止"
                    wk.log("挂机已停止")

            th = threading.Thread(target=loop, name=f"worker-{hwnd}", daemon=True)
            self._threads[hwnd] = th
            th.start()
            return True

    def _stop_worker_locked(self, hwnd: int) -> None:
        ev = self._stop_events.pop(hwnd, None)
        if ev:
            ev.set()
        wk = self._workers.get(hwnd)
        if wk:
            wk.running = False

    def stop_window(self, hwnd: int) -> None:
        with self._lock:
            self._stop_worker_locked(hwnd)

    def start_all_enabled(self) -> int:
        self.refresh_windows()
        started = 0
        with self._lock:
            targets = [h for h, w in self._workers.items() if w.profile.enabled and not w.running]
        for h in targets:
            if self.start_window(h):
                started += 1
        return started

    def stop_all(self) -> None:
        with self._lock:
            for h in list(self._workers.keys()):
                self._stop_worker_locked(h)
        self.emit_log("已停止全部窗口挂机")

    def set_window_alias(self, hwnd: int, alias: str, *, manual: bool = True) -> None:
        with self._lock:
            wk = self._workers.get(hwnd)
            if not wk:
                return
            cleaned = alias.strip()
            wk.profile.alias = cleaned
            wk.profile.manual_alias = bool(manual and cleaned)
            wk._owner_id_detected = bool(cleaned)
        self.save_config()

    def shutdown(self) -> None:
        self.stop_all()
        self.save_config()
