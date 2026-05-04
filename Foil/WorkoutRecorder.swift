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

final class WorkoutRecorder: NSObject, ObservableObject {
    @Published private(set) var state: RecordingState = .idle
    @Published private(set) var distanceMeters: CLLocationDistance = 0
    @Published private(set) var latestHeartRate: Double?
    @Published private(set) var lastExportURL: URL?
    @Published var errorMessage: String?
    @Published private(set) var accelerometerWarning: String?
    @Published private(set) var uploadState: UploadState = .idle

    // Edit this URL to point at your Foil server before building.
    private let uploadEndpoint = URL(string: "http://foil.local:8080/upload")!

    private let healthStore = HKHealthStore()
    private let locationManager = CLLocationManager()
    private let sensorRecorder = CMSensorRecorder()
    private let sampleQueue = DispatchQueue(label: "Foil.WorkoutRecorder.samples")
    private let gpxExporter = GPXExporter()

    private var workoutSession: HKWorkoutSession?
    private var workoutBuilder: HKLiveWorkoutBuilder?
    private var recordingStartDate: Date?
    private var locationSamples: [LocationSample] = []
    private var heartRateSamples: [HeartRateSample] = []
    private var previousDistanceLocation: CLLocation?
    private var accumulatedDistance: CLLocationDistance = 0
    private var recordingActive = false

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
        latestHeartRate.map { "\(Int($0.rounded())) bpm" }
    }

    func start() {
        guard state != .recording && state != .requestingAuthorization && state != .stopping else {
            return
        }

        state = .requestingAuthorization
        distanceMeters = 0
        latestHeartRate = nil
        lastExportURL = nil
        errorMessage = nil
        accelerometerWarning = nil
        uploadState = .idle

        do {
            try requestLocationAuthorizationIfPossible()
        } catch {
            fail(error)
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
                        self.fail(error)
                    }

                case .failure(let error):
                    self.fail(error)
                }
            }
        }
    }

    func stop() {
        guard state == .recording else {
            return
        }

        state = .stopping
        let endDate = Date()

        sampleQueue.sync {
            recordingActive = false
        }

        locationManager.stopUpdatingLocation()
        workoutSession?.end()

        guard let workoutBuilder else {
            exportRecording(endedAt: endDate, healthKitError: nil)
            return
        }

        workoutBuilder.endCollection(withEnd: endDate) { [weak self] _, endError in
            guard let self else { return }

            workoutBuilder.finishWorkout { _, finishError in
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
        }

        workoutSession = session
        workoutBuilder = builder
        state = .recording

        session.startActivity(with: startDate)
        builder.beginCollection(withStart: startDate) { [weak self] _, error in
            if let error {
                self?.fail(error)
            }
        }

        locationManager.startUpdatingLocation()

        if CMSensorRecorder.isAccelerometerRecordingAvailable() {
            sensorRecorder.recordAccelerometer(forDuration: 12 * 3600)
        }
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
                let exportURL = try self.gpxExporter.export(recording)

                DispatchQueue.main.async {
                    self.workoutSession = nil
                    self.workoutBuilder = nil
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
                    self.fail(error)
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

    func upload() {
        guard let fileURL = lastExportURL else { return }
        guard case .idle = uploadState else { return }

        uploadState = .uploading

        var request = URLRequest(url: uploadEndpoint)
        request.httpMethod = "POST"

        let boundary = "Boundary-\(UUID().uuidString)"
        request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")

        var body = Data()
        let filename = fileURL.lastPathComponent
        body.append("--\(boundary)\r\n".data(using: .utf8)!)
        body.append("Content-Disposition: form-data; name=\"file\"; filename=\"\(filename)\"\r\n".data(using: .utf8)!)
        body.append("Content-Type: application/gzip\r\n\r\n".data(using: .utf8)!)
        if let fileData = try? Data(contentsOf: fileURL) {
            body.append(fileData)
        }
        body.append("\r\n--\(boundary)--\r\n".data(using: .utf8)!)

        let task = URLSession.shared.uploadTask(with: request, from: body) { [weak self] _, response, error in
            DispatchQueue.main.async {
                guard let self else { return }
                if let error {
                    self.uploadState = .failed(error.localizedDescription)
                    return
                }
                let statusCode = (response as? HTTPURLResponse)?.statusCode ?? 0
                if (200...399).contains(statusCode) {
                    self.uploadState = .done
                } else {
                    self.uploadState = .failed("Server returned \(statusCode)")
                }
            }
        }
        task.resume()
    }

    private func fail(_ error: Error) {
        DispatchQueue.main.async {
            self.locationManager.stopUpdatingLocation()
            self.workoutSession?.end()
            self.sampleQueue.async {
                self.recordingActive = false
            }
            self.state = .failed
            self.errorMessage = error.localizedDescription
        }
    }
}

extension WorkoutRecorder: CLLocationManagerDelegate {
    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        for location in locations {
            recordLocation(location)
        }
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        fail(error)
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        switch manager.authorizationStatus {
        case .authorizedAlways, .authorizedWhenInUse, .notDetermined:
            break

        case .denied, .restricted:
            if state == .recording || state == .requestingAuthorization {
                fail(RecorderError.locationAuthorizationDenied)
            }

        @unknown default:
            if state == .recording || state == .requestingAuthorization {
                fail(RecorderError.locationAuthorizationDenied)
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
    }

    func workoutSession(_ workoutSession: HKWorkoutSession, didFailWithError error: Error) {
        fail(error)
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
