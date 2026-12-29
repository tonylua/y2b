import os
import subprocess
import traceback
import asyncio
import threading
import time
from datetime import datetime
from flask import request, render_template, jsonify
from yt_dlp import YoutubeDL
from forms.download import YouTubeDownloadForm
from utils.stringUtil import clean_reship_url
from utils.account import AccountUtil, get_youtube_info, base_ydl_opts, ensure_youtube_cookies, is_bot_check_error
from utils.constants import VideoStatus, DownloadStage
from utils.sys import join_root_path
from utils.db import VideoDB
from utils.progress import download_progress
from utils.logger import structured_logger
from .upload import do_upload


def _webp_thumb_path(video_path: str) -> str:
    return os.path.splitext(video_path)[0] + '.webp'


def _ensure_webp_thumbnail(video_path: str):
    """保证 <视频名>.webp 存在（list 页 poster 用）。

    yt-dlp 的 outtmpl 带 .tmp，缩略图会被写成 *.tmp.webp，
    且会被 clean_all_temp_video_files 在下次启动时清掉；
    文件已存在跳过下载时 yt-dlp 根本不执行，也需要兜底。
    """
    thumb = _webp_thumb_path(video_path)
    if os.path.exists(thumb):
        return
    try:
        result = subprocess.run(
            ['ffmpeg', '-y', '-ss', '00:00:01', '-i', video_path,
             '-vframes', '1', '-q:v', '2', thumb],
            capture_output=True, timeout=60)
        if result.returncode == 0 and os.path.exists(thumb):
            print(f"已生成封面: {thumb}")
        else:
            print(f"ffmpeg 生成封面失败: {result.stderr.decode('utf-8', 'ignore')[-300:]}")
    except Exception as e:
        print(f"生成封面失败（不影响主流程）: {e}")


async def run_yt_dlp(session, url, video_id, ydl_opts, final_save_path, temp_save_path):
    # keep prior progress value when entering downloading stage to avoid visible reset
    existing = download_progress.get_progress(video_id)
    existing_pct = existing.get('progress', 0) if existing else 0
    download_progress.update_stage(video_id, DownloadStage.DOWNLOADING_VIDEO, max(existing_pct, 15), '开始下载视频')

    download_start_time = time.time()

    if os.path.exists(final_save_path):
        print("文件已存在，跳过下载")
        download_progress.update_stage(video_id, DownloadStage.DOWNLOADING_VIDEO, 50, '使用已存在的视频文件')
        file_size = os.path.getsize(final_save_path)
        structured_logger.log_download_complete(video_id, 0, file_size)
        _ensure_webp_thumbnail(final_save_path)
    else:
        # attach a progress hook so we can update UI with percent during download
        def _ydl_progress_hook(d):
            try:
                status = d.get('status')
                if status == 'downloading':
                    total = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
                    downloaded = d.get('downloaded_bytes') or 0
                    # Map download progress to 15-50% range
                    percent = 15 + int((downloaded * 35 / total)) if total else 15
                    eta = d.get('eta')
                    speed = d.get('speed')
                    msg = ''
                    if eta is not None:
                        msg = f"ETA {eta}s"
                    elif speed:
                        msg = f"{speed / 1024 / 1024:.2f} MB/s" if speed > 1024*1024 else f"{speed / 1024:.2f} KB/s"
                    download_progress.update_stage(video_id, DownloadStage.DOWNLOADING_VIDEO, percent, msg)
                elif status == 'finished':
                    download_progress.update_stage(video_id, DownloadStage.DOWNLOADING_VIDEO, 50, 'yt-dlp: finished')
            except Exception:
                pass

        local_opts = dict(ydl_opts) if ydl_opts else {}
        hooks = list(local_opts.get('progress_hooks') or [])
        hooks.append(_ydl_progress_hook)
        local_opts['progress_hooks'] = hooks

        with YoutubeDL(local_opts) as ydl:
            print("开始下载...", video_id)
            try:
                try:
                    ydl.download([url])
                except Exception as dl_err:
                    if is_bot_check_error(dl_err) and ensure_youtube_cookies(force=True):
                        print('YouTube 触发 bot 检查，已刷新 cookie，重试下载...')
                        with YoutubeDL(local_opts) as ydl_retry:
                            ydl_retry.download([url])
                    else:
                        raise

                if os.path.exists(temp_save_path):
                    os.rename(temp_save_path, final_save_path)
                    print(f"文件已重命名: {temp_save_path} -> {final_save_path}")
                    # yt-dlp 把缩略图写成 <outtmpl去扩展名>.webp（即 .tmp.webp），
                    # 视频重命名后同步改名，否则 list 页 poster 永远 404，
                    # 且 .tmp.webp 会被启动清理逻辑删掉
                    temp_thumb = _webp_thumb_path(temp_save_path)
                    final_thumb = _webp_thumb_path(final_save_path)
                    if os.path.exists(temp_thumb) and not os.path.exists(final_thumb):
                        try:
                            os.rename(temp_thumb, final_thumb)
                        except OSError:
                            pass
                    _ensure_webp_thumbnail(final_save_path)
                    download_progress.update_stage(video_id, DownloadStage.DOWNLOADING_VIDEO, 50, '视频下载完成')

                    # 记录下载完成
                    download_duration = time.time() - download_start_time
                    file_size = os.path.getsize(final_save_path)
                    structured_logger.log_download_complete(video_id, download_duration, file_size)
                else:
                    raise Exception(f"临时文件不存在: {temp_save_path}")
            except Exception as e:
                if os.path.exists(temp_save_path):
                    print(f"保留临时文件以便恢复: {temp_save_path}")
                raise e

    download_progress.update_stage(video_id, DownloadStage.PREPARING_UPLOAD, 50, '准备上传')
    # do_upload 返回 (success, error)；必须原样透传，
    # 否则上传/字幕失败也会被上层当成成功，前端显示 100%
    return await do_upload(session, video_id)


