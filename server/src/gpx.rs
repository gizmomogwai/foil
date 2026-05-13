// gpx.rs — parse a Foil .gpx.gz file into typed structs ready for JSON serialisation.
//
// The parser is a simple state-machine over the quick-xml event stream; it does not
// build a full DOM. It extracts track points (lat/lon/ele/speed/time), track-point
// heart rate from gpxtpx:hr, and accelerometer samples from foil:samples.
use flate2::read::GzDecoder;
use quick_xml::Reader;
use quick_xml::events::Event;
use serde::Serialize;
use std::io::{BufReader, Read};

#[derive(Debug, Serialize, Clone)]
pub struct Location {
    /// Unix timestamp in milliseconds (for JS Date / uPlot)
    pub time_ms: f64,
    pub lat: f64,
    pub lon: f64,
    /// None when vertical accuracy is unavailable
    pub ele: Option<f64>,
    pub speed_kmh: f64,
    pub hacc: f64,
}

#[derive(Debug, Serialize, Clone)]
pub struct HeartRate {
    pub time_ms: f64,
    pub bpm: f64,
}

#[derive(Debug, Serialize, Clone)]
pub struct Acceleration {
    pub time_ms: f64,
    pub x: f64,
    pub y: f64,
    pub z: f64,
    /// Euclidean magnitude √(x²+y²+z²)
    pub mag: f64,
}

#[derive(Debug, Serialize)]
pub struct Recording {
    pub locations: Vec<Location>,
    pub heart_rates: Vec<HeartRate>,
    pub accelerations: Vec<Acceleration>,
    /// Moving RMS of magnitude over ≈0.5 s window (server-side pre-computed)
    pub rms_times_ms: Vec<f64>,
    pub rms_values: Vec<f64>,
}

// ── Public entry point ────────────────────────────────────────────────────────

pub fn parse_gpx_gz(bytes: &[u8]) -> Result<Recording, Box<dyn std::error::Error + Send + Sync>> {
    let gz = GzDecoder::new(bytes);
    let mut xml_bytes = Vec::new();
    BufReader::new(gz).read_to_end(&mut xml_bytes)?;
    parse_xml(&xml_bytes)
}

// ── XML state machine ─────────────────────────────────────────────────────────

#[derive(PartialEq)]
enum State {
    Root,
    InTrkpt {
        lat: f64,
        lon: f64,
        ele: Option<f64>,
    },
    InTrkptEle {
        lat: f64,
        lon: f64,
    },
    InTrkptTime {
        lat: f64,
        lon: f64,
        ele: Option<f64>,
    },
    // Pending location: waiting for foil:samples attributes inside the trkpt
    PendingLocation {
        lat: f64,
        lon: f64,
        ele: Option<f64>,
        time_ms: f64,
    },
    InTrkptHeartRate {
        lat: f64,
        lon: f64,
        ele: Option<f64>,
        time_ms: f64,
    },
}

