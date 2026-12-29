"""yt-dlp 视频下载：YouTube / B站，支持断点续传、bot check 重试、cookie 刷新。"""

import sys
import time
from pathlib import Path

# 确保 src 在 path 中（本模块可能被 cli/ 脚本或子进程调用）
_ROOT = Path(__file__).resolve().parent.parent.parent
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from yt_dlp import YoutubeDL  # noqa: E402

from utils.account import base_ydl_opts, is_bot_check_error, ensure_youtube_cookies  # noqa: E402
from url_kind import video_platform  # noqa: E402  (cli/core/url_kind.py)


def _fmt_size(n: float) -> str:
    return f"{n / 1048576:.2f}MB"


def _make_progress_hook():
    last = [0.0]

    def hook(d):
        status = d.get("status")
        if status == "downloading":
            now = time.monotonic()
            if now - last[0] < 1.0:
                return
            last[0] = now
            downloaded = d.get("downloaded_bytes") or 0
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            pct = f"{downloaded / total * 100:5.1f}%" if total else "  ?  "
            speed = d.get("speed")
            speed_s = f"{_fmt_size(speed)}/s" if speed else "  ?  "
            eta = d.get("eta")
            eta_s = f"{int(eta) // 60}:{int(eta) % 60:02d}" if eta is not None else "--:--"
            print(f"[video] {pct} {_fmt_size(downloaded)} {speed_s} ETA {eta_s}", flush=True)
        elif status == "finished":
            print("[video] 下载完成，正在合并...", flush=True)
            last[0] = 0.0

    return hook


def _build_opts(url: str, outdir: Path) -> dict:
    """根据平台构建 yt-dlp opts。B站去 proxy/cookie，YouTube 专用 proxy/cookie。"""
    plat = video_platform(url)
    is_bili = plat == "bilibili"

    opts = base_ydl_opts()
    if is_bili:
        opts.pop("proxy", None)
        opts.pop("cookiefile", None)
        opts["format"] = "bv*[height<=1080]+ba[ext=m4a]/b[height<=1080]/b"
    else:
        opts["format"] = ("bv*[height<=1080][ext=mp4]+ba[ext=m4a]/"
                          "b[height<=1080][ext=mp4]/b[height<=1080]/b")

    opts.update({
        "outtmpl": str(outdir / "%(title).100s [%(id)s].%(ext)s"),
        "merge_output_format": "mp4",
        "writethumbnail": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "continuedl": True,
        "retries": 10,
        "fragment_retries": 10,
        "extractor_retries": 3,
        "socket_timeout": 30,
        "progress_hooks": [_make_progress_hook()],
    })
    return opts


def download_video(url: str, outdir: Path) -> str:
    """下载视频到 outdir，返回落盘文件路径。失败抛异常。"""
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    opts = _build_opts(url, outdir)
    print(f"[video] 解析视频信息中：{url}", flush=True)

    try:
        with YoutubeDL(opts) as ydl:
            ydl.download([url])
    except Exception as e:
        # YouTube bot check：刷新 cookie 后重试一次
        if video_platform(url) == "youtube" and is_bot_check_error(e):
            print("[video] YouTube 触发 bot 检查，刷新 cookie 重试...", flush=True)
            if ensure_youtube_cookies(force=True):
                opts = _build_opts(url, outdir)
                with YoutubeDL(opts) as ydl_retry:
                    ydl_retry.download([url])
            else:
                raise
        else:
            raise

    files = sorted(outdir.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
    media = [p for p in files if p.suffix.lower() in
             (".mp4", ".mkv", ".webm", ".mp3", ".m4a", ".flv")]
    if media:
        return str(media[0])
    if files:
        return str(files[0])
    raise FileNotFoundError(f"下载完成但未找到文件: {outdir}")