async def yt_dlp_worker(session, url, video_id, ydl_opts, final_save_path, temp_save_path):
    try:
        return await run_yt_dlp(session, url, video_id, ydl_opts, final_save_path, temp_save_path)
    except Exception as e:
        traceback.print_exc()
        print('run_yt_dlp ERR', e, video_id)
        download_progress.set_error(video_id, str(e))
        db = VideoDB()
        db.update_video(video_id, status=VideoStatus.ERROR)
        return False, e


def yt_dlp_sync_wrapper(*args):
    return asyncio.run(yt_dlp_worker(*args))


def download_controller(session, url):
    user = session['login_name']

    try:
        bili = AccountUtil(config_path=join_root_path("config/bili_cookie.json"))
        bili_cookies = bili.verify_cookie()
        print("bilibili 登录信息有效：%s" % bili_cookies['user_name'])
    except Exception as e:
        raise(e)

    args = {
        "sessdata": bili_cookies['SESSDATA'],
        "bili_jct": bili_cookies['bili_jct'],
        "buvid3": bili_cookies['buvid3'],
        "video_url": url
    }
    form = YouTubeDownloadForm(**args)

    if form.validate_on_submit():
        # Note: for bilingual subtitles, we download English first (YouTube auto-generated
        # Chinese is low quality), then translate with LLM in subtitle.py
        subtitle_map = {
            'en': "en",
            'cn': "zh-Hans",
            'bilingual': "en",
        }
        need_subtitle = request.form.get('need_subtitle')
        session['need_subtitle'] = need_subtitle
        subtitle_locale = subtitle_map.get(need_subtitle, '')

        video_url = clean_reship_url(request.form.get('video_url'))
        session['video_url'] = video_url

        session['resolution'] = request.form.get('resolution')
        session['SESSDATA'] = request.form.get('sessdata')
        session['bili_jct'] = request.form.get('bili_jct')
        session['buvid3'] = request.form.get('buvid3')
        session['auto_upload'] = request.form.get('auto_upload')
        session['tid'] = request.form.get('tid')
        session['tags'] = request.form.get('tags')

        temp_id = f"temp_{datetime.now().strftime('%Y%m%d%H%M%S')}"
        download_progress.start_progress(temp_id, '正在准备...')
        download_progress.update_stage(temp_id, DownloadStage.PREPARING, 0, '正在初始化...')

        print('准备处理下载请求...')
        current_session = session._get_current_object()
        
        def background_task():
            video_id = None
            temp_save_path = None
            try:
                download_progress.update_stage(temp_id, DownloadStage.FETCHING_INFO, 5, '正在获取视频信息...')
                info = get_youtube_info(video_url)
                orig_id = info["id"]
                from utils.stringUtil import sanitize_title
                safe_title = sanitize_title(info.get("title", ""))
                current_session['origin_title'] = safe_title
                current_session['origin_id'] = orig_id
                current_session['origin_file_size'] = info["file_size"]
                print("获取了视频标题等...", info)

                current_session['save_video'] = f"{orig_id}.{current_session['resolution']}.mp4"
                final_save_path = os.path.join(current_session['save_dir'], current_session['save_video'])
                temp_save_path = os.path.join(current_session['save_dir'], f"{orig_id}.{current_session['resolution']}.tmp.mp4")
                save_srt = os.path.join(current_session['save_dir'], f"{orig_id}.{subtitle_locale}.srt") if subtitle_locale else ''

                # 字幕统一交给 add_subtitle 下载（带重试和多来源回退）；
                # 在这里让 yt-dlp 顺带下载字幕时，字幕 429 会中断整个视频下载。
                opts = {
                    **base_ydl_opts(),
                    'writesubtitles': False,
                    'writethumbnail': True,
                    'outtmpl': temp_save_path,
                    'format': f"bv*[height<={current_session['resolution']}][ext=mp4]+ba[ext=m4a]/b[ext=mp4]",
                    'continuedl': True,
                    'retries': 10,
                    'fragment_retries': 10,
                }

                db = VideoDB()
                existing_video = db.query_video_by_origin_id(user, orig_id)
                if existing_video:
                    video_id = existing_video['id']
                    print(f"Video {orig_id} already exists for user {user}; reusing record {video_id}")
                    # Clear any stale progress state from previous attempt
                    download_progress.remove_progress(str(video_id))
                    db.update_video(video_id, save_path=final_save_path, save_srt=save_srt, subtitle_lang=need_subtitle, status=VideoStatus.DOWNLOADING)
                else:
                    video_id = db.create_video(
                        user=user,
                        origin_id=orig_id,
                        origin_url=video_url,
                        save_path=final_save_path,
                        save_srt=save_srt,
                        title=safe_title,
                        subtitle_lang=need_subtitle
                    )
                    db.update_video(video_id, status=VideoStatus.DOWNLOADING)

                download_progress.update_video_id(temp_id, str(video_id))
                download_progress.update_stage(str(video_id), DownloadStage.FETCHING_INFO, 15, '视频信息获取完成')

                # 记录下载开始
                structured_logger.log_download_start(
                    str(video_id), video_url, user,
                    current_session['resolution'], need_subtitle
                )

                print('准备下载', video_id, '\n', opts)

                result = yt_dlp_sync_wrapper(
                    current_session,
                    video_url,
                    str(video_id),
                    opts,
                    final_save_path,
                    temp_save_path
                )
                is_succ, msg = result
                if is_succ:
                    download_progress.complete_progress(str(video_id))
                else:
                    download_progress.set_error(str(video_id), str(msg))
            except KeyboardInterrupt:
                print("\n用户中断了后台任务")
                if temp_save_path and os.path.exists(temp_save_path):
                    os.remove(temp_save_path)
                    print(f"已清理临时文件: {temp_save_path}")
                if video_id:
                    download_progress.set_error(str(video_id), '用户中断操作')
                    db = VideoDB()
                    db.update_video(video_id, status=VideoStatus.ERROR)
                else:
                    download_progress.set_error(temp_id, '用户中断操作')
            except Exception as e:
                traceback.print_exc()
                print(f'后台任务出错: {e}')
                if temp_save_path and os.path.exists(temp_save_path):
                    os.remove(temp_save_path)
                    print(f"已清理临时文件: {temp_save_path}")
                if video_id:
                    download_progress.set_error(str(video_id), str(e))
                    db = VideoDB()
                    db.update_video(video_id, status=VideoStatus.ERROR)
                else:
                    download_progress.set_error(temp_id, str(e))

        thread = threading.Thread(target=background_task)
        thread.daemon = True
        thread.start()
        
        return jsonify({'video_id': temp_id, 'status': 'started'})

    return render_template('download.html', form=form)
