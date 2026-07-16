from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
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

from . import geocoding, zenburn
from .gpx import Location, Recording, load_recording

PUMP_MIN_HEIGHT_G = 1.2
PUMP_MIN_DISTANCE_S = 0.30
PUMP_MIN_PROMINENCE = 0.15
PUMP_RATE_SIGMA_S = 5.0
GLIDE_MIN_PUMP_GAP_S = 2.0

RUN_MIN_SPEED_KMH = 5.0
RUN_MERGE_GAP_S = 15.0
RUN_MIN_DURATION_S = 5.0
GPS_SPEED_SMOOTH_WINDOW_S = 5.0

EARTH_RADIUS_M = 6_371_000.0

ZENBURN_THEME = Theme(
    json={
        "attrs": {
            "Plot": {
                "background_fill_color": zenburn.BG,
                "border_fill_color": zenburn.BG,
                "outline_line_color": zenburn.BORDER,
            },
            "Axis": {
                "axis_line_color": zenburn.BORDER,
                "major_tick_line_color": zenburn.BORDER,
                "minor_tick_line_color": zenburn.BORDER,
                "major_label_text_color": zenburn.FG,
                "axis_label_text_color": zenburn.FG,
            },
            "Grid": {
                "grid_line_color": zenburn.GRID,
                "grid_line_alpha": 0.35,
            },
            "Title": {
                "text_color": zenburn.YELLOW,
            },
            "Legend": {
                "background_fill_color": zenburn.SURFACE_ALT,
                "background_fill_alpha": 0.92,
                "border_line_color": zenburn.BORDER,
                "label_text_color": zenburn.FG,
            },
        }
    }
)

ZENBURN_BUTTON_STYLESHEET = zenburn.BUTTON_STYLESHEET
ZENBURN_DATA_TABLE_STYLESHEET = zenburn.DATA_TABLE_STYLESHEET
RECORDING_PAGE_STYLE = zenburn.RECORDING_PAGE_STYLE

RECORDING_HTML_VERSION = "zenburn-track-map-v12"
RECORDING_HTML_VERSION_MARKER = (
    f'<meta name="foil-recording-html-version" content="{RECORDING_HTML_VERSION}">'
)


def recording_html_git_describe_marker(app_git_describe: str) -> str:
    value = escape((app_git_describe or "").strip() or "unknown")
    return f'<meta name="foil-app-git-describe" content="{value}">'


@dataclass(slots=True, frozen=True)
class RunSummary:
    start: datetime
    end: datetime
    duration_s: float
    distance_m: float
    pump_count: int
    glide_count: int = 0
    glide_duration_s: float = 0.0


@dataclass(slots=True, frozen=True)
class GlideSummary:
    start: datetime
    end: datetime
    duration_s: float


@dataclass(slots=True, frozen=True)
class PlotSummary:
    pump_count: int
    runs: tuple[RunSummary, ...]
    glide_count: int = 0
    glides: tuple[GlideSummary, ...] = ()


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


def detect_glides(
    runs: Sequence[dict[str, datetime]],
    pump_times: Sequence[datetime],
    *,
    min_gap_s: float = GLIDE_MIN_PUMP_GAP_S,
) -> list[dict[str, datetime]]:
    glides: list[dict[str, datetime]] = []
    min_gap = timedelta(seconds=min_gap_s)

    for run in runs:
        run_start = run["start"]
        run_end = run["end"]
        window_start = run_start
        relevant_pumps = [
            pump_time for pump_time in pump_times if run_start <= pump_time <= run_end
        ]

        for pump_time in relevant_pumps:
            glide_start = window_start + min_gap
            if pump_time > glide_start:
                glides.append({"start": glide_start, "end": pump_time})
            window_start = pump_time

        glide_start = window_start + min_gap
        if run_end > glide_start:
            glides.append({"start": glide_start, "end": run_end})

    return glides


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
    app_git_describe: str = "unknown",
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
        app_git_describe=app_git_describe,
    )
    return output_path, summary


