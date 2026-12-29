"""上传控制器：处理视频上传到 B 站。"""

import os
from flask import request, flash, redirect, url_for

from utils.db import VideoDB
from utils.constants import VideoStatus, DownloadStage
from utils.progress import download_progress
from utils.subtitle import add_subtitle
from utils.uploader import _preflight_bili_cookie, do_upload_to_bili, prepare_upload_meta
from utils.bili_season import add_to_season_from_config
from utils.stringUtil import cleaned_text, sanitize_title


async def do_upload(session, video_id, auto_upload=None):
    """执行上传任务，返回 (success, error_message)。

    auto_upload: None 时从 session 读取（download 流程）；
                 True 时强制上传（/upload 路由手动触发）。
    """
    db = VideoDB()
    record = db.read_video(video_id)
    if not record:
        return False, '视频不存在'

    # 允许 DOWNLOADING（download 流程中调用）和 DOWNLOADED（手动上传）
    if record['status'] not in (VideoStatus.DOWNLOADING, VideoStatus.DOWNLOADED):
        return False, f'视频状态异常：{record["status"]}'

    origin_video_path = record['save_path']
    if not os.path.exists(origin_video_path):
        return False, f'视频文件不存在: {origin_video_path}'
    video_path = origin_video_path
    title = record['title']
    orig_id = record['origin_id']
    subtitles_path = ''

    print(f"准备上传 {video_id} {title}")
    download_progress.update_stage(video_id, DownloadStage.PREPARING_UPLOAD, 50, '准备上传')

    try:
        # 字幕处理：下载/翻译/烧录，生成 *.with_srt.mp4
        need_subtitle = record.get('subtitle_lang')
        if need_subtitle:
            download_progress.update_stage(video_id, DownloadStage.PROCESSING_SUBTITLE, 55, '开始处理字幕')

            def subtitle_progress_callback(percent: int, message: str):
                # subtitle.py 内部进度范围 26-39%，映射到 55-75%
                clamped = max(26, min(39, percent))
                mapped_percent = 55 + int((clamped - 26) * 20 / 13)
                download_progress.update_stage(video_id, DownloadStage.PROCESSING_SUBTITLE, mapped_percent, message)

            subtitle_result = add_subtitle(
                record=record,
                orig_id=orig_id,
                title=title,
                video_path=video_path,
                origin_video_path=origin_video_path,
                progress_callback=subtitle_progress_callback
            )
            title = subtitle_result['title']
            video_path = subtitle_result['video_path']
            subtitles_path = subtitle_result.get('subtitles_path', '')
            download_progress.update_stage(video_id, DownloadStage.PROCESSING_SUBTITLE, 75, '字幕处理完成')

        # 更新 DB：标题（可能带字幕前缀）、字幕路径。
        # 注意 save_path 保持指向原始 mp4：list 模板用它推导 with_srt 文件名，
        # 改成 with_srt 会让模板拼出 *.with_srt.with_srt.mp4。
        db_update_args = {
            'title': sanitize_title(cleaned_text(title), max_len=80),
            'save_srt': subtitles_path,
        }
        db.update_video(video_id, **db_update_args)
        # 重新读取 record，让后续上传 meta 使用新标题
        record = db.read_video(video_id)

        # auto_upload 关闭时只处理字幕，不上传
        if auto_upload is None:
            auto_upload = session.get('auto_upload')
        if not auto_upload:
            db.update_video(video_id, status=VideoStatus.DOWNLOADED)
            download_progress.complete_progress(video_id)
            return True, None

        download_progress.update_stage(video_id, DownloadStage.UPLOADING, 75, '准备上传到B站')

        # cookie 预检（失败时尝试自动刷新）
        cookies = {
            'SESSDATA': session['SESSDATA'],
            'bili_jct': session['bili_jct'],
            'buvid3': session['buvid3'],
        }
        ok, err = _preflight_bili_cookie(cookies)
        if not ok:
            download_progress.set_error(video_id, err)
            db.update_video(video_id, status=VideoStatus.ERROR)
            return False, err
        # 预检可能刷新了 cookie，同步回 session
        session['SESSDATA'] = cookies['SESSDATA']
        session['bili_jct'] = cookies['bili_jct']
        session['buvid3'] = cookies['buvid3']

        db.update_video(video_id, status=VideoStatus.UPLOADING)

        async def progress_cb(event_name, data):
            if event_name == 'UPLOAD':
                progress = data.get('data', {}).get('p', 0)
                pct = 75 + int(progress * 0.2)
                download_progress.update_stage(video_id, DownloadStage.UPLOADING, pct, f'上传中 {progress}%')

        success, error, upload_result = await do_upload_to_bili(
            record, video_path, cookies, progress_callback=progress_cb)

        if success:
            prepared = prepare_upload_meta(record, video_path)
            db.update_video(
                video_id,
                status=VideoStatus.UPLOADED,
                title=prepared['title'],
                desc=prepared['desc'],
                tid=prepared['tid'],
                tags=','.join(prepared['tags']) if isinstance(prepared['tags'], list) else prepared['tags'],
            )
            # 按 config/upload.json 把视频加入合集（未配置则静默跳过）
            try:
                ok, msg = add_to_season_from_config(
                    cookies, upload_result.get('aid'), upload_result.get('bvid'), prepared['title'])
                if msg:
                    print(f'[upload] 合集: {"成功" if ok else "失败"} - {msg}')
            except Exception as e:
                print(f'[upload] 加入合集失败（不影响上传结果）: {e}')

            download_progress.update_stage(video_id, DownloadStage.COMPLETED, 100, '上传完成')
            return True, None
        else:
            download_progress.set_error(video_id, error)
            db.update_video(video_id, status=VideoStatus.ERROR)
            return False, error

    except Exception as e:
        import traceback
        traceback.print_exc()
        download_progress.set_error(video_id, str(e))
        db.update_video(video_id, status=VideoStatus.ERROR)
        return False, str(e)


async def upload_controller(session):
    """Flask 路由处理器：接收上传请求。"""
    video_id = request.form.get('video_id')
    if not video_id:
        flash('缺少 video_id', 'danger')
        return redirect(url_for('list_page'))

    # 检查是否已登录 B 站
    if 'SESSDATA' not in session:
        flash('请先登录 B 站', 'danger')
        return redirect(url_for('list_page'))

    # 手动上传时强制执行上传（忽略 session 中可能残留的 auto_upload）
    success, error = await do_upload(session, video_id, auto_upload=True)
    if success:
        flash('上传成功', 'success')
    else:
        flash(f'上传失败: {error}', 'danger')

    return redirect(url_for('list_page'))
