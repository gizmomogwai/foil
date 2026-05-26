// WorkoutRecorder.swift
// Central coordinator for a single recording session. Owns and drives:
//
//   HKWorkoutSession / HKLiveWorkoutBuilder – keeps the app alive in the background and
//     delivers live heart-rate statistics via HKLiveWorkoutBuilderDelegate.
//
//   CLLocationManager – streams GPS fixes at best-navigation accuracy; accepted fixes
//     (horizontalAccuracy ≤ 50 m) are stored and used to accumulate distance.
//
//   CMSensorRecorder – asks the OS to buffer accelerometer data for up to 12 hours.
//     Unlike CMMotionManager, the OS recording continues while the screen is off or
//     the watch is in water-lock mode. The full batch is retrieved via paged calls to
//     accelerometerData(from:to:) when the session ends.
//
// All sample buffers are mutated on a private serial queue (sampleQueue) to prevent
// concurrent writes from the three independent sensor callbacks.
//
// On stop(), WorkoutRecorder finalises HealthKit, retrieves the accelerometer batch,
// assembles a RecordingData value, and hands it to GPXExporter. The resulting file
// URL (or any error) is published back to the UI on the main queue.
import Combine
import CoreLocation
import CoreMotion
import Foundation
import HealthKit
import WatchKit

final class WorkoutRecorder: NSObject, ObservableObject {
    @Published private(set) var state: RecordingState = .idle
    @Published private(set) var distanceMeters: CLLocationDistance = 0
    @Published private(set) var latestHeartRate: Double?
    @Published private(set) var lastExportURL: URL?
    @Published private(set) var exportProgress: Double = 0.0
    @Published private(set) var sessionElapsedText = "00:00"
    @Published private(set) var flightSummaryText = "00:00 in 0 flights"
    @Published private(set) var displayedFlightDurationText = "00:00"
    @Published private(set) var displayedFlightDistanceText = "0 m"
    @Published private(set) var isFlightActive = false
    @Published var errorMessage: String?
    @Published private(set) var accelerometerWarning: String?

    private static let flightSpeedThreshold: CLLocationSpeed = 8.0 / 3.6
    private static let flightEndDelay: TimeInterval = 15
    private static let waterLockRetryDelays: [TimeInterval] = [0.5, 1.5, 3.0]

    private let healthStore = HKHealthStore()
    private let locationManager = CLLocationManager()
    private let sensorRecorder = CMSensorRecorder()
    private let sampleQueue = DispatchQueue(label: "Foil.WorkoutRecorder.samples")
    private let workoutSessionLifecycleQueue = DispatchQueue(label: "Foil.WorkoutRecorder.workoutSessionLifecycle")
    private let gpxExporter = GPXExporter()

    private var workoutSession: HKWorkoutSession?
    private var workoutBuilder: HKLiveWorkoutBuilder?
    private var workoutSessionEndRequested = false
    private var workoutSessionState: HKWorkoutSessionState = .notStarted
    private var waterLockRetryWorkItem: DispatchWorkItem?
    private var waterLockAttemptIndex = 0
    private var waterLockActivationPending = false
    private var recordingStartDate: Date?
    private var locationSamples: [LocationSample] = []
    private var heartRateSamples: [HeartRateSample] = []
    private var previousDistanceLocation: CLLocation?
    private var accumulatedDistance: CLLocationDistance = 0
    private var recordingActive = false
    private var displayTimer: Timer?
    private var completedFlightDuration: TimeInterval = 0
    private var flightCount = 0
    private var activeFlightStartDate: Date?
    private var activeFlightDistance: CLLocationDistance = 0
    private var activeFlightPreviousLocation: CLLocation?
    private var belowFlightSpeedSince: Date?
    private var displayedFlightDuration: TimeInterval = 0
    private var displayedFlightDistance: CLLocationDistance = 0

    override init() {
        super.init()
        locationManager.delegate = self
        locationManager.desiredAccuracy = kCLLocationAccuracyBestForNavigation
        locationManager.distanceFilter = kCLDistanceFilterNone
        locationManager.activityType = .fitness
    }

    var distanceText: String {
        String(format: "%.2f km", distanceMeters / 1_000)
    }

    var heartRateText: String? {
        latestHeartRate.map { "\(Int($0.rounded()))" }
    }

