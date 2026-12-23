"""新叶助手主入口：DPI 感知 + 资源释放 + 启动多窗口主控台。"""

from __future__ import annotations

from core.paths import ensure_runtime_files
from core.win32 import ensure_dpi_aware


def main() -> None:
    ensure_dpi_aware()
    ensure_runtime_files()
    from ui.app import XinyeApp

    app = XinyeApp()
    app.mainloop()


if __name__ == "__main__":
    main()
