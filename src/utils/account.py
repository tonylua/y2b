import re
import requests
import json
from json import JSONDecodeError
from typing import List, Dict, Any
from yt_dlp import YoutubeDL
from .stringUtil import cleaned_text
from .sys import join_root_path
from ._exception import CookieException, ExceptionEnum

def load_app_accounts() -> List[Dict[str, Any]]:
    """
    加载并解析应用账户信息。
    
    从指定的JSON文件中读取用户账户数据，该文件应包含一个名为'users'的键，
    其值为一个字典列表，每个字典代表一个用户，包含'username'和'password'键。
    
    :return: 一个字典列表，即 'users' 字段，每个字典包含用户信息。例如：
             [
                 {'username': 'user1', 'password': 'hashed_password1'},
                 {'username': 'user2', 'password': 'hashed_password2'}
             ]
    """
    with open(join_root_path('config/_app_accounts.json'), 'r') as file:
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
    import os

    opts = {
        'js_runtimes': {
            'node': {'path': None},
        },
        'remote_components': ['ejs:github'],
        # 并发下载 DASH 分片，绕开单连接限速提速；8 为稳妥值，过高可能触发更激进限速
        'concurrent_fragment_downloads': 8,
        # SOCKS5 代理（v2rayN 默认 10808）
        'proxy': 'socks5://127.0.0.1:10808',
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
更新步骤（不用关浏览器）：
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
    with YoutubeDL(base_ydl_opts()) as ydl:
        try:
            info_dict = ydl.extract_info(video_url, download=False)
        except Exception as e:
            if 'not a bot' in str(e):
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

