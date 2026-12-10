# Canva, Figma & Video Creator Workflow

`ai-wrapped` ships with a 100% offline, privacy-audited creator export pipeline and a zero-dependency stdio MCP server so you can turn your local AI usage telemetry into studio-grade decks, editable social carousels, and vertical motion reels without uploading raw logs or prompts.

## Generate a Creator Pack

Export a complete, fail-closed public creator pack from your local logs (or try it immediately with the scrubbed synthetic demo):

```bash
# Synthetic scrubbed demo pack
python3 -m ai_wrapped export-pack --demo --out-dir ./my-wrapped-pack

# Or from your real local logs (privacy ON by default)
python3 -m ai_wrapped export-pack --repos ~/Projects --out-dir ./my-wrapped-pack
```

What gets written into `./my-wrapped-pack/`:

| File | Format | Best For |
| --- | --- | --- |
| `canva_bulk_create.csv` | RFC 4180 UTF-8 CSV | Canva Bulk Create & Canva MCP |
| `story_cards/*.svg` | 6 editable `1080x1920` SVGs | Figma, Canva, Illustrator, Sketch |
| `summary_og.svg` | `1200x630` SVG | X / LinkedIn / GitHub social preview |
| `summary_story.svg` | `1080x1350` SVG | Instagram / Threads feed card |
| `share_digest.md` | Markdown + social copy | Substack, LinkedIn, X/Bluesky threads |
| `video_storyboard.json` | 6-beat `9:16` 30fps JSON | HyperFrames, Remotion, Canva Video |
| `wrapped_report.json` | Canonical report JSON | Custom scripts & downstream tooling |

---

## 1. Canva Bulk Create CSV Import (`canva_bulk_create.csv`)

`canva_bulk_create.csv` emits 1 row per story slide (`01` through `06`) with clean, ready-to-bind columns:

- **Identity & Theme**: `slide_num`, `slide_id`, `theme_bg`, `theme_fg`, `accent_hex`
- **Story Copy**: `eyebrow`, `headline_big`, `subheadline`
- **Bento Stats**: `stat_1_label`, `stat_1_value`, `stat_2_label`, `stat_2_value`, `stat_3_label`, `stat_3_value`
- **Source Provenance Receipt**: `receipt_source`, `receipt_window`, `receipt_method`

### Step-by-Step in Canva

1. Open any `1080x1920` (Instagram Story / Reel) or `1080x1350` (Carousel) template in Canva.
2. In the left sidebar, open **Apps -> Bulk create** and click **Upload data (CSV)**.
3. Select `my-wrapped-pack/canva_bulk_create.csv`.
4. Right-click each text element on your template -> **Connect data** -> map `eyebrow`, `headline_big`, `subheadline`, `stat_1_value`, and `receipt_source`.
5. Click **Continue -> Generate 6 designs**. Every slide now carries your real, sourced metrics with Fresh I/O and Gross tokens kept strictly separate.

---

## 2. Chaining `ai-wrapped` MCP -> Canva MCP (Claude Code / Codex / Cursor)

`ai-wrapped` includes a zero-dependency stdlib JSON-RPC 2.0 stdio MCP server (`ai-wrapped mcp` or `ai-wrapped-mcp`) that supports both `Content-Length` and newline-delimited framing.

### Configure `mcpServers`

Add `ai-wrapped` alongside your Canva MCP server in Claude Code, Cursor, Windsurf, or Codex:

```json
{
  "mcpServers": {
    "ai-wrapped": {
      "command": "python3",
      "args": ["-m", "ai_wrapped", "mcp"]
    }
  }
}
```

### Exposed Read-Only / Privacy-First MCP Tools

1. `ai_wrapped_adapters` — Lists all 24 adapters (`supported` / `experimental`) and local detection status without revealing filesystem paths.
2. `ai_wrapped_summary` — Scans local logs and returns a fail-closed, public-audited JSON summary (`privacy_mode="public"`, `anon_repos=True`).
3. `ai_wrapped_export_pack` — Generates the full creator pack (`canva_bulk_create.csv`, `story_cards/*.svg`, `share_digest.md`, `video_storyboard.json`) into an explicit `out_dir`.
4. `ai_wrapped_audit_privacy` — Audits any text or file for PII, emails, paths, secrets, and custom forbidden terms.

### Example Agent Prompt (ai-wrapped MCP -> Canva MCP)

> "Call `ai_wrapped_summary` for 2026, then use Canva MCP to create a 6-slide `1080x1920` Year in AI carousel using the Fresh I/O and Gross totals, top tools, top models, and code output. Keep Fresh I/O and Gross separate and include the source receipt on every slide."

Because `ai_wrapped_summary` runs `assert_public_safe` before returning a single byte over MCP, your home paths, emails, API keys, raw prompts, and private repo names never leave your machine.

---

## 3. Figma & Canva Editable SVG Import (`story_cards/*.svg`)

Every SVG in `story_cards/` is authored as a pure vector `1080x1920` composition with:

- Real editable `<text>` nodes (never rasterized to flat PNGs or unreadable paths)
- Semantic `<g id="layer-...">` layer groups (`layer-bg`, `layer-header`, `layer-hero`, `layer-stats`, `layer-receipt`)
- Strict XML 1.0 escaping so Figma, Canva, Illustrator, and browsers parse every slide cleanly

### Drag-and-Drop Workflow

- **Figma**: Drag all `story_cards/*.svg` files directly onto a Figma canvas. Each slide imports as an organized frame with editable typography and separate vector layers.
- **Canva**: Upload `story_cards/*.svg` via **Uploads -> Upload files**, drop onto a `1080x1920` page, and recolor accents or tweak copy directly.

---

## 4. Motion Video Storyboard (`video_storyboard.json`)

`video_storyboard.json` (`schema_version: "ai-wrapped-storyboard/1.0"`) encodes a 6-beat `9:16` (`1080x1920`, `30fps`, `24s` default) kinetic reel spec:

```json
{
  "schema_version": "ai-wrapped-storyboard/1.0",
  "aspect": "9:16",
  "width": 1080,
  "height": 1920,
  "fps": 30,
  "duration_sec": 24,
  "scenes": [
    {
      "index": 1,
      "scene_id": "cover",
      "start_sec": 0.0,
      "end_sec": 4.0,
      "kicker": "AI WRAPPED · 2026-01-01 TO 2026-12-31",
      "hero_stat": "Year in AI 2026",
      "caption": "Multi-Agent Architect",
      "transition": "cut-in",
      "receipt": {
        "source": "8 local/upstream source(s)",
        "window": "2026-01-01 to 2026-12-31",
        "method": "100% local scan · privacy_mode=public"
      }
    }
  ]
}
```

Feed `video_storyboard.json` directly into **HyperFrames**, **Remotion**, or **Canva Video** to render a crisp 24-second vertical recap with exact beat timings and source receipts.

---

## Privacy-by-Default Guarantee

In `public` mode (the default everywhere in `export-pack` and MCP):

1. Every artifact (`canva_bulk_create.csv`, `share_digest.md`, `video_storyboard.json`, `summary_*.svg`, `story_cards/*.svg`, and `wrapped_report.json`) is built in memory first.
2. Every artifact is scanned by `audit_text_for_leaks` before `out_dir` is created.
3. If any leak is detected, `PrivacyLeakError` is raised and **zero files are written to disk**.
4. Retail list-price hype, raw prompts, and vendor line items are excluded from public creator exports.
