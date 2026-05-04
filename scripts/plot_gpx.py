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
    ColumnDataSource, CrosshairTool, CustomJS, CustomJSHover,
    DatetimeTickFormatter, HoverTool, Span,
)
from bokeh.plotting import figure, output_file, show

NS = {
    "gpx": "http://www.topografix.com/GPX/1/1",
    "gpxtpx": "http://www.garmin.com/xmlschemas/TrackPointExtension/v1",
    "foil": "urn:foil:gpx:1",
}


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
        p.add_tools(_hover([("speed", "@y{0.2f} km/h")]))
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
        src = _make_source(times, y=mags.tolist())
        p = _make_fig("Acceleration Magnitude |a|", "g")
        p.line("x", "y", source=src, color="mediumpurple", line_width=0.5, alpha=0.9)
        p.add_tools(_hover([("|a|", "@y{0.4f} g")]))
        plots.append(p)

        # Estimate sample rate from median inter-sample interval
        ts_sec = np.array([r["time"].timestamp() for r in accelerations])
        dt_median = float(np.median(np.diff(ts_sec))) if len(ts_sec) > 1 else 0.01
        fs = 1.0 / dt_median  # Hz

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
