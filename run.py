"""y2b 统一入口：python run.py <command>

命令：
    web          启动 Web 服务（Flask）
    download     批量下载视频/图片
    upload       上传视频到 B 站
    refs         抓取视频参考信息（标题/简介/字幕）
    subtitle     字幕处理
    seasons      B 站合集管理
"""

import argparse
import os
import sys

_ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, 'src'))
sys.path.insert(0, os.path.join(_ROOT, 'cli'))
sys.path.insert(0, os.path.join(_ROOT, 'cli', 'core'))


def cmd_web(args):
    """启动 Web 服务。"""
    from src.app import create_app
    app = create_app()
    app.run(debug=True, host='0.0.0.0', port=args.port)


def cmd_download(args):
    """批量下载。"""
    import download
    dl_args = [a for a in args.download_args if a != '--']
    sys.argv = ['download.py'] + dl_args
    download.main()


def cmd_upload(args):
    """上传视频。"""
    import upload
    sys.argv = ['upload.py', args.video_id]
    upload.main()


def cmd_refs(args):
    """抓取参考信息。"""
    import refs
    sys.argv = ['refs.py', args.url]
    refs.main()


def cmd_subtitle(args):
    """字幕处理。"""
    import subtitle
    sub_args = [a for a in args.subtitle_args if a != '--']
    sys.argv = ['subtitle.py'] + sub_args
    subtitle.main()


def cmd_seasons(args):
    """合集管理。"""
    import seasons
    sea_args = [a for a in args.seasons_args if a != '--']
    sys.argv = ['seasons.py'] + sea_args
    seasons.main()


def main():
    parser = argparse.ArgumentParser(description='y2b 统一入口')
    sub = parser.add_subparsers(dest='cmd', help='可用命令')

    p_web = sub.add_parser('web', help='启动 Web 服务')
    p_web.add_argument('--port', type=int, default=5003, help='端口（默认 5003）')
    p_web.set_defaults(func=cmd_web)

    p_dl = sub.add_parser('download', help='批量下载视频/图片')
    p_dl.add_argument('download_args', nargs=argparse.REMAINDER, help='传递给 download.py 的参数')
    p_dl.set_defaults(func=cmd_download)

    p_up = sub.add_parser('upload', help='上传视频到 B 站')
    p_up.add_argument('video_id', help='数据库记录 ID')
    p_up.set_defaults(func=cmd_upload)

    p_refs = sub.add_parser('refs', help='抓取视频参考信息')
    p_refs.add_argument('url', help='视频 URL')
    p_refs.set_defaults(func=cmd_refs)

    p_sub = sub.add_parser('subtitle', help='字幕处理')
    p_sub.add_argument('subtitle_args', nargs=argparse.REMAINDER, help='传递给 subtitle.py 的参数')
    p_sub.set_defaults(func=cmd_subtitle)

    p_sea = sub.add_parser('seasons', help='B 站合集管理')
    p_sea.add_argument('seasons_args', nargs=argparse.REMAINDER, help='传递给 seasons.py 的参数')
    p_sea.set_defaults(func=cmd_seasons)

    args = parser.parse_args()
    if not args.cmd:
        parser.print_help()
        sys.exit(1)

    args.func(args)


if __name__ == '__main__':
    main()
