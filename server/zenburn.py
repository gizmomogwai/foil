from __future__ import annotations

THEME_NAME = "zenburn"

BG = "#3f3f3f"
SURFACE = "#4f4f4f"
SURFACE_ALT = "#2b2b2b"
BORDER = "#709080"
GRID = "#5f5f5f"
FG = "#dcdccc"
MUTED = "#8f8f8f"
YELLOW = "#f0dfaf"
CYAN = "#8cd0d3"
CYAN_SOFT = "#93e0e3"
GREEN = "#7f9f7f"
GREEN_SOFT = "#8fb28f"
RED = "#cc9393"
RED_SOFT = "#dca3a3"
ORANGE = "#dfaf8f"
MAGENTA = "#dc8cc3"
SELECTION = "rgba(95, 127, 95, 0.35)"
INK = "#1f1f1f"

CSS_VARIABLES = f"""
:root {{
  color-scheme:dark;
  --zenburn-bg:{BG};
  --zenburn-surface:{SURFACE};
  --zenburn-surface-alt:{SURFACE_ALT};
  --zenburn-border:{BORDER};
  --zenburn-grid:{GRID};
  --zenburn-fg:{FG};
  --zenburn-muted:{MUTED};
  --zenburn-link:{CYAN};
  --zenburn-link-hover:{CYAN_SOFT};
  --zenburn-highlight:{YELLOW};
  --zenburn-primary:{GREEN};
  --zenburn-primary-hover:{GREEN_SOFT};
  --zenburn-primary-border:#6f8f6f;
  --zenburn-danger:{RED};
  --zenburn-danger-hover:{RED_SOFT};
  --zenburn-ink:{INK};
}}
"""

COMMON_STYLE = f"""<style>
{CSS_VARIABLES}
*{{box-sizing:border-box}}
html,body{{min-height:100%}}
body[data-theme="{THEME_NAME}"]{{font-family:system-ui,sans-serif;margin:0;padding:16px 20px;background:var(--zenburn-bg);color:var(--zenburn-fg);line-height:1.5}}
h1,h2{{margin:0 0 12px}}
h1{{color:var(--zenburn-highlight)}}
h2{{font-size:1em;color:var(--zenburn-link);margin-top:24px}}
table{{width:100%;border-collapse:collapse;margin-bottom:16px;background:var(--zenburn-surface-alt);border:1px solid var(--zenburn-border)}}
th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid rgba(112,144,128,0.45)}}
tbody tr:hover{{background:rgba(127,159,127,0.14)}}
th{{font-size:0.8em;color:var(--zenburn-muted);letter-spacing:0.03em;text-transform:uppercase}}
.empty{{color:var(--zenburn-muted);font-style:italic}}
a{{color:var(--zenburn-link)}}
a:hover{{color:var(--zenburn-link-hover);text-decoration:none}}
.btn{{display:inline-block;padding:4px 12px;border:1px solid var(--zenburn-primary-border);border-radius:6px;background:var(--zenburn-primary);color:var(--zenburn-ink);text-decoration:none;font-size:0.85em;font-weight:600}}
.btn:hover{{background:var(--zenburn-primary-hover)}}
.btn.secondary{{background:var(--zenburn-surface);border-color:var(--zenburn-border);color:var(--zenburn-fg)}}
.btn.secondary:hover{{background:var(--zenburn-grid)}}
.danger{{background:var(--zenburn-danger);border:1px solid #bc7f7f;color:var(--zenburn-ink)}}
.danger:hover{{background:var(--zenburn-danger-hover)}}
form{{display:flex;gap:8px;align-items:center;flex-wrap:wrap}}
input[type=file]{{color:var(--zenburn-fg)}}
input[type=file]::file-selector-button{{margin-right:10px;padding:6px 12px;border:1px solid var(--zenburn-border);border-radius:6px;background:var(--zenburn-surface);color:var(--zenburn-fg);cursor:pointer}}
input[type=file]::file-selector-button:hover{{background:var(--zenburn-grid)}}
button{{padding:6px 14px;background:var(--zenburn-primary);color:var(--zenburn-ink);border:1px solid var(--zenburn-primary-border);border-radius:6px;cursor:pointer;font-weight:600}}
button:hover{{background:var(--zenburn-primary-hover)}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--zenburn-surface-alt);border:1px solid var(--zenburn-border);border-radius:8px;padding:12px}}
code{{padding:0.1em 0.35em;background:var(--zenburn-grid);border-radius:4px;color:var(--zenburn-highlight)}}
.note{{color:var(--zenburn-muted)}}
.footer-note{{margin:24px 0 0;color:var(--zenburn-muted);font-size:0.78rem}}
</style>"""

