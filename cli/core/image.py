"""图片下载：httpx 直连，失败时走系统代理重试。"""

import os
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

import httpx

_IMAGE_MAX_BYTES = 80 * 1024 * 1024
_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}
_MIME_EXT = {
    "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
    "image/gif": ".gif", "image/svg+xml": ".svg", "image/avif": ".avif",
}


def _safe_name(url: str) -> str:
    tail = unquote(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])
    tail = re.sub(r"[^\w.\-一-鿿]+", "_", tail).strip("._") or "img"
    if len(tail) > 60:
        tail = tail[:60]
    return tail


def _resolve_proxy() -> str | None:
    return (os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
            or os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy"))


def _fetch_image(url: str) -> httpx.Response:
    """直连优先；失败再走系统代理重试一次。"""
    try:
        resp = httpx.get(url, timeout=60, follow_redirects=True, headers=_UA)
        resp.raise_for_status()
        return resp
    except Exception:
        proxy = _resolve_proxy()
        if not proxy:
            raise
        resp = httpx.get(url, timeout=60, follow_redirects=True, headers=_UA, proxy=proxy)
        resp.raise_for_status()
        return resp


def _ext_for(url: str, ctype: str) -> str:
    ext = _MIME_EXT.get(ctype)
    if ext:
        return ext
    m = re.search(r"\.(jpe?g|png|webp|gif|svg|avif|bmp)(?:$|\?)",
                  urlsplit(url).path, re.I)
    if m:
        return "." + m.group(1).lower().replace("jpeg", "jpg")
    return ".jpg"


def download_image(url: str, outdir: Path) -> str:
    """下载图片到 outdir，返回落盘文件路径。失败抛异常。"""
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    print(f"[image] 图片下载：{url}", flush=True)

    resp = _fetch_image(url)
    if len(resp.content) > _IMAGE_MAX_BYTES:
        raise RuntimeError(f"图片过大（>{_IMAGE_MAX_BYTES // 1048576}MB）")

    ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
    ext = _ext_for(url, ctype)
    name = _safe_name(url)
    if not re.search(r"\." + ext.lstrip("."), name, re.I):
        name += ext

    dest = outdir / name
    n = 1
    while dest.exists():
        stem, _, suffix = name.rpartition(".")
        name = f"{stem}_{n}.{suffix}"
        dest = outdir / name
        n += 1

    dest.write_bytes(resp.content)
    print(f"[image] → {dest}", flush=True)
    return str(dest)
