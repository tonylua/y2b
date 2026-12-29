"""上传控制器：处理视频上传到 B 站。"""

import os
import re
import json
import time
import asyncio
from datetime import datetime
from pathlib import Path

from flask import request, session, flash, redirect, url_for

from utils.db import VideoDB
from utils.constants import VideoStatus, VideoSource, BiliStatus
from utils.progress import download_progress, DownloadStage
from utils.sys import join_root_path
from utils.account import ensure_bili_cookies


def do_upload(video_id):
    """执行上传任务，返回 (success, error_message)。"""
    db = VideoDB()
    record = db.query_video_by_id(video_id)
    if not record:
        return False, '视频不存在'

    if record['status'] != VideoStatus.DOWNLOADED:
        return False, f'视频状态异常：{record["status"]}'

    try:
        download_progress.init_progress(video_id)
        download_progress.update_stage(video_id, DownloadStage.UPLOADING, 75, '准备上传到B站')

        # 上传前快速预检：用真实投稿接口 archive/pre 验证 cookie，避免走到 uploader.start() 才 403
        try:
            import requests
            _sess = requests.Session()
            _sess.cookies.set("SESSDATA", session['SESSDATA'])
            _sess.cookies.set("bili_jct", session['bili_jct'])
            _sess.cookies.set("buvid3", session['buvid3'])
            _sess.headers["User-Agent"] = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
            _sess.headers["Referer"] = "https://member.bilibili.com/platform/upload/video/frame"
            _sess.headers["Origin"] = "https://member.bilibili.com"
            _r = _sess.get("https://member.bilibili.com/x/vupre/web/archive/pre",
                           params={"lang": "cn"}, timeout=10)
            _pre = _r.json()
            if _pre.get("code") != 0:
                # 尝试自动刷新 cookie 后重试一次
                if ensure_bili_cookies(force=True):
                    # 刷新成功，重新加载 session 中的 cookie 并重试
                    from utils.account import AccountUtil
                    _bili = AccountUtil(config_path=join_root_path("config/_bili_cookie.json"))
                    _new_cookies = _bili.verify_cookie()
                    session['SESSDATA'] = _new_cookies['SESSDATA']
                    session['bili_jct'] = _new_cookies['bili_jct']
                    session['buvid3'] = _new_cookies['buvid3']
                    _sess.cookies.set("SESSDATA", session['SESSDATA'])
                    _sess.cookies.set("bili_jct", session['bili_jct'])
                    _sess.cookies.set("buvid3", session['buvid3'])
                    _r2 = _sess.get("https://member.bilibili.com/x/vupre/web/archive/pre",
                                    params={"lang": "cn"}, timeout=10)
                    _pre2 = _r2.json()
                    if _pre2.get("code") != 0:
                        msg = (f"B 站 cookie 已失效或无权限（code={_pre2.get('code')} "
                               f"{_pre2.get('message')}），请更新 config/_bili_cookie.json")
                        download_progress.set_error(video_id, msg)
                        db.update_video(video_id, status=VideoStatus.ERROR)
                        return False, msg
                    # 刷新成功，继续上传
                else:
                    msg = (f"B 站 cookie 已失效或无权限（code={_pre.get('code')} "
                           f"{_pre.get('message')}），自动刷新失败，请检查浏览器 profile 登录态")
                    download_progress.set_error(video_id, msg)
                    db.update_video(video_id, status=VideoStatus.ERROR)
                    return False, msg
        except Exception as e:
            # 预检网络异常不阻塞上传，交给 uploader 自己的错误处理
            print(f"[upload] B 站预检异常（继续上传）: {e}")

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

        # Upload metadata
        upload_meta = {
            'title': title,
            'desc': desc,
            'tid': tid,
            'tags': tags,
            'copyright': 2,  # 转载
            'cover': record.get('cover_url', ''),
            'cover43': record.get('cover_url', ''),
        }

        # 若存在视频集合，先获取或创建 collection
        collection_name = record.get('collection_name')
        collection_id = record.get('collection_id')
        if collection_name and not collection_id:
            # 尝试获取已有合集
            from utils.account import get_season_list, create_season
            seasons = get_season_list(credential)
            for s in seasons:
                if s.get('name') == collection_name:
                    collection_id = s.get('id')
                    db.update_video(video_id, collection_id=collection_id)
                    break
            if not collection_id:
                # 创建新合集
                try:
                    collection_id = create_season(collection_name, credential)
                    db.update_video(video_id, collection_id=collection_id)
                    print(f"[upload] 已创建合集: {collection_name} (id={collection_id})")
                except Exception as e:
                    print(f"[upload] 创建合集失败（继续上传）: {e}")

        # Start upload
        from bilibili_api import VideoUploader, VideoMeta
        uploader = VideoUploader(
            meta=VideoMeta(
                title=title,
                desc=desc,
                tid=tid,
                tags=tags,
                cover=record.get('cover_url', ''),
            ),
            credential=credential,
        )

        video_path = record['save_path']
        if not os.path.exists(video_path):
            return False, f'视频文件不存在: {video_path}'

        # Upload file
        await uploader.upload([video_path])
        
        # Wait for upload completion
        await uploader.wait_for_upload()
        
        # Submit video
        result = await uploader.submit()
        
        if result.get('code') == 0:
            bvid = result.get('data', {}).get('bvid', '')
            aid = result.get('data', {}).get('aid', '')
            
            # Update database
            db.update_video(
                video_id,
                status=VideoStatus.UPLOADED,
                bili_status=BiliStatus.NORMAL,
                bvid=bvid,
                aid=aid,
                upload_time=datetime.now(),
            )
            
            # 若有合集，添加到合集
            if collection_id:
                try:
                    from utils.account import add_video_to_season
                    add_video_to_season(collection_id, aid, credential)
                    print(f"[upload] 已添加到合集 id={collection_id}")
                except Exception as e:
                    print(f"[upload] 添加到合集失败: {e}")
            
            download_progress.update_stage(video_id, DownloadStage.COMPLETED, 100, '上传完成')
            return True, None
        else:
            error_msg = result.get('message', '上传失败')
            db.update_video(video_id, status=VideoStatus.ERROR)
            return False, error_msg
            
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
        return redirect(url_for('list'))
    
    # 检查是否已登录 B 站
    if 'SESSDATA' not in session:
        flash('请先登录 B 站', 'danger')
        return redirect(url_for('list'))
    
    success, error = await do_upload(video_id)
    if success:
        flash('上传成功', 'success')
    else:
        flash(f'上传失败: {error}', 'danger')
    
    return redirect(url_for('list'))
