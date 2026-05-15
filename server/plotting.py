from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from html import escape
from math import asin, cos, log, pi, radians, sin, sqrt, tan
from pathlib import Path
from typing import Sequence
from urllib.parse import quote

from bokeh.embed import file_html
from bokeh.layouts import column, row
from bokeh.models import (
    BoxAnnotation,
    ColumnDataSource,
    CrosshairTool,
    DataTable,
    CustomJS,
    CustomJSHover,
    DatetimeTickFormatter,
    Div,
    HoverTool,
    Range1d,
    Span,
    TableColumn,
    Toggle,
    WMTSTileSource,
)
from bokeh.plotting import figure
from bokeh.resources import CDN
from bokeh.themes import Theme
import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.signal import savgol_filter

from . import geocoding
from .gpx import Location, Recording, load_recording

PUMP_MIN_HEIGHT_G = 1.2
PUMP_MIN_DISTANCE_S = 0.30
PUMP_MIN_PROMINENCE = 0.15
PUMP_RATE_SIGMA_S = 10.0

RUN_MIN_SPEED_KMH = 5.0
RUN_MERGE_GAP_S = 15.0
RUN_MIN_DURATION_S = 5.0

EARTH_RADIUS_M = 6_371_000.0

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

ZENBURN_THEME = Theme(
    json={
        "attrs": {
            "Plot": {
                "background_fill_color": ZENBURN_BG,
                "border_fill_color": ZENBURN_BG,
                "outline_line_color": ZENBURN_BORDER,
            },
            "Axis": {
                "axis_line_color": ZENBURN_BORDER,
                "major_tick_line_color": ZENBURN_BORDER,
                "minor_tick_line_color": ZENBURN_BORDER,
                "major_label_text_color": ZENBURN_FG,
                "axis_label_text_color": ZENBURN_FG,
            },
            "Grid": {
                "grid_line_color": ZENBURN_GRID,
                "grid_line_alpha": 0.35,
            },
            "Title": {
                "text_color": ZENBURN_YELLOW,
            },
            "Legend": {
                "background_fill_color": ZENBURN_SURFACE_ALT,
                "background_fill_alpha": 0.92,
                "border_line_color": ZENBURN_BORDER,
                "label_text_color": ZENBURN_FG,
            },
        }
    }
)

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

RECORDING_PAGE_STYLE = f"""<style>
:root{{color-scheme:dark}}
html,body{{background:{ZENBURN_BG};color:{ZENBURN_FG}}}
body[data-theme="zenburn"].foil-recording-page{{font-family:system-ui,sans-serif;margin:0;padding:20px;background:{ZENBURN_BG};color:{ZENBURN_FG}}}
.foil-recording-shell{{max-width:1400px;margin:0 auto}}
.foil-page-header{{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin:0 0 18px}}
.foil-page-actions{{display:flex;align-items:center;gap:10px;flex-wrap:wrap}}
.foil-page-title h1{{margin:0;color:{ZENBURN_YELLOW};font-size:1.4rem;line-height:1.2}}
.foil-page-title p{{margin:3px 0 0;color:{ZENBURN_MUTED};font-size:0.92rem}}
.foil-page-inline-form{{margin:0}}
.foil-page-action{{display:inline-flex;align-items:center;justify-content:center;padding:6px 14px;border:1px solid {ZENBURN_BORDER};border-radius:6px;background:{ZENBURN_SURFACE};color:{ZENBURN_FG};text-decoration:none;font-weight:600;cursor:pointer;font:inherit;line-height:1.2}}
.foil-page-action:hover{{background:{ZENBURN_GRID};color:{ZENBURN_YELLOW}}}
.foil-page-action-danger{{background:{ZENBURN_RED};border-color:#bc7f7f;color:{ZENBURN_INK}}}
.foil-page-action-danger:hover{{background:{ZENBURN_RED_SOFT};color:{ZENBURN_INK}}}
div[data-root-id]{{display:block !important}}
</style>"""

RECORDING_HTML_VERSION = "zenburn-track-map-v12"
RECORDING_HTML_VERSION_MARKER = (
    f'<meta name="foil-recording-html-version" content="{RECORDING_HTML_VERSION}">'
)


@dataclass(slots=True, frozen=True)
class RunSummary:
    start: datetime
    end: datetime
    duration_s: float
    distance_m: float
    pump_count: int


@dataclass(slots=True, frozen=True)
class PlotSummary:
    pump_count: int
    runs: tuple[RunSummary, ...]


def detect_pumps(mags: np.ndarray, ts_sec: np.ndarray, fs: float) -> np.ndarray:
    from scipy.signal import find_peaks

    if len(mags) == 0:
        return np.array([], dtype=int)

    smoothed = gaussian_filter1d(mags.astype(float), sigma=max(1.0, 0.1 * fs))
    min_distance = max(1, int(round(PUMP_MIN_DISTANCE_S * fs)))
    peak_idx, _ = find_peaks(
        smoothed,
        height=PUMP_MIN_HEIGHT_G,
        distance=min_distance,
        prominence=PUMP_MIN_PROMINENCE,
    )
    return peak_idx


