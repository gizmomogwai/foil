// GPXExporter.swift
// Serialises a RecordingData value into a gzip-compressed GPX 1.1 file and writes it
// to the app's Documents directory as "Foil-yyyyMMdd-HHmmss.gpx.gz".
//
// Standard GPX 1.1 <trkpt> elements carry latitude, longitude, elevation, and time.
// Two extension namespaces add the richer data:
//
//   gpxtpx:TrackPointExtension / gpxtpx:hr  – latest heart rate on each track point,
//     compatible with Garmin and most GPX consumers.
//
//   foil:samples – attached to each track point (and to <metadata> when no GPS is
//     available); contains all <foil:heartRate> and <foil:acceleration> readings that
//     fell within that point's time interval, preserving full temporal resolution.
//
//   foil:summary  – in <metadata>; records total distance, start/end times, and
//     sample counts for quick inspection without parsing the full track.
//
// Compression uses zlib deflate (gzip format) via the system zlib, chunked at 16 KB.
import CoreLocation
import Foundation
import zlib

struct GPXExporter {
    private static let gzipChunkSize = 16 * 1024
    private static let namespace = "urn:foil:gpx:1"

    func export(_ recording: RecordingData) throws -> URL {
        let documentsDirectory = try FileManager.default.url(
            for: .documentDirectory,
            in: .userDomainMask,
            appropriateFor: nil,
            create: true
        )
        let fileName = "Foil-\(fileTimestamp(recording.startDate)).gpx.gz"
        let exportURL = documentsDirectory.appendingPathComponent(fileName)

        let gpxData = Data(buildGPX(for: recording).utf8)
        try gzip(gpxData).write(to: exportURL, options: .atomic)
        return exportURL
    }

