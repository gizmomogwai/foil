# Foil – Input Data Architecture

## Currently recorded data sources

| Data source | Framework | Sample type | Typical update rate | GPX output |
|---|---|---|---|---|
| GPS / location | Core Location | `LocationSample` (lat, lon, altitude, speed, h-accuracy, v-accuracy) | ~1 Hz (OS-controlled, best navigation accuracy, no distance filter) | Standard `<trkpt>` track points with `<ele>` and `<time>` |
| Heart rate | HealthKit (`HKLiveWorkoutBuilder`) | `HeartRateSample` (bpm) | ~1 sample per 5 s during active exercise (Apple Watch optical sensor cadence) | `<gpxtpx:hr>` on GPX track points only; exported at GPS cadence rather than raw sample cadence |
| Accelerometer | Core Motion (`CMMotionManager`) | `AccelerationSample` (x, y, z in g) | 100 Hz (set explicitly via `accelerometerUpdateInterval = 1/100`) | `<foil:acceleration>` extensions attached to the enclosing GPS track point interval |

## All available Core Motion sensors (Apple Watch)

| Sensor | API | Max rate (foreground) | Useful for foiling | Notes |
|---|---|---|---|---|
| Accelerometer | `CMMotionManager` / `CMSensorRecorder` | 100 Hz (CMMotionManager) / ~20 Hz (CMSensorRecorder) | ✅ G-forces, crash impacts, jumps | Only sensor with background-safe recording via `CMSensorRecorder` |
| Gyroscope | `CMMotionManager` | up to 100 Hz | ✅ Rotation rates: detecting spins, crash direction, manoeuvre sharpness | No background-safe recording API; data stops when screen turns off |
| Device motion / attitude | `CMMotionManager` | up to 100 Hz | ✅ Board tilt (roll/pitch/yaw), orientation during jumps and foiling stances | Sensor-fused: combines accel + gyro + magnetometer; also stops when screen off |
| Barometric altimeter | `CMAltimeter` | ~1 Hz (OS-controlled) | ⚠️ Proxy for relative altitude change (rough foil height indicator) | Continues during workout background/screen-off; may be throttled for power |
| Magnetometer (compass) | `CMMotionManager` | up to 100 Hz | ⚠️ Heading complement to GPS bearing | Available via `deviceMotion.heading`; stops when screen off |
| Pedometer | `CMPedometer` | event-driven | ❌ Not relevant for foiling | Step/cadence counting, not applicable |

## Behavior under lock / water mode conditions

| Data source | Screen off (wrist down, ~30–60 s) | Water lock mode (crown lock) |
|---|---|---|
| **GPS / location** | ✅ Continues. `HKWorkoutSession` grants `location` background execution time. `WKBackgroundModes` includes `location`. OS delivers location updates to the app even with screen off. | ✅ Continues. Water lock does not affect background location delivery. Screen touch is disabled but sensors and background tasks keep running. |
| **Heart rate** | ✅ Continues. HealthKit live workout data collection runs inside the workout background task, independent of screen state. The optical sensor and `HKLiveWorkoutBuilder` remain active. | ✅ Continues. Same reasoning — HealthKit workout processing is unaffected by water lock. |
| **Accelerometer (CMSensorRecorder)** | ✅ Continues. OS buffers data independently of display state. | ✅ Continues. Water lock has no effect on OS-level sensor buffering. |
| **Accelerometer (CMMotionManager, current)** | ⚠️ **Stops.** Push callbacks pause when display turns off. | ⚠️ **Stops.** Same effect as screen-off. |
| **Gyroscope** | ❌ Stops. `CMMotionManager` push callbacks require active display. No background recording API exists. | ❌ Stops. Same as screen-off. |
| **Device motion / attitude** | ❌ Stops. Same limitation as gyroscope — no background API. | ❌ Stops. Same as screen-off. |
| **Barometric altimeter** | ✅ Continues (with throttling). `CMAltimeter` delivers updates during workout background execution, but rate may decrease for power management. | ✅ Continues. Same — water lock does not interrupt background workout execution. |
| **HKWorkoutSession state** | The session stays `.running`. No state change event is fired under normal screen-off. | The session stays `.running`. Water lock is a UI feature; it does not pause or stop the workout session. |

## Notes

### Heart-rate export resolution
Foil still collects live heart-rate samples from HealthKit, but the GPX now persists heart rate only as `gpxtpx:hr` on each GPS track point. That means downstream consumers see heart rate at GPS cadence rather than at the raw HealthKit sample cadence. If a recording has no GPS track points, heart rate is not persisted.

### The background sensor divide
The fundamental constraint on Apple Watch is: **only accelerometer (via `CMSensorRecorder`) and barometric altimeter (via `CMAltimeter`) survive screen-off during a workout session.** Gyroscope, device motion, and attitude data are only available when the display is on. There is no background API for gyroscope or attitude.

### Accelerometer: CMSensorRecorder vs CMMotionManager
`CMSensorRecorder` solves the screen-off/water-lock gap by buffering accelerometer data in the OS regardless of display state. The app calls `recordAccelerometer(forDuration:)` at the start and retrieves the full batch via `accelerometerData(from:to:)` at the end.

| Property | `CMMotionManager` (current) | `CMSensorRecorder` (alternative) |
|---|---|---|
| Sample rate | 100 Hz (configured) | ~20 Hz (fixed, OS-controlled) |
| Screen off | ❌ stops | ✅ continues |
| Water lock | ❌ stops | ✅ continues |
| Data access | Real-time streaming | Batch at end of session |
| Max duration | 12 h per `recordAccelerometer` call | — |
| Max samples per retrieval | — | 2,160 (page for longer recordings) |

The main trade-off is rate: 100 Hz → ~20 Hz. For motion analysis during a foiling session this is generally adequate, but burst-impact detection benefits from higher rates.

### Gyroscope and device motion (screen-on only)
Adding `CMMotionManager.startGyroUpdates` or `startDeviceMotionUpdates` would provide rotation rates and fused attitude (roll/pitch/yaw) — both valuable for foiling technique analysis. However, these share the same screen-off limitation as the current `CMMotionManager` accelerometer. If added, they would complement `CMSensorRecorder` accelerometer: attitude captured while screen is on, reliable linear acceleration captured continuously.

### Barometric altimeter (background-capable)
`CMAltimeter.startRelativeAltitudeUpdates(to:)` delivers ~1 Hz pressure/altitude updates and continues during workout background execution even with the screen off (subject to power throttling). For foiling, relative altitude is a rough proxy for foil flight height above water. Adding it would require a new sample type, a new in-memory buffer, and a new GPX extension — similar in scope to the existing heart-rate pipeline.

### Water lock vs. screen lock
Both result in the display being off and touch being disabled. Water lock additionally disables the touchscreen entirely until the crown is turned to unlock and eject water. From the sensor-delivery perspective, both conditions are equivalent for all sensors.

### `allowsBackgroundLocationUpdates`
The app currently does not explicitly set `locationManager.allowsBackgroundLocationUpdates = true`. Location delivery works in practice because `HKWorkoutSession` provides `workout-processing` background time that covers location. Setting the flag explicitly is a defensive improvement.

### HKWorkoutSession state transitions
`workoutSession(_:didChangeTo:from:date:)` is currently unimplemented (empty). If the system pauses or ends the workout unexpectedly (e.g., low battery, watch restart), the UI stays stuck in `.recording` state and the recording is never exported. This is a known gap.