def detect_runs(locations: Sequence[Location]) -> list[dict[str, datetime]]:
    in_run = False
    run_start: datetime | None = None
    raw_segments: list[list[datetime]] = []

    for location in locations:
        if not in_run and location.speed_kmh >= RUN_MIN_SPEED_KMH:
            in_run = True
            run_start = location.time
        elif in_run and location.speed_kmh < RUN_MIN_SPEED_KMH:
            in_run = False
            raw_segments.append([run_start, location.time])  # type: ignore[list-item]

    if in_run and run_start is not None and locations:
        raw_segments.append([run_start, locations[-1].time])

    if not raw_segments:
        return []

    merged = [raw_segments[0]]
    for segment_start, segment_end in raw_segments[1:]:
        gap = (segment_start - merged[-1][1]).total_seconds()
        if gap <= RUN_MERGE_GAP_S:
            merged[-1][1] = segment_end
        else:
            merged.append([segment_start, segment_end])

    return [
        {"start": start, "end": end}
        for start, end in merged
        if (end - start).total_seconds() >= RUN_MIN_DURATION_S
    ]


def default_html_output_path(source_path: Path) -> Path:
    name = source_path.name
    if name.endswith(".gpx.gz"):
        stem = name[:-7]
    elif name.endswith(".gpx"):
        stem = name[:-4]
    else:
        stem = source_path.stem
    return source_path.with_name(f"{stem}.html")


def write_recording_html(
    source_path: Path,
    output_path: Path | None = None,
    title: str | None = None,
) -> tuple[Path, PlotSummary]:
    source_path = Path(source_path)
    recording = load_recording(source_path)
    resolved_location = geocoding.resolve_recording_location(source_path, recording)
    output_path = output_path or default_html_output_path(source_path)
    summary = save_recording_html(
        recording,
        output_path=output_path,
        title=title or source_path.name,
        recording_name=source_path.name,
        resolved_location=resolved_location,
    )
    return output_path, summary


def save_recording_html(
    recording: Recording,
    *,
    output_path: Path,
    title: str,
    recording_name: str,
    resolved_location: geocoding.ResolvedTrackLocation | None = None,
) -> PlotSummary:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    layout, summary = build_recording_layout(
        recording, resolved_location=resolved_location
    )
    html = file_html(layout, resources=CDN, title=title, theme=ZENBURN_THEME)
    html = _decorate_recording_html(html, title, recording_name)
    output_path.write_text(html, encoding="utf-8")
    return summary


def _decorate_recording_html(html: str, title: str, recording_name: str) -> str:
    safe_title = escape(title)
    cache_action = f"/delete/cache/{quote(recording_name)}"
    html = html.replace(
        "</head>",
        f"  {RECORDING_HTML_VERSION_MARKER}\n  {RECORDING_PAGE_STYLE}\n</head>",
        1,
    )
    html = html.replace(
        "<body>",
        (
            '<body data-theme="zenburn" class="foil-recording-page">\n'
            '    <div class="foil-recording-shell">\n'
            '      <header class="foil-page-header">\n'
            '        <div class="foil-page-actions">\n'
            '          <a class="foil-page-action" href="/">Back to recordings</a>\n'
            f'          <form class="foil-page-inline-form" method="post" action="{cache_action}" onsubmit="return confirm(\'Delete cached HTML for this track? Shared lake-name cache stays available.\')">\n'
            '            <button type="submit" class="foil-page-action foil-page-action-danger">Delete cached HTML</button>\n'
            "          </form>\n"
            "        </div>\n"
            '        <div class="foil-page-title">\n'
            f"          <h1>{safe_title}</h1>\n"
            "          <p>Track details</p>\n"
            "        </div>\n"
            "      </header>"
        ),
        1,
    )
    return html.replace("</body>", "    </div>\n  </body>", 1)


