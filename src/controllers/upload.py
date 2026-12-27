import os
import platform
from flask import request, redirect, url_for, flash
import bilibili_api
from bilibili_api import video_uploader, Credential
from bilibili_api.video_uploader import VideoUploaderEvents
from utils.stringUtil import cleaned_text, truncate_str
from utils.constants import Route, VideoStatus, DownloadStage
from utils.sys import find_cover_images, join_root_path, extract_cover_from_video
from utils.dict import pick
from utils.db import VideoDB
from utils.account import AccountUtil
from utils.subtitle import add_subtitle
from utils.progress import download_progress


async def do_upload(session, video_id):
    db = VideoDB()
    record = db.read_video(video_id)
    title = record['title']
    orig_id = record['origin_id']
    origin_video_path = record['save_path']
    video_path = origin_video_path
    subtitles_path = ''

    print(f"准备上传 {video_id} {title}")
    download_progress.update_stage(video_id, DownloadStage.PREPARING_UPLOAD, 50, '准备上传')

    try:
        # ensure title is cleaned and legal for bilibili (<=80 chars)
        from utils.stringUtil import sanitize_title
        title = sanitize_title(cleaned_text(title), max_len=80)
        save_dir, _ = os.path.split(video_path)

        download_progress.update_stage(video_id, DownloadStage.PREPARING_UPLOAD, 52, '检查封面...')
        cover = find_cover_images(save_dir, orig_id)
        if not cover:
            cover_path = os.path.join(save_dir, f"{orig_id}.jpg")
            if extract_cover_from_video(origin_video_path, cover_path):
                cover = cover_path
                print(f"已从视频提取封面: {cover}")
            else:
                download_progress.set_error(video_id, '封面不存在且无法从视频提取')
                raise FileNotFoundError('封面不存在', record['origin_id'])

        # session 可能因服务重启（SECRET_KEY 每次启动重新生成）而丢失，
        # 优先从数据库记录的 subtitle_lang 读取，session 仅作兜底
        need_subtitle = record.get('subtitle_lang') or session.get('need_subtitle')
        if need_subtitle:
            download_progress.update_stage(video_id, DownloadStage.PROCESSING_SUBTITLE, 55, '开始处理字幕')

            def subtitle_progress_callback(percent: int, message: str):
                # subtitle.py 内部进度范围是 26-39%，映射到 55-75%
                # 公式: 55 + (percent - 26) / (39 - 26) * (75 - 55)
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
            subtitles_path = subtitle_result['subtitles_path']
            download_progress.update_stage(video_id, DownloadStage.PROCESSING_SUBTITLE, 75, '字幕处理完成')

        db_update_args = {
            "title": title,
            "save_cover": cover,
            "save_srt": subtitles_path
        }

        if not session['auto_upload']:
            db_update_args.update({
                "status": VideoStatus.DOWNLOADED
            })
            print("not need auto_upload", db_update_args)
            db.update_video(video_id, **db_update_args)
            download_progress.complete_progress(video_id)
            return True, None

        download_progress.update_stage(video_id, DownloadStage.UPLOADING, 75, '准备上传到B站')

        args = {
            "sessdata": session['SESSDATA'],
            "bili_jct": session['bili_jct'],
            "buvid3": session['buvid3']
        }
        credential = Credential(**args)

        # include full original video name in description alongside origin URL
        origin_name = record.get('origin_title') or record.get('title') or ''
        desc = f"via. {record['origin_url']} | {origin_name}"

        # Ensure the final title passed to the uploader is legal for bilibili
        from utils.stringUtil import sanitize_title_for_bilibili
        title = sanitize_title_for_bilibili(title, max_len=80)
        tid = record['tid'] if record['tid'] else 231
        tags = record['tags'].split(',') if record['tags'] and len(record['tags']) else ['youtube']
        vu_data = {
            'tid': tid,
            'original': True,
            'source': 'youtube',
            'no_reprint': True,
            'title': title,
            'tags': tags,
            'desc': desc,
            'cover': cover
        }
        vu_meta = video_uploader.VideoMeta(**vu_data)
        page = video_uploader.VideoUploaderPage(
            path=video_path,
            title=title,
            description=desc
        )
        uploader = video_uploader.VideoUploader([page], vu_meta, credential)
        bili_cookies = {
            'SESSDATA': session['SESSDATA'],
            'bili_jct': session['bili_jct'],
            'buvid3': session['buvid3'],
        }

        @uploader.on("__ALL__")
        async def ev(data, args=db_update_args):
            if data['name'] == VideoUploaderEvents.COMPLETED.value:
                args.update(pick(vu_data, ["desc", "tid", "tags"]))
                args["status"] = VideoStatus.UPLOADED
                db.update_video(video_id, **args)
                download_progress.complete_progress(video_id)
                print('上传完成', data)
                # 按配置把视频加入合集（config/_upload.json；未配置则静默跳过）
                try:
                    ep_data = data.get('data') or ()
                    result = ep_data[0] if ep_data and isinstance(ep_data[0], dict) else {}
                    from utils.bili_season import add_to_season_from_config
                    ok, msg = add_to_season_from_config(
                        bili_cookies, result.get('aid'), result.get('bvid'), title)
                    if msg:
                        print('合集:', '成功' if ok else '失败', '-', msg)
                except Exception as e:
                    print(f'加入合集失败(不影响上传结果): {e}')
            elif data['name'] == VideoUploaderEvents.FAILED.value:
                args["status"] = VideoStatus.ERROR
                db.update_video(video_id, **args)
                err_data = data.get('data', ())
                err_msg = '上传失败'
                if err_data and len(err_data) > 0:
                    err_info = err_data[0]
                    if isinstance(err_info, dict) and 'err' in err_info:
                        err_msg = f"上传失败: {err_info['err']}"
                    else:
                        err_msg = f"上传失败: {err_info}"
                download_progress.set_error(video_id, err_msg)
                print('上传失败', data)
            else:
                if data['name'] == 'UPLOAD':
                    progress = data.get('data', {}).get('p', 0)
                    # Map upload progress to 75-100% range
                    mapped_percent = 75 + int(progress * 0.25)
                    download_progress.update_stage(video_id, DownloadStage.UPLOADING, mapped_percent, f'上传中 {progress}%')
                print('上传中', data)

        print("开始上传...")
        try:
            db.update_video(video_id, status=VideoStatus.UPLOADING)
            download_progress.update_stage(video_id, DownloadStage.UPLOADING, 77, '开始上传')
            await uploader.start()
        except bilibili_api.exceptions.NetworkException as e:
            msg = "bilibili_api 403，请尝试更新cookie信息"
            download_progress.set_error(video_id, msg)
            db.update_video(video_id, status=VideoStatus.ERROR)
            return False, msg
        except bilibili_api.exceptions.ResponseCodeException as e:
            msg = "需要输入验证码了，请稍后再投稿"
            download_progress.set_error(video_id, msg)
            db.update_video(video_id, status=VideoStatus.ERROR)
            return False, msg
        return True, None
    except KeyboardInterrupt:
        print("\n用户中断了上传流程")
        download_progress.set_error(video_id, '用户中断操作')
        db.update_video(video_id, status=VideoStatus.ERROR)
        raise
    except Exception as e:
        print(f"上传过程出错: {e}")
        download_progress.set_error(video_id, str(e))
        db.update_video(video_id, status=VideoStatus.ERROR)
        raise


async def upload_controller(session):
    session['auto_upload'] = '1'
    try:
        bili = AccountUtil(config_path=join_root_path("config/_bili_cookie.json"))
        bili_cookies = bili.verify_cookie()
        session.update(pick(bili_cookies, ["SESSDATA", "bili_jct", "buvid3"]))
    except Exception as e:
        raise(e)
    video_id = request.form.get('video_id')
    is_succ, msg = await do_upload(session, video_id)
    if not is_succ:
        flash(msg, 'warning')
        return redirect(url_for(Route.LOGIN))
    return redirect(url_for(Route.LIST))
