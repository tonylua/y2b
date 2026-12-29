import os
import re
import sys
import time
import threading
import subprocess
import requests
import json
from json import JSONDecodeError
from typing import List, Dict, Any
from yt_dlp import YoutubeDL
from .stringUtil import cleaned_text
from .sys import join_root_path
from ._exception import CookieException, ExceptionEnum
from .config import get_config, get_bili_config

YOUTUBE_PROXY = get_config('youtube_proxy', 'socks5://127.0.0.1:10808')
_COOKIE_SYNC_STATE = join_root_path('config/.youtube_cookie_sync_state')
_COOKIE_SYNC_SCRIPT = join_root_path('sync_youtube_cookies.py')
_COOKIE_SYNC_INTERVAL = get_config('cookie_sync_interval', 600)
_cookie_sync_lock = threading.Lock()
_BILI_COOKIE_SYNC_STATE = join_root_path('config/.bili_cookie_sync_state')
_BILI_COOKIE_SYNC_SCRIPT = join_root_path('sync_bili_cookies.py')
_BILI_COOKIE_SYNC_INTERVAL = get_config('bili_cookie_sync_interval', 600)
_bili_cookie_sync_lock = threading.Lock()


def ensure_bili_cookies(force: bool = False, timeout: int = 90) -> bool:
    """按需用持久化浏览器 profile 刷新 config/bili_cookie.json。

    - 默认按 Y2B_BILI_COOKIE_SYNC_INTERVAL 秒节流
    - 设置环境变量 Y2B_BILI_COOKIE_AUTO_SYNC=0 可关闭自动同步
    - 返回 True 表示本次实际执行了同步且成功
    """
    if not get_config('bili_cookie_auto_sync', True):
        return False
    if os.environ.get('Y2B_BILI_COOKIE_SYNC_IN_PROGRESS'):
        return False
    if not os.path.exists(_BILI_COOKIE_SYNC_SCRIPT):
        return False

    with _bili_cookie_sync_lock:
        now = time.time()
        if not force and os.path.exists(_BILI_COOKIE_SYNC_STATE):
            try:
                with open(_BILI_COOKIE_SYNC_STATE, 'r', encoding='utf-8') as f:
                    last = float(f.read().strip() or 0)
                if now - last < _BILI_COOKIE_SYNC_INTERVAL:
                    return False
            except Exception:
                pass

        env = dict(os.environ)
        env['Y2B_BILI_COOKIE_SYNC_IN_PROGRESS'] = '1'
        env['PYTHONIOENCODING'] = 'utf-8'
        try:
            result = subprocess.run(
                [sys.executable, _BILI_COOKIE_SYNC_SCRIPT],
                capture_output=True, text=True, timeout=timeout,
                env=env, encoding='utf-8', errors='replace'
            )
            ok = result.returncode == 0
            output = (result.stdout or '').strip()
            if ok:
                print(f"[bili-cookie] {output.splitlines()[-1] if output else 'B 站 cookies 已自动更新'}")
            else:
                detail = (output or result.stderr or '').strip()
                if detail:
                    print(f"[bili-cookie] 自动同步失败: {detail.splitlines()[-1]}")
        except subprocess.TimeoutExpired:
            ok = False
            print(f'[bili-cookie] 自动同步超时（{timeout}s）')
        except Exception as e:
            ok = False
            print(f'[bili-cookie] 自动同步出错: {e}')

        try:
            with open(_BILI_COOKIE_SYNC_STATE, 'w', encoding='utf-8') as f:
                f.write(str(time.time()))
        except Exception:
            pass
        return ok


def is_bot_check_error(error) -> bool:
    """判断 yt-dlp 报错是否属于 YouTube bot 检查 / cookie 失效。"""
    text = str(error).lower()
    return any(k in text for k in (
        'not a bot', 'sign in to confirm', 'confirm you', 'cookies are no longer valid',
        'login required', 'sign in to confirm you',
    ))


