"""批量素材下载：URL 收集、去重、状态文件、并发调度、数据库写入�?
用法�?    python cli/download.py <url> [<url>...]           # 命令�?URL
    python cli/download.py -f urls.txt                # 每行一�?URL�? 注释
    python cli/download.py --out DIR ...              # 指定输出目录
    python cli/download.py --workers 3 ...            # 并发数（默认 1�?    python cli/download.py --retry-failed ...         # 重试上次失败�?URL
    python cli/download.py --no-db ...                # 不写数据�?
断点续跑�?outdir>/.download_done.json 记录 done/failed�?Ctrl+C 中断时保存状态，下次重跑继续�?"""

import argparse
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

_cli_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _cli_dir)
sys.path.insert(0, os.path.join(_cli_dir, 'core'))
sys.path.insert(0, os.path.join(_cli_dir, '..', 'src'))

from common import setup_path, get_project_root, default_save_dir  # noqa: E402
from url_kind import is_video  # noqa: E402
from state import load_state, save_state, mark_done, mark_failed  # noqa: E402

setup_path()

_DOWNLOAD_ONE = Path(_cli_dir) / "download_one.py"
_ROOT = get_project_root()

_INTERRUPT_RETURNCODES = {130, -1073741510, 3221225786}
_VIDEO_TIMEOUT = 7200
_IMAGE_TIMEOUT = 300
_ACTIVE_PROCS: set[subprocess.Popen] = set()
_ACTIVE_LOCK = threading.Lock()


def _kill_active_procs():
    with _ACTIVE_LOCK:
        procs = list(_ACTIVE_PROCS)
    for p in procs:
        try:
            p.kill()
        except OSError:
            pass


def _kill_proc(proc: subprocess.Popen):
    if proc.poll() is None:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.wait(timeout=10)
    except Exception:
        pass


def _download_one_subprocess(url: str, outdir: Path) -> tuple[bool, str]:
    """子进程调 download_one.py，逐行转发输出，返�?(success, path_or_error)�?""
    kind = "video" if is_video(url) else "image"
    timeout = _VIDEO_TIMEOUT if kind == "video" else _IMAGE_TIMEOUT
    cmd = [sys.executable, str(_DOWNLOAD_ONE), url, str(outdir.resolve())]
    print(f"\n===== 下载 {'视频' if kind == 'video' else '图片'}: {url} =====", flush=True)
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace")
    except OSError as e:
        return False, f"{type(e).__name__}: {e}"
    with _ACTIVE_LOCK:
        _ACTIVE_PROCS.add(proc)

    timed_out = threading.Event()

    def _on_timeout():
        timed_out.set()
        _kill_proc(proc)

    timer = threading.Timer(timeout, _on_timeout)
    timer.daemon = True
    timer.start()
    last_line = ""
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip("\r\n")
            if line.startswith("{") and '"status"' in line:
                last_line = line
                continue
            print(line, flush=True)
        rc = proc.wait()
    except KeyboardInterrupt:
        _kill_proc(proc)
        raise
    finally:
        timer.cancel()
        with _ACTIVE_LOCK:
            _ACTIVE_PROCS.discard(proc)
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except Exception:
                pass
    if timed_out.is_set():
        return False, f"超时（{timeout // 60}min�?
    if rc in _INTERRUPT_RETURNCODES:
        raise KeyboardInterrupt
    if last_line:
        try:
            data = json.loads(last_line)
            if data.get("status") == "ok":
                return True, data.get("path", "")
            return False, data.get("error", "")[:300]
        except json.JSONDecodeError:
            pass
    return rc == 0, "" if rc == 0 else f"exit code {rc}"


def _write_db(url: str, path: str, user: str = "cli") -> int | None:
    """视频下载成功后写入数据库；图片不写�?""
    if not is_video(url):
        return None
    try:
        from utils.db import VideoDB
        from utils.constants import VideoStatus
        from utils.stringUtil import sanitize_title
        import re
        m = re.search(r"\[([0-9A-Za-z_-]{11})\]", Path(path).name)
        orig_id = m.group(1) if m else Path(path).stem
        title = Path(path).stem
        db = VideoDB()
        existing = db.query_video_by_origin_id(user, orig_id)
        if existing:
            video_id = existing["id"]
            db.update_video(video_id, save_path=path, status=VideoStatus.DOWNLOADED)
        else:
            video_id = db.create_video(
                user=user, origin_id=orig_id, origin_url=url,
                save_path=path, save_srt="", title=sanitize_title(title),
                subtitle_lang="")
            db.update_video(video_id, status=VideoStatus.DOWNLOADED)
        print(f"[download] 数据库记�?video_id={video_id}")
        return video_id
    except Exception as e:
        print(f"[download] 写数据库失败（文件已下载�? {e}")
        return None


