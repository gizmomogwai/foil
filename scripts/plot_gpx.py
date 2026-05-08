#!/usr/bin/env python3
"""Visualise all data from a Foil GPX / GPX.GZ recording using Bokeh.

Opens a self-contained HTML page in the browser. All panels share the same
time axis — zooming or panning one panel zooms / pans all the others.
A linked crosshair follows the cursor across every panel.

Usage:
    python3 scripts/plot_gpx.py [path/to/Foil-....gpx.gz]

If no file is given the most-recent file in data/ is used.
"""

import gzip
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.signal import savgol_filter

from bokeh.layouts import column
from bokeh.models import (
    BoxAnnotation, ColumnDataSource, CrosshairTool, CustomJS, CustomJSHover,
    DatetimeTickFormatter, HoverTool, Span,
)
from bokeh.plotting import figure, output_file, show

NS = {
    "gpx": "http://www.topografix.com/GPX/1/1",
    "gpxtpx": "http://www.garmin.com/xmlschemas/TrackPointExtension/v1",
    "foil": "urn:foil:gpx:1",
}

# ── Pump-detection tuning knobs ────────────────────────────────────────────────
PUMP_MIN_HEIGHT_G    = 1.2   # |a| must exceed this value (g) to qualify as a pump
PUMP_MIN_DISTANCE_S  = 0.30  # minimum seconds between two consecutive pumps (~3 Hz max)
PUMP_MIN_PROMINENCE  = 0.15  # peak must stand out by at least this much (g)
PUMP_RATE_SIGMA_S    = 15.0  # Gaussian σ for pump-rate smoothing (seconds)

# ── Run-detection tuning knobs ─────────────────────────────────────────────────
RUN_MIN_SPEED_KMH  = 5.0   # foil stall is ~11 km/h; below this is not foiling
RUN_MERGE_GAP_S    = 15.0   # gaps shorter than this are merged into the same run
RUN_MIN_DURATION_S = 5.0    # discard runs shorter than this


def detect_pumps(mags: np.ndarray, ts_sec: np.ndarray, fs: float) -> np.ndarray:
    """Return indices of pump peaks in the acceleration-magnitude signal.

    A light pre-smoothing (σ ≈ 0.1 s) removes sample-level noise before peak
    finding so that a single physical pump does not produce multiple adjacent hits.
    """
    from scipy.signal import find_peaks

    smoothed = gaussian_filter1d(mags.astype(float), sigma=max(1.0, 0.1 * fs))
    min_dist  = max(1, int(round(PUMP_MIN_DISTANCE_S * fs)))
    peak_idx, _ = find_peaks(
        smoothed,
        height=PUMP_MIN_HEIGHT_G,
        distance=min_dist,
        prominence=PUMP_MIN_PROMINENCE,
    )
    return peak_idx


def detect_runs(locations: list) -> list:
    """Return a list of runs detected from GPS speed data.

    Each run is a dict with keys 'start' and 'end' (datetime objects).
    A run is a continuous period where speed >= RUN_MIN_SPEED_KMH.
    Short gaps between segments are merged, and very short runs are discarded.
    """
    in_run = False
    run_start = None
    raw_segs = []

    for loc in locations:
        speed_kmh = loc["speed"] * 3.6
        t = loc["time"]
        if not in_run and speed_kmh >= RUN_MIN_SPEED_KMH:
            in_run = True
            run_start = t
        elif in_run and speed_kmh < RUN_MIN_SPEED_KMH:
            in_run = False
            raw_segs.append([run_start, t])
    if in_run and raw_segs is not None:
        raw_segs.append([run_start, locations[-1]["time"]])

    if not raw_segs:
        return []

    # Merge segments separated by short gaps
    merged = [raw_segs[0]]
    for seg_start, seg_end in raw_segs[1:]:
        gap = (seg_start - merged[-1][1]).total_seconds()
        if gap <= RUN_MERGE_GAP_S:
            merged[-1][1] = seg_end
        else:
            merged.append([seg_start, seg_end])

    return [
        {"start": s, "end": e}
        for s, e in merged
        if (e - s).total_seconds() >= RUN_MIN_DURATION_S
    ]


def _parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _collect_samples(el):
    """Return (heart_rates, accelerations) from a <foil:samples> element."""
    hrs, accs = [], []
    for hr in el.findall("foil:heartRate", NS):
        hrs.append({"time": _parse_iso(hr.get("time")), "bpm": float(hr.get("bpm"))})
    for acc in el.findall("foil:acceleration", NS):
        accs.append({
            "time": _parse_iso(acc.get("time")),
            "x": float(acc.get("x")),
            "y": float(acc.get("y")),
            "z": float(acc.get("z")),
        })
    return hrs, accs