def ensure_youtube_cookies(force: bool = False, timeout: int = 90) -> bool:
    """按需用持久化浏览器 profile 刷新 config/youtube_cookies.txt。

    - 默认按 Y2B_COOKIE_SYNC_INTERVAL 秒节流，避免频繁启动浏览器
    - 设置环境变量 Y2B_COOKIE_AUTO_SYNC=0 可关闭自动同步
    - 返回 True 表示本次实际执行了同步且成功
    """
    if not get_config('cookie_auto_sync', True):
        return False
    if os.environ.get('Y2B_COOKIE_SYNC_IN_PROGRESS'):
        return False
    if not os.path.exists(_COOKIE_SYNC_SCRIPT):
        return False

    with _cookie_sync_lock:
        now = time.time()
        if not force and os.path.exists(_COOKIE_SYNC_STATE):
            try:
                with open(_COOKIE_SYNC_STATE, 'r', encoding='utf-8') as f:
                    last = float(f.read().strip() or 0)
                if now - last < _COOKIE_SYNC_INTERVAL:
                    return False
            except Exception:
                pass

        env = dict(os.environ)
        env['Y2B_COOKIE_SYNC_IN_PROGRESS'] = '1'
        env['PYTHONIOENCODING'] = 'utf-8'
        try:
            result = subprocess.run(
                [sys.executable, _COOKIE_SYNC_SCRIPT],
                capture_output=True, text=True, timeout=timeout,
                env=env, encoding='utf-8', errors='replace'
            )
            ok = result.returncode == 0
            output = (result.stdout or '').strip()
            if ok:
                print(f"[cookie] {output.splitlines()[-1] if output else 'YouTube cookies 已自动更新'}")
            else:
                detail = (output or result.stderr or '').strip()
                if detail:
                    print(f"[cookie] 自动同步失败: {detail.splitlines()[-1]}")
        except subprocess.TimeoutExpired:
            ok = False
            print(f'[cookie] 自动同步超时（{timeout}s）')
        except Exception as e:
            ok = False
            print(f'[cookie] 自动同步出错: {e}')

        # 无论成功失败都记录时间，避免失败时每次调用都卡在同步上
        try:
            with open(_COOKIE_SYNC_STATE, 'w', encoding='utf-8') as f:
                f.write(str(time.time()))
        except Exception:
            pass
        return ok

def load_app_accounts() -> List[Dict[str, Any]]:
    """加载应用账户：优先 .env，回退到 JSON。"""
    # 优先从 .env / 配置读取
    app_config = get_config('app_accounts', {})
    if app_config.get('username'):
        return [{'username': app_config['username'], 'password': app_config['password']}]
    
    # 回退到 JSON 文件
    with open(join_root_path('config/app_accounts.json'), 'r') as file:
        accounts_data = json.load(file)
    return accounts_data['users']