def build_recording_layout(
    recording: Recording,
    *,
    resolved_location: geocoding.ResolvedTrackLocation | None = None,
):
    dt_fmt = DatetimeTickFormatter(
        seconds="%H:%M:%S",
        minutes="%H:%M:%S",
        hours="%H:%M",
        hourmin="%H:%M",
    )
    tools = "pan,box_zoom,wheel_zoom,reset,save"
    panel_h = 250

    ref_source = ColumnDataSource(data={"ref": [0]})
    all_spans: list[Span] = []
    time_plots = []
    speed_main_plots = []
    speed_detail_plots = []
    heart_main_plots = []
    accel_main_plots = []
    accel_detail_plots = []
    x_range = None

    runs = detect_runs(recording.locations)
    pump_idx = np.array([], dtype=int)
    pump_times_all: list[datetime] = []
    run_overlay_specs: list[tuple[ColumnDataSource, ColumnDataSource, str]] = []
    pump_events_source = None
    pump_count_selected_source = None
    pump_cadence_full_source = None
    pump_cadence_selected_source = None

    delta_fmt = CustomJSHover(
        args={"ref": ref_source},
        code="""
            const r = ref.data['ref'][0];
            if (!r) return '\u2013';
            const d     = value - r;
            const sign  = d >= 0 ? '+' : '-';
            const abs_d = Math.abs(d);
            const ms    = Math.round(abs_d % 1000);
            const sec   = Math.floor(abs_d /  1000) % 60;
            const min   = Math.floor(abs_d / 60000);
            return sign + min + ':'
                 + String(sec).padStart(2, '0') + '.'
                 + String(ms).padStart(3, '0');
        """,
    )

    def _make_source(times: Sequence[datetime], **cols):
        xms = [time.timestamp() * 1000 for time in times]
        return ColumnDataSource(data={"x": list(times), "xms": xms, **cols})

    def _make_fig(title: str, ylabel: str):
        nonlocal x_range
        kw = {"x_range": x_range} if x_range is not None else {}
        plot = figure(
            title=title,
            height=panel_h,
            sizing_mode="stretch_width",
            x_axis_type="datetime",
            tools=tools,
            **kw,
        )
        if x_range is None:
            x_range = plot.x_range
        plot.xaxis.formatter = dt_fmt
        plot.yaxis.axis_label = ylabel
        plot.grid.grid_line_alpha = 0.3
        plot.toolbar.logo = None
        span = Span(
            location=0,
            dimension="height",
            line_color=ZENBURN_YELLOW,
            line_dash="dashed",
            line_width=1.5,
            visible=False,
        )
        plot.add_layout(span)
        all_spans.append(span)
        return plot

    def _hover(extra_tooltips):
        return HoverTool(
            tooltips=[("time", "@x{%H:%M:%S.%3N}"), ("Δt", "@xms{custom}")]
            + extra_tooltips,
            formatters={"@x": "datetime", "@xms": delta_fmt},
            mode="vline",
        )

    def _register_plot(plot, bucket):
        time_plots.append(plot)
        bucket.append(plot)

    def _empty_like(source: ColumnDataSource) -> dict[str, list]:
        return {key: [] for key in source.data}

    def _add_overlay(
        plot,
        source: ColumnDataSource,
        *,
        time_field: str = "xms",
        color: str = ZENBURN_YELLOW,
        line_width: float | None = None,
        line_alpha: float = 0.95,
        scatter_size: float | None = None,
        marker: str = "circle",
        scatter_line_color: str | None = ZENBURN_INK,
    ) -> ColumnDataSource:
        overlay_source = ColumnDataSource(data=_empty_like(source))
        if line_width is not None:
            plot.line(
                "x",
                "y",
                source=overlay_source,
                color=color,
                line_width=line_width,
                alpha=line_alpha,
            )
        if scatter_size is not None:
            plot.scatter(
                "x",
                "y",
                source=overlay_source,
                color=color,
                size=scatter_size,
                marker=marker,
                alpha=line_alpha,
                line_color=scatter_line_color,
            )
        run_overlay_specs.append((source, overlay_source, time_field))
        return overlay_source

    map_path_source = None
    map_indicator_source = None
    track_map = _make_track_map(recording.locations)
    map_plot = None
    if track_map is not None:
        map_plot, map_path_source, map_indicator_source = track_map
        _add_overlay(
            map_plot,
            map_path_source,
            time_field="time_ms",
            color=ZENBURN_YELLOW,
            line_width=6,
            line_alpha=0.95,
            scatter_size=None,
            scatter_line_color=None,
        )

    if recording.locations:
        times = [location.time for location in recording.locations]
        speeds = [location.speed_kmh for location in recording.locations]
        source = _make_source(times, y=speeds)
        plot = _make_fig("Speed", "km/h")
        plot.line("x", "y", source=source, color=ZENBURN_CYAN, line_width=1.5)
        _add_overlay(plot, source, color=ZENBURN_YELLOW, line_width=3)

        run_colors = [ZENBURN_CYAN, ZENBURN_YELLOW]

        def _add_run_bands(fig):
            for index, run in enumerate(runs):
                fig.add_layout(
                    BoxAnnotation(
                        left=run["start"].timestamp() * 1000,
                        right=run["end"].timestamp() * 1000,
                        fill_color=run_colors[index % len(run_colors)],
                        fill_alpha=0.18,
                        line_color=None,
                    )
                )

        _add_run_bands(plot)
        plot.add_tools(_hover([("speed", "@y{0.2f} km/h")]))
        _register_plot(plot, speed_main_plots)

        spd = np.clip(np.array(speeds, dtype=float), 0.0, None)
        ts_gps = np.array(
            [location.time.timestamp() for location in recording.locations], dtype=float
        )
        dt_gps = float(np.median(np.diff(ts_gps))) if len(ts_gps) > 1 else 1.0
        fs_gps = 1.0 / dt_gps if dt_gps > 0 else 1.0

        tau_spd = 3.0
        alpha_spd = 1.0 - np.exp(-dt_gps / tau_spd)
        ema_spd = np.zeros_like(spd)
        ema_spd[0] = spd[0]
        for index in range(1, len(spd)):
            ema_spd[index] = (
                alpha_spd * spd[index] + (1.0 - alpha_spd) * ema_spd[index - 1]
            )
        source = _make_source(times, y=ema_spd.tolist())
        plot = _make_fig(
            f"Speed EMA  (τ = {tau_spd:.0f} s, α = {alpha_spd:.3f})", "km/h"
        )
        plot.line("x", "y", source=source, color=ZENBURN_ORANGE, line_width=1.5)
        _add_overlay(plot, source, color=ZENBURN_YELLOW, line_width=3)
        _add_run_bands(plot)
        plot.add_tools(_hover([("EMA speed", "@y{0.2f} km/h")]))
        _register_plot(plot, speed_detail_plots)

        speed_window = _bounded_odd_window(
            len(spd), max(5, int(round(5.0 * fs_gps)) | 1), minimum=5, polyorder=2
        )
        if speed_window is not None:
            sg_spd = savgol_filter(spd, window_length=speed_window, polyorder=2)
            sg_spd = np.clip(sg_spd, 0.0, None)
            source = _make_source(times, y=sg_spd.tolist())
            plot = _make_fig(
                f"Speed Savitzky-Golay  (window ≈ {speed_window / fs_gps:.1f} s, order 2)",
                "km/h",
            )
            plot.line("x", "y", source=source, color=ZENBURN_YELLOW, line_width=1.5)
            _add_overlay(plot, source, color=ZENBURN_YELLOW, line_width=3)
            _add_run_bands(plot)
            plot.add_tools(_hover([("SG speed", "@y{0.2f} km/h")]))
            _register_plot(plot, speed_detail_plots)

        sigma_spd = max(1.0, 2.0 * fs_gps)
        gauss_spd = gaussian_filter1d(spd, sigma=sigma_spd)
        source = _make_source(times, y=gauss_spd.tolist())
        plot = _make_fig("Speed Gaussian  (σ ≈ 2.0 s)", "km/h")
        plot.line("x", "y", source=source, color=ZENBURN_GREEN, line_width=1.5)
        _add_overlay(plot, source, color=ZENBURN_YELLOW, line_width=3)
        _add_run_bands(plot)
        plot.add_tools(_hover([("Gauss speed", "@y{0.2f} km/h")]))
        _register_plot(plot, speed_detail_plots)

    if recording.heart_rates:
        times = [heart_rate.time for heart_rate in recording.heart_rates]
        bpms = [heart_rate.bpm for heart_rate in recording.heart_rates]
        source = _make_source(times, y=bpms)
        plot = _make_fig("Heart Rate", "bpm")
        plot.line("x", "y", source=source, color=ZENBURN_RED, line_width=1.5)
        plot.scatter("x", "y", source=source, color=ZENBURN_RED, size=5)
        _add_overlay(plot, source, color=ZENBURN_YELLOW, line_width=3, scatter_size=7)
        plot.add_tools(_hover([("bpm", "@y{0.0f}")]))
        _register_plot(plot, heart_main_plots)

    if recording.accelerations:
        times = [acceleration.time for acceleration in recording.accelerations]
        mags = np.array(
            [acceleration.mag for acceleration in recording.accelerations], dtype=float
        )
        ts_sec = np.array(
            [acceleration.time.timestamp() for acceleration in recording.accelerations],
            dtype=float,
        )
        dt_median = float(np.median(np.diff(ts_sec))) if len(ts_sec) > 1 else 0.01
        fs = 1.0 / dt_median if dt_median > 0 else 100.0

        pump_idx = detect_pumps(mags, ts_sec, fs)
        pump_times_all = [recording.accelerations[index].time for index in pump_idx]

        source = _make_source(times, y=mags.tolist())
        plot = _make_fig("Acceleration Magnitude |a|", "g")
        plot.line(
            "x", "y", source=source, color=ZENBURN_MAGENTA, line_width=0.75, alpha=0.9
        )
        _add_overlay(plot, source, color=ZENBURN_YELLOW, line_width=2.5)
        if len(pump_idx):
            pump_times = [times[index] for index in pump_idx]
            pump_mags = [float(mags[index]) for index in pump_idx]
            pump_source = _make_source(pump_times, y=pump_mags)
            plot.scatter(
                "x",
                "y",
                source=pump_source,
                color=ZENBURN_RED_SOFT,
                size=8,
                marker="circle",
                legend_label="pump",
                alpha=0.8,
            )
            _add_overlay(
                plot,
                pump_source,
                color=ZENBURN_YELLOW,
                line_width=None,
                scatter_size=10,
            )
            plot.legend.location = "top_left"
        plot.add_tools(_hover([("|a|", "@y{0.4f} g")]))
        _register_plot(plot, accel_main_plots)

        if len(pump_idx):
            step_times = [times[0]] + [times[index] for index in pump_idx] + [times[-1]]
            step_values = [0] + list(range(1, len(pump_idx) + 1)) + [len(pump_idx)]
            source = _make_source(step_times, y=step_values)
            plot = _make_fig("Accumulated Pumps", "pumps")
            pump_count_selected_source = ColumnDataSource(
                data={key: list(value) for key, value in source.data.items()}
            )
            plot.step(
                "x",
                "y",
                source=pump_count_selected_source,
                color=ZENBURN_CYAN,
                line_width=2,
                mode="after",
            )
            plot.add_tools(_hover([("count", "@y{0.0f}")]))
            _register_plot(plot, accel_detail_plots)

            pump_events = np.zeros(len(mags))
            pump_events[pump_idx] = 1.0
            rate_raw = gaussian_filter1d(
                pump_events.astype(float), sigma=PUMP_RATE_SIGMA_S * fs
            )
            rate_ppm = rate_raw * fs * 60
            pump_cadence_full_source = _make_source(times, y=rate_ppm.tolist())
            pump_cadence_selected_source = ColumnDataSource(
                data={
                    key: list(value)
                    for key, value in pump_cadence_full_source.data.items()
                }
            )
            plot = _make_fig("Pump Cadence", "pumps / min")
            plot.line(
                "x",
                "y",
                source=pump_cadence_selected_source,
                color=ZENBURN_MAGENTA,
                line_width=1.5,
            )
            plot.add_tools(_hover([("cadence", "@y{0.1f} p/min")]))
            _register_plot(plot, accel_detail_plots)
            pump_events_source = ColumnDataSource(
                data={"xms": [pump_time.timestamp() * 1000 for pump_time in pump_times]}
            )

    run_summaries = tuple(
        RunSummary(
            start=run["start"],
            end=run["end"],
            duration_s=max(0.0, (run["end"] - run["start"]).total_seconds()),
            distance_m=_track_distance_in_range(
                recording.locations, run["start"], run["end"]
            ),
            pump_count=sum(
                1
                for pump_time in pump_times_all
                if run["start"] <= pump_time <= run["end"]
            ),
        )
        for run in runs
    )
    summary = PlotSummary(pump_count=int(len(pump_idx)), runs=run_summaries)

    start_time, end_time = _recording_time_bounds(recording)
    total_distance_m = (
        _track_distance_m(recording.locations) if recording.locations else None
    )
    layout_items = [
        _make_summary_div(recording, summary, resolved_location=resolved_location)
    ]
    run_table_layout = _make_run_stats_layout(
        summary,
        start_time=start_time,
        end_time=end_time,
        total_distance_m=total_distance_m,
    )
    if run_table_layout is not None:
        layout_items.append(run_table_layout)

    if not time_plots and map_plot is None:
        layout_items.append(
            Div(
                text=f'<p style="margin:0;color:{ZENBURN_MUTED};">No plottable data found.</p>'
            )
        )
        return column(layout_items, sizing_mode="stretch_width"), summary

    crosshair = CrosshairTool(
        dimensions="height", line_color=ZENBURN_YELLOW, line_width=1.2, line_alpha=0.9
    )
    for plot in time_plots:
        plot.add_tools(crosshair)

    callback_args = {"ref_source": ref_source, "spans": all_spans}
    callback_code = """
        const x_ms = cb_obj.x;
        ref_source.data = {"ref": [x_ms]};
        for (let i = 0; i < spans.length; i++) {
            spans[i].location = x_ms;
            spans[i].visible  = true;
        }
    """
    if map_path_source is not None and map_indicator_source is not None:
        callback_args["map_path_source"] = map_path_source
        callback_args["map_indicator_source"] = map_indicator_source
        callback_code += """
            const times = map_path_source.data.time_ms;
            if (times.length) {
                let bestIndex = 0;
                let bestDistance = Math.abs(times[0] - x_ms);
                for (let i = 1; i < times.length; i++) {
                    const distance = Math.abs(times[i] - x_ms);
                    if (distance < bestDistance) {
                        bestDistance = distance;
                        bestIndex = i;
                    }
                }

                map_indicator_source.data = {
                    x: [map_path_source.data.x[bestIndex]],
                    y: [map_path_source.data.y[bestIndex]],
                    lat: [map_path_source.data.lat[bestIndex]],
                    lon: [map_path_source.data.lon[bestIndex]],
                    speed_kmh: [map_path_source.data.speed_kmh[bestIndex]],
                    time: [map_path_source.data.time[bestIndex]],
                };
                map_indicator_source.change.emit();
            }
        """
    tap_callback = CustomJS(args=callback_args, code=callback_code)
    for plot in time_plots:
        plot.js_on_event("tap", tap_callback)

    if run_table_layout is not None:
        run_table = run_table_layout.children[1]
        run_table_source = run_table.source
        run_callback_args = {"run_table_source": run_table_source}
        run_callback_parts = []
        for index, (full_source, overlay_source, time_field) in enumerate(
            run_overlay_specs
        ):
            run_callback_args[f"full_source_{index}"] = full_source
            run_callback_args[f"overlay_source_{index}"] = overlay_source
            run_callback_parts.append(f"""
                {{
                    const source = full_source_{index}.data;
                    const next = {{}};
                    for (const key in source) {{
                        next[key] = [];
                    }}
                    if (indices.length) {{
                        const times = source['{time_field}'];
                        for (let row = 0; row < times.length; row++) {{
                            if (times[row] >= start_ms && times[row] <= end_ms) {{
                                for (const key in source) {{
                                    next[key].push(source[key][row]);
                                }}
                            }}
                        }}
                    }}
                    overlay_source_{index}.data = next;
                    overlay_source_{index}.change.emit();
                }}
                """)
        if pump_events_source is not None and pump_count_selected_source is not None:
            run_callback_args["pump_events_source"] = pump_events_source
            run_callback_args["pump_count_selected_source"] = pump_count_selected_source
            run_callback_parts.append("""
                {
                    const next = {x: [], xms: [], y: []};
                    const effectiveStartMs = indices.length ? start_ms : run_table_source.data.start_ms[0];
                    const effectiveEndMs = indices.length ? end_ms : run_table_source.data.end_ms[0];
                    next.x.push(effectiveStartMs);
                    next.xms.push(effectiveStartMs);
                    next.y.push(0);

                    let count = 0;
                    const eventTimes = pump_events_source.data.xms;
                    for (let row = 0; row < eventTimes.length; row++) {
                        const eventTime = eventTimes[row];
                        if (eventTime >= effectiveStartMs && eventTime <= effectiveEndMs) {
                            count += 1;
                            next.x.push(eventTime);
                            next.xms.push(eventTime);
                            next.y.push(count);
                        }
                    }

                    next.x.push(effectiveEndMs);
                    next.xms.push(effectiveEndMs);
                    next.y.push(count);
                    pump_count_selected_source.data = next;
                    pump_count_selected_source.change.emit();
                }
                """)
        if (
            pump_cadence_full_source is not None
            and pump_cadence_selected_source is not None
        ):
            run_callback_args["pump_cadence_full_source"] = pump_cadence_full_source
            run_callback_args["pump_cadence_selected_source"] = (
                pump_cadence_selected_source
            )
            run_callback_parts.append("""
                {
                    const source = pump_cadence_full_source.data;
                    const next = {};
                    for (const key in source) {
                        next[key] = [];
                    }
                    const effectiveStartMs = indices.length ? start_ms : run_table_source.data.start_ms[0];
                    const effectiveEndMs = indices.length ? end_ms : run_table_source.data.end_ms[0];
                    const times = source.xms;
                    for (let row = 0; row < times.length; row++) {
                        if (times[row] >= effectiveStartMs && times[row] <= effectiveEndMs) {
                            for (const key in source) {
                                next[key].push(source[key][row]);
                            }
                        }
                    }
                    pump_cadence_selected_source.data = next;
                    pump_cadence_selected_source.change.emit();
                }
                """)
        run_table_source.selected.js_on_change(
            "indices",
            CustomJS(
                args=run_callback_args,
                code="""
                    const indices = cb_obj.indices;
                    let start_ms = 0;
                    let end_ms = 0;
                    if (indices.length) {
                        const selected = indices[0];
                        start_ms = run_table_source.data.start_ms[selected];
                        end_ms = run_table_source.data.end_ms[selected];
                    }
                """ + "".join(run_callback_parts),
            ),
        )

    if speed_main_plots:
        speed_main_plots[
            0
        ].title.text += "   ·   click to set reference time and map marker"
    if map_plot is not None:
        layout_items.append(map_plot)

    section_toggles = []
    section_layouts = []
    for toggle_label, section_title, main_plots, detail_plots in (
        ("♥ Heart", "Heart Rate", heart_main_plots, ()),
        ("🪠 Accel", "Acceleration & Pumps", accel_main_plots, accel_detail_plots),
        ("⚡ Speed", "Speed", speed_main_plots, speed_detail_plots),
    ):
        if not main_plots:
            continue
        section_toggle, section_layout = _make_plot_section(
            toggle_label=toggle_label,
            section_title=section_title,
            main_plots=main_plots,
            detail_plots=detail_plots,
        )
        section_toggles.append(section_toggle)
        section_layouts.append(section_layout)
    if section_toggles:
        layout_items.append(row(*section_toggles, sizing_mode="stretch_width"))
        layout_items.extend(section_layouts)

    return column(layout_items, sizing_mode="stretch_width"), summary


