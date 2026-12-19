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


@dataclass(frozen=True, slots=True)
class Progress:
    stage: str
    done: int
    total: int

    def __post_init__(self):
        if (
            self.stage not in STAGES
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
        return f"{STAGES[self.stage][0]} · {self.done}/{self.total}"

    def status(self) -> dict:
        return {
            "running": True,
            "message": self.message,
            "percent": self.percent,
            "stage": self.stage,
            "done": self.done,
            "total": self.total,
        }


Reporter = Callable[[Progress], None]


def silent(step: Progress) -> None:
    pass