def _iter_downloads(urls: list[str], outdir: Path, workers: int):
    """并发下载，按完成顺序产出 (url, success, path)�?""
    q: queue.Queue = queue.Queue()

    def work(url: str):
        try:
            ok, path = _download_one_subprocess(url, outdir)
            q.put((url, ok, path))
        except Exception as e:
            print(f"[download] 下载异常：{url}（{type(e).__name__}: {e}�?)
            q.put((url, False, str(e)[:300]))

    def spawn(url: str):
        threading.Thread(target=work, args=(url,), daemon=True).start()

    for url in urls[:workers]:
        spawn(url)
    next_idx = workers
    done = 0
    try:
        while done < len(urls):
            try:
                url, ok, path = q.get(timeout=0.2)
            except queue.Empty:
                continue
            done += 1
            if next_idx < len(urls):
                spawn(urls[next_idx])
                next_idx += 1
            yield url, ok, path
    except KeyboardInterrupt:
        _kill_active_procs()
        raise


def read_url_file(path: str) -> list[str]:
    urls = []
    with open(path, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                urls.append(line)
    return urls


def main():
    parser = argparse.ArgumentParser(description="批量下载素材（YouTube/B站视�?+ 图片�?)
    parser.add_argument("urls", nargs="*", help="一个或多个 URL")
    parser.add_argument("-f", "--file", help="URL 列表文件，每行一个，# 开头的行会被忽�?)
    parser.add_argument("--out", help="输出目录（默�?static/video/YYYYMMDD�?)
    parser.add_argument("--workers", type=int, default=1,
                        help="并发下载数（默认 1；YouTube 并发太高易被限速）")
    parser.add_argument("--retry-failed", action="store_true",
                        help="重试上次失败�?URL（默认失败会被跳过）")
    parser.add_argument("--no-db", action="store_true", help="不写数据�?)
    args = parser.parse_args()

    urls = list(args.urls)
    if args.file:
        try:
            urls.extend(read_url_file(args.file))
        except OSError as e:
            parser.error(f"无法读取文件 {args.file}: {e}")

    urls = list(dict.fromkeys(u.strip() for u in urls if u.strip()))
    if not urls:
        parser.error("请提供至少一�?URL，或�?-f 指定 URL 列表文件")

    outdir = Path(args.out).resolve() if args.out else Path(default_save_dir())
    outdir.mkdir(parents=True, exist_ok=True)

    done, failed = load_state(outdir)
    pending = []
    skipped_done = skipped_failed = 0
    for url in urls:
        if url in done:
            skipped_done += 1
            continue
        if url in failed and not args.retry_failed:
            skipped_failed += 1
            print(f"[download] 跳过上次失败�?-retry-failed 可重试）：{url}")
            continue
        pending.append(url)

    if not pending:
        print(f"[download] 没有需要下载的 URL（已完成 {skipped_done}，上次失�?{skipped_failed}�?)
        return

    print(f"[download] 输出目录: {outdir}")
    print(f"[download] 待下�?{len(pending)} 个（并发 {args.workers}），"
          f"已完�?{skipped_done}，上次失败跳�?{skipped_failed}")

    results = []
    try:
        for url, ok, path in _iter_downloads(pending, outdir, max(1, args.workers)):
            results.append((url, ok, path))
            if ok:
                mark_done(outdir, done, failed, url)
                if not args.no_db:
                    _write_db(url, path)
            else:
                mark_failed(outdir, done, failed, url)
                print(f"[download] 失败: {url} �?{path[:200]}")
    except KeyboardInterrupt:
        save_state(outdir, done, failed)
        print(f"\n[download] 已中断：成功 {len([r for r in results if r[1]])}�?
              f"失败 {len([r for r in results if not r[1]])}；重跑同一命令继续 �?{outdir}")
        sys.exit(130)

    ok_count = len([r for r in results if r[1]])
    fail_count = len([r for r in results if not r[1]])
    print(f"\n[download] 完成：成�?{ok_count}，失�?{fail_count}�?
          f"跳过已完�?{skipped_done}，跳过上次失�?{skipped_failed}，共 {len(urls)}")
    for url, ok, path in results:
        if not ok:
            print(f"  失败: {url} �?{path[:120]}")
    if fail_count or len(results) < len(pending):
        sys.exit(1)


if __name__ == "__main__":
    main()