def base_ydl_opts():
    """
    yt-dlp 的基础配置，供信息提取与下载共用。

    - js_runtimes: 指定 JS 运行时。新版 yt-dlp 提取 YouTube 需要 JS 运行时来解
      challenge，缺失时会退化到弱客户端并误报 "This video is not available"。
      保留 node 作默认运行时。
    - remote_components: 启用 ejs 远程 solver 脚本（从 GitHub 拉取并缓存），
      配合运行时求解 n-challenge，否则部分格式缺失。
    - proxy: SOCKS5 代理连接 YouTube
    - cookiefile: 使用 YouTube cookies 绕过 bot 检测
    """
    # 先按需自动刷新 YouTube cookies（节流，失败不阻塞）
    try:
        ensure_youtube_cookies()
    except Exception as e:
        print(f'[cookie] 自动同步检查失败: {e}')

    opts = {
        'js_runtimes': {
            'node': {'path': None},
        },
        'remote_components': ['ejs:github'],
        # 并发下载 DASH 分片，绕开单连接限速提速；8 为稳妥值，过高可能触发更激进限速
        'concurrent_fragment_downloads': 8,
        # SOCKS5 代理（v2rayN 默认 10808）
        'proxy': YOUTUBE_PROXY,
    }

    # 使用 YouTube cookies 文件（如果存在且不为空）
    cookie_file = join_root_path('config/youtube_cookies.txt')
    if os.path.exists(cookie_file):
        file_size = os.path.getsize(cookie_file)
        if file_size > 500:  # 真实 cookies 文件通常 > 1KB
            opts['cookiefile'] = cookie_file
        else:
            # 文件太小，提示用户导出新的 cookies
            print(f"""
╔════════════════════════════════════════════════════════════════╗
║ WARNING: YouTube Cookie 文件无效或缺失                          ║
║ 文件大小: {file_size} 字节 (需要 > 500 字节)                        ║
║                                                                ║
║ 如何导出真实 Cookie:                                            ║
║ 1. 在 Microsoft Edge 中打开 youtube.com 并登录                 ║
║ 2. 安装扩展: Get cookies.txt LOCALLY                           ║
║    https://chrome.google.com/webstore/detail/get-cookiestxt/   ║
║    cclelndahbckbenkjhflpdbgdldlbecc                            ║
║ 3. 点击扩展图标 → 导出 cookies                                 ║
║ 4. 保存为: {cookie_file}            ║
║                                                                ║
║ 某些视频需要有效的 Cookie 才能下载（通过 bot 检查）              ║
╚════════════════════════════════════════════════════════════════╝
""".strip())
    else:
        # 文件不存在
        print(f"""
╔════════════════════════════════════════════════════════════════╗
║ WARNING: YouTube Cookie 文件不存在                             ║
║ 路径: {cookie_file}                   ║
║                                                                ║
║ 如何导出 Cookie:                                               ║
║ 1. 在 Microsoft Edge 中打开 youtube.com 并登录                 ║
║ 2. 安装扩展: Get cookies.txt LOCALLY                           ║
║    https://chrome.google.com/webstore/detail/get-cookiestxt/   ║
║    cclelndahbckbenkjhflpdbgdldlbecc                            ║
║ 3. 点击扩展图标 → 导出 cookies                                 ║
║ 4. 保存为: {cookie_file}            ║
║                                                                ║
║ 某些视频需要有效的 Cookie 才能下载（通过 bot 检查）              ║
╚════════════════════════════════════════════════════════════════╝
""".strip())

    return opts


COOKIE_EXPIRED_HINT = """
YouTube 要求验证（Sign in to confirm you're not a bot），config/youtube_cookies.txt 可能已过期。
自动更新（推荐）：
  python sync_youtube_cookies.py            # 自动用持久化浏览器 profile 刷新
  python sync_youtube_cookies.py --login    # 首次登录（只需一次）
手动更新（备用）：
  1. Edge 打开 youtube.com，确认已登录
  2. 点 Get cookies.txt LOCALLY 扩展图标，导出
  3. 用导出的文件覆盖 config/youtube_cookies.txt，然后重试
""".strip()


def get_youtube_info(video_url):
    """
    从YouTube视频URL中提取信息，包括视频链接、ID和标题（清理多余空格后）。

    :param video_url: YouTube视频的URL
    :return: 包含视频信息的字典，键为'url', 'id', 'title'
    """
    info_dict = None
    for attempt in range(2):
        with YoutubeDL(base_ydl_opts()) as ydl:
            try:
                info_dict = ydl.extract_info(video_url, download=False)
                break
            except Exception as e:
                if attempt == 0 and is_bot_check_error(e):
                    print('YouTube 触发 bot 检查，尝试自动刷新 cookie 后重试...')
                    if ensure_youtube_cookies(force=True):
                        continue
                if 'not a bot' in str(e) or is_bot_check_error(e):
                    print(COOKIE_EXPIRED_HINT)
                raise
    url = info_dict.get("url", None)
    video_id = info_dict.get("id", None)
    title = info_dict.get('title', None)
    file_size = info_dict.get('filesize_approx', 0)
    return {
        "url": url, 
        "id": video_id, 
        "title": cleaned_text(title),
        "file_size": file_size
    }


