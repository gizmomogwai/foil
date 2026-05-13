// CapturedFoilError.swift
// Snapshots the app-side observation point of an error so later reporting can
// render the useful source location and stack even after async hops.
import Foundation

struct CapturedFoilError: Error, LocalizedError {
    let context: String
    let capturedAt: Date
    let sourceFileID: String
    let sourceFunction: String
    let sourceLine: Int
    let threadDescription: String
    let callStackSymbols: [String]
    let underlyingError: Error

    static func capture(
        _ error: Error,
        context: String,
        file: String = #fileID,
        function: String = #function,
        line: Int = #line
    ) -> CapturedFoilError {
        if let capturedError = error as? CapturedFoilError {
            return capturedError
        }

        return CapturedFoilError(
            context: context,
            capturedAt: Date(),
            sourceFileID: file,
            sourceFunction: function,
            sourceLine: line,
            threadDescription: currentThreadDescription(),
            callStackSymbols: Thread.callStackSymbols,
            underlyingError: error
        )
    }

    var sourceLocation: String {
        "\(sourceFileID):\(sourceLine) in \(sourceFunction)"
    }

    var underlyingNSError: NSError {
        underlyingError as NSError
    }

    var errorDescription: String? {
        underlyingError.localizedDescription
    }

    static func currentThreadDescription() -> String {
        var components = [Thread.isMainThread ? "main" : "background"]
        let threadName = (Thread.current.name ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if !threadName.isEmpty {
            components.append("name=\(threadName)")
        }
        return components.joined(separator: ", ")
    }
}
