"""B 站上传前预检：验证 cookie 有效性与投稿权限，避免下载完才发现 403。

用法：
    python cli/check_bili.py          # 检查 config/_bili_cookie.json
    python cli/check_bili.py --json   # 输出 JSON 供脚本解析
"""

import argparse
import json
import os
import sys

_cli_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _cli_dir)
sys.path.insert(0, os.path.join(_cli_dir, '..', 'src'))

from common import setup_path, load_bili_cookies  # noqa: E402

setup_path()


def check_bili_cookie() -> dict:
    """验证 B 站 cookie：登录态 + 投稿权限。返回 {ok, error, user_name, checks}"""
    result = {"ok": False, "error": "", "user_name": "", "checks": {}}
    try:
        cookies = load_bili_cookies()
        result["user_name"] = cookies.get("user_name", "unknown")
        result["checks"]["cookie_load"] = True
    except Exception as e:
        result["error"] = f"cookie 加载失败: {e}"
        result["checks"]["cookie_load"] = False
        return result

    # 用真实投稿前置接口验证 cookie（比 verify_cookie 的页面检查更可靠）
    try:
        import requests
        sess = requests.Session()
        sess.cookies.set("SESSDATA", cookies["SESSDATA"])
        sess.cookies.set("bili_jct", cookies["bili_jct"])
        sess.cookies.set("buvid3", cookies["buvid3"])
        sess.headers["User-Agent"] = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
        sess.headers["Referer"] = "https://member.bilibili.com/platform/upload/video/frame"
        sess.headers["Origin"] = "https://member.bilibili.com"
        r = sess.get(
            "https://member.bilibili.com/x/vupre/web/archive/pre",
            params={"lang": "cn"},
            timeout=15,
        )
        data = r.json()
        code = data.get("code")
        if code == 0:
            result["checks"]["login"] = True
            result["checks"]["upload_permission"] = True
            result["ok"] = True
            uname = data.get("data", {}).get("user", {}).get("uname", "")
            if uname:
                result["user_name"] = uname
        elif code == -101:
            result["checks"]["login"] = False
            result["error"] = "B 站 cookie 已失效（账号未登录），请重新获取 SESSDATA"
            # 尝试自动刷新
            try:
                from utils.account import ensure_bili_cookies
                if ensure_bili_cookies(force=True):
                    # 刷新成功，重新验证
                    cookies2 = load_bili_cookies()
                    sess2 = requests.Session()
                    sess2.cookies.set("SESSDATA", cookies2["SESSDATA"])
                    sess2.cookies.set("bili_jct", cookies2["bili_jct"])
                    sess2.cookies.set("buvid3", cookies2["buvid3"])
                    sess2.headers["User-Agent"] = sess.headers["User-Agent"]
                    sess2.headers["Referer"] = sess.headers["Referer"]
                    sess2.headers["Origin"] = sess.headers["Origin"]
                    r2 = sess2.get(
                        "https://member.bilibili.com/x/vupre/web/archive/pre",
                        params={"lang": "cn"},
                        timeout=15,
                    )
                    data2 = r2.json()
                    if data2.get("code") == 0:
                        result["checks"]["login"] = True
                        result["checks"]["upload_permission"] = True
                        result["ok"] = True
                        result["error"] = ""
                        result["user_name"] = cookies2.get("user_name", "unknown")
            except Exception as e:
                result["error"] += f"（自动刷新失败: {e}）"
        else:
            result["checks"]["login"] = False
            result["error"] = f"投稿预检失败: code={code} msg={data.get('message')}"
    except Exception as e:
        result["checks"]["login"] = False
        result["error"] = f"投稿预检异常: {e}"

    return result


def main():
    parser = argparse.ArgumentParser(description="B 站上传前预检")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()

    result = check_bili_cookie()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        if result["ok"]:
            print(f"[check_bili] B 站 cookie 有效，用户: {result['user_name']}")
            for k, v in result["checks"].items():
                print(f"  {k}: {'OK' if v else 'FAIL'}")
        else:
            print(f"[check_bili] B 站 cookie 无效: {result['error']}")
            for k, v in result["checks"].items():
                print(f"  {k}: {'OK' if v else 'FAIL'}")
            sys.exit(1)


if __name__ == "__main__":
    main()
