"""单条素材下载入口：JSON 输出到 stdout，供批量编排（download.py / grab.py）调用。

用法：
    python cli/download_one.py <url> <outdir> [--kind auto|video|image]

输出：stdout 最后一行是 {"status": "ok"|"fail", "kind", "path", "error"}
过程日志打到 stderr。子进程调用方只解析最后一行 JSON。
"""

import argparse
import json
import os
import sys
from pathlib import Path

_cli_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _cli_dir)
sys.path.insert(0, os.path.join(_cli_dir, 'core'))

from url_kind import video_platform, is_probably_image  # noqa: E402


def _kind(url: str, override: str) -> str:
    if override != "auto":
        return override
    if video_platform(url):
        return "video"
    return "image"


def main() -> int:
    parser = argparse.ArgumentParser(description="下载单个素材（视频/图片）")
    parser.add_argument("url")
    parser.add_argument("outdir")
    parser.add_argument("--kind", choices=["auto", "video", "image"], default="auto")
    args = parser.parse_args()

    url = args.url.strip()
    outdir = Path(args.outdir).resolve()
    outdir.mkdir(parents=True, exist_ok=True)

    result = {"status": "fail", "kind": "", "path": "", "error": ""}
    try:
        kind = _kind(url, args.kind)
        result["kind"] = kind
        if kind == "video":
            if not video_platform(url):
                raise ValueError(f"不是受支持的视频链接：{url}")
            from video import download_video
            path = download_video(url, outdir)
        else:
            from image import download_image
            path = download_image(url, outdir)
        result.update(status="ok", path=path)
    except KeyboardInterrupt:
        result["error"] = "interrupted"
        print(json.dumps(result, ensure_ascii=False), flush=True)
        return 130
    except Exception as e:
        result["error"] = f"{type(e).__name__}: {e}"[:500]
        print(f"[download_one] 失败：{e}", file=sys.stderr, flush=True)

    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
