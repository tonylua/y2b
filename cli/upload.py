import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import asyncio
import argparse
from common import setup_path, load_bili_cookies, cli_progress, cli_progress_done

setup_path()

from utils.db import VideoDB
from utils.constants import VideoStatus
from utils.uploader import _preflight_bili_cookie, do_upload_to_bili, prepare_upload_meta
from utils.bili_season import add_to_season_from_config


async def do_cli_upload(record, cookies):
    video_id = record['id']
    video_path = record['save_path']

    if not os.path.exists(video_path):
        print(f"错误: 视频文件不存在 {video_path}")
        return False

    # cookie 预检
    ok, err = _preflight_bili_cookie(cookies)
    if not ok:
        print(f"\n{err}")
        return False

    db = VideoDB()
    db.update_video(video_id, status=VideoStatus.UPLOADING)

    async def progress_cb(event_name, data):
        if event_name == 'UPLOAD':
            progress = data.get('data', {}).get('p', 0)
            cli_progress(75 + int(progress * 0.2), f'上传中 {progress}%')

    print("开始上传...")
    success, error, upload_result = await do_upload_to_bili(
        record, video_path, cookies, progress_callback=progress_cb)

    if success:
        cli_progress(100, '上传完成')
        cli_progress_done()

        prepared = prepare_upload_meta(record, video_path)
        db.update_video(video_id, status=VideoStatus.UPLOADED,
                       title=prepared['title'], desc=prepared['desc'],
                       tid=prepared['tid'],
                       tags=','.join(prepared['tags']) if isinstance(prepared['tags'], list) else prepared['tags'])

        # 按配置把视频加入合集（config/upload.json；未配置则静默跳过）
        try:
            ok, msg = add_to_season_from_config(
                cookies, upload_result.get('aid'), upload_result.get('bvid'), prepared['title'])
            if msg:
                print('合集:', '成功' if ok else '失败', '-', msg)
        except Exception as e:
            print(f'加入合集失败(不影响上传结果): {e}')
        return True

    print(f"\n上传失败: {error}")
    db.update_video(video_id, status=VideoStatus.ERROR)
    return False


def main():
    parser = argparse.ArgumentParser(description='上传视频到 Bilibili')
    parser.add_argument('video_id', help='数据库记录 ID')
    args = parser.parse_args()

    video_id = args.video_id

    db = VideoDB()
    record = db.read_video(video_id)
    if not record:
        print(f"错误: 找不到 video_id={video_id} 的记录")
        return

    video_path = record['save_path']
    if not os.path.exists(video_path):
        print(f"错误: 视频文件不存在 {video_path}")
        return

    print(f"视频: {record['title']}")
    print(f"文件: {video_path}")

    print("验证 Bilibili cookie...")
    cookies = load_bili_cookies()
    print(f"登录用户: {cookies.get('user_name', 'unknown')}")

    success = asyncio.run(do_cli_upload(record, cookies))
    if success:
        print("\n上传成功!")


if __name__ == '__main__':
    main()
