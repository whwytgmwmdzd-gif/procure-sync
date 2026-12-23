"""工具熔断器：连续失败后短暂拒绝调用，等待窗口结束自动恢复一次试探。"""

import time
from collections.abc import Callable


class CircuitBreaker:
    """按工具名维护失败计数与恢复时间，进程内即可覆盖单实例部署。"""

    def __init__(self, clock: Callable[[], float] | None = None):
        """允许测试注入单调时钟，生产默认使用 time.monotonic。"""
        self._clock = clock or time.monotonic
        # 记录连续失败次数，成功或熔断触发后归零。
        self._failures: dict[str, int] = {}
        # 记录熔断截止时间；到期后允许一次试探调用。
        self._open_until: dict[str, float] = {}

    def allow(self, name: str) -> bool:
        """熔断窗口内拒绝调用，窗口结束后自动放行。"""
        until = self._open_until.get(name, 0.0)
        if until <= self._clock():
            if until:
                # 自动恢复时清理旧窗口，下一次失败重新累计。
                self._open_until.pop(name, None)
                self._failures[name] = 0
            return True
        return False

    def record_success(self, name: str) -> None:
        """成功立即恢复健康状态。"""
        self._failures.pop(name, None)
        self._open_until.pop(name, None)

    def record_failure(self, name: str, threshold: int, reset_seconds: float) -> None:
        """失败累计到阈值后打开熔断；threshold 为 0 表示不启用。"""
        if threshold <= 0:
            return
        count = self._failures.get(name, 0) + 1
        self._failures[name] = count
        if count >= threshold:
            self._open_until[name] = self._clock() + reset_seconds
            self._failures[name] = 0

    def state(self, name: str) -> dict[str, float | int | bool]:
        """暴露只读状态供测试和排障，不包含参数或业务数据。"""
        until = self._open_until.get(name, 0.0)
        return {
            "open": until > self._clock(),
            "failures": self._failures.get(name, 0),
            "open_until": until,
        }
