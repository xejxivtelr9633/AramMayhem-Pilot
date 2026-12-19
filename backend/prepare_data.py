"""Optional, user-initiated download. Does not start the client or a local server."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import httpx

from backend.assets import cache_assets
from backend.data_sync import load_db, sync
from backend.paths import DATABASE
from backend.progress import Progress


def prepare(path: Path = DATABASE, *, icons: bool, report=print) -> bool:
    """Reuse a valid local snapshot. Leave a failed refresh intact for the next try."""

    def progress(step: Progress):
        report(f"{step.message} · {step.percent}%")

    if path.exists():
        try:
            db = load_db(path)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            db = None
    else:
        db = None
    if db is None:
        report("正在从 GitHub 和 CommunityDragon 获取并校验国服资料…")
        db = sync(path, progress=progress)
    folder = path.parent.parent / "assets"
    folder.mkdir(parents=True, exist_ok=True)
    report(f"数据版本 {db['patch']} · 批次 {db['seq']} · 已保存到本机")
    if not icons:
        report("离线资料准备完毕 · 100%")
        return True
    report("正在缓存图标，首次准备可能需要几分钟…")
    try:
        found, total = cache_assets(db, folder=folder, progress=progress)
        report(f"本地图标 {found}/{total}" + (" · 100%" if found == total else " · 部分图标未就绪"))
        return found == total
    except (OSError, ValueError, httpx.HTTPError):
        return False


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="仅在本机准备数据。请先阅读 THIRD_PARTY.md。")
    parser.add_argument(
        "--accept-data-terms",
        required=True,
        action="store_true",
        help="已阅读数据来源与使用条件，确认有权使用并仅作非商业用途",
    )
    parser.add_argument("--without-icons", action="store_true", help="只准备统计和静态字典")
    args = parser.parse_args(argv)
    try:
        complete = prepare(icons=not args.without_icons, report=lambda s: print(s, flush=True))
    except (httpx.HTTPError, OSError, KeyError, TypeError, ValueError, IndexError, StopIteration):
        print("资料准备失败。请检查网络、数据源版本和目录写入权限，再重试。", file=sys.stderr)
        return 1
    if not complete:
        print("部分图标暂不可用。可先手动搜索，稍后点击「同步数据」补齐。", flush=True)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
