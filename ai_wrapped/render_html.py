"""Self-contained, zero-dependency, offline HTML Wrapped deck renderer.

Dual Studio Themes (live toggle):
- `editorial` (default): bold color-blocked slide chapters (Obsidian #0D0B1A, Acid Lime
  #C8FF2E, Signal Coral #FF5B47, Solar Amber #FF9A1F, Emerald #2EE59D, Electric Violet
  #6E48FF, Warm Archival Paper #F3EEE3) with offline editorial serif/grotesque/mono
  typography and a torn-paper Receipt Strip on every slide.
- `midnight`: unified deep obsidian dark deck with neon accents for dev dashboards.
"""

from __future__ import annotations

import json
import math
from html import escape as html_escape
from typing import Any

from ai_wrapped.schema import WrappedReport


def _sanitize_json_value(value: Any) -> Any:
    """Replace non-finite floats (NaN/Infinity) with None so JSON.parse never crashes."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _sanitize_json_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_json_value(v) for v in value]
    if isinstance(value, tuple):
        return [_sanitize_json_value(v) for v in value]
    return value


def _to_dict(report: WrappedReport | dict[str, Any]) -> dict[str, Any]:
    if hasattr(report, "to_dict") and callable(report.to_dict):
        return report.to_dict()
    if isinstance(report, dict):
        return report
    raise TypeError(f"Expected WrappedReport or dict, got {type(report).__name__}")


def _safe_json_for_script(payload: Any) -> str:
    """Serialize JSON safely for inline <script> embedding, blocking </script> injection."""
    clean_payload = _sanitize_json_value(payload)
    raw = json.dumps(clean_payload, ensure_ascii=False, separators=(",", ":"), default=str, allow_nan=False)
    return (
        raw.replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


_CSS = r"""
  :root {
    --bg: #0D0B1A;
    --bg-elev: #151229;
    --surface: rgba(243,238,227,0.06);
    --surface-strong: rgba(243,238,227,0.11);
    --border: rgba(243,238,227,0.14);
    --text: #F3EEE3;
    --muted: #C2BCD3;
    --dim: #8D86A3;
    --paper: #F3EEE3;
    --ink: #0D0B1A;
    --lime: #C8FF2E;
    --cyan: #22E5FF;
    --coral: #FF5B47;
    --violet: #6E48FF;
    --amber: #FF9A1F;
    --emerald: #2EE59D;
    --azure: #69B4FF;
    --magenta: #FF7AD9;
    --accent: #C8FF2E;
    --accent2: #22E5FF;
    --font-display: "SF Pro Display", "Helvetica Neue", -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
    --font-serif: "Iowan Old Style", "Palatino Linotype", "Book Antiqua", Georgia, serif;
    --font-mono: "SF Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    height: 100%;
    background: var(--bg);
    color: var(--text);
    font-family: var(--font-display);
    -webkit-font-smoothing: antialiased;
    overflow: hidden;
    transition: background-color 0.45s cubic-bezier(0.22, 1, 0.36, 1), color 0.3s ease;
  }
  body.poster-mode {
    overflow: auto;
    height: auto;
  }

  /* Editorial Studio Theme — bold color-blocked chapters with WCAG >= 4.5:1 ink */
  body[data-theme="editorial"][data-chapter="cover"],
  body[data-theme="editorial"][data-chapter="chronotype"],
  body[data-theme="editorial"][data-chapter="harness"],
  body[data-theme="editorial"][data-chapter="summary"] { --bg: #0D0B1A; }
  body[data-theme="editorial"][data-chapter="scale"] { --bg: #C8FF2E; }
  body[data-theme="editorial"][data-chapter="consistency"],
  body[data-theme="editorial"][data-chapter="funnel"] { --bg: #2EE59D; }
  body[data-theme="editorial"][data-chapter="weekly"],
  body[data-theme="editorial"][data-chapter="categories"],
  body[data-theme="editorial"][data-chapter="health"] { --bg: #F3EEE3; }
  body[data-theme="editorial"][data-chapter="agents"],
  body[data-theme="editorial"][data-chapter="repos"] { --bg: #6E48FF; }
  body[data-theme="editorial"][data-chapter="models"],
  body[data-theme="editorial"][data-chapter="churn"] { --bg: #FF5B47; }
  body[data-theme="editorial"][data-chapter="spend"],
  body[data-theme="editorial"][data-chapter="prompts"] { --bg: #FF9A1F; }

  body[data-theme="editorial"] .bg-orbs { opacity: 0.14; }
  body[data-theme="editorial"].poster-mode { --bg: #0D0B1A; }

  body[data-theme="editorial"] .slide.light-chapter {
    --text: #0D0B1A;
    --muted: #241F3D;
    --dim: #3D3659;
    --surface: rgba(13,11,26,0.075);
    --surface-strong: rgba(13,11,26,0.13);
    --border: rgba(13,11,26,0.22);
    --lime: #0D0B1A;
    --cyan: #0F2D4A;
    --emerald: #0A3D2E;
    --amber: #4A2500;
    --coral: #4A1008;
    --violet: #36198A;
    --azure: #0E2B5C;
    --magenta: #5E1448;
    --accent: #0D0B1A;
    --accent2: #36198A;
    color: var(--text);
  }
  body[data-theme="editorial"] .slide.violet-chapter {
    --text: #F3EEE3;
    --muted: #E6E0FF;
    --surface: rgba(13,11,26,0.24);
    --surface-strong: rgba(13,11,26,0.38);
    --border: rgba(243,238,227,0.26);
    --accent: #C8FF2E;
    color: var(--text);
  }
  body[data-theme="editorial"] .slide.light-chapter .badge {
    background: rgba(13,11,26,0.12);
    border-color: rgba(13,11,26,0.42);
    color: #0D0B1A;
  }
  body[data-theme="editorial"] .slide.light-chapter .bar-bg,
  body[data-theme="editorial"] .slide.light-chapter .stack-bar,
  body[data-theme="editorial"] .slide.light-chapter .funnel-track {
    background: rgba(13,11,26,0.14);
  }
  body[data-theme="editorial"] .slide.light-chapter .seg-toggle {
    background: rgba(13,11,26,0.10);
    border-color: rgba(13,11,26,0.28);
  }
  body[data-theme="editorial"] .slide.light-chapter .seg-toggle button { color: #241F3D; }
  body[data-theme="editorial"] .slide.light-chapter .seg-toggle button.active { background: #0D0B1A; color: #F3EEE3; }
  body[data-theme="editorial"] .slide.light-chapter .hm-cell { background: rgba(13,11,26,0.10); }
  body[data-theme="editorial"] .slide.light-chapter .hm-l1 { background: rgba(13,11,26,0.28); }
  body[data-theme="editorial"] .slide.light-chapter .hm-l2 { background: rgba(13,11,26,0.52); }
  body[data-theme="editorial"] .slide.light-chapter .hm-l3 { background: rgba(13,11,26,0.78); }
  body[data-theme="editorial"] .slide.light-chapter .hm-l4 { background: #0D0B1A; box-shadow: none; }
  body[data-theme="editorial"] .slide.light-chapter #waveSvg text { fill: #241F3D; }
  body[data-theme="editorial"] .slide.light-chapter #waveSvg line { stroke: rgba(13,11,26,0.16); }
  body[data-theme="editorial"] .slide.light-chapter .cov-table td { border-bottom-color: rgba(13,11,26,0.14); }
  body[data-theme="editorial"] .slide.light-chapter .chip { background: rgba(13,11,26,0.09); border-color: rgba(13,11,26,0.26); color: #0D0B1A; }
  body[data-theme="editorial"] .slide.paper-chapter .receipt-body { background: #0D0B1A; color: #F3EEE3; }
  body[data-theme="editorial"] .slide.paper-chapter .receipt-edge path { fill: #0D0B1A; }
  body[data-theme="editorial"] .slide.paper-chapter .receipt-tag { background: #C8FF2E; color: #0D0B1A; }

  /* Per-slide color-blocking in Scroll All (poster-mode) when Editorial theme is active */
  body[data-theme="editorial"].poster-mode .slide[data-id="scale"] { background: #C8FF2E; border-color: rgba(13,11,26,0.18); }
  body[data-theme="editorial"].poster-mode .slide[data-id="consistency"],
  body[data-theme="editorial"].poster-mode .slide[data-id="funnel"] { background: #2EE59D; border-color: rgba(13,11,26,0.18); }
  body[data-theme="editorial"].poster-mode .slide[data-id="weekly"],
  body[data-theme="editorial"].poster-mode .slide[data-id="categories"],
  body[data-theme="editorial"].poster-mode .slide[data-id="health"] { background: #F3EEE3; border-color: rgba(13,11,26,0.18); }
  body[data-theme="editorial"].poster-mode .slide[data-id="agents"],
  body[data-theme="editorial"].poster-mode .slide[data-id="repos"] { background: #6E48FF; border-color: rgba(243,238,227,0.22); }
  body[data-theme="editorial"].poster-mode .slide[data-id="models"],
  body[data-theme="editorial"].poster-mode .slide[data-id="churn"] { background: #FF5B47; border-color: rgba(13,11,26,0.18); }
  body[data-theme="editorial"].poster-mode .slide[data-id="spend"],
  body[data-theme="editorial"].poster-mode .slide[data-id="prompts"] { background: #FF9A1F; border-color: rgba(13,11,26,0.18); }

  /* High-contrast floating obsidian chrome bars so buttons are always legible over any chapter */
  body[data-theme="editorial"] .top-chrome {
    background: linear-gradient(to bottom, rgba(13,11,26,0.92) 0%, rgba(13,11,26,0.78) 74%, rgba(13,11,26,0) 100%);
    color: #F3EEE3;
  }
  body[data-theme="editorial"] .bottom-nav {
    background: linear-gradient(to top, rgba(13,11,26,0.92) 0%, rgba(13,11,26,0.72) 74%, rgba(13,11,26,0) 100%);
    color: #F3EEE3;
  }
  body[data-theme="editorial"] .top-chrome .mono,
  body[data-theme="editorial"] .bottom-nav .nav-hint { color: #C2BCD3; }

  /* 9:16 Vertical Story Preview Mode */
  body.story-aspect .stage {
    padding: 82px 16px 72px;
  }
  body.story-aspect .slide.active {
    display: flex;
    flex-direction: column;
    width: min(430px, calc((100vh - 156px) * 9 / 16));
    height: min(764px, calc(100vh - 156px));
    max-width: 430px;
    max-height: calc(100vh - 156px);
    padding: 22px 20px 0;
    border-radius: 28px;
    border: 2px solid rgba(243,238,227,0.28);
    box-shadow: 0 28px 80px rgba(0,0,0,0.58), 0 0 0 6px rgba(13,11,26,0.45);
    background: var(--bg);
    overflow-y: auto;
  }
  body.story-aspect .slide.active .receipt-strip {
    margin-top: auto;
    margin-left: -20px;
    margin-right: -20px;
    padding-top: 16px;
    border-radius: 0 0 26px 26px;
  }
  body.story-aspect .grid-2,
  body.story-aspect .grid-3,
  body.story-aspect .grid-4,
  body.story-aspect .grid-5 {
    grid-template-columns: 1fr;
    gap: 10px;
  }
  body.story-aspect .hero-num { font-size: clamp(36px, 6vw, 56px); }
  body.story-aspect .slide-title { font-size: clamp(22px, 3.6vw, 30px); }
  body.story-aspect .lead { font-size: 13.5px; margin-bottom: 12px; }
  body.story-aspect .card { padding: 12px 14px; }
  body.story-aspect .card-v { font-size: 24px; }
  body.story-aspect .poster-card { padding: 16px; border-radius: 18px 18px 0 0; }

  .serif-italic {
    font-family: var(--font-serif);
    font-style: italic;
    font-weight: 400;
    letter-spacing: -0.01em;
  }

  @media (prefers-reduced-motion: reduce) {
    html, body, .orb, .seg, .seg-fill, .slide, .bar-fill, .stack-seg, .hm-cell, .pill-btn, .nav-btn {
      animation: none !important;
      transition: none !important;
    }
  }

  /* Ambient kinetic backdrop */
  .bg-orbs {
    position: fixed;
    inset: 0;
    pointer-events: none;
    z-index: 0;
    overflow: hidden;
  }
  .orb {
    position: absolute;
    border-radius: 50%;
    filter: blur(120px);
    opacity: 0.22;
    transition: background 0.85s ease, transform 1.2s ease;
  }
  .orb-1 { width: 54vw; height: 54vw; top: -18vw; left: -12vw; background: var(--accent); }
  .orb-2 { width: 46vw; height: 46vw; bottom: -16vw; right: -10vw; background: var(--accent2); }
  .grain {
    position: fixed;
    inset: 0;
    pointer-events: none;
    z-index: 1;
    opacity: 0.055;
    background-image: radial-gradient(rgba(243,238,227,0.65) 1px, transparent 0);
    background-size: 22px 22px;
  }

  /* Top story chrome */
  .top-chrome {
    position: fixed;
    top: 0; left: 0; right: 0;
    z-index: 30;
    padding: 12px 22px 10px;
    background: linear-gradient(to bottom, rgba(13,11,26,0.95), rgba(13,11,26,0));
  }
  .progress-track {
    display: grid;
    gap: 5px;
    max-width: 1140px;
    margin: 0 auto 10px;
  }
  .seg {
    height: 4px;
    border-radius: 999px;
    background: rgba(243,238,227,0.18);
    overflow: hidden;
    cursor: pointer;
    transition: transform 0.15s ease;
  }
  .seg:hover { transform: scaleY(1.9); }
  .seg-fill {
    height: 100%;
    width: 0%;
    background: var(--text);
    border-radius: 999px;
    transition: width 0.25s ease, background 0.3s ease;
  }
  .seg.done .seg-fill { width: 100%; opacity: 0.72; }
  .seg.active .seg-fill { width: 100%; background: var(--accent); }

  .chrome-row {
    max-width: 1140px;
    margin: 0 auto;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 10px;
    font-size: 12.5px;
    font-weight: 800;
    letter-spacing: 0.12em;
    text-transform: uppercase;
  }
  .brand-dot {
    width: 9px; height: 9px;
    border-radius: 50%;
    background: var(--accent);
    box-shadow: 0 0 14px var(--accent);
    flex-shrink: 0;
  }
  .chrome-actions {
    display: flex;
    align-items: center;
    gap: 7px;
    flex-wrap: wrap;
  }
  .pill-btn {
    background: rgba(243,238,227,0.09);
    border: 1px solid rgba(243,238,227,0.2);
    color: var(--text);
    padding: 5px 11px;
    border-radius: 999px;
    font-size: 11.5px;
    font-weight: 700;
    cursor: pointer;
    transition: background 0.15s, border-color 0.15s, color 0.15s;
  }
  .pill-btn:hover { background: rgba(243,238,227,0.18); border-color: rgba(243,238,227,0.36); }
  .pill-btn.active { background: var(--lime); color: var(--ink); border-color: var(--lime); }

  /* Stage & slides */
  .stage {
    position: relative;
    z-index: 5;
    height: 100vh;
    width: 100vw;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 72px 26px 66px;
  }
  body.poster-mode .stage {
    height: auto;
    width: auto;
    display: block;
    padding: 86px 24px 80px;
    max-width: 1140px;
    margin: 0 auto;
  }

  .slide {
    display: none;
    width: 100%;
    max-width: 1100px;
    max-height: calc(100vh - 142px);
    overflow-y: auto;
    scrollbar-width: none;
    animation: slideIn 0.38s cubic-bezier(0.22, 1, 0.36, 1) forwards;
  }
  .slide::-webkit-scrollbar { display: none; }
  .slide.active { display: block; }
  body.poster-mode .slide {
    display: block;
    max-height: none;
    overflow: visible;
    margin-bottom: 44px;
    padding: 28px 30px 0;
    border-radius: 24px;
    background: rgba(243,238,227,0.03);
    border: 1px solid rgba(243,238,227,0.11);
    animation: none;
  }
  body.poster-mode .receipt-strip {
    margin-left: -30px;
    margin-right: -30px;
    border-radius: 0 0 23px 23px;
    overflow: hidden;
  }

  @keyframes slideIn {
    from { opacity: 0; transform: translateY(15px) scale(0.99); }
    to { opacity: 1; transform: translateY(0) scale(1); }
  }

  /* Torn-paper monospace Receipt Strip footer on EVERY slide */
  .receipt-strip {
    margin-top: 20px;
    border-radius: 0 0 16px 16px;
    overflow: hidden;
  }
  .receipt-edge {
    display: block;
    width: 100%;
    height: 11px;
  }
  .receipt-body {
    background: var(--paper);
    color: var(--ink);
    font-family: var(--font-mono);
    font-size: 11px;
    line-height: 1.5;
    letter-spacing: 0.04em;
    text-transform: uppercase;
    padding: 10px 16px 12px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 6px 16px;
  }
  .receipt-body strong { font-weight: 800; }
  .receipt-tag {
    display: inline-block;
    padding: 1px 6px;
    border-radius: 4px;
    background: var(--ink);
    color: var(--lime);
    font-weight: 800;
    margin-right: 6px;
  }

  /* Typography */
  .eyebrow {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-family: var(--font-mono);
    font-size: 11.5px;
    font-weight: 800;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: var(--accent);
    margin-bottom: 10px;
  }
  .hero-num {
    font-size: clamp(46px, 8.2vw, 110px);
    font-weight: 900;
    line-height: 0.94;
    letter-spacing: -0.04em;
    font-variant-numeric: tabular-nums;
  }
  .slide-title {
    font-size: clamp(26px, 4.2vw, 48px);
    font-weight: 900;
    line-height: 1.05;
    letter-spacing: -0.03em;
    margin-bottom: 10px;
  }
  .lead {
    font-size: clamp(14.5px, 1.7vw, 18.5px);
    line-height: 1.46;
    color: var(--muted);
    max-width: 780px;
    margin-bottom: 18px;
  }
  .lead strong { color: var(--text); font-weight: 700; }
  .mono { font-family: var(--font-mono); font-variant-numeric: tabular-nums; }

  .badge {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-family: var(--font-mono);
    font-size: 10.5px;
    font-weight: 800;
    letter-spacing: 0.09em;
    text-transform: uppercase;
    padding: 4px 11px;
    border-radius: 999px;
    background: rgba(200,255,46,0.14);
    border: 1px solid rgba(200,255,46,0.52);
    color: var(--lime);
  }
  .badge-muted {
    background: rgba(243,238,227,0.08);
    border-color: rgba(243,238,227,0.24);
    color: var(--muted);
  }
  .badge-cyan {
    background: rgba(34,229,255,0.14);
    border-color: rgba(34,229,255,0.48);
    color: var(--cyan);
  }
  .badge-amber {
    background: rgba(255,201,51,0.15);
    border-color: rgba(255,201,51,0.5);
    color: var(--amber);
  }
  .badge-emerald {
    background: rgba(46,229,157,0.15);
    border-color: rgba(46,229,157,0.5);
    color: var(--emerald);
  }

  /* Grids & Cards */
  .grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
  .grid-3 { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 13px; }
  .grid-4 { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
  .grid-5 { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; }
  @media (max-width: 880px) {
    .grid-2, .grid-3, .grid-4, .grid-5 { grid-template-columns: 1fr; }
    .stage { padding: 70px 14px 64px; }
  }
  @media (min-width: 560px) and (max-width: 880px) {
    .grid-4, .grid-5 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }

  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 17px;
    padding: 16px 18px;
    backdrop-filter: blur(14px);
  }
  .card-k {
    font-family: var(--font-mono);
    font-size: 10.5px;
    font-weight: 700;
    letter-spacing: 0.11em;
    text-transform: uppercase;
    color: var(--muted);
    margin-bottom: 5px;
  }
  .card-v {
    font-size: clamp(22px, 2.7vw, 35px);
    font-weight: 850;
    letter-spacing: -0.03em;
    font-variant-numeric: tabular-nums;
  }
  .card-s {
    font-size: 12.5px;
    color: var(--muted);
    margin-top: 5px;
    line-height: 1.42;
  }

  /* Bars & Ranked Rows */
  .rank-list { display: flex; flex-direction: column; gap: 9px; }
  .rank-row {
    display: grid;
    grid-template-columns: 30px 1fr auto;
    align-items: center;
    gap: 11px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 10px 14px;
  }
  .rank-num {
    font-family: var(--font-mono);
    font-size: 16px;
    font-weight: 900;
    color: var(--accent);
  }
  .rank-name { font-size: 15px; font-weight: 800; letter-spacing: -0.01em; word-break: break-word; }
  .rank-sub { font-size: 11.5px; color: var(--muted); margin-top: 2px; }
  .rank-val {
    text-align: right;
    font-family: var(--font-mono);
    font-size: 15px;
    font-weight: 800;
    white-space: nowrap;
  }
  .bar-bg {
    height: 7px;
    background: rgba(243,238,227,0.10);
    border-radius: 999px;
    overflow: hidden;
    margin-top: 6px;
  }
  .bar-fill {
    height: 100%;
    border-radius: 999px;
    background: var(--accent);
    transition: width 0.7s cubic-bezier(0.22, 1, 0.36, 1);
  }

  /* Multi-segment proportion bar */
  .stack-bar {
    display: flex;
    height: 14px;
    border-radius: 999px;
    overflow: hidden;
    background: rgba(243,238,227,0.09);
    gap: 2px;
  }
  .stack-seg {
    height: 100%;
    min-width: 3px;
    transition: width 0.5s ease;
  }
  .legend {
    display: flex;
    flex-wrap: wrap;
    gap: 8px 15px;
    margin-top: 9px;
    font-size: 12px;
    color: var(--muted);
  }
  .legend-item {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .legend-dot {
    width: 9px; height: 9px;
    border-radius: 50%;
    flex-shrink: 0;
  }

  /* Coverage table */
  .cov-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 12px;
    margin-top: 8px;
  }
  .cov-table th {
    text-align: left;
    font-family: var(--font-mono);
    font-size: 10px;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--muted);
    padding: 5px 8px;
    border-bottom: 1px solid var(--border);
  }
  .cov-table td {
    padding: 6px 8px;
    border-bottom: 1px solid rgba(243,238,227,0.07);
    vertical-align: middle;
  }

  /* Heatmap */
  .heatmap-wrap {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 17px;
    padding: 15px 18px;
    overflow-x: auto;
  }
  .heatmap-grid {
    display: grid;
    grid-template-rows: repeat(7, 13px);
    grid-auto-flow: column;
    grid-auto-columns: 13px;
    gap: 3.5px;
    min-width: 740px;
  }
  .hm-cell {
    width: 13px; height: 13px;
    border-radius: 3px;
    background: rgba(243,238,227,0.07);
    cursor: pointer;
    transition: transform 0.1s;
  }
  .hm-cell:hover { transform: scale(1.48); outline: 1.5px solid var(--paper); z-index: 4; }
  .hm-l1 { background: rgba(200,255,46,0.22); }
  .hm-l2 { background: rgba(200,255,46,0.46); }
  .hm-l3 { background: rgba(200,255,46,0.74); }
  .hm-l4 { background: #C8FF2E; box-shadow: 0 0 8px rgba(200,255,46,0.52); }

  /* Segmented toggle */
  .seg-toggle {
    display: inline-flex;
    background: rgba(243,238,227,0.08);
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 3px;
    gap: 3px;
  }
  .seg-toggle button {
    border: none;
    background: transparent;
    color: var(--muted);
    font-size: 12px;
    font-weight: 700;
    padding: 6px 13px;
    border-radius: 999px;
    cursor: pointer;
    transition: background 0.15s, color 0.15s;
  }
  .seg-toggle button.active { background: var(--paper); color: var(--ink); }

  /* Chip cloud */
  .chip-row { display: flex; flex-wrap: wrap; gap: 7px; margin-top: 8px; }
  .chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 10px;
    border-radius: 999px;
    font-size: 11.5px;
    background: rgba(243,238,227,0.07);
    border: 1px solid var(--border);
  }

  /* Funnel */
  .funnel-row {
    display: grid;
    grid-template-columns: 150px 1fr 110px;
    align-items: center;
    gap: 14px;
    margin-bottom: 12px;
  }
  @media (max-width: 640px) {
    .funnel-row { grid-template-columns: 110px 1fr 84px; gap: 8px; }
  }
  .funnel-track {
    height: 36px;
    background: rgba(243,238,227,0.06);
    border-radius: 10px;
    overflow: hidden;
    display: flex;
    align-items: center;
  }
  .funnel-bar {
    height: 100%;
    border-radius: 10px;
    display: flex;
    align-items: center;
    padding-left: 12px;
    font-family: var(--font-mono);
    font-size: 13px;
    font-weight: 800;
    color: var(--ink);
    min-width: 54px;
  }

  /* Tooltip */
  #tooltip {
    position: fixed;
    display: none;
    pointer-events: none;
    z-index: 80;
    background: #16132B;
    border: 1px solid rgba(243,238,227,0.28);
    border-radius: 12px;
    padding: 10px 13px;
    font-size: 12px;
    line-height: 1.48;
    box-shadow: 0 14px 36px rgba(0,0,0,0.7);
    max-width: 310px;
  }

  /* Final Shareable Poster Card */
  .poster-card {
    background: linear-gradient(145deg, #16132C 0%, #0D0B1A 58%, #1C1433 100%);
    border: 1.5px solid rgba(200,255,46,0.42);
    border-radius: 24px 24px 0 0;
    padding: 24px 26px;
    position: relative;
    overflow: hidden;
    box-shadow: 0 24px 72px rgba(0,0,0,0.65);
  }
  .poster-card::before {
    content: "";
    position: absolute;
    top: -120px; right: -80px;
    width: 320px; height: 320px;
    border-radius: 50%;
    background: radial-gradient(circle, rgba(200,255,46,0.20), transparent 68%);
    pointer-events: none;
  }
  .poster-inner { position: relative; z-index: 2; }

  /* Bottom navigation */
  .bottom-nav {
    position: fixed;
    bottom: 0; left: 0; right: 0;
    z-index: 30;
    padding: 10px 24px 14px;
    background: linear-gradient(to top, rgba(13,11,26,0.96), rgba(13,11,26,0));
  }
  body.poster-mode .bottom-nav { display: none; }
  .nav-inner {
    max-width: 1100px;
    margin: 0 auto;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }
  .nav-hint {
    font-family: var(--font-mono);
    font-size: 11.5px;
    color: var(--muted);
  }
  @media (max-width: 720px) { .nav-hint { display: none; } }
  .nav-btns { display: flex; gap: 9px; flex-wrap: wrap; }
  .nav-btn {
    background: rgba(243,238,227,0.10);
    border: 1px solid rgba(243,238,227,0.22);
    color: var(--text);
    padding: 8px 16px;
    border-radius: 999px;
    font-size: 12.5px;
    font-weight: 700;
    cursor: pointer;
    transition: background 0.15s, border-color 0.15s;
  }
  .nav-btn:hover { background: rgba(243,238,227,0.2); }
  .nav-btn.primary { background: var(--lime); color: var(--ink); border-color: transparent; }
  .nav-btn:disabled { opacity: 0.34; cursor: default; }

  @media print {
    body { overflow: auto !important; background: #0D0B1A !important; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
    .top-chrome, .bottom-nav, .no-print { display: none !important; }
    .stage { display: block !important; padding: 12px !important; height: auto !important; }
    .slide { display: none !important; }
    .slide[data-id="summary"] { display: block !important; max-height: none !important; }
  }
"""


_JS = r"""
(function () {
  "use strict";

  const RAW = JSON.parse(document.getElementById("wrapped-data").textContent || "{}");

  const PALETTE = [
    "#C8FF2E", "#22E5FF", "#B983FF", "#2EE59D",
    "#FFC933", "#FF5C72", "#69B4FF", "#FF7AD9",
    "#2DD4BF", "#FB923C"
  ];
  const AGENT_COLORS = {
    claude: "#C8FF2E", codex: "#2EE59D", antigravity: "#22E5FF", "gemini-cli": "#69B4FF",
    opencode: "#69B4FF", cursor: "#B983FF", muse: "#FF7AD9", hermes: "#FB923C",
    pi: "#34D399", devin: "#C084FC", grok: "#FFC933", cline: "#2DD4BF",
    "roo-code": "#FF5C72", continue: "#818CF8", aider: "#FBBF24", goose: "#A3E635",
    zed: "#22D3EE", windsurf: "#67E8F9", copilot: "#93C5FD", kiro: "#C4B5FD",
    crush: "#FDA4AF", factory: "#FCD34D", upstream: "#FFC933", generic: "#94A3B8"
  };
  const SLIDE_MOODS = {
    cover: ["#C8FF2E", "#22E5FF"],
    scale: ["#C8FF2E", "#2EE59D"],
    consistency: ["#2EE59D", "#C8FF2E"],
    weekly: ["#22E5FF", "#B983FF"],
    agents: ["#B983FF", "#22E5FF"],
    models: ["#FF5C72", "#B983FF"],
    chronotype: ["#22E5FF", "#FFC933"],
    spend: ["#FFC933", "#2EE59D"],
    categories: ["#FF7AD9", "#69B4FF"],
    churn: ["#2EE59D", "#22E5FF"],
    repos: ["#69B4FF", "#C8FF2E"],
    harness: ["#B983FF", "#FF5C72"],
    prompts: ["#FFC933", "#FF7AD9"],
    funnel: ["#22E5FF", "#C8FF2E"],
    health: ["#2EE59D", "#69B4FF"],
    summary: ["#C8FF2E", "#22E5FF"]
  };

  function num(v, d = 0) {
    if (v === null || v === undefined || typeof v === "boolean") return d;
    const n = Number(v);
    return Number.isFinite(n) ? n : d;
  }
  function firstNum(obj, keys, d = 0) {
    if (!obj || typeof obj !== "object") return d;
    for (const k of keys) {
      if (obj[k] !== undefined && obj[k] !== null) return num(obj[k], d);
    }
    return d;
  }
  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }
  function fmtB(n) {
    const v = Math.max(0, num(n));
    if (v >= 1e12) return (v / 1e12).toFixed(2) + "T";
    if (v >= 1e9) return (v / 1e9).toFixed(2) + "B";
    if (v >= 1e6) return (v / 1e6).toFixed(1) + "M";
    if (v >= 1e3) return (v / 1e3).toFixed(1) + "K";
    return String(Math.round(v));
  }
  function fmtInt(n) { return Math.round(num(n)).toLocaleString("en-US"); }
  function fmtUsd(n) {
    const v = Math.max(0, num(n));
    if (v >= 1e6) return "$" + (v / 1e6).toFixed(2) + "M";
    if (v >= 1e4) return "$" + (v / 1e3).toFixed(1) + "K";
    if (v >= 100) return "$" + Math.round(v).toLocaleString("en-US");
    return "$" + v.toFixed(2);
  }
  function fmtDur(sec) {
    const s = Math.max(0, Math.round(num(sec)));
    if (s < 60) return s + "s";
    const m = Math.floor(s / 60);
    if (m < 60) return m + "m";
    const h = Math.floor(m / 60);
    const remM = m % 60;
    if (h < 48) return h + "h " + remM + "m";
    const d = Math.floor(h / 24);
    return d + "d " + (h % 24) + "h";
  }
  function pctVal(v) {
    const n = num(v);
    return (n > 0 && n <= 1) ? n * 100 : n;
  }

  function receiptStripHtml(idx, source, win, method) {
    const pid = `zz-${idx}`;
    return `
      <div class="receipt-strip" data-receipt="${idx}">
        <svg class="receipt-edge" aria-hidden="true" viewBox="0 0 1080 12" preserveAspectRatio="none">
          <defs>
            <pattern id="${pid}" width="20" height="12" patternUnits="userSpaceOnUse">
              <path d="M0 12 L10 0 L20 12 Z" fill="#F3EEE3"></path>
            </pattern>
          </defs>
          <rect width="1080" height="12" fill="url(#${pid})"></rect>
        </svg>
        <div class="receipt-body">
          <span><span class="receipt-tag">RECEIPT</span><strong>SOURCE:</strong> ${esc(source)}</span>
          <span><strong>WINDOW:</strong> ${esc(win)}</span>
          <span><strong>METHOD:</strong> ${esc(method)}</span>
        </div>
      </div>
    `;
  }

  function normalize(raw) {
    const h = raw.headline || {};
    const t = raw.tokens || {};
    const git = raw.git || {};
    const spend = raw.spend || {};
    const cats = raw.categories || {};
    const dna = raw.harness_dna || {};
    const prompts = raw.prompts || {};
    const funnel = raw.idea_funnel || {};
    const health = raw.health_overlay || {};

    const inputTok = firstNum(t, ["input_tokens"], firstNum(h, ["input_tokens"], 0));
    const outputTok = firstNum(t, ["output_tokens"], firstNum(h, ["output_tokens"], 0));
    const cacheRead = firstNum(t, ["cache_read_tokens"], firstNum(h, ["cache_read_tokens"], 0));
    const cacheWrite = firstNum(t, ["cache_write_tokens"], firstNum(h, ["cache_write_tokens"], 0));
    const reasonTok = firstNum(t, ["reasoning_tokens"], firstNum(h, ["reasoning_tokens"], 0));
    const grossTok = firstNum(
      t, ["gross_tokens", "total_tokens", "measured_tokens", "reconstructed_tokens"],
      firstNum(h, ["gross_tokens", "total_tokens", "measured_tokens"],
        inputTok + outputTok + cacheRead + cacheWrite + reasonTok)
    );
    const freshIO = firstNum(
      t, ["fresh_io_tokens"],
      firstNum(h, ["fresh_io_tokens"], inputTok + outputTok + reasonTok)
    );
    let cachePct = firstNum(t, ["cache_share_pct", "cache_share"], firstNum(h, ["cache_share_pct", "cache_share"], -1));
    if (cachePct < 0) cachePct = grossTok > 0 ? ((cacheRead + cacheWrite) / grossTok) * 100 : 0;
    else cachePct = pctVal(cachePct);

    const agents = (raw.agents || []).map((a, idx) => {
      const tokObj = (a && typeof a.tokens === "object" && a.tokens) ? a.tokens : null;
      const tot = tokObj ? firstNum(tokObj, ["total_tokens"], 0) : firstNum(a, ["total_tokens", "tokens"], 0);
      const out = tokObj ? firstNum(tokObj, ["output_tokens"], 0) : firstNum(a, ["output_tokens"], 0);
      const fresh = tokObj ? firstNum(tokObj, ["fresh_io_tokens"], firstNum(tokObj, ["input_tokens"], 0) + out + firstNum(tokObj, ["reasoning_tokens"], 0)) : firstNum(a, ["fresh_io_tokens"], 0);
      const cs = tokObj ? pctVal(firstNum(tokObj, ["cache_share", "cache_share_pct"], 0)) : pctVal(firstNum(a, ["cache_share", "cache_share_pct"], 0));
      const key = String(a.agent || a.name || ("agent-" + idx)).toLowerCase();
      return {
        agent: key,
        display_name: String(a.display_name || a.name || key),
        category: String(a.category || "cli"),
        stability: String(a.stability || "supported"),
        source_type: String(a.source_type || "local"),
        detected: a.detected !== false,
        tokens: tot,
        fresh_io: fresh,
        output_tokens: out,
        cache_pct: cs,
        sessions: firstNum(a, ["session_count", "sessions"], 0),
        active_days: firstNum(a, ["active_days"], 0),
        span_days: firstNum(a, ["span_days"], 0),
        first_day: String(a.first_day || ""),
        last_day: String(a.last_day || ""),
        warnings: Array.isArray(a.warnings) ? a.warnings : [],
        extra: a.extra_metrics || {}
      };
    }).filter(a => a.detected || a.tokens > 0 || a.sessions > 0)
      .sort((a, b) => (b.tokens - a.tokens) || (b.sessions - a.sessions));

    const models = (raw.models || []).map((m) => {
      const tokObj = (m && typeof m.tokens === "object" && m.tokens) ? m.tokens : null;
      const tot = tokObj ? firstNum(tokObj, ["total_tokens"], 0) : firstNum(m, ["total_tokens", "tokens"], 0);
      const inp = tokObj ? firstNum(tokObj, ["input_tokens"], 0) : firstNum(m, ["input_tokens"], 0);
      const out = tokObj ? firstNum(tokObj, ["output_tokens"], 0) : firstNum(m, ["output_tokens", "output"], 0);
      const reas = tokObj ? firstNum(tokObj, ["reasoning_tokens"], 0) : firstNum(m, ["reasoning_tokens", "reasoning"], 0);
      const fresh = tokObj ? firstNum(tokObj, ["fresh_io_tokens"], inp + out + reas) : firstNum(m, ["fresh_io_tokens"], inp + out + reas);
      const cs = tokObj ? pctVal(firstNum(tokObj, ["cache_share", "cache_share_pct"], 0)) : pctVal(firstNum(m, ["cache_share", "cache_share_pct"], 0));
      return {
        name: String(m.model || m.name || "unknown"),
        tokens: tot,
        fresh_io: fresh,
        output: out,
        reasoning: reas,
        cache_pct: cs,
        agent: String(m.agent || m.lane || "")
      };
    }).filter(m => m.tokens > 0 || m.name !== "unknown")
      .sort((a, b) => b.tokens - a.tokens);

    const wdNames = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
    const daily = (raw.daily || []).map(d => {
      const rawWd = d.weekday ?? d.wd ?? "";
      const wd = typeof rawWd === "number" ? (wdNames[rawWd] || "") : String(rawWd);
      return {
        day: String(d.day || d.date || d.d || ""),
        weekday: wd,
        active: Boolean(d.active ?? d.a ?? (firstNum(d, ["total_tokens", "tokens", "t"], 0) > 0 || firstNum(d, ["commits", "c"], 0) > 0)),
        tokens: firstNum(d, ["total_tokens", "tokens", "t"], 0),
        fresh_io: firstNum(d, ["fresh_io_tokens"], 0),
        commits: firstNum(d, ["commits", "c"], 0),
        repos: firstNum(d, ["repos", "repos_touched", "r"], 0),
        top_repo: String(d.top_repo || d.tr || ""),
        spend: firstNum(d, ["spend_usd", "spend", "cost_usd"], 0)
      };
    }).filter(d => d.day);

    const weekly = (raw.weekly || []).map((w, idx) => ({
      week: String(w.week || w.iso_week || w.w || ("W" + String(idx + 1).padStart(2, "0"))),
      start: String(w.week_start || w.start || w.start_day || w.from || w.f || ""),
      end: String(w.week_end || w.end || w.end_day || w.to || ""),
      tokens: firstNum(w, ["total_tokens", "tokens", "t"], 0),
      fresh_io: firstNum(w, ["fresh_io_tokens"], 0),
      commits: firstNum(w, ["commits", "c"], 0),
      spend: firstNum(w, ["spend_usd", "spend", "cash_usd", "cost_usd"], 0),
      repos: firstNum(w, ["repos", "repos_touched", "r"], 0),
      top_agent: String(w.top_agent || w.dominant_agent || ""),
      top_repo: String(w.top_repo || w.what || "")
    }));

    const hourly = Array.from({ length: 24 }, (_, hr) => ({ hour: hr, tokens: 0, commits: 0, sessions: 0 }));
    if (Array.isArray(raw.hourly_clock)) {
      raw.hourly_clock.forEach((entry, idx) => {
        if (typeof entry === "number") {
          if (idx < 24) hourly[idx].tokens = entry;
        } else if (entry && typeof entry === "object") {
          const hr = Math.max(0, Math.min(23, Math.round(firstNum(entry, ["hour", "h"], idx))));
          hourly[hr].tokens += firstNum(entry, ["tokens", "total_tokens"], 0);
          hourly[hr].commits += firstNum(entry, ["commits"], 0);
          hourly[hr].sessions += firstNum(entry, ["sessions", "turns"], 0);
        }
      });
    }

    const totalDays = Math.max(1, Math.round(num(raw.total_days, daily.length || 365)));
    const activeDays = Math.round(firstNum(h, ["active_days"], daily.filter(d => d.active).length));
    const activePct = firstNum(h, ["active_pct", "active_day_pct"], (activeDays / totalDays) * 100);
    const longestStreak = Math.round(firstNum(h, ["longest_streak", "longest_streak_days", "active_streak", "longest_active_streak"], 0));
    const currentStreak = Math.round(firstNum(h, ["current_streak", "current_streak_days", "current_active_streak"], 0));
    const commitStreak = Math.round(firstNum(git, ["longest_commit_streak", "commit_streak"], firstNum(h, ["commit_streak"], 0)));

    const totalCommits = Math.round(firstNum(git, ["total_commits", "commits"], firstNum(h, ["total_commits", "commits"], 0)));
    const gitRepoList = Array.isArray(git.top_repos) ? git.top_repos : (Array.isArray(git.repos) ? git.repos : []);
    const totalRepos = Math.round(firstNum(git, ["total_repos", "repos_touched", "repo_count", "repos"], firstNum(h, ["total_repos", "repo_count", "repos"], gitRepoList.length)));
    const totalSessions = Math.round(firstNum(h, ["total_sessions", "sessions"], agents.reduce((s, a) => s + a.sessions, 0)));

    // Source coverage windows (explicit or derived cleanly from agents)
    const sourceWindows = Array.isArray(raw.source_windows) && raw.source_windows.length
      ? raw.source_windows
      : agents.map(a => ({
          agent: a.agent,
          display_name: a.display_name,
          stability: a.stability,
          source_type: a.source_type,
          first_day: a.first_day || null,
          last_day: a.last_day || null,
          span_days: a.span_days || a.active_days,
          active_days: a.active_days,
          coverage_pct: totalDays > 0 ? Math.round(((a.span_days || a.active_days) / totalDays) * 1000) / 10 : 0,
          retention_note: (a.warnings || []).find(w => /30 days|retention|deletes/i.test(String(w))) || ""
        }));

    const anchors = Array.isArray(raw.anchors) ? raw.anchors : [];

    const chron = dna.chronotype || {};
    const archetype = String(
      h.archetype || h.builder_archetype || chron.archetype || dna.archetype ||
      (agents.length >= 4 ? "MULTI-AGENT ARCHITECT" : agents.length >= 2 ? "MULTI-MODEL BUILDER" : "LOCAL-FIRST BUILDER")
    ).toUpperCase();

    const periodStart = String(raw.period_start || (daily[0] ? daily[0].day : ""));
    const periodEnd = String(raw.period_end || (daily.length ? daily[daily.length - 1].day : ""));
    const periodStr = periodStart && periodEnd ? `${periodStart} → ${periodEnd}` : `${totalDays} DAYS`;

    return {
      title: String(raw.title || "Year in AI"),
      subtitle: String(raw.subtitle || "100% Local · Tokens + Git Output + Real Cash · Every Number Sourced"),
      period_start: periodStart,
      period_end: periodEnd,
      period_str: periodStr,
      total_days: totalDays,
      privacy_mode: String(raw.privacy_mode || "public").toLowerCase(),
      is_public: String(raw.privacy_mode || "public").toLowerCase() === "public",
      generated_at: String(raw.generated_at || ""),
      archetype,
      headline: h,
      tokens: {
        gross: grossTok, total: grossTok, input: inputTok, output: outputTok,
        cache_read: cacheRead, cache_write: cacheWrite, reasoning: reasonTok,
        fresh_io: freshIO, cache_pct: cachePct
      },
      cadence: { activeDays, activePct, longestStreak, currentStreak, commitStreak },
      totals: { commits: totalCommits, repos: totalRepos, sessions: totalSessions, agents: agents.length },
      source_windows: sourceWindows,
      anchors,
      agents, models, daily, weekly, hourly,
      git, spend, categories: cats, harness_dna: dna,
      prompts, idea_funnel: funnel, health_overlay: health,
      highlights: Array.isArray(raw.highlights) ? raw.highlights : [],
      privacy_audit: raw.privacy_audit || {}
    };
  }

  const D = normalize(RAW);

  const tooltipEl = document.getElementById("tooltip");
  function showTip(ev, html) {
    tooltipEl.innerHTML = html;
    tooltipEl.style.display = "block";
    const x = Math.min(ev.clientX + 14, window.innerWidth - 322);
    const y = Math.min(ev.clientY + 14, window.innerHeight - 140);
    tooltipEl.style.left = Math.max(10, x) + "px";
    tooltipEl.style.top = Math.max(10, y) + "px";
  }
  function hideTip() { tooltipEl.style.display = "none"; }

  function hasObjectContent(obj) {
    if (!obj || typeof obj !== "object") return false;
    return Object.values(obj).some(v => {
      if (v === null || v === undefined || v === "" || v === false || v === 0) return false;
      if (Array.isArray(v)) return v.length > 0;
      if (typeof v === "object") return Object.keys(v).length > 0;
      return true;
    });
  }

  const spCash = firstNum(D.spend, ["actual_cash_usd", "total_cash_spend_usd", "ai_cash_spend_usd", "cash_spend_usd", "total_cash_usd", "ai_cash_usd", "total_spend_usd"], 0);
  const spList = D.is_public ? 0 : firstNum(D.spend, ["estimated_list_price_usd", "list_price_usd", "list_price_equivalent_usd", "estimated_list_usd", "list_usd"], 0);
  const netLocVal = firstNum(D.git, ["net_loc", "net_lines"], firstNum(D.git, ["lines_added"], 0) - firstNum(D.git, ["lines_deleted"], 0));

  const SLIDE_DEFS = [];

  // 1. COVER
  SLIDE_DEFS.push({
    id: "cover",
    receipt: () => ({
      source: `${D.totals.agents} local/upstream source(s)${D.totals.commits > 0 ? ` + ${D.totals.repos} git repos` : ""}${spCash > 0 ? " + real cash" : ""}`,
      win: `${D.period_str} (${D.total_days}d)`,
      method: `Privacy ${D.privacy_mode} · Fresh & Gross separate · zero cloud calls`
    }),
    build() {
      const privBadge = D.is_public
        ? `<span class="badge badge-emerald">PUBLIC SAFE · PRIVACY ON</span>`
        : `<span class="badge badge-muted">PRIVATE LOCAL MODE</span>`;
      const hlHtml = D.highlights.slice(0, 4).map(x => {
        const lbl = typeof x === "string" ? x : (x.label || x.title || "");
        const val = typeof x === "string" ? "" : (x.value || x.detail || "");
        if (D.is_public && /list[- ]price|retail\s+api|leverage/i.test(lbl + " " + val)) return "";
        return `<span class="chip"><strong style="color:var(--lime);">${esc(lbl)}</strong>${val ? ` <span>${esc(val)}</span>` : ""}</span>`;
      }).filter(Boolean).join("");
      return `
        <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px;margin-bottom:12px;">
          <div class="eyebrow" style="margin:0;">${esc(D.period_str)} · ${D.total_days} DAYS</div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <span class="badge">${esc(D.archetype)}</span>
            ${privBadge}
          </div>
        </div>
        <div class="hero-num" style="color:var(--lime);margin-bottom:12px;">${esc(D.title.toUpperCase())}.</div>
        <p class="lead">${esc(D.subtitle)}. Every metric below carries its exact source, window, and counting method on its receipt strip.</p>
        <div class="grid-4" style="margin-top:16px;">
          <div class="card" style="border-top:3px solid var(--lime);"><div class="card-k">Fresh I/O Tokens</div><div class="card-v" style="color:var(--lime);">${fmtB(D.tokens.fresh_io)}</div><div class="card-s">Input + Output (${fmtB(D.tokens.output)}) + Reasoning</div></div>
          <div class="card" style="border-top:3px solid var(--cyan);"><div class="card-k">Gross Total Tokens</div><div class="card-v" style="color:var(--cyan);">${fmtB(D.tokens.gross)}</div><div class="card-s">Incl. ${D.tokens.cache_pct.toFixed(1)}% prompt cache (${fmtB(D.tokens.cache_read)} read)</div></div>
          <div class="card" style="border-top:3px solid var(--emerald);"><div class="card-k">${D.totals.commits > 0 ? "Shipped Commits" : "Agent Sessions"}</div><div class="card-v" style="color:var(--emerald);">${fmtInt(D.totals.commits > 0 ? D.totals.commits : D.totals.sessions)}</div><div class="card-s">${D.totals.commits > 0 ? `Across ${fmtInt(D.totals.repos)} repos` : `Across ${D.totals.agents} sources`}</div></div>
          <div class="card" style="border-top:3px solid var(--amber);"><div class="card-k">${spCash > 0 ? "Real Cash Paid" : "Active Cadence"}</div><div class="card-v" style="color:var(--amber);">${spCash > 0 ? fmtUsd(spCash) : fmtInt(D.cadence.activeDays) + "d"}</div><div class="card-s">${spCash > 0 ? (D.totals.commits > 0 ? `$${(spCash / D.totals.commits).toFixed(2)}/commit · ${fmtInt(D.cadence.activeDays)} active d` : `${fmtInt(D.cadence.activeDays)} active days`) : `${D.cadence.activePct.toFixed(1)}% active · ${D.cadence.longestStreak}d streak`}</div></div>
        </div>
        ${hlHtml ? `<div class="chip-row" style="margin-top:14px;">${hlHtml}</div>` : ""}
      `;
    }
  });

  // 2. SCALE — FRESH VS GROSS + ALL 5 DISJOINT BUCKETS
  SLIDE_DEFS.push({
    id: "scale",
    receipt: () => ({
      source: "Normalized adapter token buckets",
      win: D.period_str,
      method: "5 disjoint buckets: fresh = input + output + reasoning; gross = all 5"
    }),
    build() {
      const tk = D.tokens;
      const tot = Math.max(1, tk.gross);
      const outWords = Math.round(tk.output * 0.75);
      const novels = Math.max(0.1, outWords / 80000);
      const segs = [
        { label: "Input", val: tk.input, col: "#22E5FF" },
        { label: "Output", val: tk.output, col: "#C8FF2E" },
        { label: "Reasoning", val: tk.reasoning, col: "#FFC933" },
        { label: "Cache Write", val: tk.cache_write, col: "#2EE59D" },
        { label: "Cache Read", val: tk.cache_read, col: "#B983FF" }
      ];
      const stackHtml = segs.filter(s => s.val > 0).map(s => `<div class="stack-seg" style="width:${(s.val / tot * 100).toFixed(2)}%;background:${s.col};" title="${esc(s.label)}: ${fmtB(s.val)}"></div>`).join("");
      const bucketCards = segs.map(s => `
        <div class="card" style="padding:12px 13px;border-top:3px solid ${s.col};">
          <div class="card-k">${esc(s.label)}</div>
          <div class="mono" style="font-size:19px;font-weight:900;color:${s.col};">${fmtB(s.val)}</div>
          <div class="card-s" style="font-size:11px;">${(s.val / tot * 100).toFixed(1)}% of gross</div>
        </div>
      `).join("");
      return `
        <div class="eyebrow">02 · COMPUTE SCALE · FRESH VS GROSS ANATOMY</div>
        <div class="grid-2" style="margin-bottom:14px;">
          <div class="card" style="border-color:rgba(200,255,46,0.45);">
            <div class="card-k" style="color:var(--lime);">Fresh I/O (Non-Cached Work)</div>
            <div class="hero-num" style="font-size:clamp(42px,6.2vw,76px);color:var(--lime);">${fmtB(tk.fresh_io)}</div>
            <div class="card-s">Strictly <strong>input + output + reasoning</strong> (${(tk.fresh_io / tot * 100).toFixed(1)}% of gross) · ≈ <strong>${fmtInt(outWords)}</strong> output words (${novels >= 10 ? fmtInt(novels) : novels.toFixed(1)} novels)</div>
          </div>
          <div class="card" style="border-color:rgba(34,229,255,0.42);">
            <div class="card-k" style="color:var(--cyan);">Gross Total (Incl. Prompt Cache)</div>
            <div class="hero-num" style="font-size:clamp(42px,6.2vw,76px);color:var(--cyan);">${fmtB(tk.gross)}</div>
            <div class="card-s"><strong>${tk.cache_pct.toFixed(1)}%</strong> cache reuse (${fmtB(tk.cache_read)} read + ${fmtB(tk.cache_write)} write) — never conflated with fresh output.</div>
          </div>
        </div>
        <div class="card" style="margin-bottom:12px;">
          <div class="card-k">All 5 Token Buckets Kept Strictly Separate</div>
          <div class="stack-bar" style="margin-top:8px;">${stackHtml || '<div class="stack-seg" style="width:100%;background:var(--lime);"></div>'}</div>
        </div>
        <div class="grid-5">${bucketCards}</div>
      `;
    }
  });

  // 3. CONSISTENCY & 365-DAY HEATMAP
  if (D.daily.length > 0 || D.cadence.activeDays > 0) {
    SLIDE_DEFS.push({
      id: "consistency",
      receipt: () => ({
        source: "Daily union of adapter logs + git commit dates",
        win: D.period_str,
        method: "Active day = >=1 token or >=1 commit; log-scaled intensity"
      }),
      build() {
        return `
          <div class="eyebrow">03 · CONSISTENCY &amp; DAILY RHYTHM</div>
          <div style="display:flex;flex-wrap:wrap;align-items:baseline;gap:16px;margin-bottom:6px;">
            <div class="hero-num" style="color:var(--emerald);">${fmtInt(D.cadence.longestStreak || D.cadence.activeDays)}</div>
            <div class="slide-title" style="margin:0;">${D.cadence.longestStreak ? "Day Longest Streak." : "Active Days."}</div>
          </div>
          <p class="lead">Active on <strong>${fmtInt(D.cadence.activeDays)} of ${D.total_days} days (${D.cadence.activePct.toFixed(1)}%)</strong>${D.cadence.commitStreak ? `, including a <strong>${fmtInt(D.cadence.commitStreak)}-day</strong> git commit streak` : ""}.</p>
          <div class="heatmap-wrap" style="margin-bottom:12px;">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:9px;flex-wrap:wrap;gap:8px;">
              <span class="mono" style="font-size:11px;color:var(--muted);">ACTIVITY MATRIX (${esc(D.period_str)}) · HOVER ANY DAY</span>
              <span class="mono" style="font-size:11px;color:var(--muted);">Less <span style="color:rgba(200,255,46,0.28)">■</span> <span style="color:rgba(200,255,46,0.55)">■</span> <span style="color:#C8FF2E">■</span> More</span>
            </div>
            <div class="heatmap-grid" id="heatmapGrid"></div>
          </div>
          <div class="grid-3">
            <div class="card"><div class="card-k">Current Streak</div><div class="card-v" style="color:var(--lime);">${fmtInt(D.cadence.currentStreak)}d</div><div class="card-s">Consecutive active days ending window</div></div>
            <div class="card"><div class="card-k">Commit Streak</div><div class="card-v" style="color:var(--cyan);">${fmtInt(D.cadence.commitStreak)}d</div><div class="card-s">Consecutive days with git commits</div></div>
            <div class="card"><div class="card-k">Busiest Weekdays</div><div id="dowMini" style="margin-top:4px;display:flex;flex-direction:column;gap:4px;"></div></div>
          </div>
        `;
      },
      mount() {
        const grid = document.getElementById("heatmapGrid");
        if (grid && D.daily.length) {
          const maxT = Math.max(...D.daily.map(d => d.tokens), 1);
          const maxC = Math.max(...D.daily.map(d => d.commits), 1);
          const firstDate = new Date(D.daily[0].day + "T12:00:00");
          const pad = Number.isFinite(firstDate.getDay()) ? firstDate.getDay() : 0;
          let html = "";
          for (let i = 0; i < pad; i++) html += `<div style="width:13px;height:13px;"></div>`;
          D.daily.forEach((d, idx) => {
            let cls = "hm-cell";
            if (d.active) {
              const score = d.tokens > 0
                ? Math.log10(1 + d.tokens) / Math.log10(1 + maxT)
                : Math.log10(1 + d.commits) / Math.log10(1 + maxC);
              if (score >= 0.85) cls += " hm-l4";
              else if (score >= 0.65) cls += " hm-l3";
              else if (score >= 0.42) cls += " hm-l2";
              else cls += " hm-l1";
            }
            html += `<div class="${cls}" data-di="${idx}"></div>`;
          });
          grid.innerHTML = html;
          grid.querySelectorAll(".hm-cell").forEach(el => {
            el.onmousemove = ev => {
              const d = D.daily[+el.dataset.di];
              showTip(ev, `<strong>${esc(d.day)}${d.weekday ? " (" + esc(d.weekday) + ")" : ""}</strong><br>Gross tokens: <strong>${fmtB(d.tokens)}</strong>${d.fresh_io ? `<br>Fresh I/O: <strong>${fmtB(d.fresh_io)}</strong>` : ""}<br>Commits: <strong>${fmtInt(d.commits)}</strong>${d.repos ? ` across ${d.repos} repo(s)` : ""}${d.top_repo ? `<br>Top repo: <span class="mono">${esc(d.top_repo)}</span>` : ""}`);
            };
            el.onmouseleave = hideTip;
          });
        }
        const dowEl = document.getElementById("dowMini");
        if (dowEl && D.daily.length) {
          const names = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
          const sums = Array(7).fill(0), cnts = Array(7).fill(0);
          D.daily.forEach(d => {
            const dt = new Date(d.day + "T12:00:00");
            const idx = dt.getDay();
            if (idx >= 0 && idx < 7) {
              sums[idx] += (d.commits > 0 ? d.commits : d.tokens / 1e6);
              cnts[idx] += 1;
            }
          });
          const avgs = names.map((nm, i) => ({ nm, val: cnts[i] ? sums[i] / cnts[i] : 0 }));
          const topDow = [...avgs].sort((a, b) => b.val - a.val).slice(0, 3);
          const maxV = Math.max(...avgs.map(x => x.val), 1);
          dowEl.innerHTML = topDow.map(x => `
            <div style="display:grid;grid-template-columns:34px 1fr;align-items:center;gap:8px;font-size:11.5px;">
              <span class="mono" style="font-weight:700;">${x.nm}</span>
              <div class="bar-bg" style="margin:0;height:6px;"><div class="bar-fill" style="width:${Math.round(x.val / maxV * 100)}%;background:var(--emerald);"></div></div>
            </div>
          `).join("");
        }
      }
    });
  }

  // 4. WEEKLY TRAJECTORY
  if (D.weekly.length > 0) {
    SLIDE_DEFS.push({
      id: "weekly",
      receipt: () => ({
        source: "ISO-week rollups across local logs, git, & cash ledger",
        win: `${D.weekly.length} ISO weeks (${D.period_str})`,
        method: "Weekly sums; toggle between Gross Tokens, Commits, and Cash"
      }),
      build() {
        const qSize = Math.max(1, Math.ceil(D.weekly.length / 4));
        const qCards = [0, 1, 2, 3].map(qi => {
          const slice = D.weekly.slice(qi * qSize, (qi + 1) * qSize);
          if (!slice.length) return "";
          const qTok = slice.reduce((s, w) => s + w.tokens, 0);
          const qCom = slice.reduce((s, w) => s + w.commits, 0);
          const qSp = slice.reduce((s, w) => s + w.spend, 0);
          const col = PALETTE[qi % PALETTE.length];
          return `
            <div class="card" style="padding:12px 14px;border-top:3px solid ${col};">
              <div class="card-k" style="color:${col};">Q${qi + 1} · ${esc(slice[0].week)}–${esc(slice[slice.length - 1].week)}</div>
              <div class="mono" style="font-size:17px;font-weight:900;margin:3px 0;">${fmtB(qTok)}</div>
              <div class="card-s" style="margin-top:2px;">${fmtInt(qCom)} commits${qSp > 0 ? ` · ${fmtUsd(qSp)}` : ""}</div>
            </div>
          `;
        }).join("");
        return `
          <div class="eyebrow">04 · WEEKLY TRAJECTORY · ${D.weekly.length} ISO WEEKS</div>
          <div class="slide-title">How Your Velocity Evolved.</div>
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:12px;">
            <div class="seg-toggle" id="waveToggle">
              <button class="active" data-wave="tokens">Tokens</button>
              <button data-wave="commits">Commits</button>
              <button data-wave="spend">Spend ($)</button>
            </div>
            <span class="mono" style="font-size:11px;color:var(--muted);">Switch metric · Hover any week bar for exact numbers</span>
          </div>
          <div class="card" style="padding:13px 15px;margin-bottom:12px;">
            <svg id="waveSvg" width="100%" height="210" viewBox="0 0 1000 210" preserveAspectRatio="none"></svg>
          </div>
          <div class="grid-4">${qCards}</div>
        `;
      },
      mount() {
        let mode = "tokens";
        const renderWave = () => {
          const svg = document.getElementById("waveSvg");
          if (!svg) return;
          const Ww = 1000, Hh = 210, ml = 54, mr = 14, mt = 14, mb = 26;
          const pw = Ww - ml - mr, ph = Hh - mt - mb;
          const data = D.weekly;
          const vals = data.map(w => mode === "tokens" ? w.tokens : mode === "commits" ? w.commits : w.spend);
          const maxV = Math.max(...vals, 1);
          const bw = Math.max(4, pw / Math.max(1, data.length) - 3);
          let s = "";
          [0, 0.5, 1].forEach(f => {
            const y = mt + ph - f * ph;
            const lbl = mode === "tokens" ? fmtB(f * maxV) : mode === "spend" ? fmtUsd(f * maxV) : fmtInt(f * maxV);
            s += `<line x1="${ml}" y1="${y}" x2="${Ww - mr}" y2="${y}" stroke="rgba(243,238,227,0.1)"/>`;
            s += `<text x="${ml - 7}" y="${y + 4}" text-anchor="end" fill="#C2BCD3" font-size="10.5" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">${esc(lbl)}</text>`;
          });
          data.forEach((w, i) => {
            const v = vals[i];
            const h = v > 0 ? Math.max(3, (v / maxV) * ph) : 2;
            const x = ml + i * (pw / data.length) + 1.5;
            const y = mt + ph - h;
            const q = Math.min(3, Math.floor((i / Math.max(1, data.length)) * 4));
            const col = mode === "spend" ? "#FFC933" : mode === "commits" ? "#22E5FF" : PALETTE[q];
            s += `<rect class="wbar" data-wi="${i}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" rx="3" fill="${col}" opacity="${v > 0 ? "0.92" : "0.22"}" style="cursor:pointer;"/>`;
            const step = Math.max(1, Math.floor(data.length / 8));
            if (i % step === 0 || i === data.length - 1) {
              const tag = w.start ? w.start.slice(2, 7) : w.week;
              s += `<text x="${(x + bw / 2).toFixed(1)}" y="${Hh - 7}" text-anchor="middle" fill="#C2BCD3" font-size="10" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">${esc(tag)}</text>`;
            }
          });
          svg.innerHTML = s;
          svg.querySelectorAll(".wbar").forEach(el => {
            el.onmousemove = ev => {
              const w = D.weekly[+el.dataset.wi];
              const span = w.start && w.end ? ` (${w.start.slice(5)} → ${w.end.slice(5)})` : "";
              showTip(ev, `<strong>${esc(w.week)}${esc(span)}</strong><br>Gross tokens: <strong>${fmtB(w.tokens)}</strong>${w.fresh_io ? `<br>Fresh I/O: <strong>${fmtB(w.fresh_io)}</strong>` : ""}<br>Commits: <strong>${fmtInt(w.commits)}</strong>${w.repos ? ` (${w.repos} repos)` : ""}${w.spend > 0 ? `<br>Cash: <strong>${fmtUsd(w.spend)}</strong>` : ""}`);
            };
            el.onmouseleave = hideTip;
          });
        };
        renderWave();
        const tog = document.getElementById("waveToggle");
        if (tog) {
          tog.querySelectorAll("button").forEach(btn => {
            btn.onclick = () => {
              tog.querySelectorAll("button").forEach(b => b.classList.remove("active"));
              btn.classList.add("active");
              mode = btn.dataset.wave;
              renderWave();
            };
          });
        }
      }
    });
  }

  // 5. MULTI-AGENT ROSTER + SOURCE COVERAGE WINDOWS + LABELED ANCHORS
  if (D.agents.length > 0 || D.source_windows.length > 0 || D.anchors.length > 0) {
    SLIDE_DEFS.push({
      id: "agents",
      receipt: () => ({
        source: `${D.source_windows.length} detected source window(s)${D.anchors.length ? ` + ${D.anchors.length} labeled anchor(s)` : ""}`,
        win: D.period_str,
        method: "Local logs, upstream exports, & vendor anchors never silently merged"
      }),
      build() {
        const sumTok = Math.max(1, D.agents.reduce((s, a) => s + a.tokens, 0));
        const stackHtml = D.agents.filter(a => a.tokens > 0).map((a, idx) => {
          const col = Object.prototype.hasOwnProperty.call(AGENT_COLORS, a.agent) ? AGENT_COLORS[a.agent] : PALETTE[idx % PALETTE.length];
          return `<div class="stack-seg" style="width:${(a.tokens / sumTok * 100).toFixed(2)}%;background:${col};" title="${esc(a.display_name)}: ${fmtB(a.tokens)}"></div>`;
        }).join("");
        const maxTok = Math.max(...D.agents.map(a => a.tokens), 1);
        const cards = D.agents.slice(0, 8).map((a, idx) => {
          const col = Object.prototype.hasOwnProperty.call(AGENT_COLORS, a.agent) ? AGENT_COLORS[a.agent] : PALETTE[idx % PALETTE.length];
          const share = (a.tokens / sumTok * 100).toFixed(1);
          const stabBadge = a.stability === "experimental"
            ? `<span class="badge badge-amber" style="padding:1px 6px;font-size:9px;">EXP</span>`
            : `<span class="badge badge-emerald" style="padding:1px 6px;font-size:9px;">SUPPORTED</span>`;
          const srcTag = a.source_type === "upstream" ? ` · upstream` : "";
          return `
            <div class="rank-row" style="border-left:3px solid ${col};">
              <div class="rank-num" style="color:${col};">${String(idx + 1).padStart(2, "0")}</div>
              <div>
                <div class="rank-name" style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">${esc(a.display_name)} ${stabBadge}</div>
                <div class="rank-sub">${fmtInt(a.sessions)} sess${a.fresh_io > 0 ? ` · Fresh ${fmtB(a.fresh_io)}` : ""}${a.cache_pct > 0 ? ` · ${a.cache_pct.toFixed(0)}% cache` : ""}${esc(srcTag)}</div>
                <div class="bar-bg"><div class="bar-fill" style="width:${Math.max(4, Math.round(a.tokens / maxTok * 100))}%;background:${col};"></div></div>
              </div>
              <div class="rank-val">${fmtB(a.tokens)}<div class="rank-sub">${share}%</div></div>
            </div>
          `;
        }).join("");

        const covRows = D.source_windows.slice(0, 10).map(sw => {
          const spanTxt = sw.first_day && sw.last_day ? `${sw.first_day} → ${sw.last_day}` : "—";
          const note = sw.retention_note ? `<div style="color:var(--amber);font-size:10.5px;margin-top:2px;">⚠ ${esc(sw.retention_note)}</div>` : "";
          return `
            <tr>
              <td><strong>${esc(sw.display_name || sw.agent)}</strong>${note}</td>
              <td class="mono">${esc(sw.source_type || "local")} · ${esc(sw.stability || "supported")}</td>
              <td class="mono">${esc(spanTxt)}</td>
              <td class="mono" style="text-align:right;">${fmtInt(sw.span_days || 0)}d (${num(sw.coverage_pct, 0).toFixed(0)}%)</td>
            </tr>
          `;
        }).join("");

        const anchorsHtml = D.anchors.length ? `
          <div class="card" style="margin-top:11px;border-color:rgba(255,201,51,0.48);background:rgba(255,201,51,0.06);">
            <div class="card-k" style="color:var(--amber);">Labeled Vendor Anchors (Stored Separately — Not Mixed Into Local Daily Sums)</div>
            <div class="chip-row">
              ${D.anchors.map(an => `
                <span class="chip mono" style="border-color:rgba(255,201,51,0.45);">
                  <strong style="color:var(--amber);">${esc(an.label || an.agent)}</strong>
                  <span>${fmtB(firstNum(an, ["total_tokens", "tokens"], 0))}</span>
                  ${an.as_of ? `<span style="color:var(--muted);">as of ${esc(an.as_of)}</span>` : ""}
                </span>
              `).join("")}
            </div>
          </div>
        ` : "";

        return `
          <div class="eyebrow">05 · MULTI-AGENT ROSTER &amp; SOURCE COVERAGE WINDOWS</div>
          <div class="slide-title">Your Fleet &amp; What Disk Actually Saw.</div>
          <div class="card" style="margin-bottom:12px;">
            <div class="card-k">Detected Source Share (${D.agents.length} Active Sources)</div>
            <div class="stack-bar" style="margin-top:7px;">${stackHtml}</div>
          </div>
          <div class="grid-2" style="align-items:start;">
            <div class="rank-list">${cards}</div>
            <div>
              <div class="card" style="padding:14px 16px;">
                <div class="card-k">Source Coverage Windows (Actual Observed Span)</div>
                <div style="overflow-x:auto;">
                  <table class="cov-table">
                    <thead><tr><th>Source</th><th>Type</th><th>Observed Span</th><th style="text-align:right;">Coverage</th></tr></thead>
                    <tbody>${covRows || '<tr><td colspan="4" style="color:var(--muted);">No local windows recorded.</td></tr>'}</tbody>
                  </table>
                </div>
              </div>
              ${anchorsHtml}
            </div>
          </div>
        `;
      }
    });
  }

  // 6. MODEL LEADERBOARD
  if (D.models.length > 0) {
    SLIDE_DEFS.push({
      id: "models",
      receipt: () => ({
        source: "Per-model token rollups across detected adapters",
        win: D.period_str,
        method: "Ranked by gross volume; fresh output & reasoning displayed separately"
      }),
      build() {
        const top = D.models.slice(0, 7);
        const maxM = Math.max(...top.map(m => m.tokens), 1);
        const totM = Math.max(1, D.models.reduce((s, m) => s + m.tokens, 0));
        const totReason = D.models.reduce((s, m) => s + m.reasoning, 0);
        const totOut = D.models.reduce((s, m) => s + m.output, 0);
        const rows = top.map((m, i) => {
          const col = PALETTE[i % PALETTE.length];
          return `
            <div class="rank-row">
              <div class="rank-num" style="color:${col};">0${i + 1}</div>
              <div>
                <div class="rank-name">${esc(m.name)}</div>
                <div class="rank-sub">${m.fresh_io > 0 ? "Fresh " + fmtB(m.fresh_io) + " · " : ""}${fmtB(m.output)} out${m.reasoning > 0 ? ` · ${fmtB(m.reasoning)} reas` : ""}${m.cache_pct > 0 ? ` · ${m.cache_pct.toFixed(1)}% cache` : ""}</div>
                <div class="bar-bg"><div class="bar-fill" style="width:${Math.max(3, Math.round(m.tokens / maxM * 100))}%;background:${col};"></div></div>
              </div>
              <div class="rank-val">${fmtB(m.tokens)}<div class="rank-sub">${(m.tokens / totM * 100).toFixed(1)}%</div></div>
            </div>
          `;
        }).join("");
        return `
          <div class="eyebrow">06 · MODEL LEADERBOARD · ${D.models.length} MODELS</div>
          <div class="slide-title">${esc(top[0].name)} Took #1.</div>
          <div class="grid-2" style="align-items:start;">
            <div class="rank-list">${rows}</div>
            <div style="display:flex;flex-direction:column;gap:11px;">
              <div class="card">
                <div class="card-k">Top Model Concentration</div>
                <div class="card-v" style="color:var(--coral);">${(top[0].tokens / totM * 100).toFixed(1)}%</div>
                <div class="card-s">Handled by #1 model · Top 3 account for <strong>${(top.slice(0, 3).reduce((s, m) => s + m.tokens, 0) / totM * 100).toFixed(1)}%</strong>.</div>
              </div>
              <div class="card">
                <div class="card-k">Reasoning &amp; Output Split</div>
                <div class="card-v" style="color:var(--violet);">${fmtB(totOut)} <span style="font-size:15px;color:var(--muted);">out</span></div>
                <div class="card-s">${totReason > 0 ? `+ <strong>${fmtB(totReason)}</strong> dedicated reasoning tokens (${(totReason / Math.max(1, totOut + totReason) * 100).toFixed(1)}% of generation)` : "Freshly generated output tokens across leaderboard models."}</div>
              </div>
              <div class="card">
                <div class="card-k">Cache Reuse Leaders</div>
                <div style="display:flex;flex-direction:column;gap:7px;margin-top:7px;">
                  ${[...top].sort((a, b) => b.cache_pct - a.cache_pct).slice(0, 4).map(m => `
                    <div style="display:flex;justify-content:space-between;font-size:12.5px;">
                      <span>${esc(m.name)}</span>
                      <span class="mono" style="color:var(--lime);font-weight:700;">${m.cache_pct.toFixed(1)}%</span>
                    </div>
                  `).join("")}
                </div>
              </div>
            </div>
          </div>
        `;
      }
    });
  }

  // 7. CHRONOTYPE & 24-HOUR POLAR CLOCK
  const hasClock = D.hourly.some(x => x.tokens > 0 || x.commits > 0 || x.sessions > 0);
  if (hasClock || hasObjectContent(D.harness_dna.chronotype)) {
    SLIDE_DEFS.push({
      id: "chronotype",
      receipt: () => ({
        source: "Local event timestamps + git commit hours",
        win: D.period_str,
        method: "24h local-clock histogram + session wall-time percentiles"
      }),
      build() {
        const chron = D.harness_dna.chronotype || {};
        const sess = D.harness_dna.sessions || D.harness_dna.session_shape || {};
        let peakH = firstNum(chron, ["peak_hour"], -1);
        if (peakH < 0) {
          let best = -1, bestVal = -1;
          D.hourly.forEach(x => {
            const v = x.tokens > 0 ? x.tokens : (x.commits > 0 ? x.commits : x.sessions);
            if (v > bestVal) { bestVal = v; best = x.hour; }
          });
          peakH = Math.max(0, best);
        }
        const totMetric = Math.max(1, D.hourly.reduce((s, x) => s + (x.tokens || x.commits || x.sessions), 0));
        const nightMetric = D.hourly.slice(0, 6).reduce((s, x) => s + (x.tokens || x.commits || x.sessions), 0);
        const tb = chron.time_blocks || {};
        const nightPct = firstNum(chron, ["overnight_pct", "overnight_share_pct"], tb.overnight !== undefined ? pctVal(tb.overnight) : (nightMetric / totMetric) * 100);
        const cLabel = String(chron.label || chron.chronotype || chron.archetype || (peakH >= 20 || peakH <= 2 ? "Night Owl" : peakH <= 11 ? "Early Bird" : "Daytime Sprinter"));
        const medSec = firstNum(sess, ["median_duration_sec", "median_sec"], firstNum(chron, ["median_session_sec"], 0));
        const p90Sec = firstNum(sess, ["p90_duration_sec", "p90_sec"], firstNum(chron, ["p90_session_sec"], 0));
        const maxSec = firstNum(sess, ["max_duration_sec", "longest_session_sec", "max_sec"], firstNum(chron, ["longest_session_sec"], 0));
        return `
          <div class="eyebrow">07 · CHRONOTYPE &amp; 24-HOUR POLAR CLOCK</div>
          <div class="slide-title">${esc(cLabel)}.</div>
          <p class="lead">Peak building hour hits at <strong>${String(Math.round(peakH)).padStart(2, "0")}:00</strong>, with overnight runs (00:00–05:59) carrying <strong>${nightPct.toFixed(1)}%</strong> of activity.</p>
          <div class="grid-2" style="align-items:center;">
            <div class="card" style="display:flex;flex-direction:column;align-items:center;padding:15px;">
              <svg id="clockSvg" width="310" height="310" viewBox="0 0 320 320"></svg>
              <div class="mono" style="font-size:11px;color:var(--muted);margin-top:6px;">
                <span style="color:#22E5FF;">●</span> Tokens / Activity &nbsp;·&nbsp; <span style="color:#FFC933;">●</span> Commits
              </div>
            </div>
            <div style="display:flex;flex-direction:column;gap:11px;">
              <div class="grid-2" style="gap:10px;">
                <div class="card"><div class="card-k">Peak Hour</div><div class="card-v" style="color:var(--cyan);">${String(Math.round(peakH)).padStart(2, "0")}:00</div><div class="card-s">Highest intensity local hour</div></div>
                <div class="card"><div class="card-k">Overnight Share</div><div class="card-v" style="color:var(--amber);">${nightPct.toFixed(1)}%</div><div class="card-s">Activity from 00:00 to 05:59</div></div>
              </div>
              <div class="card">
                <div class="card-k">Session Duration Profile</div>
                <div class="grid-3" style="margin-top:9px;gap:10px;">
                  <div><div class="card-k">Median</div><div class="mono" style="font-size:19px;font-weight:800;">${medSec > 0 ? fmtDur(medSec) : "—"}</div></div>
                  <div><div class="card-k">P90</div><div class="mono" style="font-size:19px;font-weight:800;color:var(--cyan);">${p90Sec > 0 ? fmtDur(p90Sec) : "—"}</div></div>
                  <div><div class="card-k">Longest</div><div class="mono" style="font-size:19px;font-weight:800;color:var(--lime);">${maxSec > 0 ? fmtDur(maxSec) : "—"}</div></div>
                </div>
              </div>
            </div>
          </div>
        `;
      },
      mount() {
        const svg = document.getElementById("clockSvg");
        if (!svg) return;
        const cx = 160, cy = 160, rIn = 46, rOut = 132;
        const maxT = Math.max(...D.hourly.map(x => x.tokens || x.sessions || x.commits), 1);
        const maxC = Math.max(...D.hourly.map(x => x.commits), 1);
        const hasCom = D.hourly.some(x => x.commits > 0);
        let s = `<circle cx="${cx}" cy="${cy}" r="${rIn}" fill="rgba(243,238,227,0.03)" stroke="rgba(243,238,227,0.14)"/>`;
        s += `<circle cx="${cx}" cy="${cy}" r="${(rIn + rOut) / 2}" fill="none" stroke="rgba(243,238,227,0.07)" stroke-dasharray="3 3"/>`;
        s += `<circle cx="${cx}" cy="${cy}" r="${rOut}" fill="none" stroke="rgba(243,238,227,0.12)"/>`;
        D.hourly.forEach(x => {
          const h = x.hour;
          const a0 = (h / 24) * Math.PI * 2 - Math.PI / 2;
          const a1 = ((h + 0.82) / 24) * Math.PI * 2 - Math.PI / 2;
          const v = x.tokens || x.sessions || x.commits;
          const rV = rIn + (v / maxT) * (rOut - rIn);
          const x1 = cx + Math.cos(a0) * rIn, y1 = cy + Math.sin(a0) * rIn;
          const x2 = cx + Math.cos(a0) * rV, y2 = cy + Math.sin(a0) * rV;
          const x3 = cx + Math.cos(a1) * rV, y3 = cy + Math.sin(a1) * rV;
          const x4 = cx + Math.cos(a1) * rIn, y4 = cy + Math.sin(a1) * rIn;
          const isTrough = h >= 4 && h <= 7;
          const col = isTrough ? "rgba(243,238,227,0.24)" : "#22E5FF";
          s += `<path class="clk" data-h="${h}" d="M${x1.toFixed(1)},${y1.toFixed(1)} L${x2.toFixed(1)},${y2.toFixed(1)} L${x3.toFixed(1)},${y3.toFixed(1)} L${x4.toFixed(1)},${y4.toFixed(1)} Z" fill="${col}" opacity="0.86" style="cursor:pointer;"/>`;
          const aMid = (a0 + a1) / 2;
          if (hasCom) {
            const rC = rIn + (x.commits / maxC) * (rOut - rIn);
            s += `<circle cx="${(cx + Math.cos(aMid) * rC).toFixed(1)}" cy="${(cy + Math.sin(aMid) * rC).toFixed(1)}" r="3.1" fill="#FFC933"/>`;
          }
          if (h % 3 === 0) {
            const lx = cx + Math.cos(aMid) * (rOut + 16);
            const ly = cy + Math.sin(aMid) * (rOut + 16) + 3.5;
            s += `<text x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" text-anchor="middle" fill="#C2BCD3" font-size="10" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">${String(h).padStart(2, "0")}</text>`;
          }
        });
        s += `<text x="${cx}" y="${cy - 3}" text-anchor="middle" fill="#F3EEE3" font-size="13" font-weight="800">24H</text>`;
        s += `<text x="${cx}" y="${cy + 12}" text-anchor="middle" fill="#C2BCD3" font-size="9.5" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">LOCAL</text>`;
        svg.innerHTML = s;
        svg.querySelectorAll(".clk").forEach(el => {
          el.onmousemove = ev => {
            const x = D.hourly[+el.dataset.h];
            const hr = String(x.hour).padStart(2, "0");
            showTip(ev, `<strong>${hr}:00 – ${hr}:59</strong><br>Tokens: <strong>${fmtB(x.tokens)}</strong>${x.commits ? `<br>Commits: <strong>${fmtInt(x.commits)}</strong>` : ""}${x.sessions ? `<br>Sessions: <strong>${fmtInt(x.sessions)}</strong>` : ""}`);
          };
          el.onmouseleave = hideTip;
        });
      }
    });
  }

  // 8. REAL CASH SPEND & UNIT ECONOMICS (ZERO LIST-PRICE HYPE IN PUBLIC MODE!)
  if (spCash > 0) {
    SLIDE_DEFS.push({
      id: "spend",
      receipt: () => ({
        source: "Opt-in real cash ledger joined to git & token totals",
        win: D.period_str,
        method: D.is_public
          ? "Aggregate real cash only; zero list-price hype & zero line items"
          : "Real cash paid divided by commits, net LOC, and fresh I/O"
      }),
      build() {
        const perCommit = firstNum(D.spend, ["usd_per_commit", "cost_per_commit"], D.totals.commits > 0 ? spCash / D.totals.commits : 0);
        const per1kLoc = firstNum(D.spend, ["usd_per_1k_net_loc", "cost_per_1k_net_loc"], netLocVal > 0 ? spCash / (netLocVal / 1000.0) : 0);
        const per1MFresh = firstNum(D.spend, ["usd_per_1m_fresh_io"], D.tokens.fresh_io > 0 ? spCash / (D.tokens.fresh_io / 1e6) : 0);
        const dropPct = firstNum(D.spend, ["run_rate_drop_pct", "peak_vs_current_drop_pct", "peak_to_current_drop_pct"], 0);
        const curRate = firstNum(D.spend, ["current_monthly_run_rate_usd", "active_run_rate_usd"], 0);
        const vendors = (!D.is_public && Array.isArray(D.spend.by_vendor)) ? D.spend.by_vendor : [];
        const vHtml = vendors.slice(0, 5).map(v => {
          const nm = v.vendor || v.name || "Vendor";
          const amt = firstNum(v, ["amount_usd", "usd", "total_usd", "spend_usd"], 0);
          return `<div style="display:flex;justify-content:space-between;font-size:13px;padding:5px 0;border-bottom:1px solid rgba(243,238,227,0.08);"><span>${esc(nm)}</span><span class="mono" style="font-weight:700;color:var(--amber);">${fmtUsd(amt)}</span></div>`;
        }).join("");
        const privFootnote = (!D.is_public && spList > 0)
          ? `<div class="card-s" style="margin-top:8px;font-size:11px;color:var(--dim);">Private reference footnote (non-cash): public API list-price table estimate = ${fmtUsd(spList)}.</div>`
          : "";
        return `
          <div class="eyebrow">08 · REAL CASH PAID &amp; UNIT ECONOMICS</div>
          <div class="slide-title">${fmtUsd(spCash)} Real Cash Paid.</div>
          <p class="lead">Measured directly against shipped engineering output — <strong>${perCommit > 0 ? "$" + perCommit.toFixed(2) + " per commit" : "opt-in cash totals"}</strong>${per1kLoc > 0 ? ` and <strong>$${per1kLoc.toFixed(3)} per 1K net LOC</strong>` : ""}.</p>
          <div class="grid-4" style="margin-bottom:13px;">
            <div class="card"><div class="card-k">Real Cash Paid</div><div class="card-v" style="color:var(--amber);">${fmtUsd(spCash)}</div><div class="card-s">Opt-in cash spend total</div></div>
            <div class="card"><div class="card-k">$ / Commit</div><div class="card-v" style="color:var(--lime);">${perCommit > 0 ? "$" + perCommit.toFixed(2) : "—"}</div><div class="card-s">${D.totals.commits > 0 ? fmtInt(D.totals.commits) + " commits shipped" : "Connect --repos to compute"}</div></div>
            <div class="card"><div class="card-k">$ / 1K Net LOC</div><div class="card-v" style="color:var(--cyan);">${per1kLoc > 0 ? "$" + per1kLoc.toFixed(3) : "—"}</div><div class="card-s">${per1MFresh > 0 ? "$" + per1MFresh.toFixed(3) + " / 1M fresh I/O" : "Tool-agnostic cost metric"}</div></div>
            <div class="card"><div class="card-k">Active Run-Rate</div><div class="card-v" style="color:var(--emerald);">${curRate > 0 ? fmtUsd(curRate) + "/m" : (dropPct !== 0 ? (dropPct > 0 ? "-" : "+") + Math.abs(dropPct).toFixed(0) + "%" : "—")}</div><div class="card-s">${dropPct > 0 ? "-" + dropPct.toFixed(1) + "% vs peak month" : "Latest monthly cash pace"}</div></div>
          </div>
          <div class="${vHtml ? "grid-2" : ""}">
            <div class="card">
              <div class="card-k" style="margin-bottom:8px;">Monthly Cash Curve (Aggregate Totals)</div>
              <svg id="spendMonthlySvg" width="100%" height="120" viewBox="0 0 540 120"></svg>
              ${privFootnote}
            </div>
            ${vHtml ? `<div class="card"><div class="card-k" style="margin-bottom:8px;">Private Vendor Summary</div>${vHtml}</div>` : ""}
          </div>
        `;
      },
      mount() {
        const svg = document.getElementById("spendMonthlySvg");
        const monthly = Array.isArray(D.spend.monthly) ? D.spend.monthly : (Array.isArray(D.spend.monthly_curve) ? D.spend.monthly_curve : []);
        if (!svg || !monthly.length) return;
        const vals = monthly.map(m => firstNum(m, ["total_usd", "ai_usd", "cash_usd", "amount_usd", "spend_usd", "usd"], 0));
        const maxV = Math.max(...vals, 1);
        const bw = Math.max(12, 496 / monthly.length - 6);
        let s = "";
        monthly.forEach((m, i) => {
          const v = vals[i];
          const h = Math.max(3, (v / maxV) * 86);
          const x = 20 + i * (500 / monthly.length);
          const y = 96 - h;
          const mo = String(m.month || m.label || ("M" + (i + 1))).slice(-5);
          s += `<rect class="mbar" data-mi="${i}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" rx="3" fill="#FFC933" opacity="0.9" style="cursor:pointer;"/>`;
          s += `<text x="${(x + bw / 2).toFixed(1)}" y="112" text-anchor="middle" fill="#C2BCD3" font-size="9.5" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">${esc(mo)}</text>`;
        });
        svg.innerHTML = s;
        svg.querySelectorAll(".mbar").forEach(el => {
          el.onmousemove = ev => {
            const m = monthly[+el.dataset.mi];
            showTip(ev, `<strong>${esc(m.month || m.label)}</strong><br>Real cash: <strong>${fmtUsd(firstNum(m, ["total_usd", "ai_usd", "cash_usd", "amount_usd", "spend_usd", "usd"], 0))}</strong>`);
          };
          el.onmouseleave = hideTip;
        });
      }
    });
  }

  // 9. WORK CATEGORIES & INFLECTION
  const catList = Array.isArray(D.categories.breakdown) ? D.categories.breakdown
    : Array.isArray(D.categories.totals) ? D.categories.totals
    : Array.isArray(D.categories.categories) ? D.categories.categories : [];
  const catMonthly = Array.isArray(D.categories.monthly) ? D.categories.monthly : [];
  if (catList.length > 0 || catMonthly.length > 0) {
    SLIDE_DEFS.push({
      id: "categories",
      receipt: () => ({
        source: "Rule-classified git commits + proportional token allocation",
        win: D.period_str,
        method: "Monthly share stack + #1 category flip detection"
      }),
      build() {
        const sorted = [...catList].sort((a, b) => firstNum(b, ["share", "share_pct", "commit_share", "token_share", "commits", "tokens"], 0) - firstNum(a, ["share", "share_pct", "commit_share", "token_share", "commits", "tokens"], 0));
        const totScore = Math.max(1, sorted.reduce((s, c) => s + firstNum(c, ["tokens", "commits", "share_pct", "share", "commit_share"], 0), 0));
        const infl = D.categories.primary_inflection || D.categories.inflection || {};
        const rows = sorted.slice(0, 6).map((c, i) => {
          const col = PALETTE[i % PALETTE.length];
          const nm = c.category || c.name || "Category";
          const share = firstNum(c, ["share_pct", "share", "commit_share", "token_share"], -1);
          const spct = share >= 0 ? pctVal(share) : (firstNum(c, ["tokens", "commits"], 0) / totScore * 100);
          const com = firstNum(c, ["commits"], 0);
          const tok = firstNum(c, ["tokens", "total_tokens"], 0);
          return `
            <div class="rank-row">
              <div class="rank-num" style="color:${col};">0${i + 1}</div>
              <div>
                <div class="rank-name">${esc(nm)}</div>
                <div class="rank-sub">${com ? fmtInt(com) + " commits" : ""}${tok ? (com ? " · " : "") + fmtB(tok) + " tok" : ""}</div>
                <div class="bar-bg"><div class="bar-fill" style="width:${Math.max(4, Math.round(spct))}%;background:${col};"></div></div>
              </div>
              <div class="rank-val">${spct.toFixed(1)}%</div>
            </div>
          `;
        }).join("");
        const leg = sorted.slice(0, 6).map((c, i) => `<span class="legend-item"><span class="legend-dot" style="background:${PALETTE[i % PALETTE.length]};"></span>${esc(c.category || c.name)}</span>`).join("");
        const inflCard = hasObjectContent(infl) ? `
          <div class="card" style="margin-top:11px;border-color:rgba(255,122,217,0.48);background:rgba(255,122,217,0.08);">
            <div class="card-k" style="color:var(--magenta);">#1 CATEGORY INFLECTION SHIFT</div>
            <div style="font-size:16.5px;font-weight:800;margin-top:4px;">${esc(infl.from_category || infl.previous_top || "Early Focus")} → <span style="color:var(--lime);">${esc(infl.to_category || infl.current_top || "Latest Focus")}</span></div>
            <div class="card-s">${esc(infl.summary || (infl.month ? `Primary category flipped in ${infl.month}.` : "Primary focus shifted across the window."))}</div>
          </div>
        ` : "";
        return `
          <div class="eyebrow">09 · WORK CATEGORIES &amp; INFLECTION</div>
          <div class="slide-title">Where Your Energy Went.</div>
          <div class="grid-2" style="align-items:start;">
            <div>
              <div class="card">
                <div class="card-k">Monthly Allocation Mix</div>
                <svg id="catStackedSvg" width="100%" height="190" viewBox="0 0 500 190" style="margin-top:6px;"></svg>
                <div class="legend">${leg}</div>
              </div>
              ${inflCard}
            </div>
            <div class="rank-list">${rows}</div>
          </div>
        `;
      },
      mount() {
        const svg = document.getElementById("catStackedSvg");
        if (!svg || !catMonthly.length) return;
        const names = catList.slice(0, 6).map(c => c.category || c.name);
        const bw = Math.max(12, 460 / catMonthly.length - 6);
        let s = "";
        catMonthly.forEach((m, i) => {
          const x = 18 + i * (464 / catMonthly.length);
          const rawShares = m.shares || m.categories || m.breakdown || {};
          const keys = names.length ? names : Object.keys(rawShares);
          const valOf = k => {
            const entry = rawShares[k];
            if (entry && typeof entry === "object") return firstNum(entry, ["share", "commits", "tokens", "spend_usd"], 0);
            return num(entry, 0);
          };
          const tot = Math.max(1e-6, keys.reduce((acc, k) => acc + valOf(k), 0));
          let y = 162;
          keys.forEach((k, ki) => {
            const v = valOf(k);
            if (v <= 0) return;
            const h = (v / tot) * 144;
            y -= h;
            s += `<rect class="cbar" data-mi="${i}" data-k="${esc(k)}" data-p="${(v / tot * 100).toFixed(1)}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1, h).toFixed(1)}" rx="2" fill="${PALETTE[ki % PALETTE.length]}" opacity="0.92" style="cursor:pointer;"/>`;
          });
          const lbl = String(m.month || m.label || ("M" + (i + 1))).slice(-5);
          s += `<text x="${(x + bw / 2).toFixed(1)}" y="182" text-anchor="middle" fill="#C2BCD3" font-size="9.5" font-family="ui-monospace,SFMono-Regular,Menlo,monospace">${esc(lbl)}</text>`;
        });
        svg.innerHTML = s;
        svg.querySelectorAll(".cbar").forEach(el => {
          el.onmousemove = ev => {
            const m = catMonthly[+el.dataset.mi];
            showTip(ev, `<strong>${esc(m.month || m.label)}</strong><br>${esc(el.dataset.k)}: <strong>${el.dataset.p}%</strong>`);
          };
          el.onmouseleave = hideTip;
        });
      }
    });
  }

  // 10. CODE CHURN & LANGUAGES
  const locAdded = firstNum(D.git, ["lines_added", "total_lines_added", "added"], 0);
  const locDeleted = firstNum(D.git, ["lines_deleted", "total_lines_deleted", "deleted"], 0);
  const langsRaw = D.git.languages || D.git.top_languages || [];
  const langs = Array.isArray(langsRaw)
    ? langsRaw.map(l => ({ name: String(l.language || l.name || "Other"), loc: firstNum(l, ["lines", "loc", "total_lines", "bytes"], 0) }))
    : Object.entries(langsRaw).map(([k, v]) => ({ name: k, loc: num(v, 0) }));
  langs.sort((a, b) => b.loc - a.loc);
  if (locAdded > 0 || locDeleted > 0 || langs.length > 0) {
    SLIDE_DEFS.push({
      id: "churn",
      receipt: () => ({
        source: `git log --numstat across ${D.totals.repos} repo(s)`,
        win: D.period_str,
        method: "Deduplicated by (canonical_repo, sha); churn = deleted / added"
      }),
      build() {
        const churn = firstNum(D.git, ["churn_ratio"], locAdded > 0 ? locDeleted / locAdded : 0);
        const split = D.git.work_split || D.git.code_split || D.git.content_split || {
          code: firstNum(D.git, ["code_share", "code_lines"], 0),
          tests: firstNum(D.git, ["test_share", "test_lines"], 0),
          docs: firstNum(D.git, ["docs_share", "docs_lines"], 0),
          config: firstNum(D.git, ["config_share", "config_lines"], 0)
        };
        const splitItems = [
          { k: "Code", v: firstNum(split, ["code_lines", "code_share", "code"], 0), col: "#C8FF2E" },
          { k: "Tests", v: firstNum(split, ["test_lines", "test_share", "tests", "test"], 0), col: "#22E5FF" },
          { k: "Docs", v: firstNum(split, ["docs_lines", "docs_share", "docs"], 0), col: "#B983FF" },
          { k: "Config", v: firstNum(split, ["config_lines", "config_share", "config"], 0), col: "#FFC933" }
        ].filter(x => x.v > 0);
        const splitTot = Math.max(1e-6, splitItems.reduce((s, x) => s + x.v, 0));

        const totLang = Math.max(1, langs.reduce((s, l) => s + l.loc, 0));
        const maxLang = Math.max(...langs.map(l => l.loc), 1);
        const langRows = langs.slice(0, 6).map((l, i) => {
          const col = PALETTE[i % PALETTE.length];
          return `
            <div style="margin-bottom:8px;">
              <div style="display:flex;justify-content:space-between;font-size:13px;">
                <span style="font-weight:700;">${esc(l.name)}</span>
                <span class="mono" style="color:var(--muted);">${fmtInt(l.loc)} lines (${(l.loc / totLang * 100).toFixed(1)}%)</span>
              </div>
              <div class="bar-bg"><div class="bar-fill" style="width:${Math.max(3, Math.round(l.loc / maxLang * 100))}%;background:${col};"></div></div>
            </div>
          `;
        }).join("");

        const hist = D.git.commit_size_histogram || D.git.size_histogram || {};
        const histOrder = ["micro", "small", "medium", "large", "mega"];
        const histEntries = histOrder.filter(k => hist[k] !== undefined).map(k => ({
          k,
          v: (hist[k] && typeof hist[k] === "object") ? firstNum(hist[k], ["count", "commits"], 0) : num(hist[k], 0)
        }));
        const maxH = Math.max(...histEntries.map(x => x.v), 1);
        const histHtml = histEntries.map(x => `
          <div style="display:flex;flex-direction:column;align-items:center;gap:4px;flex:1;">
            <span class="mono" style="font-size:10.5px;color:var(--muted);">${fmtInt(x.v)}</span>
            <div style="width:100%;height:54px;display:flex;align-items:flex-end;background:rgba(243,238,227,0.06);border-radius:8px;overflow:hidden;">
              <div style="width:100%;height:${Math.max(6, Math.round(x.v / maxH * 100))}%;background:var(--cyan);border-radius:6px 6px 0 0;"></div>
            </div>
            <span class="mono" style="font-size:10px;text-transform:uppercase;color:var(--muted);">${esc(x.k)}</span>
          </div>
        `).join("");

        return `
          <div class="eyebrow">10 · CODE CHURN, LANGUAGES &amp; SHAPE</div>
          <div class="slide-title">${netLocVal >= 0 ? "+" : ""}${fmtInt(netLocVal)} Net Lines.</div>
          <div class="grid-4" style="margin-bottom:13px;">
            <div class="card"><div class="card-k">Lines Added</div><div class="card-v" style="color:var(--emerald);">+${fmtInt(locAdded)}</div><div class="card-s">Gross insertions</div></div>
            <div class="card"><div class="card-k">Lines Deleted</div><div class="card-v" style="color:var(--coral);">-${fmtInt(locDeleted)}</div><div class="card-s">Refactors &amp; cleanup</div></div>
            <div class="card"><div class="card-k">Churn Ratio</div><div class="card-v" style="color:var(--cyan);">${(churn * 100).toFixed(1)}%</div><div class="card-s">Deleted / added ratio</div></div>
            <div class="card"><div class="card-k">Top Language</div><div class="card-v" style="color:var(--lime);">${esc(langs[0] ? langs[0].name : "—")}</div><div class="card-s">${langs[0] ? (langs[0].loc / totLang * 100).toFixed(1) + "% of LOC" : ""}</div></div>
          </div>
          <div class="grid-2" style="align-items:start;">
            <div class="card">
              <div class="card-k" style="margin-bottom:9px;">Top Languages by Lines Changed</div>
              ${langRows || '<div class="card-s">No language breakdown recorded.</div>'}
            </div>
            <div style="display:flex;flex-direction:column;gap:11px;">
              ${splitItems.length ? `
                <div class="card">
                  <div class="card-k">Code vs Test vs Docs Split</div>
                  <div class="stack-bar" style="margin-top:9px;">
                    ${splitItems.map(x => `<div class="stack-seg" style="width:${(x.v / splitTot * 100).toFixed(1)}%;background:${x.col};"></div>`).join("")}
                  </div>
                  <div class="legend">${splitItems.map(x => `<span class="legend-item"><span class="legend-dot" style="background:${x.col};"></span>${x.k}: <strong style="color:var(--text);">${(x.v / splitTot * 100).toFixed(1)}%</strong></span>`).join("")}</div>
                </div>
              ` : ""}
              ${histEntries.length ? `
                <div class="card">
                  <div class="card-k" style="margin-bottom:9px;">Commit Size Histogram</div>
                  <div style="display:flex;gap:8px;align-items:flex-end;">${histHtml}</div>
                </div>
              ` : ""}
            </div>
          </div>
        `;
      }
    });
  }

  // 11. TOP REPOS & LIFESPAN
  const topRepos = Array.isArray(D.git.top_repos) ? D.git.top_repos : (Array.isArray(D.git.repos) ? D.git.repos : []);
  if (topRepos.length > 0) {
    SLIDE_DEFS.push({
      id: "repos",
      receipt: () => ({
        source: `Local git histories (${D.totals.repos} repos)`,
        win: D.period_str,
        method: D.is_public ? "Sustained (>=3 active wks) vs Burst; public aliases applied" : "Sustained (>=3 active wks) vs Burst lifecycle"
      }),
      build() {
        const sorted = [...topRepos].sort((a, b) => firstNum(b, ["commits", "commit_count"], 0) - firstNum(a, ["commits", "commit_count"], 0));
        const maxCom = Math.max(...sorted.map(r => firstNum(r, ["commits", "commit_count"], 0)), 1);
        const sustained = firstNum(D.git, ["sustained_repo_count"], sorted.filter(r => String(r.status || r.lifecycle || "").toLowerCase() === "sustained").length);
        const burst = firstNum(D.git, ["burst_repo_count"], sorted.filter(r => String(r.status || r.lifecycle || "").toLowerCase() === "burst").length);
        const rows = sorted.slice(0, 7).map((r, i) => {
          const com = firstNum(r, ["commits", "commit_count"], 0);
          const days = firstNum(r, ["active_days", "days"], 0);
          const span = firstNum(r, ["lifespan_days", "span_days"], 0);
          const fDay = r.first_day || r.first_commit || "";
          const lDay = r.last_day || r.last_commit || "";
          const status = String(r.status || r.lifecycle || (span >= 30 || days >= 14 ? "sustained" : "burst")).toLowerCase();
          const stBadge = status === "sustained"
            ? `<span class="badge badge-emerald" style="padding:2px 7px;font-size:9px;">SUSTAINED</span>`
            : `<span class="badge badge-amber" style="padding:2px 7px;font-size:9px;">BURST</span>`;
          const col = PALETTE[i % PALETTE.length];
          return `
            <div class="rank-row">
              <div class="rank-num" style="color:${col};">0${i + 1}</div>
              <div>
                <div class="rank-name mono" style="display:flex;align-items:center;gap:7px;flex-wrap:wrap;">${esc(r.repo || r.name)} ${stBadge}</div>
                <div class="rank-sub">${days ? days + " active days" : ""}${span ? ` · ${span}d lifespan` : ""}${fDay && lDay ? ` · ${esc(fDay)} → ${esc(lDay)}` : ""}</div>
                <div class="bar-bg"><div class="bar-fill" style="width:${Math.max(4, Math.round(com / maxCom * 100))}%;background:${col};"></div></div>
              </div>
              <div class="rank-val">${fmtInt(com)}</div>
            </div>
          `;
        }).join("");
        return `
          <div class="eyebrow">11 · TOP REPOSITORIES &amp; LIFESPAN</div>
          <div class="slide-title">Where Your Commits Landed.</div>
          <p class="lead"><strong>${fmtInt(D.totals.commits)}</strong> commits across <strong>${fmtInt(D.totals.repos)}</strong> repositories, led by <strong class="mono">${esc(sorted[0].repo || sorted[0].name)}</strong>.</p>
          <div class="grid-2" style="align-items:start;">
            <div class="rank-list">${rows}</div>
            <div style="display:flex;flex-direction:column;gap:11px;">
              <div class="card">
                <div class="card-k">Sustained vs Burst Lifecycle</div>
                <div class="grid-2" style="margin-top:9px;gap:10px;">
                  <div><div class="card-k" style="color:var(--emerald);">Sustained</div><div class="card-v" style="color:var(--emerald);">${sustained || sorted.filter(r => firstNum(r, ["lifespan_days", "active_days"], 0) >= 14).length}</div><div class="card-s">Multi-week core repos</div></div>
                  <div><div class="card-k" style="color:var(--amber);">Burst</div><div class="card-v" style="color:var(--amber);">${burst || sorted.filter(r => firstNum(r, ["lifespan_days", "active_days"], 0) < 14).length}</div><div class="card-s">Focused sprint builds</div></div>
                </div>
              </div>
              <div class="card">
                <div class="card-k">Top-5 Concentration</div>
                <div class="card-v" style="color:var(--cyan);">${(sorted.slice(0, 5).reduce((s, r) => s + firstNum(r, ["commits", "commit_count"], 0), 0) / Math.max(1, D.totals.commits) * 100).toFixed(1)}%</div>
                <div class="card-s">Share of commits landing in your top 5 repositories.</div>
              </div>
            </div>
          </div>
        `;
      }
    });
  }

  // 12. AGENT HARNESS DNA
  const toolFamiliesRaw = D.harness_dna.tool_families || D.harness_dna.tool_mix || {};
  const toolFamilies = Array.isArray(toolFamiliesRaw)
    ? toolFamiliesRaw.map(x => ({ name: String(x.family || x.name), count: firstNum(x, ["count", "calls"], 0) }))
    : Object.entries(toolFamiliesRaw).map(([k, v]) => ({ name: k, count: num(v, 0) }));
  toolFamilies.sort((a, b) => b.count - a.count);
  const topToolsRaw = D.harness_dna.top_tools || [];
  const topTools = Array.isArray(topToolsRaw)
    ? topToolsRaw.map(x => ({ name: String(x.tool || x.name), count: firstNum(x, ["count", "calls"], 0) }))
    : Object.entries(topToolsRaw).map(([k, v]) => ({ name: k, count: num(v, 0) }));
  const subag = D.harness_dna.subagents || D.harness_dna.delegation || {};
  const retry = D.harness_dna.retry_and_errors || D.harness_dna.retries || D.harness_dna.errors || {};
  const hasToolCalls = toolFamilies.some(x => x.count > 0) || topTools.length > 0;
  if (hasToolCalls || hasObjectContent(subag)) {
    SLIDE_DEFS.push({
      id: "harness",
      receipt: () => ({
        source: "Local agent tool-use & session records",
        win: D.period_str,
        method: "7 canonical tool families + parent/child session links"
      }),
      build() {
        const totCalls = Math.max(1, toolFamilies.reduce((s, x) => s + x.count, 0));
        const stack = toolFamilies.map((x, i) => `<div class="stack-seg" style="width:${(x.count / totCalls * 100).toFixed(2)}%;background:${PALETTE[i % PALETTE.length]};" title="${esc(x.name)}: ${fmtInt(x.count)}"></div>`).join("");
        const famRows = toolFamilies.slice(0, 7).map((x, i) => {
          const col = PALETTE[i % PALETTE.length];
          return `
            <div style="margin-bottom:7px;">
              <div style="display:flex;justify-content:space-between;font-size:13px;">
                <span style="font-weight:700;">${esc(x.name)}</span>
                <span class="mono" style="color:var(--muted);">${fmtInt(x.count)} (${(x.count / totCalls * 100).toFixed(1)}%)</span>
              </div>
              <div class="bar-bg"><div class="bar-fill" style="width:${Math.max(3, Math.round(x.count / totCalls * 100))}%;background:${col};"></div></div>
            </div>
          `;
        }).join("");
        const subRatio = pctVal(firstNum(subag, ["subagent_share", "subagent_ratio", "delegation_rate"], 0));
        const maxFan = firstNum(subag, ["max_fan_out", "max_fanout", "max_children"], 0);
        const subCount = firstNum(subag, ["subagent_sessions", "delegated_sessions"], 0);
        const errRate = firstNum(retry, ["errors_per_100_tool_calls", "errors_per_100_calls", "retry_rate_per_100", "error_rate_pct"], firstNum(D.harness_dna, ["error_rate_per_100"], 0));
        const toolChips = topTools.slice(0, 12).map(t => `<span class="chip mono"><span>${esc(t.name)}</span><strong style="color:var(--lime);">${fmtInt(t.count)}</strong></span>`).join("");
        return `
          <div class="eyebrow">12 · AGENT HARNESS DNA</div>
          <div class="slide-title">How Your Agents Operate.</div>
          <p class="lead"><strong>${fmtInt(totCalls)}</strong> tool invocations grouped into canonical primitives, subagent fan-out, and error/retry rate.</p>
          <div class="card" style="margin-bottom:12px;">
            <div class="card-k">Tool-Call Mix</div>
            <div class="stack-bar" style="margin-top:7px;">${stack}</div>
          </div>
          <div class="grid-2" style="align-items:start;">
            <div class="card">
              <div class="card-k" style="margin-bottom:9px;">Canonical Tool Families</div>
              ${famRows}
            </div>
            <div style="display:flex;flex-direction:column;gap:11px;">
              <div class="grid-2" style="gap:10px;">
                <div class="card"><div class="card-k">Subagent Fan-Out</div><div class="card-v" style="color:var(--violet);">${maxFan > 0 ? fmtInt(maxFan) + "×" : (subRatio > 0 ? subRatio.toFixed(1) + "%" : "—")}</div><div class="card-s">${subCount > 0 ? fmtInt(subCount) + " subagent sess (" + subRatio.toFixed(1) + "%)" : "Delegated worker ratio"}</div></div>
                <div class="card"><div class="card-k">Error / Retry Rate</div><div class="card-v" style="color:var(--emerald);">${errRate.toFixed(2)}</div><div class="card-s">Errors per 100 tool calls</div></div>
              </div>
              ${toolChips ? `<div class="card"><div class="card-k">Top Raw Tools</div><div class="chip-row">${toolChips}</div></div>` : ""}
            </div>
          </div>
        `;
      }
    });
  }

  // 13. PROMPT VOICE & EVOLUTION (OPT-IN — STRICTLY AGGREGATE METADATA, ZERO RAW PROMPT TEXT)
  const promptCurve = Array.isArray(D.prompts.by_quarter) ? D.prompts.by_quarter
    : Array.isArray(D.prompts.evolution) ? D.prompts.evolution
    : Array.isArray(D.prompts.length_curve) ? D.prompts.length_curve : [];
  const promptTopicsRaw = D.prompts.top_topics || D.prompts.topics || D.prompts.themes || [];
  const promptTopics = Array.isArray(promptTopicsRaw)
    ? promptTopicsRaw.map(x => typeof x === "string" ? { name: x, count: 1 } : { name: String(x.topic || x.theme || x.name), count: firstNum(x, ["count", "share", "share_pct"], 1) })
    : Object.entries(promptTopicsRaw).map(([k, v]) => ({ name: k, count: num(v, 0) }));
  if (promptCurve.length > 0 || promptTopics.length > 0 || firstNum(D.prompts, ["median_chars", "median_length", "total_prompts", "prompt_count"], 0) > 0) {
    SLIDE_DEFS.push({
      id: "prompts",
      receipt: () => ({
        source: "Opt-in prompt length & coarse topic counters",
        win: D.period_str,
        method: "Metadata aggregates only — zero raw prompt text embedded"
      }),
      build() {
        const medLen = firstNum(D.prompts, ["median_chars", "median_length", "median_prompt_chars"], 0);
        const shortPct = pctVal(firstNum(D.prompts, ["short_command_share", "short_share_pct", "short_pct"], 0));
        const deepPct = pctVal(firstNum(D.prompts, ["deep_spec_share", "deep_share_pct", "long_pct"], 0));
        const midPct = Math.max(0, 100 - shortPct - deepPct);
        const totPrompts = firstNum(D.prompts, ["total_prompts", "prompt_count"], 0);
        const maxCurve = Math.max(...promptCurve.map(p => firstNum(p, ["median_chars", "median_length", "avg_chars"], 0)), 1);
        const curveHtml = promptCurve.map((p, i) => {
          const val = firstNum(p, ["median_chars", "median_length", "avg_chars"], 0);
          const lbl = p.quarter || p.period || p.label || ("P" + (i + 1));
          const col = PALETTE[i % PALETTE.length];
          return `
            <div style="display:flex;flex-direction:column;align-items:center;gap:5px;flex:1;">
              <span class="mono" style="font-size:12px;font-weight:800;color:${col};">${fmtInt(val)} ch</span>
              <div style="width:100%;height:105px;display:flex;align-items:flex-end;background:rgba(243,238,227,0.06);border-radius:10px;overflow:hidden;">
                <div style="width:100%;height:${Math.max(8, Math.round(val / maxCurve * 100))}%;background:${col};border-radius:8px 8px 0 0;"></div>
              </div>
              <span class="mono" style="font-size:11px;color:var(--muted);">${esc(lbl)}</span>
            </div>
          `;
        }).join("");
        const topicHtml = promptTopics.slice(0, 10).map((t, i) => `<span class="chip" style="border-color:${PALETTE[i % PALETTE.length]}66;"><span class="legend-dot" style="background:${PALETTE[i % PALETTE.length]};"></span><strong>${esc(t.name)}</strong>${t.count > 1 ? `<span class="mono" style="color:var(--muted);">${fmtInt(t.count)}</span>` : ""}</span>`).join("");
        return `
          <div class="eyebrow">13 · PROMPT VOICE &amp; EVOLUTION · OPT-IN METADATA</div>
          <div class="slide-title">How You Direct Agents.</div>
          <p class="lead">Strictly aggregate character lengths and coarse topic counts — <strong>zero raw prompt text</strong> is ever stored in this deck.</p>
          <div class="grid-3" style="margin-bottom:13px;">
            <div class="card"><div class="card-k">Median Length</div><div class="card-v" style="color:var(--amber);">${medLen > 0 ? fmtInt(medLen) + " ch" : "—"}</div><div class="card-s">${totPrompts > 0 ? fmtInt(totPrompts) + " prompts analyzed" : "Characters per turn"}</div></div>
            <div class="card"><div class="card-k">Short Commands</div><div class="card-v" style="color:var(--cyan);">${shortPct.toFixed(0)}%</div><div class="card-s">Fast iterative steering turns</div></div>
            <div class="card"><div class="card-k">Deep Specs</div><div class="card-v" style="color:var(--magenta);">${deepPct.toFixed(0)}%</div><div class="card-s">Structured multi-part briefings</div></div>
          </div>
          <div class="grid-2" style="align-items:start;">
            <div class="card">
              <div class="card-k" style="margin-bottom:9px;">Median Prompt Length by Period</div>
              ${curveHtml ? `<div style="display:flex;gap:12px;align-items:flex-end;">${curveHtml}</div>` : '<div class="card-s">Length distribution across window.</div>'}
              ${(shortPct + deepPct) > 0 ? `
                <div class="stack-bar" style="margin-top:13px;">
                  <div class="stack-seg" style="width:${shortPct.toFixed(1)}%;background:#22E5FF;"></div>
                  <div class="stack-seg" style="width:${midPct.toFixed(1)}%;background:#FFC933;"></div>
                  <div class="stack-seg" style="width:${deepPct.toFixed(1)}%;background:#FF7AD9;"></div>
                </div>
              ` : ""}
            </div>
            <div class="card">
              <div class="card-k">Coarse Theme Buckets</div>
              <div class="chip-row" style="margin-top:9px;">${topicHtml || '<span class="card-s">No theme buckets supplied.</span>'}</div>
            </div>
          </div>
        `;
      }
    });
  }

  // 14. IDEA-TO-SHIP FUNNEL (OPTIONAL — SHOWN ONLY WHEN PRESENT)
  const funnelStages = Array.isArray(D.idea_funnel.stages) ? D.idea_funnel.stages : (() => {
    const out = [];
    if (firstNum(D.idea_funnel, ["ideas", "total_ideas"], 0) > 0) out.push({ label: "Ideas", count: firstNum(D.idea_funnel, ["ideas", "total_ideas"], 0) });
    if (firstNum(D.idea_funnel, ["active", "active_projects"], 0) > 0) out.push({ label: "Active", count: firstNum(D.idea_funnel, ["active", "active_projects"], 0) });
    if (firstNum(D.idea_funnel, ["shipped", "shipped_projects"], 0) > 0) out.push({ label: "Shipped", count: firstNum(D.idea_funnel, ["shipped", "shipped_projects"], 0) });
    return out;
  })();
  if (funnelStages.length > 0) {
    SLIDE_DEFS.push({
      id: "funnel",
      receipt: () => ({
        source: "Opt-in idea-to-ship manifest",
        win: D.period_str,
        method: "Stage-to-stage conversion across logged ideas & shipped releases"
      }),
      build() {
        const topN = Math.max(1, firstNum(funnelStages[0], ["count", "value"], 1));
        const lastN = firstNum(funnelStages[funnelStages.length - 1], ["count", "value"], 0);
        const shipRate = firstNum(D.idea_funnel, ["ship_rate_pct", "conversion_pct"], (lastN / topN) * 100);
        const rows = funnelStages.map((st, i) => {
          const cnt = firstNum(st, ["count", "value"], 0);
          const pct = (cnt / topN) * 100;
          const prevCnt = i > 0 ? Math.max(1, firstNum(funnelStages[i - 1], ["count", "value"], 1)) : cnt;
          const stepConv = i > 0 ? (cnt / prevCnt * 100).toFixed(0) + "% conv" : "100% entry";
          const col = PALETTE[i % PALETTE.length];
          return `
            <div class="funnel-row">
              <div style="font-weight:800;font-size:15px;">${esc(st.label || st.stage || st.name)}</div>
              <div class="funnel-track"><div class="funnel-bar" style="width:${Math.max(12, Math.round(pct))}%;background:${col};">${fmtInt(cnt)}</div></div>
              <div class="mono" style="font-size:12px;color:var(--muted);text-align:right;">${stepConv}</div>
            </div>
          `;
        }).join("");
        const shippedList = Array.isArray(D.idea_funnel.highlights) ? D.idea_funnel.highlights : (Array.isArray(D.idea_funnel.top_shipped) ? D.idea_funnel.top_shipped : []);
        return `
          <div class="eyebrow">14 · IDEA-TO-SHIP FUNNEL</div>
          <div class="slide-title">${shipRate.toFixed(1)}% Idea-to-Ship Rate.</div>
          <p class="lead">Tracking how raw concepts graduated into active builds and shipped releases.</p>
          <div class="card" style="margin-bottom:13px;">${rows}</div>
          ${shippedList.length ? `
            <div class="card">
              <div class="card-k">Notable Shipped Releases</div>
              <div class="chip-row">${shippedList.slice(0, 8).map(x => `<span class="chip mono">${esc(typeof x === "string" ? x : (x.name || x.repo || x.title))}</span>`).join("")}</div>
            </div>
          ` : ""}
        `;
      }
    });
  }

  // 15. BODY VS CODE OVERLAY (STRICTLY OPT-IN — SHOWN ONLY WHEN PRESENT)
  const sleepBandsRaw = D.health_overlay.sleep_bands || [];
  const sleepBands = Array.isArray(sleepBandsRaw)
    ? sleepBandsRaw
    : Object.entries(sleepBandsRaw).map(([k, v]) => ({ band: k, ...(typeof v === "object" && v ? v : { avg_commits: num(v, 0) }) }));
  const workouts = D.health_overlay.workout_vs_rest || D.health_overlay.workouts || {};
  const healthEnabled = D.health_overlay.enabled !== false;
  if (healthEnabled && (sleepBands.length > 0 || hasObjectContent(workouts) || firstNum(D.health_overlay, ["matched_days", "days_with_health", "days_matched"], 0) > 0)) {
    SLIDE_DEFS.push({
      id: "health",
      receipt: () => ({
        source: "Opt-in local biometrics (read-only)",
        win: D.period_str,
        method: "Observational daily join; source boundaries preserved"
      }),
      build() {
        const overview = D.health_overlay.overview || {};
        const matched = firstNum(D.health_overlay, ["matched_days", "days_with_health", "days_matched", "days"], 0);
        const avgSleep = firstNum(D.health_overlay, ["avg_sleep_hours", "mean_sleep_hours"], firstNum(overview, ["avg_sleep_hours", "median_sleep_hours"], 0));
        const maxCom = Math.max(...sleepBands.map(b => firstNum(b, ["avg_commits", "commits_per_day", "commits"], 0)), 1);
        const bandCards = sleepBands.map((b, i) => {
          const lbl = b.band || b.label || ("Band " + (i + 1));
          const com = firstNum(b, ["avg_commits", "commits_per_day", "commits"], 0);
          const tok = firstNum(b, ["avg_tokens", "tokens_per_day", "tokens"], 0);
          const churn = firstNum(b, ["avg_churn_ratio", "churn_ratio"], 0);
          const days = firstNum(b, ["days", "day_count"], 0);
          const col = PALETTE[i % PALETTE.length];
          return `
            <div class="card" style="border-top:3px solid ${col};">
              <div class="card-k" style="color:${col};">SLEEP ${esc(lbl)} ${days ? `(${fmtInt(days)}d)` : ""}</div>
              <div class="card-v" style="margin:4px 0;">${com.toFixed(1)} <span style="font-size:14px;color:var(--muted);font-weight:600;">com/d</span></div>
              <div class="bar-bg"><div class="bar-fill" style="width:${Math.max(6, Math.round(com / maxCom * 100))}%;background:${col};"></div></div>
              <div class="card-s" style="margin-top:8px;">${tok > 0 ? fmtB(tok) + " tok/d" : ""}${churn > 0 ? (tok > 0 ? " · " : "") + (churn * 100).toFixed(0) + "% churn" : ""}</div>
            </div>
          `;
        }).join("");
        const wDay = workouts.workout_day || workouts.workout_days || workouts.workout || {};
        const rDay = workouts.rest_day || workouts.rest_days || workouts.rest || {};
        const insights = Array.isArray(D.health_overlay.insights) ? D.health_overlay.insights : [];
        const note = String(D.health_overlay.source_note || D.health_overlay.note || insights[0] || "Observational join across matched health & coding days.");
        return `
          <div class="eyebrow">15 · BODY VS CODE OVERLAY · ${matched ? fmtInt(matched) + " MATCHED DAYS" : "OPT-IN HEALTH"}</div>
          <div class="slide-title">Recovery Meets Output.</div>
          <p class="lead">${avgSleep > 0 ? `Average logged sleep: <strong>${avgSleep.toFixed(2)}h</strong> across <strong>${fmtInt(matched)}</strong> days.` : "Daily biometrics aligned with shipping velocity and code churn."}</p>
          ${bandCards ? `<div class="grid-3" style="margin-bottom:13px;">${bandCards}</div>` : ""}
          <div class="grid-2">
            <div class="card">
              <div class="card-k" style="color:var(--emerald);">Workout Days</div>
              <div class="card-v" style="color:var(--emerald);">${firstNum(wDay, ["avg_commits", "commits_per_day"], 0).toFixed(1)} <span style="font-size:15px;color:var(--muted);">commits/day</span></div>
              <div class="card-s">${firstNum(wDay, ["days", "day_count"], 0)} days · ${fmtB(firstNum(wDay, ["avg_tokens", "tokens_per_day"], 0))} tok/day</div>
            </div>
            <div class="card">
              <div class="card-k" style="color:var(--cyan);">Rest Days</div>
              <div class="card-v" style="color:var(--cyan);">${firstNum(rDay, ["avg_commits", "commits_per_day"], 0).toFixed(1)} <span style="font-size:15px;color:var(--muted);">commits/day</span></div>
              <div class="card-s">${firstNum(rDay, ["days", "day_count"], 0)} days · ${fmtB(firstNum(rDay, ["avg_tokens", "tokens_per_day"], 0))} tok/day</div>
            </div>
          </div>
          <div class="card-s" style="margin-top:9px;">${esc(note)}</div>
        `;
      }
    });
  }

  // 16. SHAREABLE FINAL SUMMARY CARD
  SLIDE_DEFS.push({
    id: "summary",
    receipt: () => ({
      source: `ai-wrapped ${RAW.schema_version || "1.0"} · ${D.totals.agents} source(s)${D.anchors.length ? ` + ${D.anchors.length} anchor(s)` : ""}`,
      win: D.period_str,
      method: `Mode ${D.privacy_mode} · ${D.privacy_audit && D.privacy_audit.passed === true ? "Privacy Audit PASS" : "100% Offline"}`
    }),
    build() {
      const kpi4Label = spCash > 0 ? "Real Cash Paid" : "Active Cadence";
      const kpi4Val = spCash > 0 ? fmtUsd(spCash) : `${fmtInt(D.cadence.activeDays)}d`;
      const kpi4Sub = spCash > 0
        ? (D.totals.commits > 0 ? `$${(spCash / D.totals.commits).toFixed(2)}/commit${netLocVal > 0 ? " · $" + (spCash / (netLocVal / 1000)).toFixed(3) + "/1K LOC" : ""}` : "Opt-in real cash")
        : `${D.cadence.activePct.toFixed(0)}% active · ${D.cadence.longestStreak}d streak`;
      const modList = D.models.slice(0, 5).map((m, i) => `
        <div style="display:flex;justify-content:space-between;font-size:13px;padding:4px 0;border-bottom:1px solid rgba(243,238,227,0.08);">
          <span><strong style="color:var(--lime);margin-right:8px;">${i + 1}</strong>${esc(m.name)}</span>
          <span class="mono" style="font-weight:700;">${fmtB(m.tokens)}</span>
        </div>
      `).join("");
      const rightItems = topRepos.length
        ? topRepos.slice(0, 5).map((r, i) => `
            <div style="display:flex;justify-content:space-between;font-size:13px;padding:4px 0;border-bottom:1px solid rgba(243,238,227,0.08);">
              <span class="mono"><strong style="color:var(--cyan);margin-right:8px;">${i + 1}</strong>${esc(r.repo || r.name)}</span>
              <span class="mono" style="font-weight:700;">${fmtInt(firstNum(r, ["commits", "commit_count"], 0))}</span>
            </div>
          `).join("")
        : D.agents.slice(0, 5).map((a, i) => `
            <div style="display:flex;justify-content:space-between;font-size:13px;padding:4px 0;border-bottom:1px solid rgba(243,238,227,0.08);">
              <span><strong style="color:var(--cyan);margin-right:8px;">${i + 1}</strong>${esc(a.display_name)}</span>
              <span class="mono" style="font-weight:700;">${fmtB(a.tokens)}</span>
            </div>
          `).join("");
      return `
        <div class="poster-card" id="posterCard">
          <div class="poster-inner">
            <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:15px;">
              <div class="eyebrow" style="margin:0;">${esc(D.title.toUpperCase())} · ${esc(D.period_str)}</div>
              <span class="badge">${esc(D.archetype)}</span>
            </div>
            <div class="grid-4" style="margin-bottom:14px;">
              <div class="card" style="padding:13px 15px;"><div class="card-k">Fresh I/O</div><div class="card-v" style="color:var(--lime);">${fmtB(D.tokens.fresh_io)}</div><div class="card-s">${fmtB(D.tokens.output)} output · ${fmtB(D.tokens.input)} in</div></div>
              <div class="card" style="padding:13px 15px;"><div class="card-k">Gross Total</div><div class="card-v" style="color:var(--cyan);">${fmtB(D.tokens.gross)}</div><div class="card-s">${D.tokens.cache_pct.toFixed(1)}% prompt cache reuse</div></div>
              <div class="card" style="padding:13px 15px;"><div class="card-k">${D.totals.commits > 0 ? "Commits" : "Sessions"}</div><div class="card-v" style="color:var(--emerald);">${fmtInt(D.totals.commits > 0 ? D.totals.commits : D.totals.sessions)}</div><div class="card-s">${D.totals.commits > 0 ? fmtInt(D.totals.repos) + " repos · " + D.cadence.longestStreak + "d streak" : D.totals.agents + " sources"}</div></div>
              <div class="card" style="padding:13px 15px;"><div class="card-k">${esc(kpi4Label)}</div><div class="card-v" style="color:var(--amber);">${esc(kpi4Val)}</div><div class="card-s">${esc(kpi4Sub)}</div></div>
            </div>
            <div class="grid-2" style="gap:13px;">
              <div class="card" style="padding:14px 16px;">
                <div class="card-k" style="margin-bottom:7px;">Top Models</div>
                ${modList || '<div class="card-s">No model stats recorded.</div>'}
              </div>
              <div class="card" style="padding:14px 16px;">
                <div class="card-k" style="margin-bottom:7px;">${topRepos.length ? "Top Repositories" : "Top AI Sources"}</div>
                ${rightItems || '<div class="card-s">No repository stats recorded.</div>'}
              </div>
            </div>
            <div class="no-print" style="display:flex;flex-wrap:wrap;gap:9px;margin-top:16px;">
              <button class="nav-btn primary" id="exportSlideSummaryBtn">↓ Export Current Slide PNG (1080×1920)</button>
              <button class="nav-btn" id="downloadPngBtn">↓ OG Card PNG (1200×630)</button>
              <button class="nav-btn" id="downloadStoryBtn">↓ Story Card PNG (1080×1920)</button>
              <button class="nav-btn" id="copySummaryBtn">Copy Stats Digest</button>
              <button class="nav-btn" id="printPosterBtn">Print / Save PDF</button>
              <button class="nav-btn" id="replayBtn">↺ Replay</button>
            </div>
          </div>
        </div>
      `;
    }
  });

  const EDITORIAL_CHAPTERS = {
    cover:       { bg: "#0D0B1A", fg: "#F3EEE3", muted: "#C2BCD3", accent: "#C8FF2E", isLight: false, isPaper: false },
    scale:       { bg: "#C8FF2E", fg: "#0D0B1A", muted: "#241F3D", accent: "#0D0B1A", isLight: true,  isPaper: false },
    consistency: { bg: "#2EE59D", fg: "#0D0B1A", muted: "#103628", accent: "#0D0B1A", isLight: true,  isPaper: false },
    weekly:      { bg: "#F3EEE3", fg: "#0D0B1A", muted: "#352F4D", accent: "#6E48FF", isLight: true,  isPaper: true  },
    agents:      { bg: "#6E48FF", fg: "#F3EEE3", muted: "#E6E0FF", accent: "#C8FF2E", isLight: false, isPaper: false, isViolet: true },
    models:      { bg: "#FF5B47", fg: "#0D0B1A", muted: "#36100A", accent: "#0D0B1A", isLight: true,  isPaper: false },
    chronotype:  { bg: "#0D0B1A", fg: "#F3EEE3", muted: "#C2BCD3", accent: "#22E5FF", isLight: false, isPaper: false },
    spend:       { bg: "#FF9A1F", fg: "#0D0B1A", muted: "#3B2303", accent: "#0D0B1A", isLight: true,  isPaper: false },
    categories:  { bg: "#F3EEE3", fg: "#0D0B1A", muted: "#352F4D", accent: "#FF5B47", isLight: true,  isPaper: true  },
    churn:       { bg: "#FF5B47", fg: "#0D0B1A", muted: "#36100A", accent: "#0D0B1A", isLight: true,  isPaper: false },
    repos:       { bg: "#6E48FF", fg: "#F3EEE3", muted: "#E6E0FF", accent: "#C8FF2E", isLight: false, isPaper: false, isViolet: true },
    harness:     { bg: "#0D0B1A", fg: "#F3EEE3", muted: "#C2BCD3", accent: "#B983FF", isLight: false, isPaper: false },
    prompts:     { bg: "#FF9A1F", fg: "#0D0B1A", muted: "#3B2303", accent: "#0D0B1A", isLight: true,  isPaper: false },
    funnel:      { bg: "#2EE59D", fg: "#0D0B1A", muted: "#103628", accent: "#0D0B1A", isLight: true,  isPaper: false },
    health:      { bg: "#F3EEE3", fg: "#0D0B1A", muted: "#352F4D", accent: "#0D0B1A", isLight: true,  isPaper: true  },
    summary:     { bg: "#0D0B1A", fg: "#F3EEE3", muted: "#C2BCD3", accent: "#C8FF2E", isLight: false, isPaper: false }
  };

  // Render all active slides into #stage, each ending with its visible torn-paper Receipt Strip
  const stage = document.getElementById("stage");
  stage.innerHTML = SLIDE_DEFS.map((s, idx) => {
    const r = s.receipt();
    const ch = Object.prototype.hasOwnProperty.call(EDITORIAL_CHAPTERS, s.id) ? EDITORIAL_CHAPTERS[s.id] : EDITORIAL_CHAPTERS.cover;
    const chCls = (ch.isLight ? " light-chapter" : "") + (ch.isPaper ? " paper-chapter" : "") + (ch.isViolet ? " violet-chapter" : "");
    return `<section class="slide${chCls}" data-slide="${idx}" data-id="${esc(s.id)}">${s.build()}${receiptStripHtml(idx, r.source, r.win, r.method)}</section>`;
  }).join("");
  SLIDE_DEFS.forEach(s => { if (typeof s.mount === "function") s.mount(); });

  // Progress bar + navigation state
  const TOTAL = SLIDE_DEFS.length;
  let cur = 0;
  let timer = null;
  let posterMode = false;
  let storyAspect = false;
  let currentTheme = (document.body.dataset.theme === "midnight") ? "midnight" : "editorial";

  const progressTrack = document.getElementById("progressTrack");
  progressTrack.style.gridTemplateColumns = `repeat(${TOTAL}, 1fr)`;
  progressTrack.innerHTML = Array.from({ length: TOTAL }, (_, i) => `<div class="seg" data-i="${i}" title="Slide ${i + 1}"><div class="seg-fill"></div></div>`).join("");
  progressTrack.querySelectorAll(".seg").forEach(el => { el.onclick = () => go(+el.dataset.i); });

  function applyTheme(themeName) {
    currentTheme = themeName === "midnight" ? "midnight" : "editorial";
    document.documentElement.dataset.theme = currentTheme;
    document.body.dataset.theme = currentTheme;
    const btn = document.getElementById("themeBtn");
    if (btn) {
      btn.textContent = currentTheme === "editorial" ? "Theme: Editorial" : "Theme: Midnight";
      btn.classList.toggle("active", currentTheme === "editorial");
    }
  }

  function toggleTheme() {
    applyTheme(currentTheme === "editorial" ? "midnight" : "editorial");
  }

  function toggleStoryAspect() {
    if (posterMode) togglePosterMode();
    storyAspect = !storyAspect;
    document.body.classList.toggle("story-aspect", storyAspect);
    const btn = document.getElementById("aspectBtn");
    if (btn) {
      btn.textContent = storyAspect ? "16:9 Deck" : "9:16 Story";
      btn.classList.toggle("active", storyAspect);
    }
  }

  function go(idx) {
    cur = Math.max(0, Math.min(TOTAL - 1, idx));
    const slideId = SLIDE_DEFS[cur].id;
    document.body.dataset.chapter = slideId;
    document.querySelectorAll(".slide").forEach((s, i) => s.classList.toggle("active", i === cur));
    document.querySelectorAll(".seg").forEach((s, i) => {
      s.classList.toggle("done", i < cur);
      s.classList.toggle("active", i === cur);
    });
    const mood = Object.prototype.hasOwnProperty.call(SLIDE_MOODS, slideId) ? SLIDE_MOODS[slideId] : ["#C8FF2E", "#22E5FF"];
    document.documentElement.style.setProperty("--accent", mood[0]);
    document.documentElement.style.setProperty("--accent2", mood[1]);
    document.getElementById("slideCounter").textContent = `${cur + 1} / ${TOTAL}`;
    document.getElementById("prevBtn").disabled = cur === 0;
    document.getElementById("nextBtn").textContent = cur === TOTAL - 1 ? "↺ Replay" : "Next →";
  }

  function toggleAutoplay() {
    const btn = document.getElementById("autoplayBtn");
    if (timer) {
      clearInterval(timer);
      timer = null;
      btn.textContent = "Autoplay: Off";
      btn.classList.remove("active");
    } else {
      btn.textContent = "Autoplay: On";
      btn.classList.add("active");
      timer = setInterval(() => go(cur === TOTAL - 1 ? 0 : cur + 1), 6500);
    }
  }

  function togglePosterMode() {
    if (storyAspect) {
      storyAspect = false;
      document.body.classList.remove("story-aspect");
      const aBtn = document.getElementById("aspectBtn");
      if (aBtn) { aBtn.textContent = "9:16 Story"; aBtn.classList.remove("active"); }
    }
    posterMode = !posterMode;
    document.body.classList.toggle("poster-mode", posterMode);
    const btn = document.getElementById("modeBtn");
    btn.textContent = posterMode ? "Deck Mode" : "Scroll All";
    btn.classList.toggle("active", posterMode);
    if (posterMode && timer) toggleAutoplay();
  }

  function buildTextDigest() {
    const lines = [
      `${D.title.toUpperCase()} (${D.period_str})`,
      `Archetype: ${D.archetype}`,
      `• Fresh I/O: ${fmtB(D.tokens.fresh_io)} (in ${fmtB(D.tokens.input)} · out ${fmtB(D.tokens.output)} · reas ${fmtB(D.tokens.reasoning)})`,
      `• Gross Total: ${fmtB(D.tokens.gross)} (${D.tokens.cache_pct.toFixed(1)}% prompt cache)`,
      `• Cadence: ${fmtInt(D.cadence.activeDays)}/${D.total_days} active days (${D.cadence.activePct.toFixed(1)}%) · ${D.cadence.longestStreak}d streak`,
      `• Sources: ${D.totals.agents} detected · ${fmtInt(D.totals.sessions)} sessions`
    ];
    if (D.totals.commits > 0) {
      lines.push(`• Code Shipped: ${fmtInt(D.totals.commits)} commits across ${fmtInt(D.totals.repos)} repos`);
    }
    if (spCash > 0) {
      lines.push(`• Real Cash Paid: ${fmtUsd(spCash)}${D.totals.commits > 0 ? ` ($${(spCash / D.totals.commits).toFixed(2)}/commit)` : ""}${netLocVal > 0 ? ` · $${(spCash / (netLocVal / 1000)).toFixed(3)}/1K net LOC` : ""}`);
    }
    if (D.models.length) {
      lines.push(`• Top Models: ${D.models.slice(0, 3).map((m, i) => `#${i + 1} ${m.name} (${fmtB(m.tokens)})`).join(", ")}`);
    }
    lines.push("Generated 100% offline with ai-wrapped — every number carries its source.");
    return lines.join("\n");
  }

  // Offline Canvas-to-PNG generator (1200x630 OG & 1080x1920 Vertical Story)
  function roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  function drawTornReceipt(ctx, W, H, stripH, leftTxt, rightTxt) {
    const topY = H - stripH;
    const toothW = 24;
    const toothH = 12;
    ctx.fillStyle = "#F3EEE3";
    ctx.beginPath();
    ctx.moveTo(0, topY + toothH);
    for (let x = 0; x < W; x += toothW) {
      ctx.lineTo(x + toothW / 2, topY);
      ctx.lineTo(x + toothW, topY + toothH);
    }
    ctx.lineTo(W, H);
    ctx.lineTo(0, H);
    ctx.closePath();
    ctx.fill();

    const mono = 'ui-monospace, SFMono-Regular, Menlo, monospace';
    ctx.fillStyle = "#0D0B1A";
    ctx.font = `800 ${W >= 1100 ? 13 : 20}px ${mono}`;
    ctx.fillText(leftTxt, W >= 1100 ? 44 : 64, topY + toothH + (W >= 1100 ? 28 : 48));
    ctx.font = `700 ${W >= 1100 ? 12 : 18}px ${mono}`;
    ctx.textAlign = "right";
    ctx.fillText(rightTxt, W - (W >= 1100 ? 44 : 64), topY + toothH + (W >= 1100 ? 28 : 48));
    ctx.textAlign = "left";
  }

  function downloadPngCard(variant, triggerBtn) {
    const isStory = variant === "story";
    const W = isStory ? 1080 : 1200;
    const H = isStory ? 1920 : 630;
    const canvas = document.createElement("canvas");
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext("2d");
    if (!ctx) return canvas;

    // Deep obsidian backdrop (#0D0B1A)
    ctx.fillStyle = "#0D0B1A";
    ctx.fillRect(0, 0, W, H);

    const g1 = ctx.createRadialGradient(W * 0.88, H * 0.14, 10, W * 0.88, H * 0.14, W * 0.34);
    g1.addColorStop(0, "rgba(200,255,46,0.20)");
    g1.addColorStop(1, "rgba(200,255,46,0)");
    ctx.fillStyle = g1;
    ctx.fillRect(0, 0, W, H);

    const g2 = ctx.createRadialGradient(W * 0.12, H * 0.78, 10, W * 0.12, H * 0.78, W * 0.30);
    g2.addColorStop(0, "rgba(34,229,255,0.18)");
    g2.addColorStop(1, "rgba(34,229,255,0)");
    ctx.fillStyle = g2;
    ctx.fillRect(0, 0, W, H);

    const sans = '-apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
    const mono = 'ui-monospace, SFMono-Regular, Menlo, monospace';

    const kpis = [
      { k: "FRESH I/O", v: fmtB(D.tokens.fresh_io), s: `${fmtB(D.tokens.output)} out · ${fmtB(D.tokens.input)} in`, c: "#C8FF2E" },
      { k: "GROSS TOTAL", v: fmtB(D.tokens.gross), s: `${D.tokens.cache_pct.toFixed(1)}% prompt cache`, c: "#22E5FF" },
      { k: D.totals.commits > 0 ? "CODE SHIPPED" : "SESSIONS", v: fmtInt(D.totals.commits > 0 ? D.totals.commits : D.totals.sessions), s: D.totals.commits > 0 ? `${fmtInt(D.totals.repos)} repos` : `${D.totals.agents} sources`, c: "#2EE59D" },
      { k: spCash > 0 ? "REAL CASH PAID" : "CONSISTENCY", v: spCash > 0 ? fmtUsd(spCash) : `${D.cadence.activeDays}d`, s: spCash > 0 && D.totals.commits > 0 ? `$${(spCash / D.totals.commits).toFixed(2)}/commit` : `${D.cadence.longestStreak}d streak`, c: "#FFC933" }
    ];

    if (!isStory) {
      // 1200x630 OpenGraph card
      ctx.fillStyle = "#C8FF2E";
      ctx.beginPath();
      ctx.arc(54, 52, 6, 0, Math.PI * 2);
      ctx.fill();
      ctx.font = `800 13.5px ${mono}`;
      ctx.fillText(`AI WRAPPED · ${D.period_str}`, 72, 57);

      const archTxt = D.archetype.slice(0, 28);
      ctx.font = `800 12.5px ${mono}`;
      const archW = Math.max(170, ctx.measureText(archTxt).width + 34);
      roundRect(ctx, W - 44 - archW, 34, archW, 32, 16);
      ctx.fillStyle = "rgba(200,255,46,0.14)";
      ctx.fill();
      ctx.strokeStyle = "rgba(200,255,46,0.55)";
      ctx.lineWidth = 1.2;
      ctx.stroke();
      ctx.fillStyle = "#C8FF2E";
      ctx.textAlign = "center";
      ctx.fillText(archTxt, W - 44 - archW / 2, 54);
      ctx.textAlign = "left";

      ctx.fillStyle = "#F3EEE3";
      ctx.font = `900 42px ${sans}`;
      ctx.fillText(D.title.slice(0, 36), 44, 114);

      kpis.forEach((kp, i) => {
        const kx = 44 + i * 282;
        roundRect(ctx, kx, 140, 266, 122, 16);
        ctx.fillStyle = "rgba(243,238,227,0.06)";
        ctx.fill();
        ctx.strokeStyle = "rgba(243,238,227,0.14)";
        ctx.stroke();
        ctx.fillStyle = "#C2BCD3";
        ctx.font = `700 11px ${mono}`;
        ctx.fillText(kp.k, kx + 18, 168);
        ctx.fillStyle = kp.c;
        ctx.font = `900 38px ${sans}`;
        ctx.fillText(kp.v, kx + 18, 216);
        ctx.fillStyle = "#C2BCD3";
        ctx.font = `500 12.5px ${sans}`;
        ctx.fillText(kp.s.slice(0, 30), kx + 18, 244);
      });

      roundRect(ctx, 44, 282, 548, 262, 18);
      ctx.fillStyle = "rgba(243,238,227,0.05)";
      ctx.fill();
      ctx.strokeStyle = "rgba(243,238,227,0.12)";
      ctx.stroke();
      ctx.fillStyle = "#C2BCD3";
      ctx.font = `800 11.5px ${mono}`;
      ctx.fillText("TOP MODELS", 66, 312);
      const maxMod = Math.max(...D.models.map(m => m.tokens), 1);
      D.models.slice(0, 4).forEach((m, i) => {
        const ry = 352 + i * 46;
        const col = PALETTE[i % PALETTE.length];
        ctx.fillStyle = col;
        ctx.font = `800 13px ${mono}`;
        ctx.fillText(`0${i + 1}`, 66, ry);
        ctx.fillStyle = "#F3EEE3";
        ctx.font = `700 15px ${sans}`;
        ctx.fillText(m.name.slice(0, 28), 98, ry);
        ctx.textAlign = "right";
        ctx.fillStyle = "#F3EEE3";
        ctx.font = `700 14px ${mono}`;
        ctx.fillText(fmtB(m.tokens), 570, ry);
        ctx.textAlign = "left";
        roundRect(ctx, 98, ry + 10, 472, 6, 3);
        ctx.fillStyle = "rgba(243,238,227,0.1)";
        ctx.fill();
        roundRect(ctx, 98, ry + 10, Math.max(10, (m.tokens / maxMod) * 472), 6, 3);
        ctx.fillStyle = col;
        ctx.fill();
      });

      roundRect(ctx, 610, 282, 546, 262, 18);
      ctx.fillStyle = "rgba(243,238,227,0.05)";
      ctx.fill();
      ctx.strokeStyle = "rgba(243,238,227,0.12)";
      ctx.stroke();
      ctx.fillStyle = "#C2BCD3";
      ctx.font = `800 11.5px ${mono}`;
      ctx.fillText(`WEEKLY VELOCITY · ${D.totals.agents} SOURCES`, 634, 312);
      if (D.weekly.length > 1) {
        const wVals = D.weekly.map(w => w.tokens || w.commits);
        const maxW = Math.max(...wVals, 1);
        ctx.beginPath();
        wVals.forEach((v, i) => {
          const px = 634 + (i / (wVals.length - 1)) * 498;
          const py = 516 - (v / maxW) * 164;
          if (i === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        });
        ctx.strokeStyle = "#C8FF2E";
        ctx.lineWidth = 3;
        ctx.stroke();
      }
      drawTornReceipt(ctx, W, H, 56, `RECEIPT · ${D.totals.agents} SOURCES · ${D.period_str}`, `AI-WRAPPED · MODE: ${D.privacy_mode.toUpperCase()}`);
    } else {
      // 1080x1920 Vertical Story Poster (9:16)
      ctx.fillStyle = "#C8FF2E";
      ctx.beginPath();
      ctx.arc(76, 92, 9, 0, Math.PI * 2);
      ctx.fill();
      ctx.font = `800 22px ${mono}`;
      ctx.fillText(`AI WRAPPED · ${D.period_str}`, 102, 100);

      ctx.fillStyle = "#F3EEE3";
      ctx.font = `900 84px ${sans}`;
      ctx.fillText(D.title.slice(0, 22), 64, 212);

      // Archetype pill
      ctx.font = `800 20px ${mono}`;
      const archTxt = D.archetype.slice(0, 28);
      const archW = Math.max(300, ctx.measureText(archTxt).width + 52);
      roundRect(ctx, 64, 246, archW, 52, 26);
      ctx.fillStyle = "rgba(200,255,46,0.14)";
      ctx.fill();
      ctx.strokeStyle = "rgba(200,255,46,0.55)";
      ctx.lineWidth = 2;
      ctx.stroke();
      ctx.fillStyle = "#C8FF2E";
      ctx.fillText(archTxt, 90, 280);

      // Twin Hero Fresh + Gross
      roundRect(ctx, 64, 336, 952, 252, 28);
      ctx.fillStyle = "rgba(243,238,227,0.06)";
      ctx.fill();
      ctx.strokeStyle = "rgba(200,255,46,0.45)";
      ctx.lineWidth = 2;
      ctx.stroke();
      ctx.fillStyle = "#C8FF2E";
      ctx.font = `800 20px ${mono}`;
      ctx.fillText("FRESH I/O (INPUT + OUTPUT + REASONING)", 100, 386);
      ctx.font = `900 112px ${sans}`;
      ctx.fillText(fmtB(D.tokens.fresh_io), 100, 502);
      ctx.fillStyle = "#F3EEE3";
      ctx.font = `700 26px ${mono}`;
      ctx.fillText(`GROSS TOTAL: ${fmtB(D.tokens.gross)}  ·  ${D.tokens.cache_pct.toFixed(1)}% CACHE`, 100, 558);

      // 2x2 Bento KPIs
      const storyKpis = [
        { k: D.totals.commits > 0 ? "CODE SHIPPED" : "SESSIONS", v: fmtInt(D.totals.commits > 0 ? D.totals.commits : D.totals.sessions), s: D.totals.commits > 0 ? `${fmtInt(D.totals.repos)} repos` : `${D.totals.agents} sources`, c: "#22E5FF" },
        { k: "ACTIVE CADENCE", v: `${D.cadence.activeDays}/${D.total_days}`, s: `${D.cadence.longestStreak}d longest streak`, c: "#2EE59D" },
        { k: spCash > 0 ? "REAL CASH PAID" : "FRESH OUTPUT", v: spCash > 0 ? fmtUsd(spCash) : fmtB(D.tokens.output), s: spCash > 0 && D.totals.commits > 0 ? `$${(spCash / D.totals.commits).toFixed(2)} / commit` : "Newly generated tokens", c: "#FFC933" },
        { k: "SOURCES", v: `${D.totals.agents} Tools`, s: `${fmtInt(D.totals.sessions)} sessions logged`, c: "#B983FF" }
      ];
      storyKpis.forEach((kp, i) => {
        const col = i % 2, row = Math.floor(i / 2);
        const kx = 64 + col * 488, ky = 620 + row * 194;
        roundRect(ctx, kx, ky, 464, 170, 24);
        ctx.fillStyle = "rgba(243,238,227,0.055)";
        ctx.fill();
        ctx.strokeStyle = "rgba(243,238,227,0.13)";
        ctx.stroke();
        ctx.fillStyle = "#C2BCD3";
        ctx.font = `700 18px ${mono}`;
        ctx.fillText(kp.k, kx + 28, ky + 44);
        ctx.fillStyle = kp.c;
        ctx.font = `900 62px ${sans}`;
        ctx.fillText(kp.v, kx + 28, ky + 114);
        ctx.fillStyle = "#C2BCD3";
        ctx.font = `500 20px ${sans}`;
        ctx.fillText(kp.s.slice(0, 30), kx + 28, ky + 150);
      });

      // Top 5 Models
      roundRect(ctx, 64, 1026, 952, 412, 26);
      ctx.fillStyle = "rgba(243,238,227,0.05)";
      ctx.fill();
      ctx.strokeStyle = "rgba(243,238,227,0.12)";
      ctx.stroke();
      ctx.fillStyle = "#C2BCD3";
      ctx.font = `800 18px ${mono}`;
      ctx.fillText("TOP MODELS", 100, 1072);
      const maxMod = Math.max(...D.models.map(m => m.tokens), 1);
      D.models.slice(0, 5).forEach((m, i) => {
        const ry = 1134 + i * 64;
        const col = PALETTE[i % PALETTE.length];
        ctx.fillStyle = col;
        ctx.font = `800 22px ${mono}`;
        ctx.fillText(`0${i + 1}`, 100, ry);
        ctx.fillStyle = "#F3EEE3";
        ctx.font = `700 26px ${sans}`;
        ctx.fillText(m.name.slice(0, 28), 152, ry);
        ctx.textAlign = "right";
        ctx.fillStyle = "#F3EEE3";
        ctx.font = `800 24px ${mono}`;
        ctx.fillText(fmtB(m.tokens), 980, ry);
        ctx.textAlign = "left";
        roundRect(ctx, 152, ry + 14, 828, 10, 5);
        ctx.fillStyle = "rgba(243,238,227,0.1)";
        ctx.fill();
        roundRect(ctx, 152, ry + 14, Math.max(18, (m.tokens / maxMod) * 828), 10, 5);
        ctx.fillStyle = col;
        ctx.fill();
      });

      // Weekly Sparkline
      roundRect(ctx, 64, 1468, 952, 268, 26);
      ctx.fillStyle = "rgba(243,238,227,0.05)";
      ctx.fill();
      ctx.strokeStyle = "rgba(243,238,227,0.12)";
      ctx.stroke();
      ctx.fillStyle = "#C2BCD3";
      ctx.font = `800 18px ${mono}`;
      ctx.fillText("WEEKLY TRAJECTORY", 100, 1514);
      if (D.weekly.length > 1) {
        const wVals = D.weekly.map(w => w.tokens || w.commits);
        const maxW = Math.max(...wVals, 1);
        ctx.beginPath();
        wVals.forEach((v, i) => {
          const px = 100 + (i / (wVals.length - 1)) * 880;
          const py = 1702 - (v / maxW) * 150;
          if (i === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        });
        ctx.strokeStyle = "#C8FF2E";
        ctx.lineWidth = 5;
        ctx.stroke();
      }

      drawTornReceipt(ctx, W, H, 138, `RECEIPT · ${D.totals.agents} SOURCES · EVERY NUMBER SOURCED`, `AI-WRAPPED · ${D.privacy_mode.toUpperCase()}`);
    }

    const filename = isStory ? "ai-wrapped-story-1080x1920.png" : "ai-wrapped-card-1200x630.png";
    const finish = url => {
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      if (triggerBtn) {
        const orig = triggerBtn.textContent;
        triggerBtn.textContent = "✓ PNG Saved!";
        setTimeout(() => { triggerBtn.textContent = orig; }, 2000);
      }
    };
    if (canvas.toBlob) {
      canvas.toBlob(blob => {
        if (!blob) return;
        const url = URL.createObjectURL(blob);
        finish(url);
        setTimeout(() => URL.revokeObjectURL(url), 5000);
      }, "image/png");
    } else {
      finish(canvas.toDataURL("image/png"));
    }
    return canvas;
  }

  function downloadCurrentSlidePng(triggerBtn) {
    const slideDef = SLIDE_DEFS[cur] || SLIDE_DEFS[0];
    if (!slideDef || slideDef.id === "summary") {
      return downloadPngCard("story", triggerBtn);
    }
    const W = 1080, H = 1920;
    const canvas = document.createElement("canvas");
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext("2d");
    if (!ctx) return canvas;

    const ch = (currentTheme === "editorial" && Object.prototype.hasOwnProperty.call(EDITORIAL_CHAPTERS, slideDef.id))
      ? EDITORIAL_CHAPTERS[slideDef.id]
      : { bg: "#0D0B1A", fg: "#F3EEE3", muted: "#C2BCD3", accent: "#C8FF2E", isLight: false, isPaper: false };

    const sans = '-apple-system, BlinkMacSystemFont, "SF Pro Display", "Segoe UI", sans-serif';
    const serif = '"Iowan Old Style", "Palatino Linotype", Georgia, serif';
    const mono = 'ui-monospace, SFMono-Regular, Menlo, monospace';

    ctx.fillStyle = ch.bg;
    ctx.fillRect(0, 0, W, H);

    const activeEl = document.querySelector(`.slide[data-slide="${cur}"]`);
    const eyebrow = (activeEl && activeEl.querySelector(".eyebrow") ? activeEl.querySelector(".eyebrow").textContent.trim() : `${String(cur + 1).padStart(2, "0")} · ${slideDef.id.toUpperCase()}`).slice(0, 56);
    const headlineEl = activeEl ? (activeEl.querySelector(".slide-title") || activeEl.querySelector(".hero-num")) : null;
    const headline = (headlineEl ? headlineEl.textContent.trim() : D.title.toUpperCase()).slice(0, 32);
    const leadEl = activeEl ? activeEl.querySelector(".lead") : null;
    const lead = (leadEl ? leadEl.textContent.trim() : D.subtitle).slice(0, 96);

    ctx.fillStyle = ch.accent;
    ctx.beginPath();
    ctx.arc(80, 96, 8, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = ch.muted;
    ctx.font = `800 18px ${mono}`;
    ctx.fillText(eyebrow, 104, 103);

    ctx.fillStyle = ch.fg;
    ctx.font = `900 72px ${sans}`;
    ctx.fillText(headline, 72, 212);

    ctx.fillStyle = ch.muted;
    ctx.font = `italic 26px ${serif}`;
    ctx.fillText(lead.slice(0, 54), 72, 272);
    if (lead.length > 54) ctx.fillText(lead.slice(54, 108), 72, 308);

    // Extract up to 6 visible KPI cards from the current slide DOM
    const cards = activeEl ? Array.from(activeEl.querySelectorAll(".card")).slice(0, 6) : [];
    const cardBg = ch.isLight ? "rgba(13,11,26,0.09)" : "rgba(243,238,227,0.07)";
    const cardStroke = ch.isLight ? "rgba(13,11,26,0.28)" : "rgba(243,238,227,0.18)";
    let yOff = 368;
    cards.forEach((c, idx) => {
      const k = (c.querySelector(".card-k") ? c.querySelector(".card-k").textContent.trim() : "").slice(0, 34);
      const vEl = c.querySelector(".card-v") || c.querySelector(".hero-num") || c.querySelector(".mono");
      const v = (vEl ? vEl.textContent.trim() : "").slice(0, 22);
      const s = (c.querySelector(".card-s") ? c.querySelector(".card-s").textContent.trim() : "").slice(0, 52);
      if (!k && !v) return;
      const boxH = 192;
      if (yOff + boxH > 1720) return;
      roundRect(ctx, 72, yOff, 936, boxH, 24);
      ctx.fillStyle = idx === 0 && ch.isLight ? "#0D0B1A" : cardBg;
      ctx.fill();
      ctx.strokeStyle = cardStroke;
      ctx.lineWidth = 2;
      ctx.stroke();

      const darkHero = idx === 0 && ch.isLight;
      ctx.fillStyle = darkHero ? ch.bg : ch.muted;
      ctx.font = `800 17px ${mono}`;
      ctx.fillText(k.toUpperCase(), 108, yOff + 48);

      ctx.fillStyle = darkHero ? "#F3EEE3" : ch.fg;
      ctx.font = `900 66px ${sans}`;
      ctx.fillText(v, 108, yOff + 126);

      if (s) {
        ctx.fillStyle = darkHero ? "#C2BCD3" : ch.muted;
        ctx.font = `500 21px ${sans}`;
        ctx.fillText(s, 108, yOff + 168);
      }
      yOff += boxH + 26;
    });

    const r = slideDef.receipt();
    drawTornReceipt(
      ctx,
      W,
      H,
      138,
      `RECEIPT · ${String(r.source || "").slice(0, 44)}`,
      `AI-WRAPPED · ${D.privacy_mode.toUpperCase()}`
    );

    const filename = `ai-wrapped-slide-${String(cur + 1).padStart(2, "0")}-${slideDef.id}-1080x1920.png`;
    const finish = url => {
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      if (triggerBtn) {
        const orig = triggerBtn.textContent;
        triggerBtn.textContent = "✓ Slide PNG Saved!";
        setTimeout(() => { triggerBtn.textContent = orig; }, 2000);
      }
    };
    if (canvas.toBlob) {
      canvas.toBlob(blob => {
        if (!blob) return;
        const url = URL.createObjectURL(blob);
        finish(url);
        setTimeout(() => URL.revokeObjectURL(url), 5000);
      }, "image/png");
    } else {
      finish(canvas.toDataURL("image/png"));
    }
    return canvas;
  }

  // Wire controls
  applyTheme(currentTheme);
  go(0);
  document.getElementById("prevBtn").onclick = () => go(cur - 1);
  document.getElementById("nextBtn").onclick = () => go(cur === TOTAL - 1 ? 0 : cur + 1);
  document.getElementById("autoplayBtn").onclick = toggleAutoplay;
  document.getElementById("modeBtn").onclick = togglePosterMode;
  document.getElementById("topPngBtn").onclick = e => downloadPngCard("og", e.currentTarget);

  const thBtn = document.getElementById("themeBtn");
  if (thBtn) thBtn.onclick = toggleTheme;
  const aspBtn = document.getElementById("aspectBtn");
  if (aspBtn) aspBtn.onclick = toggleStoryAspect;
  const expSlideBtn = document.getElementById("exportSlideBtn");
  if (expSlideBtn) expSlideBtn.onclick = e => downloadCurrentSlidePng(e.currentTarget);
  const topStBtn = document.getElementById("topStoryBtn");
  if (topStBtn) topStBtn.onclick = e => downloadPngCard("story", e.currentTarget);
  const expSumBtn = document.getElementById("exportSlideSummaryBtn");
  if (expSumBtn) expSumBtn.onclick = e => downloadCurrentSlidePng(e.currentTarget);

  const dlBtn = document.getElementById("downloadPngBtn");
  if (dlBtn) dlBtn.onclick = e => downloadPngCard("og", e.currentTarget);
  const stBtn = document.getElementById("downloadStoryBtn");
  if (stBtn) stBtn.onclick = e => downloadPngCard("story", e.currentTarget);
  const repBtn = document.getElementById("replayBtn");
  if (repBtn) repBtn.onclick = () => { if (posterMode) togglePosterMode(); go(0); };
  const prtBtn = document.getElementById("printPosterBtn");
  if (prtBtn) prtBtn.onclick = () => window.print();
  const cpBtn = document.getElementById("copySummaryBtn");
  if (cpBtn) {
    cpBtn.onclick = async e => {
      const btn = e.currentTarget;
      const digest = buildTextDigest();
      try {
        await navigator.clipboard.writeText(digest);
        btn.textContent = "✓ Copied Digest!";
        setTimeout(() => { btn.textContent = "Copy Stats Digest"; }, 2200);
      } catch {
        const ta = document.createElement("textarea");
        ta.value = digest;
        document.body.appendChild(ta);
        ta.select();
        try { document.execCommand("copy"); } catch {}
        ta.remove();
        btn.textContent = "✓ Copied Digest!";
        setTimeout(() => { btn.textContent = "Copy Stats Digest"; }, 2200);
      }
    };
  }

  // Keyboard navigation
  document.addEventListener("keydown", e => {
    if (posterMode) return;
    if (e.target && ["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) return;
    if (e.key === "ArrowRight" || e.key === " ") { e.preventDefault(); go(cur === TOTAL - 1 ? 0 : cur + 1); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); go(cur - 1); }
    else if (e.key === "Home") { e.preventDefault(); go(0); }
    else if (e.key === "End") { e.preventDefault(); go(TOTAL - 1); }
  });

  // Touch swipe navigation on mobile
  let touchX = null;
  document.addEventListener("touchstart", e => {
    if (posterMode || !e.touches || e.touches.length !== 1) return;
    touchX = e.touches[0].clientX;
  }, { passive: true });
  document.addEventListener("touchend", e => {
    if (posterMode || touchX === null || !e.changedTouches || !e.changedTouches.length) return;
    const dx = e.changedTouches[0].clientX - touchX;
    touchX = null;
    if (Math.abs(dx) > 48) {
      if (dx < 0) go(cur === TOTAL - 1 ? 0 : cur + 1);
      else go(cur - 1);
    }
  }, { passive: true });

  window.__AI_WRAPPED__ = {
    slideCount: TOTAL,
    slideIds: SLIDE_DEFS.map(s => s.id),
    receiptCount: document.querySelectorAll(".receipt-strip").length,
    go,
    togglePosterMode,
    toggleTheme,
    applyTheme,
    getTheme: () => currentTheme,
    toggleStoryAspect,
    isStoryAspect: () => storyAspect,
    downloadPngCard,
    downloadCurrentSlidePng
  };
})();
"""


def render_wrapped_html(
    report: WrappedReport | dict[str, Any],
    theme: str = "editorial",
) -> str:
    """Render a 100% offline, self-contained interactive HTML Wrapped deck.

    Supports dual studio themes (`"editorial"` default or `"midnight"`), live
    16:9 Deck <-> 9:16 Vertical Story preview framing, and offline Canvas PNG export.
    """
    norm_theme = (theme or "editorial").strip().lower()
    if norm_theme not in {"editorial", "midnight"}:
        raise ValueError(
            f"Unsupported theme {theme!r}; expected 'editorial' or 'midnight'"
        )
    data = _to_dict(report)
    title = html_escape(str(data.get("title") or "Year in AI"))
    brand_title = html_escape(str(data.get("title") or "AI WRAPPED").upper())
    safe_json = _safe_json_for_script(data)
    theme_btn_label = "Theme: Editorial" if norm_theme == "editorial" else "Theme: Midnight"
    theme_active_cls = " active" if norm_theme == "editorial" else ""

    return f"""<!DOCTYPE html>
<html lang="en" data-theme="{norm_theme}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} — ai-wrapped</title>
<style>
{_CSS}
</style>
</head>
<body data-theme="{norm_theme}" data-chapter="cover">
<div class="bg-orbs"><div class="orb orb-1" id="orb1"></div><div class="orb orb-2" id="orb2"></div></div>
<div class="grain"></div>
<div id="tooltip"></div>

<header class="top-chrome">
  <div class="progress-track" id="progressTrack"></div>
  <div class="chrome-row">
    <div class="brand"><span class="brand-dot" id="brandDot"></span><span>{brand_title}</span></div>
    <div class="chrome-actions">
      <button class="pill-btn{theme_active_cls}" id="themeBtn" title="Switch between Editorial color-blocked and Midnight themes">{theme_btn_label}</button>
      <button class="pill-btn" id="aspectBtn" title="Toggle 16:9 Deck and 9:16 Vertical Story preview">9:16 Story</button>
      <button class="pill-btn" id="exportSlideBtn" title="Export current slide as 1080×1920 PNG">Export Slide PNG</button>
      <button class="pill-btn" id="topPngBtn" title="Download 1200×630 OG PNG card">OG Card PNG</button>
      <button class="pill-btn" id="topStoryBtn" title="Download 1080×1920 Story Summary PNG card">Story Card PNG</button>
      <button class="pill-btn" id="autoplayBtn" title="Toggle auto-advance">Autoplay: Off</button>
      <button class="pill-btn" id="modeBtn" title="Switch between deck slides and Scroll All view">Scroll All</button>
      <span class="mono" style="font-size:12px;color:var(--muted);" id="slideCounter">1 / 1</span>
    </div>
  </div>
</header>

<main class="stage" id="stage"></main>

<footer class="bottom-nav">
  <div class="nav-inner">
    <div class="nav-hint">Use ← → or Space to navigate · Every slide carries a source receipt strip</div>
    <div class="nav-btns">
      <button class="nav-btn" id="prevBtn">← Back</button>
      <button class="nav-btn primary" id="nextBtn">Next →</button>
    </div>
  </div>
</footer>

<script id="wrapped-data" type="application/json">{safe_json}</script>
<script>
{_JS}
</script>
</body>
</html>
"""
