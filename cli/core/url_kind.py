"""URL 类型识别：判断链接是 YouTube / B站 / 图片 / 其他。"""

from urllib.parse import urlsplit


def video_platform(url: str) -> str | None:
    """返回 'youtube' / 'bilibili' / None。"""
    host = (urlsplit(url).hostname or "").lower()
    if host.endswith("bilibili.com") or host == "b23.tv":
        return "bilibili"
    if host.endswith("youtube.com") or host == "youtu.be":
        return "youtube"
    return None


def is_video(url: str) -> bool:
    return video_platform(url) is not None


def is_probably_image(url: str) -> bool:
    """启发式判断：非视频 URL 且路径/扩展名像图片。"""
    if is_video(url):
        return False
    path = urlsplit(url).path.lower()
    return any(path.endswith(ext) for ext in
               (".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".avif", ".bmp"))