def check_bili_edit_info(bvid: str):
    page_path = f"https://member.bilibili.com/x/vupre/web/archive/view?bvid={bvid}"
    cookie_path = join_root_path('config/cookie.json')
    with open(cookie_path, 'r', encoding='utf-8') as f:
        cookies = json.load(f)
    cookie_dict = {item['name']: item['value'] for item in cookies}
    cookie_string = "; ".join([f"{name}={value}" for name, value in cookie_dict.items()])
    try:
        response = requests.get(
            page_path,
            headers={"Cookie": cookie_string}
        )
        if response.status_code == 200:
            data = response.json()
            if data.get('code') == 0:
                return {
                    "cid": data["data"]["videos"][0]["cid"],
                    "aid": data["data"]["videos"][0]["aid"]
                }
            else:
                raise Exception("稿件不存在或无法获取信息")
        else:
            raise Exception(f"获取视频数据失败: {str(response.status_code)}")
    except Exception as error:
        print(f"获取视频数据失败:", str(error), page_path)
        raise

# https://github.com/SP-FA/autoBilibili
class AccountUtil:
    def __init__(self, config_path: str):
        """
        config_path 需要将 Cookie 信息填入一个配置文件 config.json 中，文件需要以下字段：
        {
            "uid": "",
            "SESSDATA": "",
            "bili_jct": "",
            "buvid3": ""
        }
        """
        try:
            with open(config_path) as f:
                cookie = json.load(f)
            self.uid = cookie['uid']
            self.session = requests.session()
            # 禁用代理，直接连接 Bilibili（避免 SOCKS 代理导致的 SSL 错误）
            self.session.proxies = {
                'http': None,
                'https': None,
            }
            self.session.cookies['SESSDATA'] = cookie['SESSDATA']
            self.session.cookies['bili_jct'] = cookie['bili_jct']
            self.session.cookies['buvid3'] = cookie['buvid3']
        except (KeyError, JSONDecodeError):
            raise CookieException(ExceptionEnum.COOKIE_CONFIG_ERR, 'Cookies are not configured in ' + config_path)
        self.headers = {
            'origin': 'https://space.bilibili.com',
            'User-Agent': "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/120.0.0.0 Safari/537.36"
        }
    def verify_cookie(self):
        """
        Verify that Cookies are available

        EXCEPTION:
          CookieException
          @ errno 0: invalid Cookie
          @ errno 1: Cookies are not configured in the init method correctly
        """
        url = 'https://space.bilibili.com/%s/favlist' % self.uid
        homePage = self.session.get(url, headers=self.headers)
        home_page = homePage.content.decode("utf-8")
        # 调试：保存页面内容到临时文件
        # import tempfile
        # with open(tempfile.gettempdir() + '/bili_home_page_debug.html', 'w', encoding='utf-8') as f:
        #     f.write(home_page)
        # 判断页面 title 是否包含 "个人空间"（SPA 页面，title 由服务端渲染）
        if '个人空间' not in home_page:
            raise CookieException(ExceptionEnum.INVALID_COOKIE_ERR, 'Invalid Cookie. ' + url)
        # 从 <title>用户名的个人空间</title> 提取用户名
        title_match = re.search(r'<title>([^<]+)的个人空间', home_page)
        if title_match:
            user_name = title_match.group(1).strip()
        else:
            # 回退：尝试旧的匹配方式
            user_name_match = re.findall(r'关注(.*)账号', home_page)
            user_name = user_name_match[0] if user_name_match else 'unknown'
        self.session.cookies['user_name'] = user_name
        return self.session.cookies

