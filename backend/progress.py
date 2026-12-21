"""Progress from completed data work, never from elapsed time."""

from collections.abc import Callable
from dataclasses import dataclass

# These ranges weight the stages. Counts within each stage are actual completions.
STAGES = {
    "meta": ("检查数据版本", 0, 4),
    "tables": ("下载并校验数据文件", 4, 50),
    "database": ("整理与保存离线数据", 50, 65),
    "load": ("载入推荐数据", 65, 70),
    "icons": ("检查并缓存图标", 70, 98),
    "index": ("刷新图标索引", 98, 99),
}

SOURCE_LABELS = {"raw": "GitHub 原站", "proxy": "GH-Proxy", "api": "GitHub 官方接口"}

# Only locally defined messages can cross the worker / browser trust boundary.
FAILURES = {
    "timeout": "连接 GitHub 超时，请检查网络或代理",
    "network": "无法从 GitHub 获取数据，请检查网络或代理",
    "limit": "GitHub 请求受限，请稍后重试",
    "invalid": "数据版本清单异常，请稍后重试",
    "checksum": "统计数据校验失败，请稍后重试",
    "static": "未能获取 CommunityDragon 游戏资料",
    "startup_timeout": "同步进程启动超时，请重启助手后重试",
    "check_timeout": "版本检查超时，请检查网络或代理",
    "download_timeout": "下载数据超时，请稍后重试",
}


class SyncError(ValueError):
    def __init__(self, code: str):
        self.code = code if code in FAILURES else "invalid"
        super().__init__(FAILURES[self.code])


@dataclass(frozen=True, slots=True)
class Progress:
    stage: str
    done: int
    total: int
    source: str = ""

    def __post_init__(self):
        if (
            self.stage not in STAGES
            or (self.source != "" and self.source not in SOURCE_LABELS)
            or type(self.done) is not int
            or type(self.total) is not int
            or not 0 <= self.done <= self.total
            or self.total == 0
        ):
            raise ValueError("无效的同步进度")

    @property
    def percent(self) -> int:
        _, start, end = STAGES[self.stage]
        return start + (end - start) * self.done // self.total

    @property
    def message(self) -> str:
        if self.stage == "meta" and self.done < self.total and self.source:
            target = "获取版本清单" if self.done == 0 else "核验数据批次"
            return f"{target} · {self.done}/{self.total} · {SOURCE_LABELS[self.source]}"
        if self.stage == "meta" and not self.done:
            return "正在启动同步进程"
        return f"{STAGES[self.stage][0]} · {self.done}/{self.total}"

    def status(self) -> dict:
        return {
            "running": True,
            "message": self.message,
            "percent": self.percent,
            "stage": self.stage,
            "done": self.done,
            "total": self.total,
            "source": self.source,
        }


Reporter = Callable[[Progress], None]


def silent(step: Progress) -> None:
    pass
