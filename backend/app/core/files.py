"""Windows: a file that was just written, or that another process has open, cannot be replaced or removed for
a moment. An antivirus, the search index and our own other process all do this, and it passes by itself."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

WAITS = (0.1, 0.2, 0.5, 1.0, 2.0, 4.0)


def patiently[T](do: Callable[[], T]) -> T:
    """`do`, tried again for a few seconds while the answer is "access denied"."""
    for wait in WAITS:
        try:
            return do()
        except PermissionError:
            time.sleep(wait)
    return do()


def take_place(new: Path, target: Path) -> None:
    patiently(lambda: new.replace(target))


def remove(path: Path) -> None:
    patiently(lambda: path.unlink(missing_ok=True))
