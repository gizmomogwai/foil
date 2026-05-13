from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Sequence

from bokeh.io import reset_output, save
from bokeh.layouts import column
from bokeh.models import (
    BoxAnnotation,
    ColumnDataSource,
    CrosshairTool,
    CustomJS,
    CustomJSHover,
    DatetimeTickFormatter,
    Div,
    HoverTool,
    Span,
)
from bokeh.plotting import figure
from bokeh.resources import CDN
import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.signal import savgol_filter

try:
    from .gpx import Location, Recording, load_recording
except ImportError:  # pragma: no cover - allows `python server/main.py`
    from gpx import Location, Recording, load_recording

PUMP_MIN_HEIGHT_G = 1.2
PUMP_MIN_DISTANCE_S = 0.30
PUMP_MIN_PROMINENCE = 0.15
PUMP_RATE_SIGMA_S = 15.0

RUN_MIN_SPEED_KMH = 5.0
RUN_MERGE_GAP_S = 15.0
RUN_MIN_DURATION_S = 5.0


@dataclass(slots=True, frozen=True)
class RunSummary:
    start: datetime
    end: datetime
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
    output_path = output_path or default_html_output_path(source_path)
    summary = save_recording_html(recording, output_path=output_path, title=title or source_path.name)
    return output_path, summary


def save_recording_html(recording: Recording, *, output_path: Path, title: str) -> PlotSummary:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    layout, summary = build_recording_layout(recording)
    reset_output()
    save(layout, filename=str(output_path), title=title, resources=CDN)
    return summary