def _make_summary_div(
    recording: Recording,
    summary: PlotSummary,
    *,
    resolved_location: geocoding.ResolvedTrackLocation | None = None,
) -> Div:
    items = _summary_items(recording, summary, resolved_location=resolved_location)
    headers = "".join(
        f'<th style="padding:6px 8px;border-bottom:1px solid {ZENBURN_BORDER};color:{ZENBURN_MUTED};font-size:0.72rem;letter-spacing:0.03em;text-transform:uppercase;text-align:left;">{escape(label)}</th>'
        for label, _ in items
    )
    values = "".join(
        f'<td style="padding:8px;color:{ZENBURN_FG};font-size:0.9rem;font-weight:600;word-break:break-word;">{escape(value)}</td>'
        for _, value in items
    )
    return Div(text=f"""
        <section style="margin:0 0 12px;">
          <h2 style="margin:0 0 8px;color:{ZENBURN_YELLOW};font-size:0.95rem;line-height:1.2;">Rough Data</h2>
          <div style="overflow-x:auto;">
            <table style="width:100%;border-collapse:collapse;table-layout:fixed;background:{ZENBURN_SURFACE_ALT};border:1px solid {ZENBURN_BORDER};">
              <thead><tr>{headers}</tr></thead>
              <tbody><tr>{values}</tr></tbody>
            </table>
          </div>
        </section>
        """)


