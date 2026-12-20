"""refs.py - 给外部项目（ai-knowledge）用的视频参考抓取入口：输出一行 JSON 到 stdout。

用法：
    .venv\\Scripts\\python.exe cli\\refs.py <视频URL>

输出：{"status": "ok"|"fail", "platform", "title", "description", "subtitle", "error"}
- YouTube：标题/简介走 yt-dlp（base_ydl_opts），字幕复用 utils.subtitle._download_track
  （YouTubeTranscriptApi → yt-dlp → youtube-dl）。
- B站：bilibili_api 取标题/简介；字幕走匿名弹幕视图接口 /x/v2/dm/view
  （不依赖登录 cookie，有 AI/CC 字幕轨道才能取到正文），无字幕或校验失败时
  subtitle 为空，不算失败。
过程日志打到 stderr 并追加到 logs/refs_YYYYMMDD.log，stdout 只留最后一行 JSON。
"""

import contextlib
import json
import os
import re
import sys
import tempfile
import time
import traceback
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import setup_path  # noqa: E402

setup_path()

_REAL_STDERR = sys.stderr
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_LOG_DIR = os.path.join(_PROJECT_ROOT, "logs")
_LAST_CHECK_FILE = os.path.join(_PROJECT_ROOT, ".yt-dlp-last-check")
_SUB_LANGS = ["zh-Hans", "zh-CN", "zh", "zh-Hant", "en", "en-US", "en-GB"]
_BILI_LANGS = ["zh-Hans", "zh-CN", "zh", "ai-zh", "zh-Hant", "en", "en-US", "en-GB"]
_BILI_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Referer": "https://www.bilibili.com/",
}


def _ensure_log_file() -> str:
    os.makedirs(_LOG_DIR, exist_ok=True)
    return os.path.join(_LOG_DIR, f"refs_{datetime.now():%Y%m%d}.log")