def build_recording_layout(recording: Recording):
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
    plots = []
    x_range = None

    runs = detect_runs(recording.locations)
    pump_idx = np.array([], dtype=int)
    pump_times_all: list[datetime] = []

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
            line_color="tomato",
            line_dash="dashed",
            line_width=1.5,
            visible=False,
        )
        plot.add_layout(span)
        all_spans.append(span)
        return plot

    def _hover(extra_tooltips):
        return HoverTool(
            tooltips=[("time", "@x{%H:%M:%S.%3N}"), ("Δt", "@xms{custom}")] + extra_tooltips,
            formatters={"@x": "datetime", "@xms": delta_fmt},
            mode="vline",
        )

    if recording.locations:
        times = [location.time for location in recording.locations]
        speeds = [location.speed_kmh for location in recording.locations]
        source = _make_source(times, y=speeds)
        plot = _make_fig("Speed", "km/h")
        plot.line("x", "y", source=source, color="steelblue", line_width=1.5)

        run_colors = ["#cce5ff", "#fff3cc"]

        def _add_run_bands(fig):
            for index, run in enumerate(runs):
                fig.add_layout(
                    BoxAnnotation(
                        left=run["start"].timestamp() * 1000,
                        right=run["end"].timestamp() * 1000,
                        fill_color=run_colors[index % len(run_colors)],
                        fill_alpha=0.4,
                        line_color=None,
                    )
                )

        _add_run_bands(plot)
        plot.add_tools(_hover([("speed", "@y{0.2f} km/h")]))
        plots.append(plot)

        spd = np.clip(np.array(speeds, dtype=float), 0.0, None)
        ts_gps = np.array([location.time.timestamp() for location in recording.locations], dtype=float)
        dt_gps = float(np.median(np.diff(ts_gps))) if len(ts_gps) > 1 else 1.0
        fs_gps = 1.0 / dt_gps if dt_gps > 0 else 1.0

        tau_spd = 3.0
        alpha_spd = 1.0 - np.exp(-dt_gps / tau_spd)
        ema_spd = np.zeros_like(spd)
        ema_spd[0] = spd[0]
        for index in range(1, len(spd)):
            ema_spd[index] = alpha_spd * spd[index] + (1.0 - alpha_spd) * ema_spd[index - 1]
        source = _make_source(times, y=ema_spd.tolist())
        plot = _make_fig(f"Speed EMA  (τ = {tau_spd:.0f} s, α = {alpha_spd:.3f})", "km/h")
        plot.line("x", "y", source=source, color="coral", line_width=1.5)
        _add_run_bands(plot)
        plot.add_tools(_hover([("EMA speed", "@y{0.2f} km/h")]))
        plots.append(plot)

        speed_window = _bounded_odd_window(len(spd), max(5, int(round(5.0 * fs_gps)) | 1), minimum=5, polyorder=2)
        if speed_window is not None:
            sg_spd = savgol_filter(spd, window_length=speed_window, polyorder=2)
            sg_spd = np.clip(sg_spd, 0.0, None)
            source = _make_source(times, y=sg_spd.tolist())
            plot = _make_fig(
                f"Speed Savitzky-Golay  (window ≈ {speed_window / fs_gps:.1f} s, order 2)",
                "km/h",
            )
            plot.line("x", "y", source=source, color="goldenrod", line_width=1.5)
            _add_run_bands(plot)
            plot.add_tools(_hover([("SG speed", "@y{0.2f} km/h")]))
            plots.append(plot)

        sigma_spd = max(1.0, 2.0 * fs_gps)
        gauss_spd = gaussian_filter1d(spd, sigma=sigma_spd)
        source = _make_source(times, y=gauss_spd.tolist())
        plot = _make_fig("Speed Gaussian  (σ ≈ 2.0 s)", "km/h")
        plot.line("x", "y", source=source, color="mediumseagreen", line_width=1.5)
        _add_run_bands(plot)
        plot.add_tools(_hover([("Gauss speed", "@y{0.2f} km/h")]))
        plots.append(plot)

        altitude_points = [(location.time, location.ele) for location in recording.locations if location.ele is not None]
        if altitude_points:
            altitude_times, altitudes = zip(*altitude_points)
            source = _make_source(list(altitude_times), y=list(altitudes))
            plot = _make_fig("Altitude", "m")
            plot.line("x", "y", source=source, color="saddlebrown", line_width=1.5)
            plot.add_tools(_hover([("altitude", "@y{0.1f} m")]))
            plots.append(plot)

    if recording.heart_rates:
        times = [heart_rate.time for heart_rate in recording.heart_rates]
        bpms = [heart_rate.bpm for heart_rate in recording.heart_rates]
        source = _make_source(times, y=bpms)
        plot = _make_fig("Heart Rate", "bpm")
        plot.line("x", "y", source=source, color="crimson", line_width=1.5)
        plot.scatter("x", "y", source=source, color="crimson", size=5)
        plot.add_tools(_hover([("bpm", "@y{0.0f}")]))
        plots.append(plot)

    if recording.accelerations:
        times = [acceleration.time for acceleration in recording.accelerations]
        for axis, color in (("x", "steelblue"), ("y", "darkorange"), ("z", "seagreen")):
            values = [getattr(acceleration, axis) for acceleration in recording.accelerations]
            source = _make_source(times, y=values)
            plot = _make_fig(f"Acceleration {axis.upper()}", "g")
            plot.line("x", "y", source=source, color=color, line_width=0.5, alpha=0.85)
            plot.add_tools(_hover([(axis, "@y{0.4f} g")]))
            plots.append(plot)

        mags = np.array([acceleration.mag for acceleration in recording.accelerations], dtype=float)
        ts_sec = np.array([acceleration.time.timestamp() for acceleration in recording.accelerations], dtype=float)
        dt_median = float(np.median(np.diff(ts_sec))) if len(ts_sec) > 1 else 0.01
        fs = 1.0 / dt_median if dt_median > 0 else 100.0

        pump_idx = detect_pumps(mags, ts_sec, fs)
        pump_times_all = [recording.accelerations[index].time for index in pump_idx]

        source = _make_source(times, y=mags.tolist())
        plot = _make_fig("Acceleration Magnitude |a|", "g")
        plot.line("x", "y", source=source, color="mediumpurple", line_width=0.5, alpha=0.9)
        if len(pump_idx):
            pump_times = [times[index] for index in pump_idx]
            pump_mags = [float(mags[index]) for index in pump_idx]
            pump_source = _make_source(pump_times, y=pump_mags)
            plot.scatter(
                "x",
                "y",
                source=pump_source,
                color="tomato",
                size=8,
                marker="circle",
                legend_label="pump",
                alpha=0.8,
            )
            plot.legend.location = "top_left"
        plot.add_tools(_hover([("|a|", "@y{0.4f} g")]))
        plots.append(plot)

        window_fifth = _window_size(len(mags), 0.2, fs, minimum=3)
        window_half = _window_size(len(mags), 0.5, fs, minimum=3)
        window_one = _window_size(len(mags), 1.0, fs, minimum=5)

        mags_sq = mags**2

        def _rms(window: int):
            kernel = np.ones(window) / window
            return np.sqrt(np.convolve(mags_sq, kernel, mode="same"))

        rms = _rms(window_half)
        source = _make_source(times, y=rms.tolist())
        plot = _make_fig(f"Moving RMS  (window ≈ {window_half / fs:.2f} s)", "g")
        plot.line("x", "y", source=source, color="darkcyan", line_width=1.5)
        plot.add_tools(_hover([("RMS", "@y{0.4f} g")]))
        plots.append(plot)

        rms_short = _rms(window_fifth)
        source = _make_source(times, y=rms_short.tolist())
        plot = _make_fig(f"Moving RMS  (window ≈ {window_fifth / fs:.2f} s)", "g")
        plot.line("x", "y", source=source, color="teal", line_width=1.5)
        plot.add_tools(_hover([("RMS", "@y{0.4f} g")]))
        plots.append(plot)

        tau = 0.5
        alpha = 1.0 - np.exp(-dt_median / tau)
        ema = np.zeros_like(mags)
        ema[0] = mags[0]
        for index in range(1, len(mags)):
            ema[index] = alpha * mags[index] + (1.0 - alpha) * ema[index - 1]
        source = _make_source(times, y=ema.tolist())
        plot = _make_fig(f"EMA  (τ = {tau} s, α = {alpha:.3f})", "g")
        plot.line("x", "y", source=source, color="coral", line_width=1.5)
        plot.add_tools(_hover([("EMA", "@y{0.4f} g")]))
        plots.append(plot)

        accel_window = _bounded_odd_window(len(mags), window_one | 1, minimum=5, polyorder=3)
        if accel_window is not None:
            sg = savgol_filter(mags, window_length=accel_window, polyorder=3)
            sg = np.clip(sg, 0, None)
            source = _make_source(times, y=sg.tolist())
            plot = _make_fig(f"Savitzky-Golay  (window ≈ {accel_window / fs:.2f} s, order 3)", "g")
            plot.line("x", "y", source=source, color="goldenrod", line_width=1.5)
            plot.add_tools(_hover([("SG", "@y{0.4f} g")]))
            plots.append(plot)

        sigma = max(1.0, 0.2 * fs)
        gauss = gaussian_filter1d(mags.astype(float), sigma=sigma)
        source = _make_source(times, y=gauss.tolist())
        plot = _make_fig("Gaussian  (σ ≈ 0.2 s)", "g")
        plot.line("x", "y", source=source, color="mediumseagreen", line_width=1.5)
        plot.add_tools(_hover([("Gauss", "@y{0.4f} g")]))
        plots.append(plot)

        if len(pump_idx):
            step_times = [times[0]] + [times[index] for index in pump_idx] + [times[-1]]
            step_values = [0] + list(range(1, len(pump_idx) + 1)) + [len(pump_idx)]
            source = _make_source(step_times, y=step_values)
            plot = _make_fig("Cumulative Pump Count", "pumps")
            plot.step("x", "y", source=source, color="slateblue", line_width=2, mode="after")
            plot.add_tools(_hover([("count", "@y{0.0f}")]))
            plots.append(plot)

            pump_events = np.zeros(len(mags))
            pump_events[pump_idx] = 1.0
            rate_raw = gaussian_filter1d(pump_events.astype(float), sigma=PUMP_RATE_SIGMA_S * fs)
            rate_ppm = rate_raw * fs * 60
            source = _make_source(times, y=rate_ppm.tolist())
            plot = _make_fig("Pump Rate", "pumps / min")
            plot.line("x", "y", source=source, color="darkorchid", line_width=1.5)
            plot.add_tools(_hover([("rate", "@y{0.1f} p/min")]))
            plots.append(plot)

    run_summaries = tuple(
        RunSummary(
            start=run["start"],
            end=run["end"],
            pump_count=sum(1 for pump_time in pump_times_all if run["start"] <= pump_time <= run["end"]),
        )
        for run in runs
    )
    summary = PlotSummary(pump_count=int(len(pump_idx)), runs=run_summaries)

    if not plots:
        return Div(text="<p>No plottable data found.</p>"), summary

    crosshair = CrosshairTool(dimensions="height")
    for plot in plots:
        plot.add_tools(crosshair)

    tap_callback = CustomJS(
        args={"ref_source": ref_source, "spans": all_spans},
        code="""
            const x_ms = cb_obj.x;
            ref_source.data = {"ref": [x_ms]};
            for (let i = 0; i < spans.length; i++) {
                spans[i].location = x_ms;
                spans[i].visible  = true;
            }
        """,
    )
    for plot in plots:
        plot.js_on_event("tap", tap_callback)

    plots[0].title.text += "   ·   click to set reference time"
    return column(plots, sizing_mode="stretch_width"), summary


def _bounded_odd_window(sample_count: int, target_window: int, minimum: int, polyorder: int) -> int | None:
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
