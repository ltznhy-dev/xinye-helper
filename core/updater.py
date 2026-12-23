"""零第三方依赖的 GitHub Releases 自动版本检测与 Windows 一键原地升级模块。

特性：
1. 纯 Python 标准库 urllib 实现，零体积增量。
2. 支持直连 GitHub + 国内加速节点自动回退（方便未挂代理的朋友顺畅检测与下载）。
3. 下载后校验文件大小与 Windows PE 魔数（MZ），杜绝 HTML 错误页覆盖正常程序。
4. 打包版支持生成临时自替换脚本自动覆盖旧 exe 并重启新版。
"""

from __future__ import annotations

import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from core.paths import APP_VERSION, GITHUB_REPO, is_frozen

# 国内可加速 GitHub Release 下载的常用代理前缀（自动依次尝试并回退直连）
CN_DOWNLOAD_MIRRORS: tuple[str, ...] = (
    "https://ghfast.top/",
    "https://gh-proxy.com/",
)

# 至少 3 MB 才视为合法打包后的 exe，避免误把网页错误内容当成 exe
MIN_VALID_EXE_BYTES = 3 * 1024 * 1024


@dataclass
class ReleaseInfo:
    tag: str
    version: str
    title: str
    notes: str
    html_url: str
    asset_name: str = ""
    asset_url: str = ""
    asset_size: int = 0


@dataclass
class UpdateCheckResult:
    ok: bool
    has_update: bool
    current_version: str
    release: Optional[ReleaseInfo] = None
    error: str = ""


def parse_version(text: str) -> tuple[int, ...]:
    """解析语义化版本号，如 'v2.2.0' / '2.10.1-beta' -> (2, 2, 0) / (2, 10, 1)。"""
    nums = re.findall(r"\d+", text or "")
    if not nums:
        return (0,)
    return tuple(int(n) for n in nums[:4])


def is_newer_version(remote_ver: str, current_ver: str) -> bool:
    r = list(parse_version(remote_ver))
    c = list(parse_version(current_ver))
    n = max(len(r), len(c))
    r.extend([0] * (n - len(r)))
    c.extend([0] * (n - len(c)))
    return tuple(r) > tuple(c)


def _ssl_context() -> ssl.SSLContext:
    try:
        return ssl.create_default_context()
    except Exception:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx


def _http_get_json(url: str, timeout: float = 8.0) -> dict:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"XinyeHelper/{APP_VERSION}",
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("返回格式异常")
        return data


def _extract_release_info(data: dict, repo: str) -> ReleaseInfo:
    tag = str(data.get("tag_name") or "").strip()
    ver = tag.lstrip("vV")
    title = str(data.get("name") or tag or "新版本").strip()
    notes = str(data.get("body") or "优化与问题修复").strip()
    html_url = str(data.get("html_url") or f"https://github.com/{repo}/releases/latest")

    asset_name = ""
    asset_url = ""
    asset_size = 0
    assets = data.get("assets")
    if isinstance(assets, list):
        # 优先选择 .exe 资产
        for a in assets:
            if not isinstance(a, dict):
                continue
            name = str(a.get("name") or "")
            dl = str(a.get("browser_download_url") or "")
            if name.lower().endswith(".exe") and dl:
                asset_name = name
                asset_url = dl
                asset_size = int(a.get("size") or 0)
                break
        if not asset_url:
            for a in assets:
                if not isinstance(a, dict):
                    continue
                name = str(a.get("name") or "")
                dl = str(a.get("browser_download_url") or "")
                if name.lower().endswith(".zip") and dl:
                    asset_name = name
                    asset_url = dl
                    asset_size = int(a.get("size") or 0)
                    break

    return ReleaseInfo(
        tag=tag,
        version=ver,
        title=title,
        notes=notes,
        html_url=html_url,
        asset_name=asset_name,
        asset_url=asset_url,
        asset_size=asset_size,
    )


def check_latest_release(
    current_version: str = APP_VERSION,
    repo: str = GITHUB_REPO,
    timeout: float = 8.0,
) -> UpdateCheckResult:
    """查询 GitHub Releases 最新版本，失败时自动尝试国内加速镜像。"""
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    candidates = [api_url] + [f"{m}{api_url}" for m in CN_DOWNLOAD_MIRRORS]

    last_err = ""
    for url in candidates:
        try:
            data = _http_get_json(url, timeout=timeout)
            rel = _extract_release_info(data, repo)
            if not rel.version:
                continue
            newer = is_newer_version(rel.version, current_version)
            return UpdateCheckResult(
                ok=True,
                has_update=newer,
                current_version=current_version,
                release=rel,
            )
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return UpdateCheckResult(
                    ok=True,
                    has_update=False,
                    current_version=current_version,
                    error="仓库尚未发布 Release 版本",
                )
            last_err = f"HTTP {exc.code}"
        except Exception as exc:
            last_err = str(exc)

    return UpdateCheckResult(
        ok=False,
        has_update=False,
        current_version=current_version,
        error=f"无法连接更新服务器（{last_err or '网络超时'}）",
    )