    func start() {
        guard state != .recording && state != .requestingAuthorization && state != .stopping else {
            return
        }

        state = .requestingAuthorization
        distanceMeters = 0
        latestHeartRate = nil
        lastExportURL = nil
        exportProgress = 0.0
        resetFlightDisplayText()
        errorMessage = nil
        accelerometerWarning = nil

        do {
            try requestLocationAuthorizationIfPossible()
        } catch {
            fail(error, context: "location-authorization")
            return
        }

        requestHealthAuthorization { [weak self] result in
            DispatchQueue.main.async {
                guard let self else { return }

                switch result {
                case .success:
                    do {
                        try self.beginRecording()
                    } catch {
                        self.fail(error, context: "begin-recording")
                    }

                case .failure(let error):
                    self.fail(error, context: "health-authorization")
                }
            }
        }
    }

    func stop() {
        guard state == .recording else {
            return
        }

        state = .stopping
        waterLockRetryWorkItem?.cancel()
        waterLockRetryWorkItem = nil
        waterLockActivationPending = false
        let endDate = Date()
        stopDisplayTimer()

        sampleQueue.sync {
            recordingActive = false
        }

        locationManager.stopUpdatingLocation()
        endWorkoutSession()

        guard let workoutBuilder else {
            exportRecording(endedAt: endDate, healthKitError: nil)
            return
        }

        workoutBuilder.endCollection(withEnd: endDate) { [weak self] _, endError in
            guard let self else { return }

            if let endError {
                self.writeErrorReport(context: "healthkit-end-collection", error: endError)
            }

            workoutBuilder.finishWorkout { _, finishError in
                if let finishError {
                    self.writeErrorReport(context: "healthkit-finish-workout", error: finishError)
                }
                let healthKitError = endError ?? finishError
                self.exportRecording(endedAt: endDate, healthKitError: healthKitError)
            }
        }
    }

    private func requestLocationAuthorizationIfPossible() throws {
        switch locationManager.authorizationStatus {
        case .authorizedAlways, .authorizedWhenInUse:
            return

        case .notDetermined:
            locationManager.requestWhenInUseAuthorization()

        case .denied, .restricted:
            throw RecorderError.locationAuthorizationDenied

        @unknown default:
            throw RecorderError.locationAuthorizationDenied
        }
    }

    private func requestHealthAuthorization(completion: @escaping (Result<Void, Error>) -> Void) {
        guard HKHealthStore.isHealthDataAvailable() else {
            completion(.failure(RecorderError.healthDataUnavailable))
            return
        }

        guard let heartRateType = HKObjectType.quantityType(forIdentifier: .heartRate) else {
            completion(.failure(RecorderError.heartRateUnavailable))
            return
        }

        let typesToShare: Set<HKSampleType> = [HKObjectType.workoutType()]
        let typesToRead: Set<HKObjectType> = [heartRateType]

        healthStore.requestAuthorization(toShare: typesToShare, read: typesToRead) { success, error in
            if let error {
                completion(.failure(error))
            } else if success {
                completion(.success(()))
            } else {
                completion(.failure(RecorderError.healthAuthorizationDenied))
            }
        }
    }

    private func beginRecording() throws {
        let startDate = Date()
        let configuration = HKWorkoutConfiguration()
        configuration.activityType = .running
        configuration.locationType = .outdoor

        let session = try HKWorkoutSession(healthStore: healthStore, configuration: configuration)
        let builder = session.associatedWorkoutBuilder()
        builder.dataSource = HKLiveWorkoutDataSource(healthStore: healthStore, workoutConfiguration: configuration)
        builder.delegate = self
        session.delegate = self

        sampleQueue.sync {
            recordingStartDate = startDate
            locationSamples.removeAll(keepingCapacity: true)
            heartRateSamples.removeAll(keepingCapacity: true)
            previousDistanceLocation = nil
            accumulatedDistance = 0
            recordingActive = true
            resetFlightState()
        }

        resetWorkoutSessionLifecycle()
        workoutSession = session
        workoutBuilder = builder
        state = .recording
        startDisplayTimer()

        session.startActivity(with: startDate)
        builder.beginCollection(withStart: startDate) { [weak self] _, error in
            if let error {
                self?.reportNonFatalRecordingError(
                    error,
                    context: "healthkit-begin-collection",
                    message: "HealthKit reported an error. Recording is still running."
                )
            }
        }

        locationManager.startUpdatingLocation()
        prepareWaterLockActivation()

        if CMSensorRecorder.isAccelerometerRecordingAvailable() {
            sensorRecorder.recordAccelerometer(forDuration: 12 * 3600)
        }
    }

