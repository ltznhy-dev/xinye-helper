"""零第三方依赖的自动版本检测与无残留 Windows PowerShell 升级模块（v2.3）。

彻底修复 v2.2 更新报错并遗留 .exe.new 的问题：
1. 先下载到系统 %TEMP%，校验 PE 魔数（MZ）与体积通过后，直接原子落盘为正式可双击运行的
   `XinyeHelper-vX.X.X.exe`（绝不再生成打不开的 .exe.new 文件！）。
2. 使用 PowerShell `-EncodedCommand` + 环境变量传参（免疫括号 `(1)(2)`、空格与中文路径问题）：
   等待旧进程及 PyInstaller bootloader 退出 -> 直接启动新版 exe -> 安全清理旧版 exe。
3. 支持自定义国内自建下载站（如 pika 工具页）优先 + 国内镜像多节点 + GitHub 直连回退。
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from core.paths import APP_VERSION, GITHUB_REPO, app_dir, is_frozen

CN_DOWNLOAD_MIRRORS: tuple[str, ...] = (
    "https://ghfast.top/",
    "https://gh-proxy.com/",
    "https://ghproxy.net/",
)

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
    fallback_asset_url: str = ""


@dataclass
class UpdateCheckResult:
    ok: bool
    has_update: bool
    current_version: str
    release: Optional[ReleaseInfo] = None
    error: str = ""


def parse_version(text: str) -> tuple[int, ...]:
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
            "Accept": "application/vnd.github+json, application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("返回格式异常")
        return data


def _extract_release_info(data: dict, repo: str) -> ReleaseInfo:
    tag = str(data.get("tag_name") or data.get("version") or "").strip()
    ver = tag.lstrip("vV")
    title = str(data.get("name") or data.get("title") or tag or "新版本").strip()
    notes = str(data.get("body") or data.get("notes") or "优化与问题修复").strip()
    html_url = str(data.get("html_url") or f"https://github.com/{repo}/releases/latest")

    asset_name = str(data.get("asset_name") or "")
    asset_url = str(data.get("asset_url") or data.get("download_url") or "")
    asset_size = int(data.get("asset_size") or 0)
    fallback_asset_url = str(data.get("fallback_asset_url") or "")

    assets = data.get("assets")
    if not asset_url and isinstance(assets, list):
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
        tag=tag or f"v{ver}",
        version=ver,
        title=title,
        notes=notes,
        html_url=html_url,
        asset_name=asset_name,
        asset_url=asset_url,
        asset_size=asset_size,
        fallback_asset_url=fallback_asset_url,
    )


def check_latest_release(
    current_version: str = APP_VERSION,
    repo: str = GITHUB_REPO,
    *,
    custom_base_url: str = "",
    timeout: float = 8.0,
) -> UpdateCheckResult:
    """查询最新版本：若配置了自建站点（如 pika 工具页）则优先走自建接口，否则走 GitHub + 国内镜像。"""
    candidates: list[str] = []
    base = (custom_base_url or "").strip().rstrip("/")
    if base:
        candidates.append(f"{base}/api/xinye/latest")

    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    candidates.append(api_url)
    candidates.extend(f"{m}{api_url}" for m in CN_DOWNLOAD_MIRRORS)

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
            if exc.code == 404 and "api.github.com" in url:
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
    if not path.exists():
        return False, "文件不存在"
    size = path.stat().st_size
    if size < min_bytes:
        return False, f"文件过小（{size} 字节），可能下载中断或节点返回异常页面"
    with open(path, "rb") as f:
        magic = f.read(2)
    if magic != b"MZ":
        return False, "文件头校验失败（非有效 Windows 可执行文件）"
    return True, "OK"


def target_exe_path_for_release(release: ReleaseInfo) -> Path:
    """生成干净规范的目标 .exe 文件名（绝不使用 .exe.new，下载完即是直接可运行的 .exe）。"""
    name = (release.asset_name or "").strip()
    if not name.lower().endswith(".exe"):
        name = f"XinyeHelper-v{release.version}.exe"
    dest = app_dir() / name
    # 若与当前正在运行的 exe 完全同名，则附加版本号避免文件锁冲突
    if is_frozen():
        try:
            if dest.resolve() == Path(sys.executable).resolve():
                dest = app_dir() / f"XinyeHelper-v{release.version}.exe"
        except Exception:
            pass
    return dest


def download_release_asset(
    asset_url: str,
    dest_path: Path,
    *,
    expected_size: int = 0,
    fallback_url: str = "",
    use_cn_mirror: bool = True,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    timeout: float = 22.0,
) -> tuple[bool, str]:
    """先下载到 %TEMP% 校验完整后再原子落盘为目标 .exe，绝不污染应用目录。"""
    urls: list[tuple[str, str]] = []
    is_github = "github.com" in asset_url or "githubusercontent.com" in asset_url
    if not is_github:
        urls.append(("pika 极速节点", asset_url))
    if use_cn_mirror and is_github:
        for idx, prefix in enumerate(CN_DOWNLOAD_MIRRORS, start=1):
            urls.append((f"国内加速节点 {idx}", f"{prefix}{asset_url}"))
    if is_github:
        urls.append(("GitHub 直连", asset_url))
    if fallback_url and fallback_url != asset_url:
        if use_cn_mirror and ("github.com" in fallback_url or "githubusercontent.com" in fallback_url):
            for idx, prefix in enumerate(CN_DOWNLOAD_MIRRORS, start=1):
                urls.append((f"备用加速节点 {idx}", f"{prefix}{fallback_url}"))
        urls.append(("GitHub 备用直连", fallback_url))

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = Path(tempfile.gettempdir()) / f"xinye_dl_{os.getpid()}.tmp"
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
                with open(tmp_path, "wb") as out:
                    while True:
                        if cancel_check and cancel_check():
                            return False, "已取消下载"
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        out.write(chunk)
                        downloaded += len(chunk)
                        if on_progress:
                            on_progress(downloaded, total, f"正在通过 {label} 下载…")

            if dest_path.name.lower().endswith(".exe"):
                ok, reason = validate_downloaded_exe(tmp_path)
                if not ok:
                    last_err = f"{label}: {reason}"
                    tmp_path.unlink(missing_ok=True)
                    continue

            shutil.move(str(tmp_path), str(dest_path))
            return True, f"已通过 {label} 下载完成"
        except Exception as exc:
            last_err = f"{label}: {exc}"
            tmp_path.unlink(missing_ok=True)

    return False, f"所有下载节点均失败（{last_err}）"


_SWITCH_EXE_PS = r"""
$OldExe = $env:XINYE_OLD_EXE
$NewExe = $env:XINYE_NEW_EXE
$OldPid = [int]$env:XINYE_OLD_PID