def validate_downloaded_exe(path: Path, min_bytes: int = MIN_VALID_EXE_BYTES) -> tuple[bool, str]:
    """校验下载文件为合法 Windows PE 可执行文件（MZ 魔数 + 合理体积）。"""
    if not path.exists():
        return False, "文件不存在"
    size = path.stat().st_size
    if size < min_bytes:
        return False, f"文件过小（{size} 字节），可能下载被中断或返回错误页"
    with open(path, "rb") as f:
        magic = f.read(2)
    if magic != b"MZ":
        return False, "文件头校验失败（非有效 Windows 可执行文件）"
    return True, "OK"


def download_release_asset(
    asset_url: str,
    dest_path: Path,
    *,
    expected_size: int = 0,
    use_cn_mirror: bool = True,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    timeout: float = 20.0,
) -> tuple[bool, str]:
    """流式下载更新包，支持国内镜像优先 + 自动回退直连 + 完整性校验。"""
    urls: list[tuple[str, str]] = []
    if use_cn_mirror:
        for idx, prefix in enumerate(CN_DOWNLOAD_MIRRORS, start=1):
            urls.append((f"加速节点{idx}", f"{prefix}{asset_url}"))
    urls.append(("GitHub 直连", asset_url))

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    last_err = ""

    for label, url in urls:
        if cancel_check and cancel_check():
            return False, "已取消下载"
        try:
            if on_progress:
                on_progress(0, expected_size, f"连接 {label}…")
            req = urllib.request.Request(url, headers={"User-Agent": f"XinyeHelper/{APP_VERSION}"})
            with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
                total = int(resp.headers.get("Content-Length") or expected_size or 0)
                downloaded = 0
                with open(dest_path, "wb") as out:
                    while True:
                        if cancel_check and cancel_check():
                            return False, "已取消下载"
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        out.write(chunk)
                        downloaded += len(chunk)
                        if on_progress:
                            on_progress(downloaded, total, f"正在从 {label} 下载…")

            if dest_path.name.lower().endswith(".exe") or dest_path.name.lower().endswith(".exe.new"):
                ok, reason = validate_downloaded_exe(dest_path)
                if not ok:
                    last_err = f"{label}: {reason}"
                    try:
                        dest_path.unlink()
                    except Exception:
                        pass
                    continue
            return True, f"已通过 {label} 下载完成"
        except Exception as exc:
            last_err = f"{label}: {exc}"
            try:
                if dest_path.exists():
                    dest_path.unlink()
            except Exception:
                pass

    return False, f"所有下载节点均失败（{last_err}）"


def launch_self_replace_and_restart(new_exe_path: Path) -> tuple[bool, str]:
    """Windows 打包版原地自替换并重启：写入临时批处理脚本等待当前进程退出后覆盖 exe。"""
    if sys.platform != "win32" or not is_frozen():
        return False, "当前为源码运行模式，请直接运行下载的新版程序或 git pull 更新。"

    cur_exe = Path(sys.executable).resolve()
    new_exe = new_exe_path.resolve()
    bat_path = Path(tempfile.gettempdir()) / f"xinye_update_{os.getpid()}.bat"

    bat_content = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "ping 127.0.0.1 -n 2 >nul\r\n"
        "set RETRY=0\r\n"
        ":loop\r\n"
        f'move /Y "{new_exe}" "{cur_exe}" >nul 2>&1\r\n'
        "if errorlevel 1 (\r\n"
        "  set /a RETRY+=1\r\n"
        "  if %RETRY% LSS 12 (\r\n"
        "    ping 127.0.0.1 -n 2 >nul\r\n"
        "    goto loop\r\n"
        "  )\r\n"
        "  exit /b 1\r\n"
        ")\r\n"
        f'start "" "{cur_exe}"\r\n'
        'del "%~f0"\r\n'
    )
    try:
        bat_path.write_text(bat_content, encoding="utf-8")
        creation_flags = 0x08000000 | 0x00000008  # CREATE_NO_WINDOW | DETACHED_PROCESS
        subprocess.Popen(
            ["cmd.exe", "/c", str(bat_path)],
            creationflags=creation_flags,
            close_fds=True,
        )
        return True, "正在重启并应用新版本…"
    except Exception as exc:
        return False, f"启动更新脚本失败: {exc}"