    private func prepareWaterLockActivation() {
        waterLockRetryWorkItem?.cancel()
        waterLockRetryWorkItem = nil
        waterLockAttemptIndex = 0
        waterLockActivationPending = true
        attemptWaterLockActivation()
    }

    private func attemptWaterLockActivation() {
        assert(Thread.isMainThread)

        guard waterLockActivationPending, state == .recording else { return }

        let device = WKInterfaceDevice.current()
        guard supportsWaterLock(on: device) else {
            waterLockActivationPending = false
            return
        }

        if device.isWaterLockEnabled {
            waterLockActivationPending = false
            return
        }

        guard workoutSession?.state == .running else {
            scheduleWaterLockRetry()
            return
        }

        device.enableWaterLock()
        if device.isWaterLockEnabled {
            waterLockActivationPending = false
            waterLockRetryWorkItem?.cancel()
            waterLockRetryWorkItem = nil
            return
        }

        scheduleWaterLockRetry()
    }

    private func scheduleWaterLockRetry() {
        guard waterLockActivationPending else { return }

        waterLockRetryWorkItem?.cancel()
        waterLockRetryWorkItem = nil

        guard waterLockAttemptIndex < Self.waterLockRetryDelays.count else {
            waterLockActivationPending = false
            if errorMessage == nil {
                errorMessage = "Water Lock did not turn on automatically. Enable it manually from Control Center."
            }
            return
        }

        let delay = Self.waterLockRetryDelays[waterLockAttemptIndex]
        waterLockAttemptIndex += 1
        let workItem = DispatchWorkItem { [weak self] in
            self?.attemptWaterLockActivation()
        }
        waterLockRetryWorkItem = workItem
        DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: workItem)
    }

    private func supportsWaterLock(on device: WKInterfaceDevice) -> Bool {
        switch device.waterResistanceRating {
        case .wr50, .wr100:
            return true
        case .ipx7:
            return false
        @unknown default:
            return true
        }
    }

    private func startDisplayTimer() {
        displayTimer?.invalidate()
        publishFlightDisplaySnapshot(at: Date())
        displayTimer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
            self?.publishFlightDisplaySnapshot(at: Date())
        }
    }

    private func stopDisplayTimer() {
        displayTimer?.invalidate()
        displayTimer = nil
    }

    private func resetFlightDisplayText() {
        sessionElapsedText = "00:00"
        flightSummaryText = "00:00 in 0 flights"
        displayedFlightDurationText = "00:00"
        displayedFlightDistanceText = "0 m"
        isFlightActive = false
    }

    private func resetFlightState() {
        completedFlightDuration = 0
        flightCount = 0
        activeFlightStartDate = nil
        activeFlightDistance = 0
        activeFlightPreviousLocation = nil
        belowFlightSpeedSince = nil
        displayedFlightDuration = 0
        displayedFlightDistance = 0
    }

    private func publishFlightDisplaySnapshot(at now: Date) {
        sampleQueue.async { [weak self] in
            guard let self else { return }

            let sessionElapsed = self.recordingStartDate.map { max(0, now.timeIntervalSince($0)) } ?? 0
            let activeFlightDuration = self.activeFlightStartDate.map { max(0, now.timeIntervalSince($0)) } ?? 0
            let totalFlightDuration = self.completedFlightDuration + activeFlightDuration
            let displayedDuration = self.activeFlightStartDate == nil
                ? self.displayedFlightDuration
                : activeFlightDuration
            let displayedDistance = self.activeFlightStartDate == nil
                ? self.displayedFlightDistance
                : self.activeFlightDistance
            let flightCount = self.flightCount
            let isFlightActive = self.activeFlightStartDate != nil

            DispatchQueue.main.async {
                guard self.state == .recording || self.state == .stopping else { return }
                self.sessionElapsedText = Self.formatDuration(sessionElapsed)
                self.flightSummaryText = "\(Self.formatDuration(totalFlightDuration)) / \(flightCount)"
                self.displayedFlightDurationText = Self.formatDuration(displayedDuration)
                self.displayedFlightDistanceText = Self.formatDistance(displayedDistance)
                self.isFlightActive = isFlightActive
            }
        }
    }

    private func updateFlightState(with location: CLLocation) {
        let isAboveFlightSpeed = location.speed >= Self.flightSpeedThreshold

        if activeFlightStartDate == nil {
            guard isAboveFlightSpeed else { return }
            flightCount += 1
            activeFlightStartDate = location.timestamp
            activeFlightDistance = 0
            activeFlightPreviousLocation = location
            belowFlightSpeedSince = nil
            displayedFlightDuration = 0
            displayedFlightDistance = 0
            return
        }

        if let previous = activeFlightPreviousLocation {
            let delta = location.distance(from: previous)
            if delta >= 0, delta < 200 {
                activeFlightDistance += delta
            }
        }
        activeFlightPreviousLocation = location

        if isAboveFlightSpeed {
            belowFlightSpeedSince = nil
        } else if belowFlightSpeedSince == nil {
            belowFlightSpeedSince = location.timestamp
        }

        guard let flightStart = activeFlightStartDate,
              let belowSpeedDate = belowFlightSpeedSince,
              location.timestamp.timeIntervalSince(belowSpeedDate) >= Self.flightEndDelay else {
            return
        }

        let flightDuration = max(0, location.timestamp.timeIntervalSince(flightStart))
        completedFlightDuration += flightDuration
        displayedFlightDuration = flightDuration
        displayedFlightDistance = activeFlightDistance
        activeFlightStartDate = nil
        activeFlightDistance = 0
        activeFlightPreviousLocation = nil
        belowFlightSpeedSince = nil
    }

    private static func formatDuration(_ duration: TimeInterval) -> String {
        let totalSeconds = max(0, Int(duration.rounded(.down)))
        let hours = totalSeconds / 3600
        let minutes = (totalSeconds % 3600) / 60
        let seconds = totalSeconds % 60

        if hours > 0 {
            return String(format: "%d:%02d:%02d", hours, minutes, seconds)
        }

        return String(format: "%02d:%02d", minutes, seconds)
    }

    private static func formatDistance(_ distance: CLLocationDistance) -> String {
        if distance >= 1_000 {
            return String(format: "%.2f km", distance / 1_000)
        }

        return "\(Int(distance.rounded())) m"
    }

    private func fetchAccelerometerSamples(from start: Date, to end: Date) -> [AccelerationSample] {
        var samples: [AccelerationSample] = []
        var fetchStart = start
        repeat {
            guard let list = sensorRecorder.accelerometerData(from: fetchStart, to: end) else { break }
            var count = 0
            for item in AnySequence({ NSFastEnumerationIterator(list) }) {
                guard let data = item as? CMRecordedAccelerometerData else { continue }
                samples.append(AccelerationSample(
                    timestamp: data.startDate,
                    x: data.acceleration.x,
                    y: data.acceleration.y,
                    z: data.acceleration.z
                ))
                fetchStart = data.startDate
                count += 1
            }
            guard count >= 2160 else { break }
            fetchStart = fetchStart.addingTimeInterval(0.001)
        } while true
        return samples
    }

    private func exportRecording(endedAt endDate: Date, healthKitError: Error?) {
        sampleQueue.async { [weak self] in
            guard let self else { return }

            let startDate = self.recordingStartDate ?? endDate
            let accelerations = self.fetchAccelerometerSamples(from: startDate, to: endDate)

            let recording = RecordingData(
                startDate: startDate,
                endDate: endDate,
                distanceMeters: self.accumulatedDistance,
                locations: self.locationSamples,
                heartRates: self.heartRateSamples,
                accelerations: accelerations
            )

            do {
                let exportURL = try self.gpxExporter.export(recording) { fraction in
                    DispatchQueue.main.async { self.exportProgress = fraction }
                }

                DispatchQueue.main.async {
                    self.waterLockRetryWorkItem?.cancel()
                    self.waterLockRetryWorkItem = nil
                    self.waterLockActivationPending = false
                    self.workoutSession = nil
                    self.workoutBuilder = nil
                    self.stopDisplayTimer()
                    self.distanceMeters = recording.distanceMeters
                    self.lastExportURL = exportURL
                    self.state = .completed

                    if let healthKitError {
                        self.errorMessage = "GPX saved. HealthKit save failed: \(healthKitError.localizedDescription)"
                    }

                    if recording.accelerations.isEmpty,
                       recording.endDate.timeIntervalSince(recording.startDate) > 5,
                       self.accelerometerWarning == nil {
                        self.accelerometerWarning = "No acceleration data captured — check Motion & Fitness permissions in Settings."
                    }
                }
            } catch {
                DispatchQueue.main.async {
                    self.fail(error, context: "gpx-export")
                }
            }
        }
    }

    private func recordHeartRate(_ beatsPerMinute: Double, at timestamp: Date) {
        let sample = HeartRateSample(timestamp: timestamp, beatsPerMinute: beatsPerMinute)

        sampleQueue.async { [weak self] in
            guard let self, self.recordingActive else { return }
            self.heartRateSamples.append(sample)
        }

        DispatchQueue.main.async {
            self.latestHeartRate = beatsPerMinute
        }
    }

    private func recordLocation(_ location: CLLocation) {
        guard location.horizontalAccuracy >= 0, location.horizontalAccuracy <= 50 else {
            return
        }

        sampleQueue.async { [weak self] in
            guard let self, self.recordingActive else { return }

            if let startDate = self.recordingStartDate, location.timestamp < startDate {
                return
            }

            let sample = LocationSample(location: location)
            self.locationSamples.append(sample)
            self.updateFlightState(with: location)

            if let previousLocation = self.previousDistanceLocation {
                let delta = location.distance(from: previousLocation)
                if delta >= 0, delta < 200 {
                    self.accumulatedDistance += delta
                }
            }

            self.previousDistanceLocation = location
            let distance = self.accumulatedDistance

            DispatchQueue.main.async {
                self.distanceMeters = distance
            }
        }
    }

    private func fail(
        _ error: Error,
        context: String = "unknown",
        file: String = #fileID,
        function: String = #function,
        line: Int = #line
    ) {
        let capturedError = CapturedFoilError.capture(
            error,
            context: context,
            file: file,
            function: function,
            line: line
        )
        FoilErrorReportWriter.write(capturedError)
        DispatchQueue.main.async {
            self.waterLockRetryWorkItem?.cancel()
            self.waterLockRetryWorkItem = nil
            self.waterLockActivationPending = false
            self.locationManager.stopUpdatingLocation()
            self.endWorkoutSession()
            self.stopDisplayTimer()
            self.sampleQueue.async {
                self.recordingActive = false
            }
            self.state = .failed
            self.errorMessage = capturedError.localizedDescription
        }
    }

    /// Records a runtime issue without ending an already-running session.
    private func reportNonFatalRecordingError(
        _ error: Error,
        context: String,
        message: String,
        file: String = #fileID,
        function: String = #function,
        line: Int = #line
    ) {
        writeErrorReport(
            context: context,
            error: error,
            file: file,
            function: function,
            line: line
        )
        DispatchQueue.main.async {
            guard self.state == .recording else { return }
            self.errorMessage = message
        }
    }

    private func locationErrorCode(for error: Error) -> CLError.Code? {
        let nsError = error as NSError
        guard nsError.domain == kCLErrorDomain else { return nil }
        return CLError.Code(rawValue: nsError.code)
    }

    private func shouldIgnoreLocationError(_ error: Error) -> Bool {
        locationErrorCode(for: error) == .locationUnknown
    }

    private func locationErrorMessage(for error: Error) -> String {
        switch locationErrorCode(for: error) {
        case .denied:
            return "Location access was lost. Recording is still running, but GPS samples may be missing."
        case .network:
            return "Location networking failed. Recording is still running."
        default:
            return "GPS updates failed. Recording is still running."
        }
    }

    private func resetWorkoutSessionLifecycle() {
        workoutSessionLifecycleQueue.sync {
            workoutSessionEndRequested = false
            workoutSessionState = .notStarted
        }
    }

    private func updateWorkoutSessionState(_ state: HKWorkoutSessionState) {
        workoutSessionLifecycleQueue.sync {
            workoutSessionState = state
            if state == .ended {
                workoutSessionEndRequested = true
            }
        }
    }

    private func shouldIgnoreWorkoutSessionFailure(_ error: Error) -> Bool {
        if isRedundantWorkoutSessionEndError(error) {
            workoutSessionLifecycleQueue.sync {
                workoutSessionState = .ended
                workoutSessionEndRequested = true
            }
            return true
        }

        return workoutSessionLifecycleQueue.sync {
            workoutSessionState == .ended || workoutSessionEndRequested
        }
    }

    private func isRedundantWorkoutSessionEndError(_ error: Error) -> Bool {
        let nsError = error as NSError
        guard nsError.domain == "com.apple.healthkit" else { return false }
        guard let selector = nsError.userInfo["HKErrorSelector"] as? String,
              selector == "stateMachine:didIgnoreEvent:state:" else { return false }

        let description = nsError.localizedDescription
        return description.contains("'end'") && description.contains("'Ended'")
    }

    /// Ends the HKWorkoutSession exactly once. Subsequent calls are no-ops.
    /// Must be called on the main thread.
    private func endWorkoutSession() {
        guard let workoutSession else { return }

        let shouldEnd = workoutSessionLifecycleQueue.sync { () -> Bool in
            if workoutSessionEndRequested || workoutSessionState == .ended || workoutSession.state == .ended {
                if workoutSession.state == .ended {
                    workoutSessionState = .ended
                }
                workoutSessionEndRequested = true
                return false
            }

            workoutSessionEndRequested = true
            return true
        }

        guard shouldEnd else { return }
        workoutSession.end()
    }

    private func writeErrorReport(
        context: String,
        error: Error,
        file: String = #fileID,
        function: String = #function,
        line: Int = #line
    ) {
        FoilErrorReportWriter.write(
            context: context,
            error: error,
            file: file,
            function: function,
            line: line
        )
    }
}

