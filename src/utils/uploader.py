"""B 站上传核心逻辑：供 web 控制器和 cli 脚本共用。

- prepare_upload_meta: 从 DB record 构造 VideoMeta + VideoUploaderPage
- do_upload_to_bili: 执行上传（含事件监听、进度回调），返回 (success, error, upload_result)
- check_bili_cookie_preflight: 上传前 cookie 预检（archive/pre 接口）
"""

import os
import requests
import bilibili_api
from bilibili_api import video_uploader, Credential
from bilibili_api.video_uploader import VideoUploaderEvents

from utils.sys import join_root_path, find_cover_images, extract_cover_from_video
from utils.stringUtil import sanitize_title_for_bilibili, cleaned_text
from utils.account import ensure_bili_cookies, AccountUtil


def _preflight_bili_cookie(cookies: dict) -> tuple[bool, str]:
    """用真实投稿接口 archive/pre 验证 cookie，避免走到 uploader.start() 才 403。
    返回 (ok, error_message)。失败时尝试自动刷新 cookie 重试一次。
    """
    sess = requests.Session()
    sess.cookies.set("SESSDATA", cookies['SESSDATA'])
    sess.cookies.set("bili_jct", cookies['bili_jct'])
    sess.cookies.set("buvid3", cookies['buvid3'])
    sess.headers["User-Agent"] = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    sess.headers["Referer"] = "https://member.bilibili.com/platform/upload/video/frame"
    sess.headers["Origin"] = "https://member.bilibili.com"

    def _check():
        r = sess.get("https://member.bilibili.com/x/vupre/web/archive/pre",
                     params={"lang": "cn"}, timeout=10)
        return r.json()

    try:
        pre = _check()
        if pre.get("code") == 0:
            return True, ""
        # 尝试自动刷新 cookie 后重试
        if ensure_bili_cookies(force=True):
            bili = AccountUtil(config_path=join_root_path("config/bili_cookie.json"))
            new_cookies = bili.verify_cookie()
            cookies.update({
                'SESSDATA': new_cookies['SESSDATA'],
                'bili_jct': new_cookies['bili_jct'],
                'buvid3': new_cookies['buvid3'],
            })
            sess.cookies.set("SESSDATA", cookies['SESSDATA'])
            sess.cookies.set("bili_jct", cookies['bili_jct'])
            sess.cookies.set("buvid3", cookies['buvid3'])
            pre2 = _check()
            if pre2.get("code") == 0:
                return True, ""
            return False, (f"B 站 cookie 已失效或无权限（code={pre2.get('code')} "
                          f"{pre2.get('message')}），请更新 config/bili_cookie.json")
        return False, (f"B 站 cookie 已失效或无权限（code={pre.get('code')} "
                      f"{pre.get('message')}），自动刷新失败，请检查浏览器 profile 登录态")
    except Exception as e:
        # 预检网络异常不阻塞上传
        print(f"[upload] B 站预检异常（继续上传）: {e}")
        return True, ""


def prepare_upload_meta(record: dict, video_path: str) -> dict:
    """从 DB record 构造上传所需的 meta、page、credential。
    返回 dict 包含 title, desc, tid, tags, cover, meta, page, credential。
    """
    save_dir = os.path.dirname(video_path)
    orig_id = record['origin_id']
    cover = find_cover_images(save_dir, orig_id)
    if not cover:
        cover_path = os.path.join(save_dir, f"{orig_id}.jpg")
        if extract_cover_from_video(video_path, cover_path):
            cover = cover_path

    title = sanitize_title_for_bilibili(cleaned_text(record['title']), max_len=80)
    origin_name = record.get('title') or ''
    desc = f"via. {record['origin_url']} | {origin_name}"
    tid = record['tid'] if record.get('tid') else 231
    tags = record['tags'].split(',') if record.get('tags') and len(record['tags']) else ['youtube']

    meta = video_uploader.VideoMeta(
        tid=tid,
        original=True,
        source='youtube',
        no_reprint=True,
        title=title,
        tags=tags,
        desc=desc,
        cover=cover or '',
    )
    page = video_uploader.VideoUploaderPage(
        path=video_path,
        title=title,
        description=desc,
    )
    return {
        'title': title,
        'desc': desc,
        'tid': tid,
        'tags': tags,
        'cover': cover,
        'meta': meta,
        'page': page,
    }


async def do_upload_to_bili(record: dict, video_path: str, cookies: dict,
                            progress_callback=None) -> tuple[bool, str, dict]:
    """执行 B 站上传。
    
    Args:
        record: DB record dict（需含 title, origin_url, origin_id, save_path, tid, tags）
        video_path: 视频文件路径
        cookies: {'SESSDATA', 'bili_jct', 'buvid3'}
        progress_callback: 可选，async def callback(event_name, data) 用于进度上报
    
    Returns:
        (success, error_message, upload_result)
        upload_result 包含 aid/bvid（成功时）
    """
    if not os.path.exists(video_path):
        return False, f'视频文件不存在: {video_path}', {}

    credential = Credential(
        sessdata=cookies['SESSDATA'],
        bili_jct=cookies['bili_jct'],
        buvid3=cookies['buvid3'],
    )

    prepared = prepare_upload_meta(record, video_path)
    uploader = video_uploader.VideoUploader([prepared['page']], prepared['meta'], credential)

    success = False
    upload_result = {}
    error_msg = ''

    @uploader.on("__ALL__")
    async def ev(data):
        nonlocal success, error_msg
        name = data.get('name')
        if name == VideoUploaderEvents.COMPLETED.value:
            success = True
            ep_data = data.get('data') or ()
            if ep_data and isinstance(ep_data[0], dict):
                upload_result.update(ep_data[0])
        elif name == VideoUploaderEvents.FAILED.value:
            error_msg = 'B 站上传失败'
        elif progress_callback:
            await progress_callback(name, data)

    try:
        await uploader.start()
    except bilibili_api.exceptions.NetworkException:
        return False, 'bilibili_api 403，请更新 cookie 信息', {}
    except bilibili_api.exceptions.ResponseCodeException:
        return False, '需要输入验证码，请稍后再投稿', {}
    except Exception as e:
        import traceback
        traceback.print_exc()
        return False, str(e), {}

    if success:
        return True, '', upload_result
    return False, error_msg or '上传失败', {}
