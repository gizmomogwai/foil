from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest

from bokeh.models import DataTable, Div, HoverTool, Toggle
from bokeh.models.layouts import Column, Row

from server import zenburn
from server.geocoding import ResolvedTrackLocation
from server.gpx import Acceleration, HeartRate, Location, Recording
from server.gpx import TrackCenter
from server.plotting import _gps_distance_speed_kmh, build_recording_layout
from server.plotting import detect_glides


class BuildRecordingLayoutTests(unittest.TestCase):
    def test_layout_starts_with_summary_then_map_then_toggleable_graphs(self):
        start = datetime(2026, 5, 11, 10, 0, 5, tzinfo=timezone.utc)
        recording = Recording(
            locations=[
                Location(
                    time=start, lat=47.0, lon=8.0, ele=405.0, speed_kmh=14.4, hacc=5.0
                ),
                Location(
                    time=start + timedelta(seconds=60),
                    lat=47.003,
                    lon=8.0,
                    ele=406.0,
                    speed_kmh=18.0,
                    hacc=5.0,
                ),
                Location(
                    time=start + timedelta(seconds=120),
                    lat=47.006,
                    lon=8.0,
                    ele=407.0,
                    speed_kmh=16.2,
                    hacc=5.0,
                ),
                Location(
                    time=start + timedelta(seconds=180),
                    lat=47.009,
                    lon=8.0,
                    ele=408.0,
                    speed_kmh=19.8,
                    hacc=5.0,
                ),
            ],
            heart_rates=[
                HeartRate(time=start + timedelta(seconds=5), bpm=123.0),
                HeartRate(time=start + timedelta(seconds=175), bpm=131.0),
            ],
            accelerations=[
                Acceleration(
                    time=start + timedelta(seconds=1.0), x=0.3, y=0.0, z=0.0, mag=0.3
                ),
                Acceleration(
                    time=start + timedelta(seconds=1.2), x=0.4, y=0.0, z=0.0, mag=0.4
                ),
                Acceleration(
                    time=start + timedelta(seconds=1.4), x=0.6, y=0.0, z=0.0, mag=0.6
                ),
                Acceleration(
                    time=start + timedelta(seconds=1.6), x=2.8, y=0.0, z=0.0, mag=2.8
                ),
                Acceleration(
                    time=start + timedelta(seconds=1.8), x=0.6, y=0.0, z=0.0, mag=0.6
                ),
                Acceleration(
                    time=start + timedelta(seconds=2.0), x=0.4, y=0.0, z=0.0, mag=0.4
                ),
                Acceleration(
                    time=start + timedelta(seconds=2.2), x=0.3, y=0.0, z=0.0, mag=0.3
                ),
            ],
            rms_times_ms=[],
            rms_values=[],
        )

        layout, _ = build_recording_layout(recording)

        self.assertIsInstance(layout, Column)
        self.assertEqual(len(layout.children), 8)
        self.assertIsInstance(layout.children[0], Div)
        self.assertIn("Rough Data", layout.children[0].text)
        self.assertIn("<table", layout.children[0].text)
        self.assertIn("Distance", layout.children[0].text)
        self.assertIn("1.00 km", layout.children[0].text)
        self.assertIn("Max heart rate", layout.children[0].text)
        self.assertIn("131 bpm", layout.children[0].text)
        self.assertIsInstance(layout.children[1], Column)
        self.assertIn("Run Statistics", layout.children[1].children[0].text)
        self.assertIn("focus every chart", layout.children[1].children[0].text)
        self.assertIsInstance(layout.children[1].children[1], DataTable)
        self.assertEqual(
            [column.title for column in layout.children[1].children[1].columns],
            [
                "Run",
                "Duration",
                "Distance",
                "Pumps",
                "Glides",
            ],
        )
        self.assertEqual(
            layout.children[1].children[1].source.data["label"], ["Total", "Run 1"]
        )
        self.assertEqual(
            layout.children[1].children[1].source.data["duration"], ["3m 00s", "3m 00s"]
        )
        self.assertEqual(
            layout.children[1].children[1].source.data["distance"],
            ["1.00 km", "1.00 km"],
        )
        self.assertEqual(
            layout.children[1].children[1].source.data["pump_count"], ["1", "1"]
        )
        self.assertEqual(
            layout.children[1].children[1].source.data["glide_count"], ["1", "1"]
        )
        run_table_callback = (
            layout.children[1]
            .children[1]
            .source.selected.js_property_callbacks["change:indices"][0]
            .code
        )
        self.assertIn("time_range.start = effectiveStartMs;", run_table_callback)
        self.assertIn("time_range.end = effectiveEndMs;", run_table_callback)
        self.assertIn("let hasRunSelection = false;", run_table_callback)
        self.assertIn("if (!hasRunSelection) {", run_table_callback)
        self.assertIn("next[key] = [...source[key]];", run_table_callback)
        self.assertIn("const source = pump_count_full_source.data;", run_table_callback)
        self.assertNotIn("map_x_range.start = fullMapXStart;", run_table_callback)
        self.assertNotIn("map_x_range.end = fullMapXEnd;", run_table_callback)
        self.assertNotIn("map_y_range.start = fullMapYStart;", run_table_callback)
        self.assertNotIn("map_y_range.end = fullMapYEnd;", run_table_callback)
        self.assertIn("next.x.push(effectiveStartMs);", run_table_callback)
        self.assertIn("next.x.push(eventTime);", run_table_callback)
        self.assertIn("next.x.push(effectiveEndMs);", run_table_callback)
        self.assertNotIn("new Date(", run_table_callback)
        self.assertIn("glide_count", run_table_callback)
        self.assertEqual(layout.children[2].title.text, "Track Map")
        map_overlay_renderers = [
            renderer
            for renderer in layout.children[2].renderers
            if getattr(getattr(renderer, "glyph", None), "line_color", None)
            == zenburn.YELLOW
        ]
        self.assertTrue(
            any(
                len(renderer.data_source.data["x"]) == len(recording.locations)
                for renderer in map_overlay_renderers
            )
        )
        self.assertIsInstance(layout.children[3], Row)
        self.assertEqual(
            [child.label for child in layout.children[3].children],
            ["♥ Heart", "🪠 Accel", "🪁 Glide", "⚡ Speed"],
        )
        self.assertTrue(
            all(isinstance(child, Toggle) for child in layout.children[3].children)
        )

        self.assertIsInstance(layout.children[4], Column)
        self.assertFalse(layout.children[4].visible)
        self.assertEqual(layout.children[4].children[1].title.text, "Heart Rate")

        self.assertIsInstance(layout.children[5], Column)
        self.assertFalse(layout.children[5].visible)
        self.assertEqual(
            layout.children[5].children[1].title.text, "Acceleration Magnitude |a|"
        )
        self.assertIsInstance(layout.children[5].children[2], Toggle)
        self.assertEqual(layout.children[5].children[2].label, "Details (2)")
        self.assertIsInstance(layout.children[5].children[3], Column)
        self.assertFalse(layout.children[5].children[3].visible)
        self.assertEqual(
            [child.title.text for child in layout.children[5].children[3].children],
            [
                "Accumulated Pumps",
                "Pump Cadence",
            ],
        )

        self.assertIsInstance(layout.children[6], Column)
        self.assertFalse(layout.children[6].visible)
        self.assertEqual(layout.children[6].children[1].title.text, "Glide Phases")
        glide_hover_tools = [
            tool
            for tool in layout.children[6].children[1].tools
            if isinstance(tool, HoverTool)
        ]
        self.assertEqual(glide_hover_tools[0].tooltips, [("time", "@x{%H:%M:%S.%3N}"), ("duration", "@duration_label")])
        self.assertEqual(
            layout.children[6].children[1].renderers[0].data_source.data["duration_label"],
            ["2s", "3s"],
        )

        self.assertIsInstance(layout.children[7], Column)
        self.assertFalse(layout.children[7].visible)
        self.assertEqual(
            layout.children[7].children[1].title.text,
            "Speed   ·   click to set reference time and map marker",
        )
        speed_overlay_renderers = [
            renderer
            for renderer in layout.children[7].children[1].renderers
            if getattr(getattr(renderer, "glyph", None), "line_color", None)
            == zenburn.YELLOW
        ]
        self.assertTrue(
            any(
                len(renderer.data_source.data["x"]) == len(recording.locations)
                for renderer in speed_overlay_renderers
            )
        )
        speed_legend_labels = [
            item.label["value"]
            for item in layout.children[7].children[1].legend[0].items
        ]
        self.assertEqual(speed_legend_labels, ["Watch speed", "GPS distance speed"])
        speed_hover_tools = [
            tool
            for tool in layout.children[7].children[1].tools
            if isinstance(tool, HoverTool)
        ]
        self.assertEqual(len(speed_hover_tools), 1)
        self.assertEqual(
            speed_hover_tools[0].tooltips,
            [
                ("time", "@x{%H:%M:%S.%3N}"),
                ("GPS speed", "@gps_speed_kmh{0.2f} km/h"),
                ("speed", "@y{0.2f} km/h"),
            ],
        )
        self.assertNotIn("Δt", str(speed_hover_tools[0].tooltips))
        self.assertIsInstance(layout.children[7].children[2], Toggle)
        self.assertEqual(layout.children[7].children[2].label, "Details (3)")
        self.assertIsInstance(layout.children[7].children[3], Column)
        self.assertFalse(layout.children[7].children[3].visible)
        self.assertEqual(
            [child.title.text for child in layout.children[7].children[3].children],
            [
                "Speed EMA  (τ = 3 s, α = 1.000)",
                "Speed Savitzky-Golay  (window ≈ 180.0 s, order 2)",
                "Speed Gaussian  (σ ≈ 2.0 s)",
            ],
        )

    def test_detect_glides_starts_after_two_seconds_without_pumping(self):
        start = datetime(2026, 5, 11, 10, 0, 5, tzinfo=timezone.utc)
        runs = [{"start": start, "end": start + timedelta(seconds=10)}]
        pump_times = [start + timedelta(seconds=1), start + timedelta(seconds=5)]

        glides = detect_glides(runs, pump_times)

        self.assertEqual(len(glides), 2)
        self.assertEqual(glides[0]["start"], start + timedelta(seconds=3))
        self.assertEqual(glides[0]["end"], start + timedelta(seconds=5))
        self.assertEqual(glides[1]["start"], start + timedelta(seconds=7))
        self.assertEqual(glides[1]["end"], start + timedelta(seconds=10))

    def test_gps_distance_speed_matches_constant_motion_track(self):
        start = datetime(2026, 5, 11, 10, 0, 5, tzinfo=timezone.utc)
        meters_per_second = 2.5
        lat_step = meters_per_second / 111_111.0
        locations = [
            Location(
                time=start + timedelta(seconds=index),
                lat=47.0 + lat_step * index,
                lon=8.0,
                ele=405.0,
                speed_kmh=0.0,
                hacc=5.0,
            )
            for index in range(20)
        ]

        gps_speed = _gps_distance_speed_kmh(locations, smoothing_window_s=15.0)

        self.assertEqual(len(gps_speed), len(locations))
        self.assertTrue(all(value >= 0.0 for value in gps_speed))
        self.assertAlmostEqual(float(gps_speed[10]), 9.0, delta=0.4)
        self.assertAlmostEqual(float(gps_speed[-1]), 9.0, delta=0.4)

    def test_layout_summary_shows_resolved_location(self):
        start = datetime(2026, 5, 11, 10, 0, 5, tzinfo=timezone.utc)
        recording = Recording(
            locations=[
                Location(
                    time=start, lat=47.0, lon=8.0, ele=405.0, speed_kmh=14.4, hacc=5.0
                ),
                Location(
                    time=start + timedelta(seconds=60),
                    lat=47.003,
                    lon=8.0,
                    ele=406.0,
                    speed_kmh=18.0,
                    hacc=5.0,
                ),
            ],
            heart_rates=[],
            accelerations=[],
            rms_times_ms=[],
            rms_values=[],
        )

        layout, _ = build_recording_layout(
            recording,
            resolved_location=ResolvedTrackLocation(
                label="Lake Zurich",
                provider="overpass",
                kind="lake",
                center=TrackCenter(lat=47.0015, lon=8.0),
            ),
        )

        self.assertIn("Location", layout.children[0].text)
        self.assertIn("Lake Zurich", layout.children[0].text)


if __name__ == "__main__":
    unittest.main()