fn parse_xml(xml: &[u8]) -> Result<Recording, Box<dyn std::error::Error + Send + Sync>> {
    let mut reader = Reader::from_reader(xml);
    reader.config_mut().trim_text(true);

    let mut locations: Vec<Location> = Vec::new();
    let mut heart_rates: Vec<HeartRate> = Vec::new();
    let mut accelerations: Vec<Acceleration> = Vec::new();

    let mut state = State::Root;
    let mut buf = Vec::new();

    loop {
        match reader.read_event_into(&mut buf)? {
            Event::Start(e) | Event::Empty(e) => {
                let local = local_name(e.name().as_ref());
                match local.as_str() {
                    // ── <trkpt lat="…" lon="…"> ──────────────────────────
                    "trkpt" => {
                        let lat = attr_f64(&e, b"lat").unwrap_or(0.0);
                        let lon = attr_f64(&e, b"lon").unwrap_or(0.0);
                        state = State::InTrkpt {
                            lat,
                            lon,
                            ele: None,
                        };
                    }
                    // ── <ele> inside trkpt ───────────────────────────────
                    "ele" => {
                        if let State::InTrkpt { lat, lon, .. } = state {
                            state = State::InTrkptEle { lat, lon };
                        }
                    }
                    // ── <time> inside trkpt ──────────────────────────────
                    "time" => {
                        if let State::InTrkpt { lat, lon, ele } = state {
                            state = State::InTrkptTime { lat, lon, ele };
                        }
                    }
                    // ── <foil:samples speedMetersPerSecond="…" …> ────────
                    "samples" => {
                        if let State::PendingLocation {
                            lat,
                            lon,
                            ele,
                            time_ms,
                        } = state
                        {
                            let speed_ms = attr_f64(&e, b"speedMetersPerSecond").unwrap_or(0.0);
                            let hacc = attr_f64(&e, b"horizontalAccuracyMeters").unwrap_or(-1.0);
                            locations.push(Location {
                                time_ms,
                                lat,
                                lon,
                                ele,
                                speed_kmh: speed_ms * 3.6,
                                hacc,
                            });
                            state = State::PendingLocation {
                                lat,
                                lon,
                                ele,
                                time_ms,
                            };
                        }
                    }
                    // ── <gpxtpx:hr>…</gpxtpx:hr> inside trkpt ─────────────
                    "hr" => {
                        if let State::PendingLocation {
                            lat,
                            lon,
                            ele,
                            time_ms,
                        } = state
                        {
                            state = State::InTrkptHeartRate {
                                lat,
                                lon,
                                ele,
                                time_ms,
                            };
                        }
                    }
                    // ── <foil:acceleration time="…" x y z /> ─────────────
                    "acceleration" => {
                        if let (Some(t), Some(x), Some(y), Some(z)) = (
                            attr_iso_ms(&e, b"time"),
                            attr_f64(&e, b"x"),
                            attr_f64(&e, b"y"),
                            attr_f64(&e, b"z"),
                        ) {
                            let mag = (x * x + y * y + z * z).sqrt();
                            accelerations.push(Acceleration {
                                time_ms: t,
                                x,
                                y,
                                z,
                                mag,
                            });
                        }
                    }
                    _ => {}
                }
            }

            Event::Text(e) => {
                let text = e.unescape()?.trim().to_string();
                match state {
                    State::InTrkptEle { lat, lon } => {
                        let ele = text.parse::<f64>().ok();
                        state = State::InTrkpt { lat, lon, ele };
                    }
                    State::InTrkptTime { lat, lon, ele } => {
                        if let Some(ms) = parse_iso_ms(&text) {
                            state = State::PendingLocation {
                                lat,
                                lon,
                                ele,
                                time_ms: ms,
                            };
                        }
                    }
                    State::InTrkptHeartRate {
                        lat,
                        lon,
                        ele,
                        time_ms,
                    } => {
                        if let Ok(bpm) = text.parse::<f64>() {
                            heart_rates.push(HeartRate { time_ms, bpm });
                        }
                        state = State::PendingLocation {
                            lat,
                            lon,
                            ele,
                            time_ms,
                        };
                    }
                    _ => {}
                }
            }

            Event::End(e) => {
                let local = local_name(e.name().as_ref());
                match local.as_str() {
                    "trkpt" => {
                        state = State::Root;
                    }
                    "hr" => {
                        if let State::InTrkptHeartRate {
                            lat,
                            lon,
                            ele,
                            time_ms,
                        } = state
                        {
                            state = State::PendingLocation {
                                lat,
                                lon,
                                ele,
                                time_ms,
                            };
                        }
                    }
                    _ => {}
                }
            }

            Event::Eof => break,
            _ => {}
        }
        buf.clear();
    }

    locations.sort_by(|a, b| a.time_ms.partial_cmp(&b.time_ms).unwrap());
    heart_rates.sort_by(|a, b| a.time_ms.partial_cmp(&b.time_ms).unwrap());
    accelerations.sort_by(|a, b| a.time_ms.partial_cmp(&b.time_ms).unwrap());

    let (rms_times_ms, rms_values) = compute_rms(&accelerations, 0.5);

    Ok(Recording {
        locations,
        heart_rates,
        accelerations,
        rms_times_ms,
        rms_values,
    })
}

// ── RMS computation ───────────────────────────────────────────────────────────

/// Compute moving RMS of acceleration magnitude over a window of `window_secs` seconds.
/// Returns (timestamps_ms, rms_values) matching the original acceleration sample count.
fn compute_rms(accs: &[Acceleration], window_secs: f64) -> (Vec<f64>, Vec<f64>) {
    if accs.len() < 2 {
        return (vec![], vec![]);
    }
    // Estimate sample rate from median interval
    let mut intervals: Vec<f64> = accs
        .windows(2)
        .map(|w| (w[1].time_ms - w[0].time_ms) / 1000.0)
        .filter(|&d| d > 0.0)
        .collect();
    intervals.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let dt = if intervals.is_empty() {
        0.01
    } else {
        intervals[intervals.len() / 2]
    };
    let fs = 1.0 / dt;
    let half_win = ((window_secs * fs / 2.0).round() as usize).max(1);

    let mags: Vec<f64> = accs.iter().map(|a| a.mag).collect();
    let mags_sq: Vec<f64> = mags.iter().map(|m| m * m).collect();
    let n = mags.len();

    let mut rms_values = Vec::with_capacity(n);
    for i in 0..n {
        let lo = i.saturating_sub(half_win);
        let hi = (i + half_win + 1).min(n);
        let window_len = hi - lo;
        let sum_sq: f64 = mags_sq[lo..hi].iter().sum();
        rms_values.push((sum_sq / window_len as f64).sqrt());
    }

    let times_ms: Vec<f64> = accs.iter().map(|a| a.time_ms).collect();
    (times_ms, rms_values)
}

