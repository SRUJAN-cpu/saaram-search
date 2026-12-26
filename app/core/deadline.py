import time
from contextvars import ContextVar
from dataclasses import dataclass

from app.core.config import LARGE_SECONDS, STANDARD_SECONDS


@dataclass(frozen=True)
class Deadline:
    expires: float

    @classmethod
    def start(cls, *, large: bool = False):
        seconds = LARGE_SECONDS if large else STANDARD_SECONDS
        return cls(time.monotonic() + seconds - 0.5)

    def remaining(self) -> float:
        left = self.expires - time.monotonic()
        if left <= 0:
            raise TimeoutError
        return left


current: ContextVar[Deadline] = ContextVar("deadline")