RECORDING_PAGE_STYLE = f"""<style>
{CSS_VARIABLES}
html,body{{background:var(--zenburn-bg);color:var(--zenburn-fg)}}
body[data-theme="{THEME_NAME}"].foil-recording-page{{font-family:system-ui,sans-serif;margin:0;padding:20px;background:var(--zenburn-bg);color:var(--zenburn-fg)}}
.foil-recording-shell{{max-width:1400px;margin:0 auto}}
.foil-page-header{{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin:0 0 18px}}
.foil-page-actions{{display:flex;align-items:center;gap:10px;flex-wrap:wrap}}
.foil-page-title h1{{margin:0;color:var(--zenburn-highlight);font-size:1.4rem;line-height:1.2}}
.foil-page-title p{{margin:3px 0 0;color:var(--zenburn-muted);font-size:0.92rem}}
.foil-page-inline-form{{margin:0}}
.foil-page-action{{display:inline-flex;align-items:center;justify-content:center;padding:6px 14px;border:1px solid var(--zenburn-border);border-radius:6px;background:var(--zenburn-surface);color:var(--zenburn-fg);text-decoration:none;font-weight:600;cursor:pointer;font:inherit;line-height:1.2}}
.foil-page-action:hover{{background:var(--zenburn-grid);color:var(--zenburn-highlight)}}
.foil-page-action-danger{{background:var(--zenburn-danger);border-color:#bc7f7f;color:var(--zenburn-ink)}}
.foil-page-action-danger:hover{{background:var(--zenburn-danger-hover);color:var(--zenburn-ink)}}
.foil-page-footer{{margin:24px 0 0;color:var(--zenburn-muted);font-size:0.78rem}}
div[data-root-id]{{display:block !important}}
</style>"""

BUTTON_STYLESHEET = f"""
:host {{
  --color:{FG};
  --inverted-color:{INK};
  --default:{SURFACE};
  --default-border:{BORDER};
  --default-hover:{GRID};
  --default-hover-border:{YELLOW};
  --default-active:{GRID};
  --default-active-border:{YELLOW};
  --default-disabled:{SURFACE};
  --default-disabled-border:{BORDER};
  --primary:{CYAN};
  --primary-border:{CYAN};
  --primary-hover:{CYAN_SOFT};
  --primary-hover-border:{CYAN_SOFT};
  --primary-active:{CYAN_SOFT};
  --primary-active-border:{CYAN};
  --primary-disabled:{CYAN};
  --primary-disabled-border:{CYAN};
  --success:{GREEN};
  --success-border:{GREEN};
  --success-hover:{GREEN_SOFT};
  --success-hover-border:{GREEN_SOFT};
  --success-active:{GREEN_SOFT};
  --success-active-border:{GREEN};
  --success-disabled:{GREEN};
  --success-disabled-border:{GREEN};
  --warning:{YELLOW};
  --warning-border:{YELLOW};
  --warning-hover:{ORANGE};
  --warning-hover-border:{ORANGE};
  --warning-active:{ORANGE};
  --warning-active-border:{YELLOW};
  --warning-disabled:{YELLOW};
  --warning-disabled-border:{YELLOW};
  --danger:{RED};
  --danger-border:{RED};
  --danger-hover:{RED_SOFT};
  --danger-hover-border:{RED_SOFT};
  --danger-active:{RED_SOFT};
  --danger-active-border:{RED};
  --danger-disabled:{RED};
  --danger-disabled-border:{RED};
  --light:{SURFACE};
  --light-border:{BORDER};
  --light-hover:{GRID};
  --light-hover-border:{YELLOW};
  --light-active:{GRID};
  --light-active-border:{YELLOW};
  --light-disabled:{SURFACE};
  --light-disabled-border:{BORDER};
}}
"""

DATA_TABLE_STYLESHEET = f"""
:host {{
  --color:{FG};
  --border-color:{BORDER};
  --special:{SURFACE_ALT};
  --odd:{BG};
  --muted-text:{MUTED};
  --selected:{SELECTION};
}}
.bk-data-table {{
  background:{SURFACE_ALT};
  color:{FG};
  border:1px solid {BORDER};
  border-radius:8px;
}}
.slick-header-columns {{
  background:{SURFACE};
  border-bottom:1px solid {BORDER};
}}
.slick-header-column,
.slick-header-column.ui-state-default {{
  background:{SURFACE};
  color:{YELLOW};
  border-right:1px solid {BORDER};
  font-size:0.72rem;
  letter-spacing:0.03em;
  text-transform:uppercase;
}}
.slick-header-column:hover {{
  background:{GRID};
}}
.slick-viewport,
.slick-pane {{
  background:{SURFACE_ALT};
}}
.slick-row {{
  background:{SURFACE_ALT};
  color:{FG};
}}
.slick-row.odd {{
  background:{BG};
}}
.slick-cell {{
  color:{FG};
}}
.slick-cell.active {{
  border-color:{YELLOW};
}}
"""