// ── Attribute helpers ─────────────────────────────────────────────────────────

fn local_name(name: &[u8]) -> String {
    let s = std::str::from_utf8(name).unwrap_or("");
    // Strip namespace prefix "prefix:"
    if let Some(pos) = s.rfind(':') {
        s[pos + 1..].to_string()
    } else {
        s.to_string()
    }
}

fn attr_f64(e: &quick_xml::events::BytesStart, key: &[u8]) -> Option<f64> {
    e.attributes()
        .flatten()
        .find(|a| a.key.as_ref() == key)
        .and_then(|a| std::str::from_utf8(a.value.as_ref()).ok()?.parse().ok())
}

fn attr_iso_ms(e: &quick_xml::events::BytesStart, key: &[u8]) -> Option<f64> {
    e.attributes()
        .flatten()
        .find(|a| a.key.as_ref() == key)
        .and_then(|a| {
            let s = std::str::from_utf8(a.value.as_ref()).ok()?;
            parse_iso_ms(s)
        })
}

fn parse_iso_ms(s: &str) -> Option<f64> {
    // Handles "2026-05-03T16:20:47.509Z" and "+00:00" offset variants.
    // We parse manually to avoid a chrono/time dependency.
    let s = s.trim_end_matches('Z').trim_end_matches("+00:00");
    // Format: YYYY-MM-DDTHH:MM:SS[.sss]
    let (date_part, time_part) = s.split_once('T')?;
    let mut dp = date_part.splitn(3, '-');
    let year: i64 = dp.next()?.parse().ok()?;
    let month: i64 = dp.next()?.parse().ok()?;
    let day: i64 = dp.next()?.parse().ok()?;

    let (hms, frac) = if let Some((h, f)) = time_part.split_once('.') {
        let frac_ms: f64 = format!("0.{f}").parse().unwrap_or(0.0) * 1000.0;
        (h, frac_ms)
    } else {
        (time_part, 0.0)
    };
    let mut tp = hms.splitn(3, ':');
    let hour: i64 = tp.next()?.parse().ok()?;
    let min: i64 = tp.next()?.parse().ok()?;
    let sec: i64 = tp.next()?.parse().ok()?;

    // Days since Unix epoch (1970-01-01)
    let days = days_since_epoch(year, month, day);
    let total_ms = days * 86_400_000 + hour * 3_600_000 + min * 60_000 + sec * 1_000;
    Some(total_ms as f64 + frac)
}

fn days_since_epoch(year: i64, month: i64, day: i64) -> i64 {
    // Algorithm: days from Civil epoch (Gregorian proleptic). Works for all modern dates.
    let m = if month <= 2 { month + 9 } else { month - 3 };
    let y = if month <= 2 { year - 1 } else { year };
    let era = y.div_euclid(400);
    let yoe = y.rem_euclid(400);
    let doy = (153 * m + 2) / 5 + day - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

#[cfg(test)]
mod tests {
    use super::parse_xml;

    #[test]
    fn parses_track_point_heart_rate_from_gpxtpx() {
        let xml = br#"<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="Foil" xmlns="http://www.topografix.com/GPX/1/1" xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1" xmlns:foil="urn:foil:gpx:1">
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
            <foil:acceleration time="2026-05-11T10:00:05.000Z" x="0.1" y="0.2" z="0.3"/>
          </foil:samples>
        </extensions>
      </trkpt>
    </trkseg>
  </trk>
</gpx>"#;

        let recording = parse_xml(xml).expect("parser should accept gpxtpx:hr");

        assert_eq!(recording.locations.len(), 1);
        assert_eq!(recording.heart_rates.len(), 1);
        assert_eq!(recording.heart_rates[0].bpm, 123.0);
        assert_eq!(
            recording.heart_rates[0].time_ms,
            recording.locations[0].time_ms
        );
        assert_eq!(recording.accelerations.len(), 1);
    }

    #[test]
    fn no_gps_recordings_can_have_empty_heart_rate_output() {
        let xml = br#"<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="Foil" xmlns="http://www.topografix.com/GPX/1/1" xmlns:foil="urn:foil:gpx:1">
  <metadata>
    <extensions>
      <foil:summary distanceMeters="0.0" start="2026-05-11T10:00:00.000Z" end="2026-05-11T10:00:10.000Z" locations="0" heartRates="0" accelerations="1"/>
      <foil:samples>
        <foil:acceleration time="2026-05-11T10:00:05.000Z" x="1.0" y="2.0" z="2.0"/>
      </foil:samples>
    </extensions>
  </metadata>
</gpx>"#;

        let recording = parse_xml(xml).expect("parser should accept metadata-only accelerations");

        assert!(recording.locations.is_empty());
        assert!(recording.heart_rates.is_empty());
        assert_eq!(recording.accelerations.len(), 1);
    }
}