    private func buildGPX(for recording: RecordingData) -> String {
        let locations = recording.locations.sorted { $0.timestamp < $1.timestamp }
        let heartRates = recording.heartRates.sorted { $0.timestamp < $1.timestamp }
        let accelerations = recording.accelerations.sorted { $0.timestamp < $1.timestamp }

        var gpx: [String] = []
        gpx.append(#"<?xml version="1.0" encoding="UTF-8"?>"#)
        gpx.append(#"<gpx version="1.1" creator="Foil" xmlns="http://www.topografix.com/GPX/1/1" xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1" xmlns:foil="\#(Self.namespace)" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">"#)
        gpx.append("  <metadata>")
        gpx.append("    <name>Foil Run</name>")
        gpx.append("    <time>\(iso8601(recording.startDate))</time>")
        gpx.append("    <extensions>")
        gpx.append(#"      <foil:summary distanceMeters="\#(format(recording.distanceMeters, precision: 2))" start="\#(iso8601(recording.startDate))" end="\#(iso8601(recording.endDate))" locations="\#(locations.count)" heartRates="\#(heartRates.count)" accelerations="\#(accelerations.count)"/>"#)
        if locations.isEmpty {
            appendSampleBlock(to: &gpx, heartRates: heartRates, accelerations: accelerations, indent: "      ")
        }
        gpx.append("    </extensions>")
        gpx.append("  </metadata>")
        gpx.append("  <trk>")
        gpx.append("    <name>Foil Run</name>")
        gpx.append("    <type>running</type>")
        gpx.append("    <trkseg>")

        var heartRateIndex = 0
        var accelerationIndex = 0
        var latestHeartRate: HeartRateSample?
        var previousTimestamp = recording.startDate

        for (index, location) in locations.enumerated() {
            let intervalStart = previousTimestamp
            let intervalEnd = index == locations.indices.last ? recording.endDate : location.timestamp

            var intervalHeartRates: [HeartRateSample] = []
            while heartRateIndex < heartRates.count, heartRates[heartRateIndex].timestamp <= intervalEnd {
                let sample = heartRates[heartRateIndex]
                if sample.timestamp >= intervalStart {
                    intervalHeartRates.append(sample)
                }
                latestHeartRate = sample
                heartRateIndex += 1
            }

            var intervalAccelerations: [AccelerationSample] = []
            while accelerationIndex < accelerations.count, accelerations[accelerationIndex].timestamp <= intervalEnd {
                let sample = accelerations[accelerationIndex]
                if sample.timestamp >= intervalStart {
                    intervalAccelerations.append(sample)
                }
                accelerationIndex += 1
            }

            gpx.append(#"      <trkpt lat="\#(format(location.latitude, precision: 8))" lon="\#(format(location.longitude, precision: 8))">"#)
            if location.verticalAccuracy >= 0 {
                gpx.append("        <ele>\(format(location.altitude, precision: 2))</ele>")
            }
            gpx.append("        <time>\(iso8601(location.timestamp))</time>")
            gpx.append("        <extensions>")

            if let latestHeartRate {
                gpx.append("          <gpxtpx:TrackPointExtension>")
                gpx.append("            <gpxtpx:hr>\(Int(latestHeartRate.beatsPerMinute.rounded()))</gpxtpx:hr>")
                gpx.append("          </gpxtpx:TrackPointExtension>")
            }

            gpx.append(#"          <foil:samples speedMetersPerSecond="\#(format(max(location.speed, 0), precision: 3))" horizontalAccuracyMeters="\#(format(location.horizontalAccuracy, precision: 2))">"#)

            for heartRate in intervalHeartRates {
                gpx.append(#"            <foil:heartRate time="\#(iso8601(heartRate.timestamp))" bpm="\#(format(heartRate.beatsPerMinute, precision: 1))"/>"#)
            }

            for acceleration in intervalAccelerations {
                gpx.append(#"            <foil:acceleration time="\#(iso8601(acceleration.timestamp))" x="\#(format(acceleration.x, precision: 6))" y="\#(format(acceleration.y, precision: 6))" z="\#(format(acceleration.z, precision: 6))"/>"#)
            }

            gpx.append("          </foil:samples>")
            gpx.append("        </extensions>")
            gpx.append("      </trkpt>")

            previousTimestamp = intervalEnd
        }

        gpx.append("    </trkseg>")
        gpx.append("  </trk>")
        gpx.append("</gpx>")

        return gpx.joined(separator: "\n") + "\n"
    }

    private func iso8601(_ date: Date) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter.string(from: date)
    }

    private func appendSampleBlock(
        to gpx: inout [String],
        heartRates: [HeartRateSample],
        accelerations: [AccelerationSample],
        indent: String
    ) {
        gpx.append("\(indent)<foil:samples>")

        for heartRate in heartRates {
            gpx.append(#"\#(indent)  <foil:heartRate time="\#(iso8601(heartRate.timestamp))" bpm="\#(format(heartRate.beatsPerMinute, precision: 1))"/>"#)
        }

        for acceleration in accelerations {
            gpx.append(#"\#(indent)  <foil:acceleration time="\#(iso8601(acceleration.timestamp))" x="\#(format(acceleration.x, precision: 6))" y="\#(format(acceleration.y, precision: 6))" z="\#(format(acceleration.z, precision: 6))"/>"#)
        }

        gpx.append("\(indent)</foil:samples>")
    }

    private func fileTimestamp(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.dateFormat = "yyyyMMdd-HHmmss"
        return formatter.string(from: date)
    }

    private func format(_ value: Double, precision: Int) -> String {
        String(format: "%.\(precision)f", locale: Locale(identifier: "en_US_POSIX"), value)
    }

    private func gzip(_ data: Data) throws -> Data {
        var stream = z_stream()
        let initializationStatus = deflateInit2_(
            &stream,
            Z_DEFAULT_COMPRESSION,
            Z_DEFLATED,
            16 + MAX_WBITS,
            8,
            Z_DEFAULT_STRATEGY,
            ZLIB_VERSION,
            Int32(MemoryLayout<z_stream>.size)
        )
        guard initializationStatus == Z_OK else {
            throw ExportError.gzipInitializationFailed(initializationStatus)
        }
        defer { deflateEnd(&stream) }

        return try data.withUnsafeBytes { inputBuffer in
            stream.next_in = UnsafeMutablePointer<Bytef>(
                mutating: inputBuffer.bindMemory(to: Bytef.self).baseAddress
            )
            stream.avail_in = uInt(inputBuffer.count)

            var gzipped = Data()
            var outputBuffer = [UInt8](repeating: 0, count: Self.gzipChunkSize)
            var compressionStatus: Int32

            repeat {
                compressionStatus = outputBuffer.withUnsafeMutableBytes { outputBytes in
                    guard let outputBaseAddress = outputBytes.bindMemory(to: Bytef.self).baseAddress else {
                        return Z_MEM_ERROR
                    }

                    stream.next_out = outputBaseAddress
                    stream.avail_out = uInt(Self.gzipChunkSize)
                    return deflate(&stream, Z_FINISH)
                }

                let byteCount = Self.gzipChunkSize - Int(stream.avail_out)
                if byteCount > 0 {
                    gzipped.append(outputBuffer, count: byteCount)
                }

                guard compressionStatus == Z_OK || compressionStatus == Z_STREAM_END else {
                    throw ExportError.gzipCompressionFailed(compressionStatus)
                }
            } while compressionStatus != Z_STREAM_END

            return gzipped
        }
    }

    private enum ExportError: LocalizedError {
        case gzipInitializationFailed(Int32)
        case gzipCompressionFailed(Int32)

        var errorDescription: String? {
            switch self {
            case .gzipInitializationFailed(let status):
                return "Could not initialize GPX gzip compression (zlib status \(status))."
            case .gzipCompressionFailed(let status):
                return "Could not compress GPX data (zlib status \(status))."
            }
        }
    }
}