def load(path: Path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as f:
        root = ET.parse(f).getroot()

    locations, heart_rates, accelerations = [], [], []

    # Track points
    for trkpt in root.findall(".//gpx:trkseg/gpx:trkpt", NS):
        t = _parse_iso(trkpt.findtext("gpx:time", namespaces=NS))
        lat = float(trkpt.get("lat"))
        lon = float(trkpt.get("lon"))
        ele_el = trkpt.find("gpx:ele", NS)
        ele = float(ele_el.text) if ele_el is not None else None

        samples_el = trkpt.find(".//foil:samples", NS)
        speed = float(samples_el.get("speedMetersPerSecond", 0)) if samples_el is not None else 0.0
        hacc = float(samples_el.get("horizontalAccuracyMeters", -1)) if samples_el is not None else -1.0

        locations.append({"time": t, "lat": lat, "lon": lon, "ele": ele, "speed": speed, "hacc": hacc})

        if samples_el is not None:
            hrs, accs = _collect_samples(samples_el)
            heart_rates.extend(hrs)
            accelerations.extend(accs)

    # GPS-less recordings store samples in <metadata>
    meta_samples = root.find(".//gpx:metadata/gpx:extensions/foil:samples", NS)
    if meta_samples is not None:
        hrs, accs = _collect_samples(meta_samples)
        heart_rates.extend(hrs)
        accelerations.extend(accs)

    locations.sort(key=lambda r: r["time"])
    heart_rates.sort(key=lambda r: r["time"])
    accelerations.sort(key=lambda r: r["time"])

    return locations, heart_rates, accelerations


def plot(path: Path):
    print(f"Loading {path.name} …")
    locations, heart_rates, accelerations = load(path)

    print(f"  {len(locations)} GPS points  |  "
          f"{len(heart_rates)} HR samples  |  "
          f"{len(accelerations)} acceleration samples")

    # ── Run detection ──────────────────────────────────────────────────────────
    runs = detect_runs(locations)
    # (pump counts per run are filled in after pump detection below)

    dt_fmt = DatetimeTickFormatter(
        seconds="%H:%M:%S",
        minutes="%H:%M:%S",
        hours="%H:%M",
        hourmin="%H:%M",
    )
    TOOLS = "pan,box_zoom,wheel_zoom,reset,save"
    PANEL_H = 250

    # ── Shared reference-time state ────────────────────────────────────────
    # ref_source holds one value: the reference timestamp in ms since epoch.
    # all_spans collects one Span per panel; all are updated together on tap.
    ref_source = ColumnDataSource(data={"ref": [0]})
    all_spans: list = []

    # CustomJSHover: formats @xms as Δt from the reference (e.g. +0:03.142)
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

    plots = []
    x_range = None

    def _make_source(times, **cols):
        """ColumnDataSource with x (datetime), xms (ms since epoch), + extra cols."""
        xms = [t.timestamp() * 1000 for t in times]
        return ColumnDataSource(data={"x": list(times), "xms": xms, **cols})

    def _make_fig(title: str, ylabel: str) -> figure:
        nonlocal x_range
        kw = {"x_range": x_range} if x_range is not None else {}
        p = figure(
            title=title,
            height=PANEL_H,
            sizing_mode="stretch_width",
            x_axis_type="datetime",
            tools=TOOLS,
            **kw,
        )
        if x_range is None:
            x_range = p.x_range
        p.xaxis.formatter = dt_fmt
        p.yaxis.axis_label = ylabel
        p.grid.grid_line_alpha = 0.3
        p.toolbar.logo = None
        # Each panel gets its own Span; all are driven by the same tap callback.
        span = Span(
            location=0, dimension="height",
            line_color="tomato", line_dash="dashed", line_width=1.5, visible=False,
        )
        p.add_layout(span)
        all_spans.append(span)
        return p

    def _hover(extra_tooltips):
        return HoverTool(
            tooltips=[
                ("time", "@x{%H:%M:%S.%3N}"),
                ("Δt",   "@xms{custom}"),
            ] + extra_tooltips,
            formatters={"@x": "datetime", "@xms": delta_fmt},
            mode="vline",
        )

    # ── Speed ──────────────────────────────────────────────────────────────
    if locations:
        times  = [r["time"] for r in locations]
        speeds = [r["speed"] * 3.6 for r in locations]
        src = _make_source(times, y=speeds)
        p = _make_fig("Speed", "km/h")
        p.line("x", "y", source=src, color="steelblue", line_width=1.5)
        # Mark each detected run with a shaded band
        run_colors = ["#cce5ff", "#fff3cc"]
        for i, run in enumerate(runs):
            p.add_layout(BoxAnnotation(
                left=run["start"].timestamp() * 1000,
                right=run["end"].timestamp() * 1000,
                fill_color=run_colors[i % len(run_colors)],
                fill_alpha=0.4,
                line_color=None,
            ))
        p.add_tools(_hover([("speed", "@y{0.2f} km/h")]))
        plots.append(p)

        # ── Smoothed speed panels ───────────────────────────────────────────
        # Clip to ≥ 0 km/h before smoothing (CLLocation reports -1 for invalid fixes).
        spd = np.clip(np.array(speeds, dtype=float), 0.0, None)

        # Estimate GPS sample rate from median inter-sample interval.
        ts_gps = np.array([r["time"].timestamp() for r in locations])
        dt_gps = float(np.median(np.diff(ts_gps))) if len(ts_gps) > 1 else 1.0
        fs_gps = 1.0 / dt_gps  # Hz  (typically ~1 Hz)

        def _add_run_bands(fig):
            for i, run in enumerate(runs):
                fig.add_layout(BoxAnnotation(
                    left=run["start"].timestamp() * 1000,
                    right=run["end"].timestamp() * 1000,
                    fill_color=run_colors[i % len(run_colors)],
                    fill_alpha=0.4,
                    line_color=None,
                ))

        # ── EMA  (τ = 3 s) ─────────────────────────────────────────────────
        tau_spd = 3.0  # seconds
        alpha_spd = 1.0 - np.exp(-dt_gps / tau_spd)
        ema_spd = np.zeros_like(spd)
        ema_spd[0] = spd[0]
        for i in range(1, len(spd)):
            ema_spd[i] = alpha_spd * spd[i] + (1.0 - alpha_spd) * ema_spd[i - 1]
        src = _make_source(times, y=ema_spd.tolist())
        p = _make_fig(f"Speed EMA  (τ = {tau_spd:.0f} s, α = {alpha_spd:.3f})", "km/h")
        p.line("x", "y", source=src, color="coral", line_width=1.5)
        _add_run_bands(p)
        p.add_tools(_hover([("EMA speed", "@y{0.2f} km/h")]))
        plots.append(p)

        # ── Savitzky-Golay  (window ≈ 5 s, poly order 2) ───────────────────
        win_spd = max(5, int(round(5.0 * fs_gps)) | 1)  # odd, ≥ 5 samples
        sg_spd = savgol_filter(spd, window_length=win_spd, polyorder=2)
        sg_spd = np.clip(sg_spd, 0.0, None)
        src = _make_source(times, y=sg_spd.tolist())
        p = _make_fig(f"Speed Savitzky-Golay  (window ≈ {win_spd / fs_gps:.1f} s, order 2)", "km/h")
        p.line("x", "y", source=src, color="goldenrod", line_width=1.5)
        _add_run_bands(p)
        p.add_tools(_hover([("SG speed", "@y{0.2f} km/h")]))
        plots.append(p)

        # ── Gaussian  (σ ≈ 2 s) ────────────────────────────────────────────
        sigma_spd = 2.0 * fs_gps  # σ in samples
        gauss_spd = gaussian_filter1d(spd, sigma=max(1.0, sigma_spd))
        src = _make_source(times, y=gauss_spd.tolist())
        p = _make_fig(f"Speed Gaussian  (σ ≈ 2.0 s)", "km/h")
        p.line("x", "y", source=src, color="mediumseagreen", line_width=1.5)
        _add_run_bands(p)
        p.add_tools(_hover([("Gauss speed", "@y{0.2f} km/h")]))
        plots.append(p)

        # ── Altitude ───────────────────────────────────────────────────────
        pts = [(r["time"], r["ele"]) for r in locations if r["ele"] is not None]
        if pts:
            t, e = zip(*pts)
            src = _make_source(list(t), y=list(e))
            p = _make_fig("Altitude", "m")
            p.line("x", "y", source=src, color="saddlebrown", line_width=1.5)
            p.add_tools(_hover([("altitude", "@y{0.1f} m")]))
            plots.append(p)

    # ── Heart rate ─────────────────────────────────────────────────────────
    if heart_rates:
        times = [r["time"] for r in heart_rates]
        bpms  = [r["bpm"]  for r in heart_rates]
        src = _make_source(times, y=bpms)
        p = _make_fig("Heart Rate", "bpm")
        p.line("x", "y", source=src, color="crimson", line_width=1.5)
        p.scatter("x", "y", source=src, color="crimson", size=5)
        p.add_tools(_hover([("bpm", "@y{0.0f}")]))
        plots.append(p)

    # ── Acceleration (one panel per axis) ──────────────────────────────────
    if accelerations:
        times = [r["time"] for r in accelerations]
        for axis, color in (("x", "steelblue"), ("y", "darkorange"), ("z", "seagreen")):
            vals = [r[axis] for r in accelerations]
            src = _make_source(times, y=vals)
            p = _make_fig(f"Acceleration {axis.upper()}", "g")
            p.line("x", "y", source=src, color=color, line_width=0.5, alpha=0.85)
            p.add_tools(_hover([(axis, "@y{0.4f} g")]))
            plots.append(p)

        # ── Acceleration magnitude ─────────────────────────────────────────
        mags = np.array([(r["x"]**2 + r["y"]**2 + r["z"]**2) ** 0.5 for r in accelerations])

        # Estimate sample rate from median inter-sample interval
        ts_sec = np.array([r["time"].timestamp() for r in accelerations])
        dt_median = float(np.median(np.diff(ts_sec))) if len(ts_sec) > 1 else 0.01
        fs = 1.0 / dt_median  # Hz

        # ── Pump detection ─────────────────────────────────────────────────
        pump_idx = detect_pumps(mags, ts_sec, fs)
        pump_times_all = [accelerations[i]["time"] for i in pump_idx]

        # ── Run summary ────────────────────────────────────────────────────
        print(f"  Detected {len(pump_idx)} pumps")
        if runs:
            print(f"  Detected {len(runs)} runs:")
            for i, run in enumerate(runs):
                dur = (run["end"] - run["start"]).total_seconds()
                n_pumps = sum(
                    1 for pt in pump_times_all
                    if run["start"] <= pt <= run["end"]
                )
                print(
                    f"    Run {i + 1}: "
                    f"{run['start'].strftime('%H:%M:%S')} → "
                    f"{run['end'].strftime('%H:%M:%S')}  "
                    f"({dur:.0f} s)  –  {n_pumps} pumps"
                )
        else:
            print("  No runs detected")

        src = _make_source(times, y=mags.tolist())
        p = _make_fig("Acceleration Magnitude |a|", "g")
        p.line("x", "y", source=src, color="mediumpurple", line_width=0.5, alpha=0.9)
        if len(pump_idx):
            pump_times = [times[i] for i in pump_idx]
            pump_mags  = [float(mags[i]) for i in pump_idx]
            pump_src   = _make_source(pump_times, y=pump_mags)
            p.scatter("x", "y", source=pump_src, color="tomato", size=8,
                      marker="circle", legend_label="pump", alpha=0.8)
            p.legend.location = "top_left"
        p.add_tools(_hover([("|a|", "@y{0.4f} g")]))
        plots.append(p)

        # Window sizes: ~0.2 s, ~0.5 s, ~1.0 s
        win_fifth = max(3, int(round(0.2 * fs)) | 1)   # nearest odd integer
        win_half  = max(3, int(round(0.5 * fs)) | 1)
        win_one   = max(5, int(round(1.0 * fs)) | 1)

        mags_sq = mags ** 2

        def _rms(window: int):
            kernel = np.ones(window) / window
            return np.sqrt(np.convolve(mags_sq, kernel, mode="same"))

        # ── Moving RMS (0.5 s window) ──────────────────────────────────────
        rms = _rms(win_half)
        src = _make_source(times, y=rms.tolist())
        p = _make_fig(f"Moving RMS  (window ≈ {win_half / fs:.2f} s)", "g")
        p.line("x", "y", source=src, color="darkcyan", line_width=1.5)
        p.add_tools(_hover([("RMS", "@y{0.4f} g")]))
        plots.append(p)

        # ── Moving RMS (0.2 s window) ──────────────────────────────────────
        rms2 = _rms(win_fifth)
        src = _make_source(times, y=rms2.tolist())
        p = _make_fig(f"Moving RMS  (window ≈ {win_fifth / fs:.2f} s)", "g")
        p.line("x", "y", source=src, color="teal", line_width=1.5)
        p.add_tools(_hover([("RMS", "@y{0.4f} g")]))
        plots.append(p)

        # ── Exponential Moving Average ─────────────────────────────────────
        # alpha controls responsiveness; ~0.5 s time-constant → alpha = 1 - e^(-dt/τ)
        tau = 0.5  # seconds
        alpha = 1.0 - np.exp(-dt_median / tau)
        ema = np.zeros_like(mags)
        ema[0] = mags[0]
        for i in range(1, len(mags)):
            ema[i] = alpha * mags[i] + (1.0 - alpha) * ema[i - 1]
        src = _make_source(times, y=ema.tolist())
        p = _make_fig(f"EMA  (τ = {tau} s, α = {alpha:.3f})", "g")
        p.line("x", "y", source=src, color="coral", line_width=1.5)
        p.add_tools(_hover([("EMA", "@y{0.4f} g")]))
        plots.append(p)

        # ── Savitzky-Golay (1 s window, poly order 3) ─────────────────────
        # Fits a low-degree polynomial over a sliding window; preserves peaks.
        sg = savgol_filter(mags, window_length=win_one, polyorder=3)
        sg = np.clip(sg, 0, None)  # magnitude can't be negative
        src = _make_source(times, y=sg.tolist())
        p = _make_fig(f"Savitzky-Golay  (window ≈ {win_one / fs:.2f} s, order 3)", "g")
        p.line("x", "y", source=src, color="goldenrod", line_width=1.5)
        p.add_tools(_hover([("SG", "@y{0.4f} g")]))
        plots.append(p)

        # ── Gaussian (σ ≈ 0.2 s) ──────────────────────────────────────────
        # Symmetric kernel → zero phase-shift (no lag).
        sigma = 0.2 * fs  # σ in samples
        gauss = gaussian_filter1d(mags.astype(float), sigma=sigma)
        src = _make_source(times, y=gauss.tolist())
        p = _make_fig(f"Gaussian  (σ ≈ 0.2 s)", "g")
        p.line("x", "y", source=src, color="mediumseagreen", line_width=1.5)
        p.add_tools(_hover([("Gauss", "@y{0.4f} g")]))
        plots.append(p)

        # ── Cumulative pump count ──────────────────────────────────────────
        if len(pump_idx):
            step_times = [times[0]] + [times[i] for i in pump_idx] + [times[-1]]
            step_vals  = [0] + list(range(1, len(pump_idx) + 1)) + [len(pump_idx)]
            cum_src = _make_source(step_times, y=step_vals)
            p = _make_fig("Cumulative Pump Count", "pumps")
            p.step("x", "y", source=cum_src, color="slateblue", line_width=2, mode="after")
            p.add_tools(_hover([("count", "@y{0.0f}")]))
            plots.append(p)

        # ── Pump rate (pumps / min) ────────────────────────────────────────
        if len(pump_idx):
            pump_events = np.zeros(len(mags))
            pump_events[pump_idx] = 1.0
            rate_raw = gaussian_filter1d(pump_events.astype(float),
                                         sigma=PUMP_RATE_SIGMA_S * fs)
            rate_ppm = rate_raw * fs * 60  # convert: per-sample density → per-minute
            src = _make_source(times, y=rate_ppm.tolist())
            p = _make_fig("Pump Rate", "pumps / min")
            p.line("x", "y", source=src, color="darkorchid", line_width=1.5)
            p.add_tools(_hover([("rate", "@y{0.1f} p/min")]))
            plots.append(p)

    if not plots:
        print("No plottable data found.")
        return

    # ── Linked crosshair ───────────────────────────────────────────────────
    crosshair = CrosshairTool(dimensions="height")
    for p in plots:
        p.add_tools(crosshair)

    # ── Tap → set reference time (red dashed line + Δt in hover) ──────────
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
    for p in plots:
        p.js_on_event("tap", tap_callback)

    # Hint in the first panel title
    plots[0].title.text += "   ·   click to set reference time"

    # Build output file name (strip .gpx.gz or .gpx)
    name = path.name
    stem = name[:-7] if name.endswith(".gpx.gz") else (name[:-4] if name.endswith(".gpx") else name)
    out_path = path.parent / (stem + ".html")

    output_file(str(out_path), title=path.name)
    show(column(plots, sizing_mode="stretch_width"))
    print(f"Saved → {out_path}")


if __name__ == "__main__":
    if len(sys.argv) >= 2:
        path = Path(sys.argv[1])
    else:
        data_dir = Path(__file__).parent.parent / "data"
        candidates = sorted(data_dir.glob("*.gpx.gz")) + sorted(data_dir.glob("*.gpx"))
        if not candidates:
            print("Usage: python3 scripts/plot_gpx.py <file.gpx[.gz]>")
            sys.exit(1)
        path = candidates[-1]
        print(f"No file given — using most-recent: {path.name}")

    if not path.exists():
        print(f"File not found: {path}")
        sys.exit(1)

    plot(path)