extension WorkoutRecorder: CLLocationManagerDelegate {
    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        for location in locations {
            recordLocation(location)
        }
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        guard !shouldIgnoreLocationError(error) else { return }
        reportNonFatalRecordingError(
            error,
            context: "location-update",
            message: locationErrorMessage(for: error)
        )
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        switch manager.authorizationStatus {
        case .authorizedAlways, .authorizedWhenInUse, .notDetermined:
            break

        case .denied, .restricted:
            if state == .recording {
                reportNonFatalRecordingError(
                    RecorderError.locationAuthorizationDenied,
                    context: "location-authorization",
                    message: "Location access was lost. Recording is still running, but GPS samples may be missing."
                )
            } else if state == .requestingAuthorization {
                fail(RecorderError.locationAuthorizationDenied, context: "location-authorization")
            }

        @unknown default:
            if state == .recording {
                reportNonFatalRecordingError(
                    RecorderError.locationAuthorizationDenied,
                    context: "location-authorization",
                    message: "Location access changed unexpectedly. Recording is still running, but GPS samples may be missing."
                )
            } else if state == .requestingAuthorization {
                fail(RecorderError.locationAuthorizationDenied, context: "location-authorization")
            }
        }
    }
}

extension WorkoutRecorder: HKLiveWorkoutBuilderDelegate {
    func workoutBuilderDidCollectEvent(_ workoutBuilder: HKLiveWorkoutBuilder) {
    }

