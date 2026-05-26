// GPXExporter.swift
// Serialises a RecordingData value into a gzip-compressed GPX 1.1 file and writes it
// to the app's Documents directory.
//
// Standard GPX 1.1 <trkpt> elements carry latitude, longitude, elevation, and time.
// Two extension namespaces add the richer data:
//
//   gpxtpx:TrackPointExtension / gpxtpx:hr  – latest heart rate on each track point,
//     compatible with Garmin and most GPX consumers.
//
//   foil:samples – attached to each track point (and to <metadata> when no GPS is
//     available); contains <foil:acceleration> readings that fell within that point's
//     time interval. Heart rate is only exported through gpxtpx:hr.
//
//   foil:summary  – in <metadata>; records total distance, start/end times, and
//     persisted sample counts for quick inspection without parsing the full track.
//
// Compression uses zlib deflate (gzip format) via the system zlib, chunked at 16 KB.
// GPX lines are fed directly into the compressor, which writes compressed output
// straight to a temporary file on disk — no in-memory buffer is ever accumulated.
// On success the temporary file is renamed to the final path (atomic-like behaviour).
import CoreLocation
import Foundation
import zlib

struct GPXExporter {
    private static let namespace = "urn:foil:gpx:1"

    func export(_ recording: RecordingData, progress: ((Double) -> Void)? = nil) throws -> URL {
        let documentsDirectory = try FileManager.default.url(
            for: .documentDirectory,
            in: .userDomainMask,
            appropriateFor: nil,
            create: true
        )
        let fileName = "\(recording.startDate.isoFileTimestamp).gpx.gz"
        let exportURL = documentsDirectory.appendingPathComponent(fileName)
        let tempURL = exportURL.appendingPathExtension("tmp")
        let formatting = ExportFormattingContext()

        let writer = try GzipWriter(writingTo: tempURL)
        do {
            try writeGPX(for: recording, to: writer, formatting: formatting, progress: progress)
            try writer.finalize()
        } catch {
            try? FileManager.default.removeItem(at: tempURL)
            throw error
        }

        let fm = FileManager.default
        if fm.fileExists(atPath: exportURL.path) {
            try fm.removeItem(at: exportURL)
        }
        try fm.moveItem(at: tempURL, to: exportURL)
        return exportURL
    }

