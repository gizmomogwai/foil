# Foil architecture

Foil is a watchOS-only app with one main runtime pipeline plus a local upload browser:

- `ContentView` owns the recording UI, reflects the recorder's published state, and links into the upload browser.
- `WorkoutRecorder` coordinates permissions, the workout session, sensor collection, and GPX export.
- `UploadBrowserView` enumerates local `.gpx.gz` exports and timestamp-leading `*-error.txt` reports (while still recognising legacy `Foil-error-*.txt` files), shows persisted upload counts, uploads individual files, and lets local files be deleted with a swipe action.
- `RecordingModels` defines the immutable sample types passed across that pipeline.
- `GPXExporter` turns a finished `RecordingData` snapshot into a gzip-compressed GPX file in the app's Documents directory.

## Threading

- **Main thread:** SwiftUI actions and all `@Published` UI state updates (`state`, distance, latest heart rate, progress, saved file, upload-browser entries, upload row state, errors).
- **`sampleQueue` (serial):** the mutable recording buffers live here: start time, GPS samples, heart-rate samples, accumulated distance, and the final export assembly. GPS and heart-rate callbacks enqueue work onto this queue so they do not race each other.
- **`workoutSessionLifecycleQueue` (serial):** protects `HKWorkoutSession` state/end bookkeeping so shutdown only happens once.
- **System-managed buffering:** accelerometer data is collected by `CMSensorRecorder` in the OS while recording is active; the app reads that buffered batch back only when the session stops.

## Sensor data path

1. `ContentView` calls `WorkoutRecorder.start()`.
2. `WorkoutRecorder` requests location and HealthKit access, creates `HKWorkoutSession` + `HKLiveWorkoutBuilder`, starts `CLLocationManager`, and asks `CMSensorRecorder` to buffer accelerometer data when available.
3. During recording:
   - **GPS:** `locationManager(_:didUpdateLocations:)` filters inaccurate fixes, converts each accepted `CLLocation` into `LocationSample`, appends it on `sampleQueue`, and updates the live distance on the main thread.
   - **Heart rate:** `workoutBuilder(_:didCollectDataOf:)` reads the latest HealthKit statistic, converts it into `HeartRateSample`, appends it on `sampleQueue`, and updates the live bpm on the main thread.
   - **Accelerometer:** samples are buffered by `CMSensorRecorder` outside the app process while the workout stays active.
4. `WorkoutRecorder.stop()` stops location updates, ends HealthKit collection, and triggers export on `sampleQueue`.
5. `exportRecording()` fetches the buffered accelerometer batch, combines it with the stored GPS and heart-rate arrays into `RecordingData`, and hands that immutable snapshot to `GPXExporter`.
6. `GPXExporter` writes `yyyy-MM-dd'T'HH:mm:ss.gpx.gz` in Documents:
   - GPS becomes GPX `<trkpt>` points.
   - The latest heart rate for each point becomes `gpxtpx:hr`.
   - Accelerometer samples that fall into each GPS interval become `foil:acceleration` entries inside `foil:*` extensions.
   - If no GPS points were captured, only accelerometer samples still go into GPX metadata extensions; heart rate is not persisted for that case.
7. If the user opens **Uploads**, `UploadBrowserView` scans the app's Documents directory for `.gpx.gz` exports and error reports, recognising both timestamp-leading `*-error.txt` files and legacy `Foil-error-*.txt` files during migration, merges that list with persisted per-file upload counts from `UserDefaults`, and shows the newest files first.
8. When the user taps **Upload** or **Re-upload** on one row, the browser posts that specific file to the local Foil server:
   - `.gpx.gz` recordings still go to `/upload`.
   - Error reports go to `/upload/error-report` using timestamp-leading `*-error.txt` filenames; legacy `Foil-error-*.txt` files are still accepted during migration.
   - A successful upload increments the stored count for that filename; failures write a new local error report.
9. If a row is not currently uploading, the user can swipe to reveal a destructive delete action that removes the local watch copy and any stored upload-count metadata for that filename.
