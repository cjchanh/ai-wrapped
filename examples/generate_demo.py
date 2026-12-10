#!/usr/bin/env python3
"""Generate scrubbed synthetic demo artifacts for ai-wrapped.

Produces:
  - examples/sample_wrapped.html (self-contained offline editorial deck with per-slide receipt strips)
  - examples/sample_card.svg (1200x630 OpenGraph summary card)
  - examples/sample_story.svg (1080x1920 9:16 vertical story summary card)

Strictly clean-room demo hygiene: ZERO health data, ZERO prompt text, ZERO spend
line items, ZERO personal user data, paths, emails, or real repository names.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_wrapped.cli import build_demo_report
from ai_wrapped.privacy import assert_public_safe
from ai_wrapped.render_card import render_summary_svg
from ai_wrapped.render_html import render_wrapped_html


def generate_demo_files(out_dir: Path | None = None, seed: int = 2026) -> tuple[Path, Path, Path]:
    target_dir = out_dir or Path(__file__).resolve().parent
    target_dir.mkdir(parents=True, exist_ok=True)

    report = build_demo_report(seed=seed)
    html = render_wrapped_html(report, theme="editorial")
    og_svg = render_summary_svg(report, variant="og")
    story_svg = render_summary_svg(report, variant="story-tall")

    # Fail-closed privacy verification on generated demo outputs
    assert_public_safe(html, context="examples/sample_wrapped.html")
    assert_public_safe(og_svg, context="examples/sample_card.svg")
    assert_public_safe(story_svg, context="examples/sample_story.svg")

    html_path = target_dir / "sample_wrapped.html"
    svg_path = target_dir / "sample_card.svg"
    story_path = target_dir / "sample_story.svg"
    html_path.write_text(html, encoding="utf-8")
    svg_path.write_text(og_svg, encoding="utf-8")
    story_path.write_text(story_svg, encoding="utf-8")
    return html_path, svg_path, story_path


def main() -> int:
    html_path, svg_path, story_path = generate_demo_files()
    print(f"Wrote {html_path} ({html_path.stat().st_size:,} bytes)")
    print(f"Wrote {svg_path} ({svg_path.stat().st_size:,} bytes)")
    print(f"Wrote {story_path} ({story_path.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
