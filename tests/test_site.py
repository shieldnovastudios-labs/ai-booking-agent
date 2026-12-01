import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_site  # noqa: E402


def test_static_site_is_up_to_date():
    # If this fails, run: python scripts/build_site.py
    assert (ROOT / "site" / "index.html").read_text(encoding="utf-8") == build_site.build()


def test_site_is_replay_only_and_labelled():
    html = build_site.build()
    assert "data-demo-only" in html and "Sample conversation (replay)" in html
    assert '"scenes"' in html


def test_every_price_in_the_demo_is_in_the_docs():
    demo = json.loads((ROOT / "static" / "demo-conversation.json").read_text(encoding="utf-8"))
    docs = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "docs").glob("*.md"))
    prices = {m for s in demo["scenes"] for msg in s["messages"] for m in re.findall(r"\$\d+", msg["text"])}
    assert prices and all(p in docs for p in prices)
    assert {s["id"] for s in demo["scenes"]} == {"en", "es", "handoff"}
