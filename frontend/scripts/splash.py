"""The picture an iPhone shows while the installed app opens (public/icons/splash-*.png). Needs Pillow.

iOS wants the exact size of each screen. A size that is missing opens with a blank screen, nothing worse.
Run again after adding a size here and in src/lib/splash.ts.
"""

import re
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parents[1]
ICONS = HERE / "public" / "icons"
logo = Image.open(ICONS / "icon-512.png").convert("RGBA")
for w, h, dpr in re.findall(r"\[(\d+), (\d+), (\d)\]", (HERE / "src/lib/splash.ts").read_text()):
    size = (int(w) * int(dpr), int(h) * int(dpr))
    side = 112 * int(dpr)
    page = Image.new("RGB", size, "#07080b")
    small = logo.resize((side, side), Image.Resampling.LANCZOS)
    page.paste(small, ((size[0] - side) // 2, (size[1] - side) // 2 - 20 * int(dpr)), small)
    page.quantize(64).save(ICONS / f"splash-{size[0]}x{size[1]}.png", optimize=True)