def _make_plot_section(
    *,
    toggle_label: str,
    section_title: str,
    main_plots: Sequence,
    detail_plots: Sequence,
):
    section_children = [
        Div(
            text=(
                f'<section style="margin:12px 0 8px;">'
                f'<h2 style="margin:0;color:{ZENBURN_YELLOW};font-size:1rem;">{escape(section_title)}</h2>'
                f"</section>"
            )
        ),
        *list(main_plots),
    ]

    if detail_plots:
        detail_layout = column(
            list(detail_plots), sizing_mode="stretch_width", visible=False
        )
        detail_count = len(detail_plots)
        detail_toggle = Toggle(
            label=f"Details ({detail_count})",
            active=False,
            button_type="default",
            width=120,
            stylesheets=[ZENBURN_BUTTON_STYLESHEET],
        )
        detail_toggle.js_on_change(
            "active",
            CustomJS(
                args={"detail_layout": detail_layout},
                code=f"""
                    detail_layout.visible = cb_obj.active;
                    cb_obj.label = cb_obj.active
                        ? "Hide details ({detail_count})"
                        : "Details ({detail_count})";
                    cb_obj.button_type = cb_obj.active ? "primary" : "default";
                """,
            ),
        )
        section_children.extend([detail_toggle, detail_layout])

    section_layout = column(
        section_children, sizing_mode="stretch_width", visible=False
    )
    section_toggle = Toggle(
        label=toggle_label,
        active=False,
        button_type="default",
        width=120,
        stylesheets=[ZENBURN_BUTTON_STYLESHEET],
    )
    section_toggle.js_on_change(
        "active",
        CustomJS(
            args={"section_layout": section_layout},
            code="""
                section_layout.visible = cb_obj.active;
                cb_obj.button_type = cb_obj.active ? "success" : "default";
            """,
        ),
    )
    return section_toggle, section_layout


