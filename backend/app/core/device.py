"""Where this program runs. The whole app also runs by itself inside a phone's browser (phone/), without
a server: there Python reports the platform "emscripten". It is never a setting, so nothing can turn it on
on a computer, where it would open the app without a password."""

from __future__ import annotations

import sys


def on_phone() -> bool:
    return sys.platform == "emscripten"
