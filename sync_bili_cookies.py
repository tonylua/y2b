#!/usr/bin/env python3
"""自动同步 B 站 cookies 到 config/bili_cookie.json。

背景：
  B 站的 SESSDATA / bili_jct 是登录凭证，过期后上传会 403。
  这里用 Playwright 持久化 profile 维护一份 B 站登录态，
  定时打开创作中心页面让 cookie 刷新，再导出为项目使用的 JSON 格式。

用法：
  python sync_bili_cookies.py              # 无头刷新并导出
  python sync_bili_cookies.py --login      # 首次登录：打开有头浏览器，登录后自动保存
  python sync_bili_cookies.py --status     # 查看当前 cookie 状态
"""
import os
import sys
import time
import json
import argparse
from datetime import datetime

_ROOT = os.path.dirname(os.path.abspath(__file__))

COOKIE_JSON = os.path.join(_ROOT, 'config', 'bili_cookie.json')
PROFILE_DIR = os.path.join(_ROOT, 'config', '.bili_browser_profile')
LOCK_FILE = os.path.join(_ROOT, 'config', '.bili_cookie_sync.lock')
SYNC_STATE_FILE = os.path.join(_ROOT, 'config', '.bili_cookie_sync_state')
DEFAULT_PROXY = os.environ.get('Y2B_BILI_PROXY', '')  # B 站通常不需要代理

# B 站登录关键 cookie
LOGIN_COOKIE_NAMES = ('SESSDATA', 'bili_jct', 'buvid3')


def _playwright_proxy():
    proxy = DEFAULT_PROXY
    if not proxy:
        return None
    return {'server': proxy}


def _chromium_executable():
    """优先使用 Playwright 默认浏览器；版本不匹配时回退到本机 ms-playwright 里的 chrome。"""
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            default_exe = p.chromium.executable_path
        if default_exe and os.path.exists(default_exe):
            return default_exe
    except Exception:
        pass

    import glob
    candidates = []
    local_app_data = os.environ.get('LOCALAPPDATA', '')
    if local_app_data:
        candidates.extend(glob.glob(os.path.join(
            local_app_data, 'ms-playwright', 'chromium-*', 'chrome-win64', 'chrome.exe')))
    for path in sorted(candidates, reverse=True):
        if os.path.exists(path):
            return path
    return None


def _has_login(cookies) -> bool:
    for c in cookies:
        if c.get('name') in LOGIN_COOKIE_NAMES and (c.get('value') or '').strip():
            return True
    return False


def _get_cookie_value(cookies, name: str) -> str:
    for c in cookies:
        if c.get('name') == name:
            return c.get('value') or ''
    return ''


def _get_uid(cookies) -> str:
    """从 cookie 或 DedeUserID 中获取 uid。"""
    # 尝试从 DedeUserID 获取
    uid = _get_cookie_value(cookies, 'DedeUserID')
    if uid:
        return uid
    # 尝试从 bili_jct 解析（不可靠，跳过）
    return ''


def _write_cookie_json(cookies, path: str) -> bool:
    """把 Playwright cookies 写成项目使用的 bili_cookie.json，原子替换。"""
    sessdata = _get_cookie_value(cookies, 'SESSDATA')
    bili_jct = _get_cookie_value(cookies, 'bili_jct')
    buvid3 = _get_cookie_value(cookies, 'buvid3')
    uid = _get_uid(cookies)

    if not (sessdata and bili_jct and buvid3):
        print('缺少必要的 cookie（SESSDATA/bili_jct/buvid3），不写入')
        return False

    # 尝试获取用户名（从 space 页面或 API）
    user_name = 'unknown'
    try:
        # 简单方式：从 cookie 中找，或后续手动补充
        user_name = _get_cookie_value(cookies, 'user_name') or 'current'
    except Exception:
        pass

    data = {
        'uid': uid,
        'SESSDATA': sessdata,
        'bili_jct': bili_jct,
        'buvid3': buvid3,
        'user_name': user_name,
    }

    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = path + '.tmp'
    with open(tmp_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)
    return True


def _touch_sync_state():
    try:
        with open(SYNC_STATE_FILE, 'w', encoding='utf-8') as f:
            f.write(str(time.time()))
    except Exception:
        pass


def _load_cookie_json(path: str) -> dict:
    """读取现有 bili_cookie.json，用于导入 profile。"""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def _acquire_lock(timeout: float = 120.0) -> bool:
    start = time.time()
    while True:
        try:
            fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return True
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(LOCK_FILE) > 120:
                    os.remove(LOCK_FILE)
                    continue
            except OSError:
                pass
            if time.time() - start > timeout:
                return False
            time.sleep(0.5)


def _release_lock():
    try:
        os.remove(LOCK_FILE)
    except OSError:
        pass


def _launch_context(p, headless: bool):
    exe = _chromium_executable()
    kwargs = {
        'user_data_dir': PROFILE_DIR,
        'headless': headless,
        'proxy': _playwright_proxy(),
        'args': ['--disable-blink-features=AutomationControlled'],
        'ignore_default_args': ['--enable-automation'],
    }
    if exe:
        kwargs['executable_path'] = exe
    return p.chromium.launch_persistent_context(**kwargs)


