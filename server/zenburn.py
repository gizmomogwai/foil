from __future__ import annotations

THEME_NAME = "zenburn"

ZENBURN_BG = "#3f3f3f"
ZENBURN_SURFACE = "#4f4f4f"
ZENBURN_SURFACE_ALT = "#2b2b2b"
ZENBURN_BORDER = "#709080"
ZENBURN_GRID = "#5f5f5f"
ZENBURN_FG = "#dcdccc"
ZENBURN_MUTED = "#8f8f8f"
ZENBURN_YELLOW = "#f0dfaf"
ZENBURN_CYAN = "#8cd0d3"
ZENBURN_CYAN_SOFT = "#93e0e3"
ZENBURN_GREEN = "#7f9f7f"
ZENBURN_GREEN_SOFT = "#8fb28f"
ZENBURN_RED = "#cc9393"
ZENBURN_RED_SOFT = "#dca3a3"
ZENBURN_ORANGE = "#dfaf8f"
ZENBURN_MAGENTA = "#dc8cc3"
ZENBURN_SELECTION = "rgba(95, 127, 95, 0.35)"
ZENBURN_INK = "#1f1f1f"

ZENBURN_CSS_VARIABLES = f"""
:root {{
  color-scheme:dark;
  --zenburn-bg:{ZENBURN_BG};
  --zenburn-surface:{ZENBURN_SURFACE};
  --zenburn-surface-alt:{ZENBURN_SURFACE_ALT};
  --zenburn-border:{ZENBURN_BORDER};
  --zenburn-grid:{ZENBURN_GRID};
  --zenburn-fg:{ZENBURN_FG};
  --zenburn-muted:{ZENBURN_MUTED};
  --zenburn-link:{ZENBURN_CYAN};
  --zenburn-link-hover:{ZENBURN_CYAN_SOFT};
  --zenburn-highlight:{ZENBURN_YELLOW};
  --zenburn-primary:{ZENBURN_GREEN};
  --zenburn-primary-hover:{ZENBURN_GREEN_SOFT};
  --zenburn-primary-border:#6f8f6f;
  --zenburn-danger:{ZENBURN_RED};
  --zenburn-danger-hover:{ZENBURN_RED_SOFT};
  --zenburn-ink:{ZENBURN_INK};
}}
"""

COMMON_STYLE = f"""<style>
{ZENBURN_CSS_VARIABLES}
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
</style>"""

RECORDING_PAGE_STYLE = f"""<style>
{ZENBURN_CSS_VARIABLES}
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
div[data-root-id]{{display:block !important}}
</style>"""

ZENBURN_BUTTON_STYLESHEET = f"""
:host {{
  --color:{ZENBURN_FG};
  --inverted-color:{ZENBURN_INK};
  --default:{ZENBURN_SURFACE};
  --default-border:{ZENBURN_BORDER};
  --default-hover:{ZENBURN_GRID};
  --default-hover-border:{ZENBURN_YELLOW};
  --default-active:{ZENBURN_GRID};
  --default-active-border:{ZENBURN_YELLOW};
  --default-disabled:{ZENBURN_SURFACE};
  --default-disabled-border:{ZENBURN_BORDER};
  --primary:{ZENBURN_CYAN};
  --primary-border:{ZENBURN_CYAN};
  --primary-hover:{ZENBURN_CYAN_SOFT};
  --primary-hover-border:{ZENBURN_CYAN_SOFT};
  --primary-active:{ZENBURN_CYAN_SOFT};
  --primary-active-border:{ZENBURN_CYAN};
  --primary-disabled:{ZENBURN_CYAN};
  --primary-disabled-border:{ZENBURN_CYAN};
  --success:{ZENBURN_GREEN};
  --success-border:{ZENBURN_GREEN};
  --success-hover:{ZENBURN_GREEN_SOFT};
  --success-hover-border:{ZENBURN_GREEN_SOFT};
  --success-active:{ZENBURN_GREEN_SOFT};
  --success-active-border:{ZENBURN_GREEN};
  --success-disabled:{ZENBURN_GREEN};
  --success-disabled-border:{ZENBURN_GREEN};
  --warning:{ZENBURN_YELLOW};
  --warning-border:{ZENBURN_YELLOW};
  --warning-hover:{ZENBURN_ORANGE};
  --warning-hover-border:{ZENBURN_ORANGE};
  --warning-active:{ZENBURN_ORANGE};
  --warning-active-border:{ZENBURN_YELLOW};
  --warning-disabled:{ZENBURN_YELLOW};
  --warning-disabled-border:{ZENBURN_YELLOW};
  --danger:{ZENBURN_RED};
  --danger-border:{ZENBURN_RED};
  --danger-hover:{ZENBURN_RED_SOFT};
  --danger-hover-border:{ZENBURN_RED_SOFT};
  --danger-active:{ZENBURN_RED_SOFT};
  --danger-active-border:{ZENBURN_RED};
  --danger-disabled:{ZENBURN_RED};
  --danger-disabled-border:{ZENBURN_RED};
  --light:{ZENBURN_SURFACE};
  --light-border:{ZENBURN_BORDER};
  --light-hover:{ZENBURN_GRID};
  --light-hover-border:{ZENBURN_YELLOW};
  --light-active:{ZENBURN_GRID};
  --light-active-border:{ZENBURN_YELLOW};
  --light-disabled:{ZENBURN_SURFACE};
  --light-disabled-border:{ZENBURN_BORDER};
}}
"""

ZENBURN_DATA_TABLE_STYLESHEET = f"""
:host {{
  --color:{ZENBURN_FG};
  --border-color:{ZENBURN_BORDER};
  --special:{ZENBURN_SURFACE_ALT};
  --odd:{ZENBURN_BG};
  --muted-text:{ZENBURN_MUTED};
  --selected:{ZENBURN_SELECTION};
}}
.bk-data-table {{
  background:{ZENBURN_SURFACE_ALT};
  color:{ZENBURN_FG};
  border:1px solid {ZENBURN_BORDER};
  border-radius:8px;
}}
.slick-header-columns {{
  background:{ZENBURN_SURFACE};
  border-bottom:1px solid {ZENBURN_BORDER};
}}
.slick-header-column,
.slick-header-column.ui-state-default {{
  background:{ZENBURN_SURFACE};
  color:{ZENBURN_YELLOW};
  border-right:1px solid {ZENBURN_BORDER};
  font-size:0.72rem;
  letter-spacing:0.03em;
  text-transform:uppercase;
}}
.slick-header-column:hover {{
  background:{ZENBURN_GRID};
}}
.slick-viewport,
.slick-pane {{
  background:{ZENBURN_SURFACE_ALT};
}}
.slick-row {{
  background:{ZENBURN_SURFACE_ALT};
  color:{ZENBURN_FG};
}}
.slick-row.odd {{
  background:{ZENBURN_BG};
}}
.slick-cell {{
  color:{ZENBURN_FG};
}}
.slick-cell.active {{
  border-color:{ZENBURN_YELLOW};
}}
"""
