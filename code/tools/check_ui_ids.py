"""Check that every string id the UI can emit exists in strings.json,
in both languages. Run from code/: python tools/check_ui_ids.py

Two kinds of id are checked:
  - literal ids in ui_snapshot.py and the JS renderers
  - dynamic ui_reason_<CODE> ids, one for every code in vault.REASON_CODES
The second matters: ui_snapshot builds outcome.id with an f-string, so
a regex over the source cannot see which ids are actually emitted.
A missing id would paint a raw key on the kiosk, which is fail-loud here.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from si_console import vault  # noqa: E402

strings = json.loads((ROOT / "dashboard" / "strings.json").read_text(encoding="utf-8"))
sources = [
    ROOT / "si_console" / "ui_snapshot.py",
    ROOT / "dashboard" / "mockups" / "js" / "live.js",
    ROOT / "dashboard" / "mockups" / "js" / "mini.js",
    ROOT / "dashboard" / "mockups" / "js" / "monitor.js",
    ROOT / "dashboard" / "mockups" / "js" / "parts.js",
]
text = "\n".join(p.read_text(encoding="utf-8") for p in sources)
ids = set(re.findall(r"ui_[a-z][A-Za-z0-9_]*", text))
# Drop template fragments: JS builds ids as "ui_mode_" + s.mode, and
# the trailing underscore in the source is not a real id.
ids = {i for i in ids if not i.endswith("_")}
ids = {i for i in ids if not any(o.startswith(i + "_") for o in ids)}
ids |= {f"ui_reason_{code}" for code in vault.REASON_CODES}
missing = sorted(i for i in ids if i not in strings["en"] or i not in strings["zh"])
print(f"checked {len(ids)} ids; missing: {missing}")
raise SystemExit(1 if missing else 0)
