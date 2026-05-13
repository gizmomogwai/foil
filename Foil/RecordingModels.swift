// RecordingModels.swift
// Plain value types shared across the recording pipeline.
//
// RecordingState  – lifecycle enum driven by WorkoutRecorder and observed by ContentView.
// UploadState     – lifecycle enum for the optional post-workout upload to a local server.
// LocationSample  – a single GPS fix (lat/lon/altitude/speed/accuracy) copied from CLLocation.
// HeartRateSample – a timestamped heart-rate reading in bpm from HKLiveWorkoutBuilder.
// AccelerationSample – a timestamped x/y/z accelerometer reading in g from CMSensorRecorder.
// RecordingData   – the complete, immutable snapshot handed to GPXExporter when a session ends.
import CoreLocation
import Foundation

enum RecordingState {
    case idle
    case requestingAuthorization
    case recording
    case stopping
    case completed
    case failed
}

enum UploadState {
    case idle
    case uploading
    case done
    case failed(String)
}

struct LocationSample {
    let timestamp: Date
    let latitude: CLLocationDegrees
    let longitude: CLLocationDegrees
    let altitude: CLLocationDistance
    let horizontalAccuracy: CLLocationAccuracy
    let verticalAccuracy: CLLocationAccuracy
    let speed: CLLocationSpeed

    init(location: CLLocation) {
        timestamp = location.timestamp
        latitude = location.coordinate.latitude
        longitude = location.coordinate.longitude
        altitude = location.altitude
        horizontalAccuracy = location.horizontalAccuracy
        verticalAccuracy = location.verticalAccuracy
        speed = location.speed
    }
}

struct HeartRateSample {
    let timestamp: Date
    let beatsPerMinute: Double
}

struct AccelerationSample {
    let timestamp: Date
    let x: Double
    let y: Double
    let z: Double
}

struct RecordingData {
    let startDate: Date
    let endDate: Date
    let distanceMeters: CLLocationDistance
    let locations: [LocationSample]
    let heartRates: [HeartRateSample]
    let accelerations: [AccelerationSample]
}

extension Date {
    var isoFileTimestamp: String {
        Self.makeIsoFileTimestampFormatter().string(from: self)
    }

    static func fromIsoFileTimestamp(_ value: String) -> Date? {
        makeIsoFileTimestampFormatter().date(from: value)
    }

    private static func makeIsoFileTimestampFormatter() -> DateFormatter {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        return formatter
    }
}
