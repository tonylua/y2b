import os
import json


def ensure_file_exists(filepath, content):
    """确保文件存在，如果不存在则创建并写入默认内容"""
    if not os.path.exists(filepath):
        with open(filepath, 'w', encoding='utf-8') as file:
            json.dump(content, file, ensure_ascii=False, indent=4)
        print(f"Created {filepath}")
    else:
        print(f"Already exists: {filepath}")


def main():
    # 定义配置文件路径和初始内容（敏感配置用 _ 前缀避免误提交）
    bili_cookie_path = 'config/_bili_cookie.json'

    # 初始化 bili_cookie.json 的内容
    bili_cookie_content = {
        "uid": "43244387",
        "SESSDATA": "",
        "bili_jct": "",
        "buvid3": ""
    }

    # 确保配置文件存在
    ensure_file_exists(bili_cookie_path, bili_cookie_content)

    # YouTube cookies：从仓库内的示例文件初始化（真实文件不入库）
    youtube_cookies_path = 'config/youtube_cookies.txt'
    youtube_cookies_sample = 'config/youtube_cookies.txt.example'
    if not os.path.exists(youtube_cookies_path) and os.path.exists(youtube_cookies_sample):
        with open(youtube_cookies_sample, 'r', encoding='utf-8') as src, \
                open(youtube_cookies_path, 'w', encoding='utf-8') as dst:
            dst.write(src.read())
        print(f"Created {youtube_cookies_path} (from example)")
    elif os.path.exists(youtube_cookies_path):
        print(f"Already exists: {youtube_cookies_path}")

    print("\n配置文件初始化完成。")
    print("提示：")
    print("  - 编辑 .env 填写 LLM/上传/账户等配置（可选）")
    print("  - 编辑 config/_bili_cookie.json 填写 B站 cookie，或运行 python sync_bili_cookies.py --login 自动生成")
    print("  - 编辑 config/youtube_cookies.txt 填写 YouTube cookies，或运行 python sync_youtube_cookies.py --login 自动生成（可选）")
    print("  - config/glossary.json 可根据视频内容添加专业术语")


if __name__ == "__main__":
    main()
