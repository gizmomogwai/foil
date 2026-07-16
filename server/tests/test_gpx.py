from __future__ import annotations

from datetime import datetime
import gzip
import unittest
import xml.etree.ElementTree as ET

from server.gpx import average_location_center, parse_xml_bytes, to_pumpfoil_bytes


class ParseXmlTests(unittest.TestCase):
    def test_prefers_sample_heart_rates_and_falls_back_to_trackpoint_rates(self):
        xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="Foil"
     xmlns="http://www.topografix.com/GPX/1/1"
     xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1"
     xmlns:foil="urn:foil:gpx:1">
  <trk>
    <trkseg>
      <trkpt lat="47.0" lon="8.0">
        <ele>405.0</ele>
        <time>2026-05-11T10:00:05.000Z</time>
        <extensions>
          <gpxtpx:TrackPointExtension>
            <gpxtpx:hr>123</gpxtpx:hr>
          </gpxtpx:TrackPointExtension>
          <foil:samples speedMetersPerSecond="4.0" horizontalAccuracyMeters="5.0">
            <foil:heartRate time="2026-05-11T10:00:04.500Z" bpm="124.0"/>
            <foil:acceleration time="2026-05-11T10:00:05.000Z" x="0.1" y="0.2" z="0.3"/>
          </foil:samples>
        </extensions>
      </trkpt>
      <trkpt lat="47.1" lon="8.1">
        <time>2026-05-11T10:00:06.000Z</time>
        <extensions>
          <gpxtpx:TrackPointExtension>
            <gpxtpx:hr>125</gpxtpx:hr>
          </gpxtpx:TrackPointExtension>
        </extensions>
      </trkpt>
    </trkseg>
  </trk>
</gpx>"""

        recording = parse_xml_bytes(xml)

        self.assertEqual(len(recording.locations), 2)
        self.assertEqual(len(recording.heart_rates), 2)
        self.assertEqual(recording.heart_rates[0].bpm, 124.0)
        self.assertEqual(
            recording.heart_rates[0].time,
            datetime.fromisoformat("2026-05-11T10:00:04.500+00:00"),
        )
        self.assertEqual(recording.heart_rates[1].bpm, 125.0)
        self.assertEqual(
            recording.heart_rates[1].time,
            datetime.fromisoformat("2026-05-11T10:00:06+00:00"),
        )
        self.assertEqual(len(recording.accelerations), 1)

    def test_metadata_only_accelerations_are_supported(self):
        xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="Foil"
     xmlns="http://www.topografix.com/GPX/1/1"
     xmlns:foil="urn:foil:gpx:1">
  <metadata>
    <extensions>
      <foil:samples>
        <foil:acceleration time="2026-05-11T10:00:05.000Z" x="1.0" y="2.0" z="2.0"/>
      </foil:samples>
    </extensions>
  </metadata>
</gpx>"""

        recording = parse_xml_bytes(xml)

        self.assertEqual(recording.locations, [])
        self.assertEqual(recording.heart_rates, [])
        self.assertEqual(len(recording.accelerations), 1)

    def test_average_location_center_returns_arithmetic_mean(self):
        xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="Foil"
     xmlns="http://www.topografix.com/GPX/1/1">
  <trk>
    <trkseg>
      <trkpt lat="47.0" lon="8.0">
        <time>2026-05-11T10:00:05.000Z</time>
      </trkpt>
      <trkpt lat="47.2" lon="8.4">
        <time>2026-05-11T10:00:15.000Z</time>
      </trkpt>
      <trkpt lat="46.8" lon="7.6">
        <time>2026-05-11T10:00:25.000Z</time>
      </trkpt>
    </trkseg>
  </trk>
</gpx>"""

        recording = parse_xml_bytes(xml)
        center = average_location_center(recording.locations)

        self.assertIsNotNone(center)
        self.assertAlmostEqual(center.lat, 47.0)
        self.assertAlmostEqual(center.lon, 8.0)


class ToPumpfoilBytesTests(unittest.TestCase):
    FOIL_GPX = b"""<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="Foil"
     xmlns="http://www.topografix.com/GPX/1/1"
     xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1"
     xmlns:foil="urn:foil:gpx:1">
  <trk><trkseg>
    <trkpt lat="47.0" lon="8.0">
      <time>2026-05-11T10:00:05.000Z</time>
      <extensions>
        <foil:samples speedMetersPerSecond="4.0" horizontalAccuracyMeters="5.0">
          <foil:heartRate time="2026-05-11T10:00:04.500Z" bpm="142.0"/>
          <foil:acceleration time="2026-05-11T10:00:05.000Z" x="0.1" y="0.2" z="0.3"/>
        </foil:samples>
      </extensions>
    </trkpt>
    <trkpt lat="47.1" lon="8.1">
      <time>2026-05-11T10:00:06.000Z</time>
      <extensions>
        <gpxtpx:TrackPointExtension><gpxtpx:hr>99</gpxtpx:hr></gpxtpx:TrackPointExtension>
        <foil:samples>
          <foil:heartRate time="2026-05-11T10:00:05.500Z" bpm="143.0"/>
          <foil:acceleration time="2026-05-11T10:00:06.000Z" x="0.4" y="0.5" z="0.6"/>
        </foil:samples>
      </extensions>
    </trkpt>
  </trkseg></trk>
</gpx>"""

    def _parse(self, data: bytes) -> ET.Element:
        return ET.fromstring(data.lstrip(b"<?xml version='1.0' encoding='utf-8'?>").lstrip())

    def test_decompresses_gzip(self):
        gz = gzip.compress(self.FOIL_GPX)
        result = to_pumpfoil_bytes(gz)
        self.assertTrue(result.startswith(b"<?xml"))

    def test_injects_gpxtpx_hr_from_foil_heart_rate(self):
        result = to_pumpfoil_bytes(self.FOIL_GPX)
        root = ET.fromstring(result)
        ns = {
            "gpx": "http://www.topografix.com/GPX/1/1",
            "gpxtpx": "http://www.garmin.com/xmlschemas/TrackPointExtension/v1",
        }
        hrs = [el.text for el in root.findall(".//gpxtpx:hr", ns)]
        self.assertEqual(hrs[0], "142")

    def test_does_not_overwrite_existing_gpxtpx_hr(self):
        result = to_pumpfoil_bytes(self.FOIL_GPX)
        root = ET.fromstring(result)
        ns = {"gpxtpx": "http://www.garmin.com/xmlschemas/TrackPointExtension/v1"}
        hrs = [el.text for el in root.findall(".//gpxtpx:hr", ns)]
        self.assertEqual(hrs[1], "99")

    def test_removes_foil_heart_rate_elements(self):
        result = to_pumpfoil_bytes(self.FOIL_GPX)
        root = ET.fromstring(result)
        foil_hr = list(root.iter("{urn:foil:gpx:1}heartRate"))
        self.assertEqual(foil_hr, [])

    def test_preserves_acceleration_elements(self):
        result = to_pumpfoil_bytes(self.FOIL_GPX)
        root = ET.fromstring(result)
        accel = list(root.iter("{urn:foil:gpx:1}acceleration"))
        self.assertEqual(len(accel), 2)

    def test_plain_input_passes_through(self):
        result = to_pumpfoil_bytes(self.FOIL_GPX)
        self.assertFalse(result[:2] == b"\x1f\x8b")


if __name__ == "__main__":
    unittest.main()