# 等待旧 Python 子进程退出
for ($i = 0; $i -lt 30; $i++) {
    if (-not (Get-Process -Id $OldPid -ErrorAction SilentlyContinue)) { break }
    Start-Sleep -Milliseconds 300
}
Start-Sleep -Milliseconds 800

# 启动已校验的新版 exe（自带管理员 UAC 清单）
if ($NewExe -and (Test-Path -LiteralPath $NewExe)) {
    Start-Process -FilePath $NewExe -WorkingDirectory (Split-Path -LiteralPath $NewExe)
}

# 若旧版与新版文件名不同，等待 PyInstaller bootloader 释放后清理旧版 exe
if ($OldExe -and $NewExe -and ($OldExe -ine $NewExe) -and (Test-Path -LiteralPath $OldExe)) {
    for ($j = 0; $j -lt 20; $j++) {
        try {
            Remove-Item -LiteralPath $OldExe -Force -ErrorAction Stop
            break
        } catch {
            Start-Sleep -Milliseconds 600
        }
    }
}
"""


def launch_self_replace_and_restart(new_exe_path: Path) -> tuple[bool, str]:
    """通过 PowerShell -EncodedCommand 安全启动新版 exe 并清理旧版（免疫括号与中文路径）。"""
    if sys.platform != "win32" or not is_frozen():
        return False, "当前为源码运行模式，请直接运行下载的新版程序或 git pull 更新。"

    cur_exe = Path(sys.executable).resolve()
    new_exe = new_exe_path.resolve()
    if not new_exe.exists():
        return False, f"未找到已下载的新版文件: {new_exe.name}"

    try:
        encoded_ps = base64.b64encode(_SWITCH_EXE_PS.encode("utf-16-le")).decode("ascii")
        env = dict(os.environ)
        env["XINYE_OLD_EXE"] = str(cur_exe)
        env["XINYE_NEW_EXE"] = str(new_exe)
        env["XINYE_OLD_PID"] = str(os.getpid())
        creation_flags = 0x08000000 | 0x00000008  # CREATE_NO_WINDOW | DETACHED_PROCESS
        subprocess.Popen(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-EncodedCommand",
                encoded_ps,
            ],
            env=env,
            creationflags=creation_flags,
            close_fds=True,
        )
        return True, f"正在启动新版 {new_exe.name} 并清理旧版本…"
    except Exception as exc:
        return False, f"自动启动新版失败（新版已保存至 {new_exe.name}，可直接双击运行）: {exc}"
