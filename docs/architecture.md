# Foil architecture

Foil is a standalone watchOS SwiftUI application. The Xcode project contains a single watch app target with `TARGETED_DEVICE_FAMILY = 4`, watchOS-only supported platforms, plus `WKApplication` and `WKWatchOnly` in the app plist. There is no iOS companion target.

## Runtime flow

`ContentView` owns a `WorkoutRecorder` state object and presents the watch UI:

- Start begins authorization and recording.
- The center distance display updates from GPS distance accumulation.
- Stop ends live collection and writes the captured run as a GPX file.
- The saved file name or any recording error is shown after completion.

`WorkoutRecorder` coordinates the platform frameworks:

- HealthKit starts an outdoor running `HKWorkoutSession` and `HKLiveWorkoutBuilder`. The live builder emits heart-rate statistics that are stored as timestamped samples.
- Core Location runs at best navigation accuracy with no distance filter. Accepted GPS points are stored and the distance display is updated from consecutive location deltas.
- Core Motion samples the watch accelerometer at 100 Hz and stores timestamped x/y/z acceleration values.

Samples are appended on a private serial queue so high-frequency accelerometer callbacks, location callbacks, and HealthKit callbacks do not mutate shared buffers concurrently.

## GPX export

`GPXExporter` writes the completed recording into the app's Documents directory as a gzipped `Foil-yyyyMMdd-HHmmss.gpx.gz`.

The GPX uses standard GPX 1.1 track points for GPS data. Each track point includes:

- latitude and longitude attributes
- elevation when vertical accuracy is available
- a timestamp
- Garmin `gpxtpx:TrackPointExtension` / `gpxtpx:hr` with the latest heart rate for compatibility with common GPX tools
- custom `foil:*` extensions containing all heart-rate samples and high-frequency accelerometer samples that occurred since the previous GPS point; GPX 1.1 and Garmin GPXTPX do not define a standard x/y/z acceleration extension

The final GPS point carries samples collected through the stop time so data after the last GPS fix is not dropped. If no GPS point is available, the GPX still includes the heart-rate and accelerometer samples in metadata extensions. The GPX metadata also includes a `foil:summary` extension with total distance, start and end timestamps, and sample counts.

## Permissions and background behavior

The watch app plist declares HealthKit, location, and motion usage descriptions plus `WKBackgroundModes` for workout processing and location. The HealthKit entitlement is enabled in `Foil.entitlements`. Recording is driven by an active HealthKit workout session so the watch can continue collecting live workout data during a run.
