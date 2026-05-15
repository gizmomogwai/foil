# Heart-rate timing plan

## Problem

Foil currently makes heart-rate values look newer than they really are. The exported GPX and the server plots preserve the latest bpm value at each GPS point, but they do not preserve enough timing information to show how old that heart-rate measurement was when the point was recorded.

## Current findings

- `WorkoutRecorder` records heart rate with the callback `Date()` instead of an original HealthKit sample timestamp.
- `GPXExporter` writes only `gpxtpx:hr` on each `<trkpt>`, using the latest known heart rate for that GPS interval.
- Raw heart-rate sample timestamps are not exported, even though the server parser already supports `foil:heartRate time="..." bpm="..."`.
- `server/gpx.py` falls back to the trackpoint timestamp for `gpxtpx:hr`, so measurement age cannot be reconstructed from current files.
- If a recording has no GPS points, heart rate is not currently persisted at all.

## Goals

- Preserve the original heart-rate sample timestamp end to end.
- Keep the existing `gpxtpx:hr` export in place for GPX compatibility and third-party apps.
- Export raw Foil heart-rate samples with explicit timestamps.
- Compute and display heart-rate measurement age in the server UI.
- Keep older GPX files readable without breaking the current plots.

## Proposed approach

### 1. Capture the true sample time on watch

- Investigate whether `HKLiveWorkoutBuilder` can provide the timestamp of the most recent heart-rate sample directly, for example through the most-recent date interval on the heart-rate statistics.
- Store that HealthKit-provided timestamp in `HeartRateSample` instead of `Date()`.
- If the live builder does not expose the true sample time reliably, fall back to a dedicated query strategy and document the trade-off.

### 2. Export raw heart-rate samples while preserving the current GPX-compatible export

- Extend `GPXExporter` to emit `<foil:heartRate time="..." bpm="..."/>` entries inside `foil:samples`, using the same interval bucketing model already used for accelerometer samples.
- Continue writing `gpxtpx:hr` on the enclosing trackpoint exactly as today so external GPX viewers and third-party apps still see heart rate without needing Foil extensions.
- Consider adding metadata-level `foil:samples` heart-rate entries for sessions with no GPS points, matching the existing accelerometer fallback.

### 3. Parse and model heart-rate age on the server

- Make `server.gpx` prefer raw `foil:heartRate` samples whenever they are available.
- Only fall back to `gpxtpx:hr` when no matching `foil:heartRate` data exists for the file or interval being rendered.
- Add a helper that resolves, for any hover time or GPS point, the most recent heart-rate sample and the elapsed age in seconds.
- Keep a clear fallback path for legacy files that only contain `gpxtpx:hr`.

### 4. Expose age in the UI

- Show heart-rate age in the server tooltip alongside bpm and sample time.
- Decide on one consistent rule for age evaluation: at hover time, at the nearest GPS point, or at the current chart cursor selection.
- Optionally highlight stale readings once the age exceeds a chosen threshold.

### 5. Backward compatibility, docs, and tests

- Keep older GPX exports working even when raw heart-rate timestamps are absent.
- Update `docs/data.md` and `docs/architecture.md` to describe the new heart-rate export semantics.
- Add tests for watch-side timestamp capture, GPX export, server parsing, and tooltip age display.

## Validation

- Unit test that recorded heart-rate samples keep the real sample timestamp.
- GPX export test that writes both `gpxtpx:hr` and raw `foil:heartRate` entries without regressing the current third-party-compatible output.
- Parser test that raw `foil:heartRate` timestamps win over `gpxtpx:hr` times, with fallback to `gpxtpx:hr` only when Foil heart-rate samples are absent.
- Plot test that the heart-rate tooltip shows age correctly.
- Manual check on a recent recording to compare GPS point time, heart-rate sample time, and displayed age.

## Proposed implementation todos

1. Preserve true HealthKit heart-rate sample timestamps on the watch.
2. Export raw `foil:heartRate` samples alongside the unchanged `gpxtpx:hr` output.
3. Compute heart-rate age from `foil:heartRate` on the server, with fallback to `gpxtpx:hr` only when Foil data is missing.
4. Show heart-rate age in the plotting UI and any related JSON output.
5. Update docs and test coverage for the new timing model.

## Open questions

- What should the UI show before the first heart-rate sample exists?
- What age threshold should count as stale for visual emphasis?
- Should heart-rate age be shown only in server plots or also in the live watch UI?
- Do we want to persist heart rate for no-GPS sessions as part of the same change?