def _make_run_stats_layout(
    summary: PlotSummary,
    *,
    start_time: datetime | None,
    end_time: datetime | None,
    total_distance_m: float | None,
):
    if not summary.runs or start_time is None or end_time is None:
        return None

    labels = ["Total"] + [
        f"Run {index}" for index, _ in enumerate(summary.runs, start=1)
    ]
    durations = [_format_duration_seconds((end_time - start_time).total_seconds())] + [
        _format_duration_seconds(run.duration_s) for run in summary.runs
    ]
    distances = [_format_distance(total_distance_m)] + [
        _format_distance(run.distance_m) for run in summary.runs
    ]
    pump_counts = [str(summary.pump_count)] + [
        str(run.pump_count) for run in summary.runs
    ]
    start_ms = [start_time.timestamp() * 1000] + [
        run.start.timestamp() * 1000 for run in summary.runs
    ]
    end_ms = [end_time.timestamp() * 1000] + [
        run.end.timestamp() * 1000 for run in summary.runs
    ]
    source = ColumnDataSource(
        data={
            "label": labels,
            "duration": durations,
            "distance": distances,
            "pump_count": pump_counts,
            "start_ms": start_ms,
            "end_ms": end_ms,
        }
    )
    table = DataTable(
        source=source,
        columns=[
            TableColumn(field="label", title="Run"),
            TableColumn(field="duration", title="Duration"),
            TableColumn(field="distance", title="Distance"),
            TableColumn(field="pump_count", title="Pumps"),
        ],
        selectable=True,
        reorderable=False,
        sortable=False,
        index_position=None,
        height=min(240, 32 * (len(labels) + 1)),
        sizing_mode="stretch_width",
        stylesheets=[ZENBURN_DATA_TABLE_STYLESHEET],
    )
    return column(
        Div(
            text=(
                '<section style="margin:0 0 6px;">'
                f'<h3 style="margin:0;color:{ZENBURN_MUTED};font-size:0.8rem;letter-spacing:0.03em;text-transform:uppercase;">'
                "Run Statistics · click a row to overlay that segment, or Total to restore the full track"
                "</h3>"
                "</section>"
            )
        ),
        table,
        sizing_mode="stretch_width",
    )