def _page_logged_in(page) -> bool:
    """通过 B 站页面判断是否登录。
    
    space.bilibili.com 未登录时会重定向到 passport.bilibili.com 登录页，
    需要检查当前 URL 是否仍在 space 域名下，且页面包含登录后特征。
    """
    try:
        url = page.url
        # 如果被重定向到登录页，说明未登录
        if 'passport.bilibili.com' in url or 'account.bilibili.com' in url:
            return False
        # 检查页面是否包含登录后的特征
        html = page.content()
        return any(k in html for k in (
            '退出登录', '我的消息', '我的收藏', '个人中心',
            'space.bilibili.com/',  # 仍在空间页
        ))
    except Exception:
        return False


def _goto_bili(page, timeout_ms: int = 30000):
    try:
        # 访问 space 页面，未登录会重定向到 passport
        page.goto('https://space.bilibili.com/', wait_until='domcontentloaded', timeout=timeout_ms)
        page.wait_for_timeout(3000)
        # 检查是否被重定向到登录页
        url = page.url
        if 'passport.bilibili.com' in url or 'account.bilibili.com' in url:
            print('已被重定向到登录页')
    except Exception as e:
        print(f'访问 space.bilibili.com 失败: {e}')


def sync_from_profile(login: bool = False) -> int:
    """用持久化 profile 刷新并导出 cookies。login=True 时打开有头浏览器等待手动登录。"""
    if not _acquire_lock():
        print('另一个 cookie 同步进程正在运行，跳过')
        return 2
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            ctx = _launch_context(p, headless=not login)
            try:
                cookies = ctx.cookies()
                if not _has_login(cookies):
                    # 首次使用：把现有 bili_cookie.json 导入 profile
                    existing = _load_cookie_json(COOKIE_JSON)
                    if existing.get('SESSDATA'):
                        print('导入现有 cookie 到浏览器 profile...')
                        ctx.add_cookies([
                            {'name': 'SESSDATA', 'value': existing['SESSDATA'], 'domain': '.bilibili.com', 'path': '/'},
                            {'name': 'bili_jct', 'value': existing['bili_jct'], 'domain': '.bilibili.com', 'path': '/'},
                            {'name': 'buvid3', 'value': existing['buvid3'], 'domain': '.bilibili.com', 'path': '/'},
                        ])
                        cookies = ctx.cookies()

                page = ctx.pages[0] if ctx.pages else ctx.new_page()

                if login:
                    _goto_bili(page, 60000)
                    print('请在弹出的浏览器窗口中登录 B 站，登录后会自动保存并关闭。')
                    deadline = time.time() + 600
                    logged_in = False
                    while time.time() < deadline:
                        # 检查 cookie 是否出现（登录成功的标志）
                        if _has_login(ctx.cookies()):
                            logged_in = True
                            print('检测到 cookie 已设置，等待页面稳定后保存...')
                            page.wait_for_timeout(4000)
                            break
                        # 同时检查页面是否已登录
                        if _page_logged_in(page):
                            logged_in = True
                            print('检测到已登录，等待页面稳定后保存...')
                            page.wait_for_timeout(4000)
                            break
                        time.sleep(2)
                    if not logged_in:
                        print('等待登录超时（10 分钟）')
                        return 1
                    # 不再调用 _goto_bili，避免用户手动导航后被重置
                else:
                    if not _has_login(cookies):
                        print('浏览器 profile 中未检测到 B 站登录态。')
                        print('请先运行一次: python sync_bili_cookies.py --login')
                        return 1
                    _goto_bili(page)
                    if not _page_logged_in(page):
                        print('浏览器 profile 的 B 站会话已失效（已登出）。')
                        print('请运行一次: python sync_bili_cookies.py --login')
                        return 1

                cookies = ctx.cookies()
                if not _has_login(cookies):
                    print('导出前仍未检测到 B 站登录态，保留原 cookie 文件')
                    return 1
                if _write_cookie_json(cookies, COOKIE_JSON):
                    _touch_sync_state()
                    print(f'已更新 {COOKIE_JSON}（{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}）')
                    return 0
                return 1
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
    except Exception as e:
        print(f'同步 B 站 cookie 失败: {e}')
        return 1
    finally:
        _release_lock()


def show_status() -> int:
    print(f'cookie 文件: {COOKIE_JSON}')
    if not os.path.exists(COOKIE_JSON):
        print('  文件不存在')
        return 1
    stat = os.stat(COOKIE_JSON)
    print(f'  修改时间: {datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")}')
    try:
        with open(COOKIE_JSON, 'r', encoding='utf-8') as f:
            data = json.load(f)
        for k in ('uid', 'user_name', 'SESSDATA', 'bili_jct', 'buvid3'):
            v = data.get(k, '')
            if k in ('SESSDATA', 'bili_jct') and v:
                print(f'  {k}: {v[:20]}...')
            else:
                print(f'  {k}: {v}')
    except Exception as e:
        print(f'  读取失败: {e}')
        return 1
    print(f'浏览器 profile: {PROFILE_DIR}（{"存在" if os.path.isdir(PROFILE_DIR) else "不存在"}）')
    return 0


def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass

    parser = argparse.ArgumentParser(description='自动同步 B 站 cookies')
    parser.add_argument('--login', action='store_true', help='打开有头浏览器登录 B 站（首次使用）')
    parser.add_argument('--status', action='store_true', help='查看当前 cookie 状态')
    args = parser.parse_args()

    if args.status:
        return show_status()
    return sync_from_profile(login=args.login)


if __name__ == '__main__':
    sys.exit(main())