    func workoutBuilder(_ workoutBuilder: HKLiveWorkoutBuilder, didCollectDataOf collectedTypes: Set<HKSampleType>) {
        guard let heartRateType = HKObjectType.quantityType(forIdentifier: .heartRate),
              collectedTypes.contains(heartRateType),
              let statistics = workoutBuilder.statistics(for: heartRateType),
              let heartRate = statistics.mostRecentQuantity() else {
            return
        }

        let unit = HKUnit.count().unitDivided(by: .minute())
        recordHeartRate(heartRate.doubleValue(for: unit), at: Date())
    }
}

extension WorkoutRecorder: HKWorkoutSessionDelegate {
    func workoutSession(_ workoutSession: HKWorkoutSession, didChangeTo toState: HKWorkoutSessionState, from fromState: HKWorkoutSessionState, date: Date) {
        updateWorkoutSessionState(toState)
        if toState == .running {
            DispatchQueue.main.async { [weak self] in
                self?.attemptWaterLockActivation()
            }
        }
    }

    func workoutSession(_ workoutSession: HKWorkoutSession, didFailWithError error: Error) {
        guard !shouldIgnoreWorkoutSessionFailure(error) else { return }

        reportNonFatalRecordingError(
            error,
            context: "healthkit-workout-session",
            message: "The workout session reported an error. Recording is still running."
        )
    }
}

enum RecorderError: LocalizedError {
    case healthDataUnavailable
    case healthAuthorizationDenied
    case heartRateUnavailable
    case locationAuthorizationDenied

    var errorDescription: String? {
        switch self {
        case .healthDataUnavailable:
            return "Health data is not available on this device."
        case .healthAuthorizationDenied:
            return "Health access was not granted."
        case .heartRateUnavailable:
            return "Heart-rate data is not available."
        case .locationAuthorizationDenied:
            return "Location access is required for GPS recording."
        }
    }
}