def _summary_items(
    recording: Recording,
    summary: PlotSummary,
    *,
    resolved_location: geocoding.ResolvedTrackLocation | None = None,
) -> list[tuple[str, str]]:
    start_time, end_time = _recording_time_bounds(recording)
    distance_m = _track_distance_m(recording.locations) if recording.locations else None
    max_speed = max(
        (location.speed_kmh for location in recording.locations), default=None
    )
    max_heart_rate = max(
        (heart_rate.bpm for heart_rate in recording.heart_rates), default=None
    )
    location_label = resolved_location.label if resolved_location is not None else "–"

    return [
        ("Start", _format_datetime(start_time)),
        ("End", _format_datetime(end_time)),
        ("Duration", _format_duration(start_time, end_time)),
        ("Location", location_label),
        ("Distance", _format_distance(distance_m)),
        ("Max speed", _format_speed(max_speed)),
        ("Max heart rate", _format_heart_rate(max_heart_rate)),
        ("Runs", str(len(summary.runs))),
        ("Pumps", str(summary.pump_count)),
    ]


def _recording_time_bounds(
    recording: Recording,
) -> tuple[datetime | None, datetime | None]:
    timestamps = [
        *(location.time for location in recording.locations),
        *(heart_rate.time for heart_rate in recording.heart_rates),
        *(acceleration.time for acceleration in recording.accelerations),
    ]
    if not timestamps:
        return None, None
    return min(timestamps), max(timestamps)


def _format_datetime(value: datetime | None) -> str:
    if value is None:
        return "–"
    timezone_name = value.strftime("%Z")
    suffix = f" {timezone_name}" if timezone_name else ""
    return f"{value.strftime('%Y-%m-%d %H:%M:%S')}{suffix}"


def _format_duration(start_time: datetime | None, end_time: datetime | None) -> str:
    if start_time is None or end_time is None:
        return "–"
    return _format_duration_seconds((end_time - start_time).total_seconds())


def _format_duration_seconds(total_seconds: float | None) -> str:
    if total_seconds is None:
        return "–"

    total_seconds = max(0, int(round(total_seconds)))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {seconds:02d}s"
    if minutes:
        return f"{minutes}m {seconds:02d}s"
    return f"{seconds}s"


def _format_distance(distance_m: float | None) -> str:
    if distance_m is None:
        return "–"
    if distance_m >= 1000.0:
        return f"{distance_m / 1000.0:.2f} km"
    return f"{distance_m:.0f} m"


def _format_speed(speed_kmh: float | None) -> str:
    if speed_kmh is None:
        return "–"
    return f"{speed_kmh:.1f} km/h"


