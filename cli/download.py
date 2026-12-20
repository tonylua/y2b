import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import argparse
from yt_dlp import YoutubeDL
from common import setup_path, get_project_root, cli_progress, cli_progress_done, default_save_dir

setup_path()

from utils.account import get_youtube_info, base_ydl_opts, ensure_youtube_cookies, is_bot_check_error
from utils.stringUtil import sanitize_title, sanitize_filename, clean_reship_url
from utils.sys import ensure_yt_dlp_updated
from utils.db import VideoDB
from utils.constants import VideoStatus


def download_one(url):
    """下载单个视频并写入数据库，成功返回 video_id，失败返回 None。"""
    url = clean_reship_url(url)
    resolution = '1080'
    user = 'cli'

    print(f"正在获取视频信息: {url}")
    info = get_youtube_info(url)
    orig_id = info['id']
    title = sanitize_title(info.get('title', ''))
    file_size = info.get('file_size', 0)
    print(f"视频: {title} ({orig_id})")
    if file_size:
        print(f"预估大小: {file_size / 1024 / 1024:.1f} MB")

    save_dir = default_save_dir()
    # 以正式标题命名，视频 id 作为方括号后缀附加（保留 id 便于封面匹配与查重）。
    # 仅当「标题 + id 后缀」总长仍在 max_len 内时才附加 id，否则只用标题。
    max_len = 80
    safe_title = sanitize_filename(info.get('title', ''), max_len=max_len)
    suffix = f" [{orig_id}]"
    if len(safe_title) + len(suffix) <= max_len:
        base_name = f"{safe_title}{suffix}"
    else:
        base_name = safe_title
    final_save_path = os.path.join(save_dir, f"{base_name}.{resolution}.mp4")
    temp_save_path = os.path.join(save_dir, f"{base_name}.{resolution}.tmp.mp4")

    if os.path.exists(final_save_path):
        print(f"文件已存在，跳过下载: {final_save_path}")
    else:
        def progress_hook(d):
            status = d.get('status')
            if status == 'downloading':
                total = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
                downloaded = d.get('downloaded_bytes') or 0
                percent = int(downloaded * 100 / total) if total else 0
                cli_progress(percent, f"下载中... {downloaded // 1024 // 1024}MB")
            elif status == 'finished':
                cli_progress(100, '下载完成')
                cli_progress_done()

        opts = {
            **base_ydl_opts(),
            'outtmpl': temp_save_path,
            'format': f"bv*[height<={resolution}][ext=mp4]+ba[ext=m4a]/b[ext=mp4]",
            'continuedl': True,
            'retries': 10,
            'fragment_retries': 10,
            'writethumbnail': True,
            'progress_hooks': [progress_hook],
        }

        print("开始下载...")
        with YoutubeDL(opts) as ydl:
            try:
                ydl.download([url])
            except Exception as dl_err:
                if is_bot_check_error(dl_err) and ensure_youtube_cookies(force=True):
                    print('YouTube 触发 bot 检查，已刷新 cookie，重试下载...')
                    with YoutubeDL(opts) as ydl_retry:
                        ydl_retry.download([url])
                else:
                    raise

        if os.path.exists(temp_save_path):
            os.rename(temp_save_path, final_save_path)
        else:
            print(f"错误: 临时文件不存在 {temp_save_path}")
            return None

    db = VideoDB()
    existing = db.query_video_by_origin_id(user, orig_id)
    if existing:
        video_id = existing['id']
        db.update_video(video_id, save_path=final_save_path, status=VideoStatus.DOWNLOADED)
    else:
        video_id = db.create_video(
            user=user,
            origin_id=orig_id,
            origin_url=url,
            save_path=final_save_path,
            save_srt='',
            title=title,
            subtitle_lang=''
        )
        db.update_video(video_id, status=VideoStatus.DOWNLOADED)

    print(f"\n完成! video_id={video_id}")
    print(f"文件: {final_save_path}")
    return video_id


def read_url_file(path):
    urls = []
    with open(path, 'r', encoding='utf-8-sig') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#'):
                urls.append(line)
    return urls


def main():
    parser = argparse.ArgumentParser(description='下载 YouTube 视频（支持批量）')
    parser.add_argument('urls', nargs='*', help='一个或多个 YouTube 视频 URL')
    parser.add_argument('-f', '--file', help='URL 列表文件，每行一个，空行和 # 开头的行会被忽略')
    args = parser.parse_args()

    urls = list(args.urls)
    if args.file:
        try:
            urls.extend(read_url_file(args.file))
        except OSError as e:
            parser.error(f"无法读取文件 {args.file}: {e}")

    # 去重并保持顺序
    urls = list(dict.fromkeys(urls))
    if not urls:
        parser.error("请提供至少一个 URL，或用 -f 指定 URL 列表文件")

    ensure_yt_dlp_updated()

    total = len(urls)
    results = []
    for i, url in enumerate(urls, 1):
        print(f"\n===== [{i}/{total}] {url} =====")
        try:
            video_id = download_one(url)
        except KeyboardInterrupt:
            print("\n已中断")
            break
        except Exception as e:
            print(f"\n下载失败: {e}")
            video_id = None
        results.append((url, video_id))

    if total > 1:
        failed = [url for url, vid in results if vid is None]
        print(f"\n批量完成: 成功 {len(results) - len(failed)}，失败 {len(failed)}，共 {total}")
        for url in failed:
            print(f"  失败: {url}")
        if failed or len(results) < total:
            sys.exit(1)
    elif results and results[0][1] is None:
        sys.exit(1)


if __name__ == '__main__':
    main()
