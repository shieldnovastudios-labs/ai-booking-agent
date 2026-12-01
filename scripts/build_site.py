"""Build site/index.html: a single static page that replays the sample conversations.

It is the same widget as static/index.html, locked to replay mode, with the sample
conversations embedded, so it works on GitHub Pages (or opened as a local file)
without any server or API key.

Run:  python scripts/build_site.py
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "static" / "index.html"
DEMO = ROOT / "static" / "demo-conversation.json"
OUT = ROOT / "site" / "index.html"
PLACEHOLDER = '<script id="demo-data" type="application/json"></script>'


def build() -> str:
    html = SOURCE.read_text(encoding="utf-8")
    data = json.loads(DEMO.read_text(encoding="utf-8"))
    # "</" must not appear inside a <script> element.
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    assert PLACEHOLDER in html and '<html lang="en">' in html
    html = html.replace(PLACEHOLDER, f'<script id="demo-data" type="application/json">{payload}</script>')
    html = html.replace('<html lang="en">', '<html lang="en" data-demo-only>', 1)
    html = html.replace("<title>Booking Assistant</title>", "<title>AI Booking Agent Demo</title>", 1)
    return html


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(build(), encoding="utf-8")
    print(f"Wrote {OUT.relative_to(ROOT)}")