def _format_heart_rate(heart_rate_bpm: float | None) -> str:
    if heart_rate_bpm is None:
        return "–"
    return f"{heart_rate_bpm:.0f} bpm"


def _track_distance_m(locations: Sequence[Location]) -> float:
    return sum(
        _haversine_distance_m(first.lat, first.lon, second.lat, second.lon)
        for first, second in zip(locations, locations[1:])
    )


def _track_distance_in_range(
    locations: Sequence[Location], start_time: datetime, end_time: datetime
) -> float:
    run_locations = [
        location for location in locations if start_time <= location.time <= end_time
    ]
    if len(run_locations) < 2:
        return 0.0
    return _track_distance_m(run_locations)


def _haversine_distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    lat1_rad = radians(lat1)
    lat2_rad = radians(lat2)
    delta_lat = radians(lat2 - lat1)
    delta_lon = radians(lon2 - lon1)
    haversine = (
        sin(delta_lat / 2.0) ** 2
        + cos(lat1_rad) * cos(lat2_rad) * sin(delta_lon / 2.0) ** 2
    )
    return 2.0 * EARTH_RADIUS_M * asin(min(1.0, sqrt(haversine)))


def _make_track_map(locations: Sequence[Location]):
    if not locations:
        return None

    lons = [location.lon for location in locations]
    lats = [location.lat for location in locations]
    xs = [_mercator_x(lon) for lon in lons]
    ys = [_mercator_y(lat) for lat in lats]

    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    x_pad = max((max_x - min_x) * 0.08, 200.0)
    y_pad = max((max_y - min_y) * 0.08, 200.0)

    plot = figure(
        title="Track Map",
        height=420,
        sizing_mode="stretch_width",
        x_axis_type="mercator",
        y_axis_type="mercator",
        x_range=Range1d(min_x - x_pad, max_x + x_pad),
        y_range=Range1d(min_y - y_pad, max_y + y_pad),
        tools="pan,wheel_zoom,reset,save",
    )
    plot.add_tile(
        WMTSTileSource(
            url="https://tile.openstreetmap.org/{Z}/{X}/{Y}.png",
            attribution=(
                '&copy; <a href="https://www.openstreetmap.org/copyright">'
                "OpenStreetMap</a> contributors"
            ),
        )
    )
    plot.match_aspect = True
    plot.grid.visible = False
    plot.axis.visible = False
    plot.toolbar.logo = None

    path_source = ColumnDataSource(
        data={
            "x": xs,
            "y": ys,
            "lat": lats,
            "lon": lons,
            "speed_kmh": [location.speed_kmh for location in locations],
            "time": [location.time for location in locations],
            "time_ms": [location.time.timestamp() * 1000 for location in locations],
        }
    )
    indicator_source = ColumnDataSource(
        data={"x": [], "y": [], "lat": [], "lon": [], "speed_kmh": [], "time": []}
    )
    plot.line(
        "x",
        "y",
        source=path_source,
        color=ZENBURN_CYAN,
        line_width=4,
        alpha=0.9,
        legend_label="track",
    )
    hover_points = plot.scatter(
        "x", "y", source=path_source, size=4, color=ZENBURN_FG, alpha=0.2
    )
    selected_point = plot.scatter(
        "x",
        "y",
        source=indicator_source,
        size=18,
        color=ZENBURN_YELLOW,
        line_color=ZENBURN_INK,
        line_width=2,
    )

    plot.scatter(
        [xs[0]],
        [ys[0]],
        size=12,
        color=ZENBURN_GREEN,
        marker="circle",
        legend_label="start",
    )
    plot.scatter(
        [xs[-1]],
        [ys[-1]],
        size=12,
        color=ZENBURN_RED,
        marker="diamond",
        legend_label="finish",
    )
    plot.legend.location = "top_left"
    plot.legend.click_policy = "hide"
    plot.add_tools(
        HoverTool(
            renderers=[hover_points, selected_point],
            tooltips=[
                ("time", "@time{%H:%M:%S}"),
                ("lat", "@lat{0.00000}"),
                ("lon", "@lon{0.00000}"),
                ("speed", "@speed_kmh{0.2f} km/h"),
            ],
            formatters={"@time": "datetime"},
            mode="mouse",
        )
    )
    return plot, path_source, indicator_source


def _mercator_x(lon: float) -> float:
    return 6378137.0 * radians(lon)


def _mercator_y(lat: float) -> float:
    clamped = max(min(lat, 85.05112878), -85.05112878)
    return 6378137.0 * log(tan((pi / 4.0) + (radians(clamped) / 2.0)))


def _bounded_odd_window(
    sample_count: int, target_window: int, minimum: int, polyorder: int
) -> int | None:
    if sample_count <= polyorder:
        return None

    window = max(minimum, target_window)
    if window % 2 == 0:
        window += 1

    if window > sample_count:
        window = sample_count if sample_count % 2 == 1 else sample_count - 1

    required = polyorder + 1
    if required % 2 == 0:
        required += 1

    if window < required:
        if required > sample_count:
            return None
        window = required

    return window


def _window_size(sample_count: int, seconds: float, fs: float, minimum: int) -> int:
    if sample_count <= 0:
        return 1
    target = int(round(seconds * fs))
    return max(1, min(sample_count, max(minimum, target)))