def _log(level: str, event: str, message: str = "", **fields) -> None:
    payload = {}
    if message:
        payload["message"] = message
    payload.update(fields)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    line = f"{ts} [{level}] {event}"
    if payload:
        line += " " + json.dumps(payload, ensure_ascii=False, default=str)
    try:
        print(line, file=_REAL_STDERR)
    except Exception:
        pass
    try:
        with open(_ensure_log_file(), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception as e:
        try:
            print(f"[refs] 写日志失败: {e}", file=_REAL_STDERR)
        except Exception:
            pass


class _LogTee:
    """把第三方 print 输出同时转发到原 stderr 和日志文件，保持 stdout 纯净。"""

    def __init__(self, stream, log_file):
        self._stream = stream
        self._log_file = log_file

    def write(self, data):
        if not isinstance(data, str):
            data = str(data)
        self._stream.write(data)
        if data:
            try:
                with open(self._log_file, "a", encoding="utf-8") as f:
                    f.write(data)
            except Exception:
                pass
        return len(data)

    def flush(self):
        self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


def _package_version(name: str) -> str:
    try:
        from importlib.metadata import version
        return version(name)
    except Exception:
        return "unknown"


def _last_check_date():
    try:
        with open(_LAST_CHECK_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


def _cookie_diagnostics(cookie_file):
    info = {"path": cookie_file or "", "exists": bool(cookie_file and os.path.exists(cookie_file))}
    if not info["exists"]:
        return info
    st = os.stat(cookie_file)
    info.update(size=st.st_size, mtime=datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"))
    try:
        from http.cookiejar import MozillaCookieJar
        jar = MozillaCookieJar(cookie_file)
        jar.load(ignore_discard=True, ignore_expires=True)
        yt = [c for c in jar if "youtube.com" in c.domain or "google.com" in c.domain]
        auth_names = {
            "SID", "HSID", "SSID", "APISID", "SAPISID", "LOGIN_INFO",
            "__Secure-1PAPISID", "__Secure-3PAPISID",
            "__Secure-1PSID", "__Secure-3PSID",
            "__Secure-1PSIDTS", "__Secure-3PSIDTS",
        }
        present = sorted({c.name for c in yt} & auth_names)
        now = time.time()
        info.update(
            parsed=True,
            total=len(jar),
            youtube_google=len(yt),
            expired=sum(1 for c in yt if c.expires and c.expires < now),
            auth_names=present,
            missing_auth_names=sorted(auth_names - set(present)),
        )
    except Exception as e:
        info.update(parsed=False, parse_error=f"{type(e).__name__}: {e}")
    return info


def _bili_track_rank(track: dict) -> int:
    lan = str(track.get("lan") or "").lower()
    for i, lang in enumerate(_BILI_LANGS):
        if lan == lang.lower():
            return i
    return len(_BILI_LANGS) + (0 if "zh" in lan else 1)


def _bili_track_belongs(url: str, aid, cid) -> bool:
    """AI 字幕 URL 的 prod 对象名内嵌 <aid><cid><hex 摘要>，校验归属防拿错视频。"""
    path = url.split("?", 1)[0].split("#", 1)[0]
    marker = "/bfs/ai_subtitle/prod/"
    if marker not in path:
        return True  # 普通 CC 字幕文件（/bfs/subtitle/ 等），没有 prod 归属可校验
    body = path.split(marker, 1)[1].split("/", 1)[0]
    expected = f"{aid}{cid}"
    if not body.startswith(expected):
        return False
    digest = body[len(expected):]
    return len(digest) in (16, 32, 40, 64, 128) and all(c in "0123456789abcdefABCDEF" for c in digest)


def _youtube_id(url: str) -> str:
    m = re.search(r"(?:v=|youtu\.be/|/shorts/|/embed/)([0-9A-Za-z_-]{11})", url)
    if not m:
        raise ValueError("无法从 URL 解析出 YouTube 视频 ID")
    return m.group(1)


def _youtube(url: str) -> dict:
    """标题/简介（yt-dlp）与字幕（_download_track）互不依赖：任一拿到即算成功。"""
    from utils.account import base_ydl_opts
    from utils.subtitle import _download_track, _parse_srt_file
    from yt_dlp import YoutubeDL

    vid = _youtube_id(url)
    out = {"platform": "youtube", "title": "", "description": "", "subtitle": ""}
    errors = []
    try:
        from utils.account import ensure_youtube_cookies, is_bot_check_error

        def _build_opts():
            return {
                **base_ydl_opts(),
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "ignore_no_formats_error": True,
            }

        opts = _build_opts()
        _log(
            "INFO", "youtube_opts",
            url=url,
            proxy=opts.get("proxy"),
            cookie=_cookie_diagnostics(opts.get("cookiefile")),
            yt_dlp_version=_package_version("yt-dlp"),
        )
        try:
            with YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except Exception as info_err:
            if is_bot_check_error(info_err) and ensure_youtube_cookies(force=True):
                _log("INFO", "youtube_info_retry_after_cookie_sync", url=url)
                with YoutubeDL(_build_opts()) as ydl:
                    info = ydl.extract_info(url, download=False)
            else:
                raise
        out["title"] = info.get("title") or ""
        out["description"] = info.get("description") or ""
        _log("INFO", "youtube_info_ok", title_len=len(out["title"]), description_len=len(out["description"]))
    except Exception as e:
        _log(
            "ERROR", "youtube_info_failed",
            f"{type(e).__name__}: {e}",
            traceback=traceback.format_exc(),
        )
        errors.append(f"info: {type(e).__name__}: {e}")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            track = _download_track(vid, os.path.join(tmp, f"{vid}.srt"), _SUB_LANGS, lambda *_: None)
            if track:
                cues = _parse_srt_file(track["path"])
                out["subtitle"] = "\n".join(" ".join(c["lines"]) for c in cues)
                _log("INFO", "youtube_subtitle_ok", subtitle_len=len(out["subtitle"]), lang=track.get("lang"))
            else:
                _log("WARNING", "youtube_subtitle_empty")
    except Exception as e:
        _log(
            "ERROR", "youtube_subtitle_failed",
            f"{type(e).__name__}: {e}",
            traceback=traceback.format_exc(),
        )
        errors.append(f"subtitle: {type(e).__name__}: {e}")
    if not (out["title"] or out["subtitle"]):
        raise RuntimeError("; ".join(errors) or "未取到标题和字幕")
    return out


def _bili_credential():
    from bilibili_api import Credential
    from utils.sys import join_root_path

    path = join_root_path("config/_bili_cookie.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        c = json.load(f)
    return Credential(sessdata=c.get("SESSDATA"), bili_jct=c.get("bili_jct"), buvid3=c.get("buvid3"))


def _bilibili(url: str) -> dict:
    import httpx
    from bilibili_api import sync, video

    _log("INFO", "bilibili_start", url=url)
    if "b23.tv" in url:
        r = httpx.get(url, follow_redirects=False, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        url = r.headers.get("location") or url
    bv = re.search(r"BV[0-9A-Za-z]{10}", url)
    av = re.search(r"/av(\d+)", url)
    if not (bv or av):
        raise ValueError("短链接已失效或无法解析出 BV/av 号")
    cred = _bili_credential()
    v = video.Video(bvid=bv.group(0), credential=cred) if bv else video.Video(aid=int(av.group(1)), credential=cred)
    info = sync(v.get_info())
    out = {"platform": "bilibili", "title": info.get("title") or "",
           "description": info.get("desc") or "", "subtitle": ""}
    _log("INFO", "bilibili_info_ok", title_len=len(out["title"]), description_len=len(out["description"]))
    try:
        aid = info.get("aid")
        cid = info["pages"][0]["cid"]
        dm = httpx.get("https://api.bilibili.com/x/v2/dm/view",
                       params={"aid": aid, "oid": cid, "type": 1},
                       headers=_BILI_HEADERS, timeout=20).json()
        if dm.get("code") != 0:
            raise RuntimeError(f"dm/view code={dm.get('code')} message={dm.get('message')}")
        tracks = (((dm.get("data") or {}).get("subtitle") or {}).get("subtitles") or [])
        tracks = [t for t in tracks
                  if t.get("subtitle_url") and _bili_track_belongs(t["subtitle_url"], aid, cid)]
        if tracks:
            tracks.sort(key=_bili_track_rank)
            sub_url = tracks[0]["subtitle_url"]
            sub_url = "https:" + sub_url if sub_url.startswith("//") else sub_url
            body = httpx.get(sub_url, timeout=20, headers=_BILI_HEADERS).json().get("body", [])
            out["subtitle"] = "\n".join(x.get("content", "") for x in body).strip()
            _log("INFO", "bilibili_subtitle_ok", subtitle_len=len(out["subtitle"]))
        else:
            _log("WARNING", "bilibili_subtitle_empty")
    except Exception as e:  # 字幕拿不到不算失败：标题和简介仍有用
        _log(
            "WARNING", "bilibili_subtitle_failed",
            f"[refs] B站字幕获取失败: {e}",
            traceback=traceback.format_exc(),
        )
    return out


def main():
    if len(sys.argv) < 2:
        print("用法: python cli/refs.py <视频URL>", file=sys.stderr)
        sys.exit(2)
    url = sys.argv[1]
    started = time.time()
    log_file = _ensure_log_file()
    _log(
        "INFO", "refs_start",
        url=url,
        cwd=os.getcwd(),
        python=sys.executable,
        argv=sys.argv,
        yt_dlp_version=_package_version("yt-dlp"),
        log_file=log_file,
    )
    result = {"status": "fail", "platform": "", "title": "", "description": "", "subtitle": "", "error": None}
    tee = _LogTee(_REAL_STDERR, log_file)
    try:
        with contextlib.redirect_stdout(tee), contextlib.redirect_stderr(tee):
            _log("INFO", "yt_dlp_update_begin", last_check=_last_check_date())
            from utils.sys import ensure_yt_dlp_updated
            ensure_yt_dlp_updated()
            _log("INFO", "yt_dlp_update_end", yt_dlp_version=_package_version("yt-dlp"))
            low = url.lower()
            data = _bilibili(url) if ("bilibili.com" in low or "b23.tv" in low) else _youtube(url)
        result.update(data, status="ok")
    except Exception as e:
        _log(
            "ERROR", "refs_failed",
            f"{type(e).__name__}: {e}",
            traceback=traceback.format_exc(),
        )
        result["error"] = f"{type(e).__name__}: {e}"[:500]
    _log(
        "INFO", "refs_end",
        status=result["status"],
        elapsed_seconds=round(time.time() - started, 3),
        platform=result.get("platform"),
        title_len=len(result.get("title") or ""),
        description_len=len(result.get("description") or ""),
        subtitle_len=len(result.get("subtitle") or ""),
        error=result.get("error"),
    )
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