def save_recording_html(
    recording: Recording,
    *,
    output_path: Path,
    title: str,
    recording_name: str,
    resolved_location: geocoding.ResolvedTrackLocation | None = None,
    app_git_describe: str = "unknown",
) -> PlotSummary:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    layout, summary = build_recording_layout(
        recording, resolved_location=resolved_location
    )
    html = file_html(layout, resources=CDN, title=title, theme=ZENBURN_THEME)
    html = _decorate_recording_html(
        html,
        title,
        recording_name,
        app_git_describe=app_git_describe,
    )
    output_path.write_text(html, encoding="utf-8")
    return summary


def _decorate_recording_html(
    html: str,
    title: str,
    recording_name: str,
    *,
    app_git_describe: str,
) -> str:
    safe_title = escape(title)
    cache_action = f"/delete/cache/{quote(recording_name)}"
    safe_footer_version = escape((app_git_describe or "").strip() or "unknown")
    html = html.replace(
        "</head>",
        "  "
        + RECORDING_HTML_VERSION_MARKER
        + "\n  "
        + recording_html_git_describe_marker(app_git_describe)
        + f"\n  {RECORDING_PAGE_STYLE}\n</head>",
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
    return html.replace(
        "</body>",
        (
            f'      <footer class="foil-page-footer"><code>Foil app version: {safe_footer_version}</code></footer>\n'
            "    </div>\n"
            "  </body>"
        ),
        1,
    )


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
    glide_main_plots = []
    start_time, end_time = _recording_time_bounds(recording)
    shared_time_range = None
    if start_time is not None and end_time is not None:
        range_start_ms = start_time.timestamp() * 1000
        range_end_ms = end_time.timestamp() * 1000
        if range_end_ms <= range_start_ms:
            range_start_ms -= 1000
            range_end_ms += 1000
        shared_time_range = Range1d(
            start=range_start_ms,
            end=range_end_ms,
            reset_start=range_start_ms,
            reset_end=range_end_ms,
        )

    runs = detect_runs(recording.locations)
    pump_idx = np.array([], dtype=int)
    pump_times_all: list[datetime] = []
    glides: list[dict[str, datetime]] = []
    run_overlay_specs: list[tuple[ColumnDataSource, ColumnDataSource, str]] = []
    pump_events_source = None
    pump_count_full_source = None
    pump_count_selected_source = None
    pump_cadence_full_source = None
    pump_cadence_selected_source = None

    def _make_source(times: Sequence[datetime], **cols):
        xms = [time.timestamp() * 1000 for time in times]
        return ColumnDataSource(data={"x": list(times), "xms": xms, **cols})

    def _make_fig(title: str, ylabel: str):
        kw = {"x_range": shared_time_range} if shared_time_range is not None else {}
        plot = figure(
            title=title,
            height=panel_h,
            sizing_mode="stretch_width",
            x_axis_type="datetime",
            tools=tools,
            **kw,
        )
        plot.xaxis.formatter = dt_fmt
        plot.yaxis.axis_label = ylabel
        plot.grid.grid_line_alpha = 0.3
        plot.toolbar.logo = None
        span = Span(
            location=0,
            dimension="height",
            line_color=zenburn.YELLOW,
            line_dash="dashed",
            line_width=1.5,
            visible=False,
        )
        plot.add_layout(span)
        all_spans.append(span)
        return plot

    def _hover(extra_tooltips, *, attachment: str = "vertical", renderers=None):
        kwargs = {"renderers": renderers} if renderers is not None else {}
        return HoverTool(
            tooltips=[("time", "@x{%H:%M:%S.%3N}")] + extra_tooltips,
            formatters={"@x": "datetime"},
            mode="vline",
            attachment=attachment,
            **kwargs,
        )

    def _register_plot(plot, bucket):
        time_plots.append(plot)
        bucket.append(plot)

    def _copy_source_data(source: ColumnDataSource) -> dict[str, list]:
        return {key: list(value) for key, value in source.data.items()}

    def _add_overlay(
        plot,
        source: ColumnDataSource,
        *,
        time_field: str = "xms",
        color: str = zenburn.YELLOW,
        line_width: float | None = None,
        line_alpha: float = 0.95,
        scatter_size: float | None = None,
        marker: str = "circle",
        scatter_line_color: str | None = zenburn.INK,
    ) -> ColumnDataSource:
        overlay_source = ColumnDataSource(data=_copy_source_data(source))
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
            color=zenburn.YELLOW,
            line_width=6,
            line_alpha=0.95,
            scatter_size=None,
            scatter_line_color=None,
        )

    if recording.locations:
        times = [location.time for location in recording.locations]
        speeds = [location.speed_kmh for location in recording.locations]
        gps_distance_speed_kmh = _gps_distance_speed_kmh(recording.locations)
        source = _make_source(
            times,
            y=speeds,
            gps_speed_kmh=gps_distance_speed_kmh.tolist(),
        )
        plot = _make_fig("Speed", "km/h")
        plot.line(
            "x",
            "y",
            source=source,
            color=zenburn.CYAN,
            line_width=1.5,
            legend_label="Watch speed",
        )
        gps_speed_renderer = plot.line(
            "x",
            "gps_speed_kmh",
            source=source,
            color=zenburn.GREEN_SOFT,
            line_width=2,
            line_dash="dashed",
            alpha=0.95,
            legend_label="GPS distance speed",
        )
        _add_overlay(plot, source, color=zenburn.YELLOW, line_width=3)
        plot.legend.location = "top_left"
        plot.legend.click_policy = "hide"

        run_colors = [zenburn.CYAN, zenburn.YELLOW]
        glide_colors = [zenburn.GREEN_SOFT, zenburn.CYAN_SOFT]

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

        def _add_glide_bands(fig):
            for index, glide in enumerate(glides):
                fig.add_layout(
                    BoxAnnotation(
                        left=glide["start"].timestamp() * 1000,
                        right=glide["end"].timestamp() * 1000,
                        fill_color=glide_colors[index % len(glide_colors)],
                        fill_alpha=0.16,
                        line_color=None,
                    )
                )

        _add_run_bands(plot)
        _add_glide_bands(plot)
        plot.add_tools(
            _hover(
                [
                    ("GPS speed", "@gps_speed_kmh{0.2f} km/h"),
                    ("speed", "@y{0.2f} km/h"),
                ],
                renderers=[gps_speed_renderer],
            )
        )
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
        plot.line("x", "y", source=source, color=zenburn.ORANGE, line_width=1.5)
        _add_overlay(plot, source, color=zenburn.YELLOW, line_width=3)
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
            plot.line("x", "y", source=source, color=zenburn.YELLOW, line_width=1.5)
            _add_overlay(plot, source, color=zenburn.YELLOW, line_width=3)
            _add_run_bands(plot)
            plot.add_tools(_hover([("SG speed", "@y{0.2f} km/h")]))
            _register_plot(plot, speed_detail_plots)

        sigma_spd = max(1.0, 2.0 * fs_gps)
        gauss_spd = gaussian_filter1d(spd, sigma=sigma_spd)
        source = _make_source(times, y=gauss_spd.tolist())
        plot = _make_fig("Speed Gaussian  (σ ≈ 2.0 s)", "km/h")
        plot.line("x", "y", source=source, color=zenburn.GREEN, line_width=1.5)
        _add_overlay(plot, source, color=zenburn.YELLOW, line_width=3)
        _add_run_bands(plot)
        plot.add_tools(_hover([("Gauss speed", "@y{0.2f} km/h")]))
        _register_plot(plot, speed_detail_plots)

    if recording.heart_rates:
        times = [heart_rate.time for heart_rate in recording.heart_rates]
        bpms = [heart_rate.bpm for heart_rate in recording.heart_rates]
        source = _make_source(times, y=bpms)
        plot = _make_fig("Heart Rate", "bpm")
        plot.line("x", "y", source=source, color=zenburn.RED, line_width=1.5)
        plot.scatter("x", "y", source=source, color=zenburn.RED, size=5)
        _add_overlay(plot, source, color=zenburn.YELLOW, line_width=3, scatter_size=7)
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
            "x", "y", source=source, color=zenburn.MAGENTA, line_width=0.75, alpha=0.9
        )
        _add_overlay(plot, source, color=zenburn.YELLOW, line_width=2.5)
        if len(pump_idx):
            pump_times = [times[index] for index in pump_idx]
            pump_mags = [float(mags[index]) for index in pump_idx]
            pump_source = _make_source(pump_times, y=pump_mags)
            plot.scatter(
                "x",
                "y",
                source=pump_source,
                color=zenburn.RED_SOFT,
                size=8,
                marker="circle",
                legend_label="pump",
                alpha=0.8,
            )
            _add_overlay(
                plot,
                pump_source,
                color=zenburn.YELLOW,
                line_width=None,
                scatter_size=10,
            )
            plot.legend.location = "top_left"
        plot.add_tools(_hover([("|a|", "@y{0.4f} g")]))
        _register_plot(plot, accel_main_plots)

        if len(pump_idx):
            step_times = [times[0]] + [times[index] for index in pump_idx] + [times[-1]]
            step_values = [0] + list(range(1, len(pump_idx) + 1)) + [len(pump_idx)]
            pump_count_full_source = _make_source(step_times, y=step_values)
            plot = _make_fig("Accumulated Pumps", "pumps")
            pump_count_selected_source = ColumnDataSource(
                data=_copy_source_data(pump_count_full_source)
            )
            plot.step(
                "x",
                "y",
                source=pump_count_selected_source,
                color=zenburn.CYAN,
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
                data=_copy_source_data(pump_cadence_full_source)
            )
            plot = _make_fig("Pump Cadence", "pumps / min")
            plot.line(
                "x",
                "y",
                source=pump_cadence_selected_source,
                color=zenburn.MAGENTA,
                line_width=1.5,
            )
            plot.add_tools(_hover([("cadence", "@y{0.1f} p/min")]))
            _register_plot(plot, accel_detail_plots)
            pump_events_source = ColumnDataSource(
                data={"xms": [pump_time.timestamp() * 1000 for pump_time in pump_times]}
            )

        glides = detect_glides(runs, pump_times_all)
        glide_times = [glide["start"] for glide in glides]
        glide_ends = [glide["end"] for glide in glides]
        glide_centers = [
            glide["start"] + (glide["end"] - glide["start"]) / 2 for glide in glides
        ]
        glide_durations = [
            max(0.0, (glide["end"] - glide["start"]).total_seconds())
            for glide in glides
        ]
        glide_labels = [_format_duration_seconds(duration) for duration in glide_durations]
        glide_source = ColumnDataSource(
            data={
                "x": glide_times,
                "xms": [time.timestamp() * 1000 for time in glide_times],
                "left": glide_times,
                "right": glide_ends,
                "center": glide_centers,
                "y": [1.0] * len(glides),
                "label_y": [1.08] * len(glides),
                "duration_s": glide_durations,
                "duration_label": glide_labels,
            }
        )
        glide_overlay_source = ColumnDataSource(data=_copy_source_data(glide_source))
        plot = _make_fig("Glide Phases", "glide")
        plot.hbar(
            y="y",
            left="left",
            right="right",
            height=0.45,
            source=glide_overlay_source,
            color=zenburn.GREEN_SOFT,
            alpha=0.85,
        )
        plot.text(
            "center",
            "label_y",
            text="duration_label",
            source=glide_overlay_source,
            text_align="center",
            text_baseline="bottom",
            text_color=zenburn.YELLOW,
            text_font_size="9pt",
        )
        run_overlay_specs.append((glide_source, glide_overlay_source, "xms"))
        _add_run_bands(plot)
        _add_glide_bands(plot)
        plot.add_tools(_hover([("duration", "@duration_label")]))
        _register_plot(plot, glide_main_plots)

        for plot in [*speed_main_plots, *speed_detail_plots, *accel_main_plots]:
            _add_glide_bands(plot)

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
            glide_count=sum(
                1
                for glide in glides
                if run["start"] <= glide["start"] and glide["end"] <= run["end"]
            ),
            glide_duration_s=sum(
                max(0.0, (glide["end"] - glide["start"]).total_seconds())
                for glide in glides
                if run["start"] <= glide["start"] and glide["end"] <= run["end"]
            ),
        )
        for run in runs
    )
    summary = PlotSummary(
        pump_count=int(len(pump_idx)),
        runs=run_summaries,
        glide_count=len(glides),
        glides=tuple(
            GlideSummary(
                start=glide["start"],
                end=glide["end"],
                duration_s=max(0.0, (glide["end"] - glide["start"]).total_seconds()),
            )
            for glide in glides
        ),
    )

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
                text=f'<p style="margin:0;color:{zenburn.MUTED};">No plottable data found.</p>'
            )
        )
        return column(layout_items, sizing_mode="stretch_width"), summary

    crosshair = CrosshairTool(
        dimensions="height", line_color=zenburn.YELLOW, line_width=1.2, line_alpha=0.9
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
        if shared_time_range is not None:
            run_callback_args["time_range"] = shared_time_range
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
                    if (!hasRunSelection) {{
                        for (const key in source) {{
                            next[key] = [...source[key]];
                        }}
                    }} else {{
                        const times = source['{time_field}'];
                        for (let row = 0; row < times.length; row++) {{
                            if (times[row] >= effectiveStartMs && times[row] <= effectiveEndMs) {{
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
        if (
            pump_events_source is not None
            and pump_count_full_source is not None
            and pump_count_selected_source is not None
        ):
            run_callback_args["pump_events_source"] = pump_events_source
            run_callback_args["pump_count_full_source"] = pump_count_full_source
            run_callback_args["pump_count_selected_source"] = pump_count_selected_source
            run_callback_parts.append("""
                {
                    let next;
                    if (!hasRunSelection) {
                        next = {};
                        const source = pump_count_full_source.data;
                        for (const key in source) {
                            next[key] = [...source[key]];
                        }
                    } else {
                        next = {x: [], xms: [], y: []};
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
                    }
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
                    if (!hasRunSelection) {
                        for (const key in source) {
                            next[key] = [...source[key]];
                        }
                    } else {
                        const times = source.xms;
                        for (let row = 0; row < times.length; row++) {
                            if (times[row] >= effectiveStartMs && times[row] <= effectiveEndMs) {
                                for (const key in source) {
                                    next[key].push(source[key][row]);
                                }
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
                    let effectiveStartMs = run_table_source.data.start_ms[0];
                    let effectiveEndMs = run_table_source.data.end_ms[0];
                    let hasRunSelection = false;
                    if (indices.length) {
                        const selected = indices[0];
                        effectiveStartMs = run_table_source.data.start_ms[selected];
                        effectiveEndMs = run_table_source.data.end_ms[selected];
                        hasRunSelection = selected !== 0;
                    }
                """
                + (
                    """
                    time_range.start = effectiveStartMs;
                    time_range.end = effectiveEndMs;
                    """
                    if shared_time_range is not None
                    else ""
                )
                + "".join(run_callback_parts),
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
        ("🪁 Glide", "Glides", glide_main_plots, ()),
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
        f'<th style="padding:6px 8px;border-bottom:1px solid {zenburn.BORDER};color:{zenburn.MUTED};font-size:0.72rem;letter-spacing:0.03em;text-transform:uppercase;text-align:left;">{escape(label)}</th>'
        for label, _ in items
    )
    values = "".join(
        f'<td style="padding:8px;color:{zenburn.FG};font-size:0.9rem;font-weight:600;word-break:break-word;">{escape(value)}</td>'
        for _, value in items
    )
    return Div(text=f"""
        <section style="margin:0 0 12px;">
          <h2 style="margin:0 0 8px;color:{zenburn.YELLOW};font-size:0.95rem;line-height:1.2;">Rough Data</h2>
          <div style="overflow-x:auto;">
            <table style="width:100%;border-collapse:collapse;table-layout:fixed;background:{zenburn.SURFACE_ALT};border:1px solid {zenburn.BORDER};">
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
                f'<h2 style="margin:0;color:{zenburn.YELLOW};font-size:1rem;">{escape(section_title)}</h2>'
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
    glide_counts = [str(summary.glide_count)] + [
        str(run.glide_count) for run in summary.runs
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
            "glide_count": glide_counts,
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
            TableColumn(field="glide_count", title="Glides"),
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
                f'<h3 style="margin:0;color:{zenburn.MUTED};font-size:0.8rem;letter-spacing:0.03em;text-transform:uppercase;">'
                "Run Statistics · click a run row to focus every chart on that segment, or Total to restore the full track"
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
        ("Glides", str(summary.glide_count)),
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


def _gps_distance_speed_kmh(
    locations: Sequence[Location],
    *,
    smoothing_window_s: float = GPS_SPEED_SMOOTH_WINDOW_S,
) -> np.ndarray:
    if not locations:
        return np.array([], dtype=float)
    if len(locations) == 1:
        return np.array([0.0], dtype=float)

    times_sec = np.array(
        [location.time.timestamp() for location in locations], dtype=float
    )
    cumulative_distance_m = np.zeros(len(locations), dtype=float)
    for index, (first, second) in enumerate(zip(locations, locations[1:]), start=1):
        cumulative_distance_m[index] = cumulative_distance_m[index - 1] + (
            _haversine_distance_m(first.lat, first.lon, second.lat, second.lon)
        )

    positive_dt = np.diff(times_sec)
    positive_dt = positive_dt[positive_dt > 0]
    dt_median = float(np.median(positive_dt)) if len(positive_dt) else 1.0
    fs = 1.0 / dt_median if dt_median > 0 else 1.0
    window_points = _bounded_odd_window(
        len(locations),
        max(5, int(round(smoothing_window_s * fs)) | 1),
        minimum=5,
        polyorder=1,
    )
    half_window = 1 if window_points is None else max(1, window_points // 2)

    gps_speed_kmh = np.zeros(len(locations), dtype=float)
    for index in range(len(locations)):
        lower = max(0, index - half_window)
        upper = min(len(locations) - 1, index + half_window)
        delta_t = times_sec[upper] - times_sec[lower]
        if delta_t <= 0:
            if index > 0:
                gps_speed_kmh[index] = gps_speed_kmh[index - 1]
            continue
        gps_speed_kmh[index] = (
            (cumulative_distance_m[upper] - cumulative_distance_m[lower])
            / delta_t
            * 3.6
        )

    return gps_speed_kmh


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
        color=zenburn.CYAN,
        line_width=4,
        alpha=0.9,
        legend_label="track",
    )
    hover_points = plot.scatter(
        "x", "y", source=path_source, size=4, color=zenburn.FG, alpha=0.2
    )
    selected_point = plot.scatter(
        "x",
        "y",
        source=indicator_source,
        size=18,
        color=zenburn.YELLOW,
        line_color=zenburn.INK,
        line_width=2,
    )

    plot.scatter(
        [xs[0]],
        [ys[0]],
        size=12,
        color=zenburn.GREEN,
        marker="circle",
        legend_label="start",
    )
    plot.scatter(
        [xs[-1]],
        [ys[-1]],
        size=12,
        color=zenburn.RED,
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
