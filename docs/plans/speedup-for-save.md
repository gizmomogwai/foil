# Save performance plan

## Problem

Stopping a recording feels slow because Foil does a large amount of work at save time: it fetches buffered accelerometer samples, assembles the full recording payload, serializes GPX XML, compresses it with gzip, and writes the final file to disk before the UI returns to the completed state.

## Current findings

- `WorkoutRecorder.stop()` triggers `fetchAccelerometerSamples(from:to:)`, which pages through `CMSensorRecorder` and materializes one large `[AccelerationSample]` array at the end of the session.
- `GPXExporter` sorts `locations`, `heartRates`, and `accelerations` again during export, even though they are already recorded in timestamp order.
- Export previously recreated `ISO8601DateFormatter` and `Locale` values repeatedly while writing XML.
- Export previously published `exportProgress` on every GPS point, causing avoidable main-thread churn during save.
- `GPXExporter` still allocates aggressively while writing: each XML fragment is converted into fresh UTF-8 storage, compressed output is repeatedly wrapped in new `Data` objects, and temporary per-point accelerometer arrays are created.

## Progress

- Step 3 completed.
  - Reused one export-scoped `ISO8601DateFormatter` and one export-scoped `Locale` instead of recreating them for every value.
- Step 6 completed.
  - Throttled export progress updates to percentage changes instead of updating for every track point.

## Proposed speedups

### 1. Add timing instrumentation

- Measure `fetchAccelerometerSamples`, GPX serialization, gzip finalization, and file move separately.
- Use those timings to verify which changes matter on real recordings and to avoid optimizing the wrong part.

### 2. Remove redundant sorting

- Stop sorting `locations`, `heartRates`, and `accelerations` in `GPXExporter` if the watch-side pipeline already guarantees timestamp order.
- This removes unnecessary `O(n log n)` work and avoids extra array copies during export.
- Status: rejected for now. Progressbar is almost instant -> sorting is not the limiting factor. the slow export is in the middle of the tracks.

### 3. Cache formatters and numeric formatting helpers

- Reuse export-scoped formatting state instead of recreating formatters during XML generation.
- Status: completed.

### 4. Reduce write-time allocation churn

- Avoid `Array(string.utf8)` for every XML line if possible.
- Avoid wrapping every compressed output slice in a new `Data` value before writing.
- Batch more XML text before feeding it into zlib so the exporter performs fewer tiny allocations and fewer tiny compression calls.

### 5. Stop building per-point `intervalAccelerations` arrays

- Stream accelerometer samples directly into each `<foil:samples>` block while advancing the shared `accelerationIndex`.
- This avoids allocating a short-lived `[AccelerationSample]` for every GPS point.

### 6. Throttle UI progress updates

- Publish `exportProgress` less frequently instead of once per track point.
- Status: completed.

### 7. Stream accelerometer export instead of materializing all samples first

- Change the stop/export path so accelerometer pages are fetched from `CMSensorRecorder` and fed directly into GPX export.
- Avoid building one giant in-memory accelerometer array before serialization starts.
- Expected impact: high. This is likely the biggest remaining user-visible win because the current design defers a large amount of sensor retrieval work until Stop.

### 8. Reconsider the persisted format if needed

- If save time is still too high after the structural optimizations above, reduce accelerometer density in GPX, move rich sensor payload to a sidecar file, or store non-GPS sensor data in a more compact binary format.
- This is the highest-impact fallback, but it changes persistence semantics and compatibility, so it should come last.

## Recommended order

1. Add timing instrumentation.
2. Remove redundant sorting.
3. Reduce write-time allocation churn.
4. Stop building per-point `intervalAccelerations` arrays.
5. Stream accelerometer export instead of materializing all samples first.
6. Reconsider the persisted format only if save time is still unacceptable.

## Expected impact

- Highest likely remaining win: streaming accelerometer export instead of building one large `[AccelerationSample]` at stop time.
- Next likely wins: reducing write-time allocation churn and removing per-track-point temporary accelerometer arrays.
- Lower-risk, medium-value win: removing the redundant sorts once the ordering guarantee is explicitly documented and trusted.

## Validation

- Capture timings on at least one short recording and one long recording before more changes.
- After each optimization, compare stop-to-complete latency on device.
- Confirm that exported GPX remains byte-for-byte valid and still imports correctly in the current server tooling.
