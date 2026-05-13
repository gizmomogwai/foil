#!/usr/bin/env python3
"""Visualise all data from a Foil GPX / GPX.GZ recording using Bokeh."""

from __future__ import annotations

from pathlib import Path
import sys
import webbrowser

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from server.gpx import load_recording
from server.plotting import default_html_output_path, save_recording_html


def default_input_path() -> Path:
    data_dir = REPO_ROOT / "data"
    candidates = sorted(data_dir.glob("*.gpx.gz")) + sorted(data_dir.glob("*.gpx"))
    if not candidates:
        print("Usage: python3 scripts/plot_gpx.py <file.gpx[.gz]>")
        raise SystemExit(1)
    path = candidates[-1]
    print(f"No file given — using most-recent: {path.name}")
    return path


def plot(path: Path) -> None:
    print(f"Loading {path.name} …")
    recording = load_recording(path)
    print(
        f"  {len(recording.locations)} GPS points  |  "
        f"{len(recording.heart_rates)} HR samples  |  "
        f"{len(recording.accelerations)} acceleration samples"
    )

    out_path = default_html_output_path(path)
    summary = save_recording_html(recording, output_path=out_path, title=path.name)

    print(f"  Detected {summary.pump_count} pumps")
    if summary.runs:
        print(f"  Detected {len(summary.runs)} runs:")
        for index, run in enumerate(summary.runs, start=1):
            duration = (run.end - run.start).total_seconds()
            print(
                f"    Run {index}: "
                f"{run.start.strftime('%H:%M:%S')} → "
                f"{run.end.strftime('%H:%M:%S')}  "
                f"({duration:.0f} s)  –  {run.pump_count} pumps"
            )
    else:
        print("  No runs detected")

    print(f"Saved → {out_path}")
    webbrowser.open(out_path.resolve().as_uri())


if __name__ == "__main__":
    if len(sys.argv) >= 2:
        input_path = Path(sys.argv[1])
    else:
        input_path = default_input_path()

    if not input_path.exists():
        print(f"File not found: {input_path}")
        raise SystemExit(1)

    plot(input_path)