    private func writeGPX(
        for recording: RecordingData,
        to writer: GzipWriter,
        formatting: ExportFormattingContext,
        progress: ((Double) -> Void)? = nil
    ) throws {
        let locations = recording.locations.sorted { $0.timestamp < $1.timestamp }
        let heartRates = recording.heartRates.sorted { $0.timestamp < $1.timestamp }
        let accelerations = recording.accelerations.sorted { $0.timestamp < $1.timestamp }
        let exportedHeartRateCount = countExportedHeartRates(
            in: locations,
            heartRates: heartRates,
            endDate: recording.endDate
        )

        try writer.write(#"<?xml version="1.0" encoding="UTF-8"?>"# + "\n")
        try writer.write(#"<gpx version="1.1" creator="Foil" xmlns="http://www.topografix.com/GPX/1/1" xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1" xmlns:foil="\#(Self.namespace)" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">"# + "\n")
        try writer.write("  <metadata>\n")
        try writer.write("    <name>Foil Run</name>\n")
        try writer.write("    <time>\(iso8601(recording.startDate, formatting: formatting))</time>\n")
        try writer.write("    <extensions>\n")
        try writer.write(#"      <foil:summary distanceMeters="\#(format(recording.distanceMeters, precision: 2, formatting: formatting))" start="\#(iso8601(recording.startDate, formatting: formatting))" end="\#(iso8601(recording.endDate, formatting: formatting))" locations="\#(locations.count)" heartRates="\#(exportedHeartRateCount)" accelerations="\#(accelerations.count)"/>"# + "\n")
        if locations.isEmpty {
            if !accelerations.isEmpty {
                try writeAccelerationSampleBlock(
                    to: writer,
                    accelerations: accelerations,
                    indent: "      ",
                    formatting: formatting
                )
            }
            progress?(1.0)
        }
        try writer.write("    </extensions>\n")
        try writer.write("  </metadata>\n")
        try writer.write("  <trk>\n")
        try writer.write("    <name>Foil Run</name>\n")
        try writer.write("    <type>running</type>\n")
        try writer.write("    <trkseg>\n")

        var heartRateIndex = 0
        var accelerationIndex = 0
        var latestHeartRate: HeartRateSample?
        var previousTimestamp = recording.startDate
        let totalLocations = locations.count
        var lastReportedPercent = -1

        for (index, location) in locations.enumerated() {
            let intervalStart = previousTimestamp
            let intervalEnd = index == locations.indices.last ? recording.endDate : location.timestamp

            while heartRateIndex < heartRates.count, heartRates[heartRateIndex].timestamp <= intervalEnd {
                latestHeartRate = heartRates[heartRateIndex]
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

            try writer.write(#"      <trkpt lat="\#(format(location.latitude, precision: 8, formatting: formatting))" lon="\#(format(location.longitude, precision: 8, formatting: formatting))">"# + "\n")
            if location.verticalAccuracy >= 0 {
                try writer.write("        <ele>\(format(location.altitude, precision: 2, formatting: formatting))</ele>\n")
            }
            try writer.write("        <time>\(iso8601(location.timestamp, formatting: formatting))</time>\n")
            try writer.write("        <extensions>\n")

            if let latestHeartRate {
                try writer.write("          <gpxtpx:TrackPointExtension>\n")
                try writer.write("            <gpxtpx:hr>\(Int(latestHeartRate.beatsPerMinute.rounded()))</gpxtpx:hr>\n")
                try writer.write("          </gpxtpx:TrackPointExtension>\n")
            }

            try writer.write(#"          <foil:samples speedMetersPerSecond="\#(format(max(location.speed, 0), precision: 3, formatting: formatting))" horizontalAccuracyMeters="\#(format(location.horizontalAccuracy, precision: 2, formatting: formatting))">"# + "\n")

            for acceleration in intervalAccelerations {
                try writer.write(#"            <foil:acceleration time="\#(iso8601(acceleration.timestamp, formatting: formatting))" x="\#(format(acceleration.x, precision: 6, formatting: formatting))" y="\#(format(acceleration.y, precision: 6, formatting: formatting))" z="\#(format(acceleration.z, precision: 6, formatting: formatting))"/>"# + "\n")
            }

            try writer.write("          </foil:samples>\n")
            try writer.write("        </extensions>\n")
            try writer.write("      </trkpt>\n")

            previousTimestamp = intervalEnd
            let progressValue = Double(index + 1) / Double(totalLocations)
            let progressPercent = min(100, Int(progressValue * 100))
            if progressPercent != lastReportedPercent || index == locations.indices.last {
                lastReportedPercent = progressPercent
                progress?(progressValue)
            }
        }

        try writer.write("    </trkseg>\n")
        try writer.write("  </trk>\n")
        try writer.write("</gpx>\n")
    }

    private func iso8601(_ date: Date, formatting: ExportFormattingContext) -> String {
        formatting.iso8601Formatter.string(from: date)
    }

    private func countExportedHeartRates(
        in locations: [LocationSample],
        heartRates: [HeartRateSample],
        endDate: Date
    ) -> Int {
        guard !locations.isEmpty else { return 0 }

        var heartRateIndex = 0
        var latestHeartRate: HeartRateSample?
        var exportedCount = 0

        for (index, location) in locations.enumerated() {
            let intervalEnd = index == locations.indices.last ? endDate : location.timestamp
            while heartRateIndex < heartRates.count, heartRates[heartRateIndex].timestamp <= intervalEnd {
                latestHeartRate = heartRates[heartRateIndex]
                heartRateIndex += 1
            }

            if latestHeartRate != nil {
                exportedCount += 1
            }
        }

        return exportedCount
    }

    private func writeAccelerationSampleBlock(
        to writer: GzipWriter,
        accelerations: [AccelerationSample],
        indent: String,
        formatting: ExportFormattingContext
    ) throws {
        try writer.write("\(indent)<foil:samples>\n")

        for acceleration in accelerations {
            try writer.write(#"\#(indent)  <foil:acceleration time="\#(iso8601(acceleration.timestamp, formatting: formatting))" x="\#(format(acceleration.x, precision: 6, formatting: formatting))" y="\#(format(acceleration.y, precision: 6, formatting: formatting))" z="\#(format(acceleration.z, precision: 6, formatting: formatting))"/>"# + "\n")
        }

        try writer.write("\(indent)</foil:samples>\n")
    }

    private func format(_ value: Double, precision: Int, formatting: ExportFormattingContext) -> String {
        String(format: "%.\(precision)f", locale: formatting.locale, value)
    }

    private final class ExportFormattingContext {
        let iso8601Formatter: ISO8601DateFormatter
        let locale = Locale(identifier: "en_US_POSIX")

        init() {
            let formatter = ISO8601DateFormatter()
            formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
            iso8601Formatter = formatter
        }
    }

    private enum ExportError: LocalizedError {
        case fileCreationFailed
        case gzipInitializationFailed(Int32)
        case gzipCompressionFailed(Int32)

        var errorDescription: String? {
            switch self {
            case .fileCreationFailed:
                return "Could not create the GPX output file."
            case .gzipInitializationFailed(let status):
                return "Could not initialize GPX gzip compression (zlib status \(status))."
            case .gzipCompressionFailed(let status):
                return "Could not compress GPX data (zlib status \(status))."
            }
        }
    }

    // Streams UTF-8 bytes through a zlib gzip compressor, writing compressed output
    // directly to a file. Using a class keeps the z_stream at a stable heap address
    // as required by zlib.
    private final class GzipWriter {
        private var stream: z_stream
        private let fileHandle: FileHandle
        private static let chunkSize = 16 * 1024
        private var outputBuffer = [UInt8](repeating: 0, count: chunkSize)
        private var finalised = false

        init(writingTo url: URL) throws {
            guard FileManager.default.createFile(atPath: url.path, contents: nil) else {
                throw ExportError.fileCreationFailed
            }
            let handle = try FileHandle(forWritingTo: url)

            self.stream = z_stream()
            self.fileHandle = handle

            let status = deflateInit2_(
                &stream,
                Z_DEFAULT_COMPRESSION,
                Z_DEFLATED,
                16 + MAX_WBITS,
                8,
                Z_DEFAULT_STRATEGY,
                ZLIB_VERSION,
                Int32(MemoryLayout<z_stream>.size)
            )
            guard status == Z_OK else {
                handle.closeFile()
                throw ExportError.gzipInitializationFailed(status)
            }
        }

        deinit {
            if !finalised { deflateEnd(&stream) }
        }

        // Compress one UTF-8 string fragment and write the compressed bytes directly to the file.
        func write(_ string: String) throws {
            let bytes = Array(string.utf8)
            guard !bytes.isEmpty else { return }
            try bytes.withUnsafeBytes { inputBytes in
                stream.next_in = UnsafeMutablePointer(
                    mutating: inputBytes.bindMemory(to: Bytef.self).baseAddress
                )
                stream.avail_in = uInt(bytes.count)
                var status: Int32
                repeat {
                    status = outputBuffer.withUnsafeMutableBytes { outputBytes -> Int32 in
                        guard let base = outputBytes.bindMemory(to: Bytef.self).baseAddress else {
                            return Z_MEM_ERROR
                        }
                        stream.next_out = base
                        stream.avail_out = uInt(Self.chunkSize)
                        return deflate(&stream, Z_NO_FLUSH)
                    }
                    let produced = Self.chunkSize - Int(stream.avail_out)
                    if produced > 0 { fileHandle.write(Data(outputBuffer[0..<produced])) }
                    guard status == Z_OK || status == Z_BUF_ERROR else {
                        throw ExportError.gzipCompressionFailed(status)
                    }
                } while stream.avail_in > 0 || stream.avail_out == 0
            }
        }

        // Flush remaining compressed bytes to the file and close it.
        func finalize() throws {
            var status: Int32
            repeat {
                status = outputBuffer.withUnsafeMutableBytes { outputBytes -> Int32 in
                    guard let base = outputBytes.bindMemory(to: Bytef.self).baseAddress else {
                        return Z_MEM_ERROR
                    }
                    stream.next_out = base
                    stream.avail_out = uInt(Self.chunkSize)
                    return deflate(&stream, Z_FINISH)
                }
                let produced = Self.chunkSize - Int(stream.avail_out)
                if produced > 0 { fileHandle.write(Data(outputBuffer[0..<produced])) }
                guard status == Z_OK || status == Z_STREAM_END else {
                    throw ExportError.gzipCompressionFailed(status)
                }
            } while status != Z_STREAM_END
            deflateEnd(&stream)
            finalised = true
            fileHandle.closeFile()
        }
    }
}
