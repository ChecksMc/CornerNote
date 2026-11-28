"""Lifecycle contracts for subscriptions supplied by a platform host."""

from typing import Callable, Protocol


class Subscription(Protocol):
    def close(self) -> None:
        """Release the subscription; repeated calls must be harmless."""
        ...


SleepMonitorFactory = Callable[[Callable[[bool], None]], Subscription]
