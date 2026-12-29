"""批量任务状态文件：done/failed 记录，支持断点续跑与 --retry-failed。"""

import json
from pathlib import Path


def done_path(outdir: Path) -> Path:
    return outdir / ".download_done.json"


def load_state(outdir: Path) -> tuple[set[str], set[str]]:
    """返回 (done, failed)。文件不存在或损坏时返回空集合。"""
    path = done_path(outdir)
    if not path.exists():
        return set(), set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return set(data.get("done", [])), set(data.get("failed", []))
    except Exception:
        return set(), set()


def save_state(outdir: Path, done: set[str], failed: set[str]) -> None:
    done_path(outdir).write_text(
        json.dumps({"done": sorted(done), "failed": sorted(failed)},
                   ensure_ascii=False, indent=1),
        encoding="utf-8")


def mark_done(outdir: Path, done: set[str], failed: set[str], url: str) -> None:
    done.add(url)
    failed.discard(url)
    save_state(outdir, done, failed)


def mark_failed(outdir: Path, done: set[str], failed: set[str], url: str) -> None:
    failed.add(url)
    save_state(outdir, done, failed)
