"""Every action of the history has a Greek name on the security page."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_every_action_of_the_history_is_named_in_greek():
    found: set[str] = set()
    for f in (ROOT / "backend" / "app").rglob("*.py"):
        for call in re.findall(r"audit\.record\(\s*db,\s*([^\n]+)", f.read_text(encoding="utf-8")):
            found |= set(re.findall(r'"([a-z_]+\.[a-z_]+)"', call))
    labels = (ROOT / "frontend" / "src" / "lib" / "audit.ts").read_text(encoding="utf-8")
    assert len(found) > 50
    assert not {a for a in found if f'"{a}": ' not in labels}
