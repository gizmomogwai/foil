// UploadBrowserView.swift
// Browse locally saved GPX exports and error reports, show per-file upload counts,
// upload or re-upload individual entries to the Foil server, and delete local
// files from the watch with a swipe action.
import Foundation
import SwiftUI
import Network
import Combine

// Inline MdnsDiscoverer to ensure included in build target (avoid separate file not added to Xcode project).
private final class MdnsDiscoverer {
    private var browser: NWBrowser?
    private let queue = DispatchQueue(label: "foil.mdns.browser")
    let discoveredName = PassthroughSubject<String, Never>()

    func startBrowsing() {
        queue.async { [weak self] in
            guard let self = self else { return }
            if self.browser != nil { return }

            let descriptor = NWBrowser.Descriptor.bonjourWithTXTRecord(type: "_foil._tcp", domain: nil)
            let params = NWParameters()
            let browser = NWBrowser(for: descriptor, using: params)

            browser.browseResultsChangedHandler = { results, _ in
                for result in results {
                    let discoveredHost: String? = {
                        if case let .bonjour(txtRecord) = result.metadata {
                            return txtRecord["ip"]
                        }

                        return nil
                    }()

                    if let discoveredHost {
                        self.discoveredName.send(discoveredHost)
                        self.stopBrowsing()
                        return
                    }
                }
            }

            browser.stateUpdateHandler = { newState in
                switch newState {
                case .failed(_), .cancelled:
                    self.stopBrowsing()
                default:
                    break
                }
            }

            self.browser = browser
            browser.start(queue: self.queue)
        }
    }

    func stopBrowsing() {
        queue.async { [weak self] in
            guard let self = self else { return }
            self.browser?.cancel()
            self.browser = nil
        }
    }
}

struct UploadBrowserView: View {
    @ObservedObject var model: UploadBrowserModel

    var body: some View {
        List {
            if model.discoveredServerName == nil {
                HStack {
                    ProgressView()
                    Text("Searching for server…")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            } else {
                if let name = model.discoveredServerName {
                    Button {
                        model.rediscoverServer()
                    } label: {
                        HStack {
                            Text("Server: \(name)")
                            Spacer(minLength: 8)
                            Image(systemName: "arrow.clockwise")
                                .font(.caption2)
                        }
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                    }
                    .buttonStyle(.plain)
                }
            }

            if let inventoryErrorMessage = model.inventoryErrorMessage {
                Text(inventoryErrorMessage)
                    .font(.caption2)
                    .foregroundStyle(.red)
            }

            if model.entries.isEmpty, model.inventoryErrorMessage == nil {
                Text("No local GPX exports or error reports yet.")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            } else {
                ForEach(model.entries) { entry in
                    VStack(alignment: .leading, spacing: 6) {
                        Text(entry.fileName)
                            .font(.caption2)
                            .lineLimit(3)

                        HStack {
                            Text(entry.kind.label)
                            Spacer()
                            Text(entry.uploadCountText)
                        }
                        .font(.caption2)
                        .foregroundStyle(.secondary)

                        uploadStateView(for: model.uploadState(for: entry))

                        Button(entry.uploadActionTitle) {
                            model.upload(entry)
                        }
                        .buttonStyle(.bordered)
                        .font(.caption2)
                        .disabled(model.isUploading(entry) || model.discoveredServerName == nil)
                    }
                    .padding(.vertical, 2)
                    .swipeActions(edge: .trailing, allowsFullSwipe: false) {
                        if model.canDelete(entry) {
                            Button(role: .destructive) {
                                model.delete(entry)
                            } label: {
                                Label("Delete", systemImage: "trash")
                            }
                        }
                    }
                }
            }
        }
        .navigationTitle("Uploads")
        .onAppear {
            model.refresh()
        }
        .onDisappear {
            model.stopDiscovery()
        }
    }

    @ViewBuilder
    private func uploadStateView(for state: UploadState) -> some View {
        switch state {
        case .idle:
            EmptyView()

        case .uploading:
            ProgressView("Uploading")
                .font(.caption2)

        case .done:
            Label("Uploaded", systemImage: "checkmark.circle.fill")
                .font(.caption2)
                .foregroundStyle(.green)

        case .failed(let message):
            VStack(alignment: .leading, spacing: 2) {
                Label("Upload failed", systemImage: "exclamationmark.circle")
                    .font(.caption2)
                    .foregroundStyle(.red)
                Text(message)
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
            }
        }
    }
}

@MainActor
final class UploadBrowserModel: ObservableObject {
    @Published private(set) var entries: [LocalDocumentFileEntry] = []
    @Published private(set) var inventoryErrorMessage: String?
    @Published private var uploadStates: [String: UploadState] = [:]
    @Published var discoveredServerName: String? = nil

    private let inventory = LocalDocumentFileInventory()
    private let metadataStore = UploadMetadataStore()
    private let uploader = FoilFileUploader()
    private let mdns = MdnsDiscoverer()
    private var mdnsCancellable: AnyCancellable? = nil

    func refresh() {
        do {
            entries = try inventory.loadEntries(uploadMetadata: metadataStore.load())
            inventoryErrorMessage = nil

            let validEntryIDs = Set(entries.map(\.id))
            uploadStates = uploadStates.filter { validEntryIDs.contains($0.key) }
        } catch {
            entries = []
            inventoryErrorMessage = error.localizedDescription
        }

        // Start discovery when refreshing view
        startDiscoveryIfNeeded()
    }

    private func startDiscoveryIfNeeded() {
        guard discoveredServerName == nil else { return }
        mdnsCancellable = mdns.discoveredName
            .receive(on: DispatchQueue.main)
            .sink { [weak self] (name: String) in
                self?.discoveredServerName = name
                self?.mdnsCancellable?.cancel()
                self?.mdnsCancellable = nil
            }
        mdns.startBrowsing()
    }

    func rediscoverServer() {
        stopDiscovery()
        discoveredServerName = nil
        startDiscoveryIfNeeded()
    }

    func stopDiscovery() {
        mdns.stopBrowsing()
        mdnsCancellable?.cancel()
        mdnsCancellable = nil
    }

    func upload(_ entry: LocalDocumentFileEntry) {
        guard !isUploading(entry) else { return }
        guard let serverHost = discoveredServerName else {
            startDiscoveryIfNeeded()
            return
        }

        uploadStates[entry.id] = .uploading
        uploader.upload(fileAt: entry.url, kind: entry.kind, serverHost: serverHost) { [weak self] result in
            DispatchQueue.main.async {
                guard let self else { return }

                switch result {
                case .success:
                    self.metadataStore.recordSuccessfulUpload(for: entry.fileName)
                    self.refresh()
                    self.uploadStates[entry.id] = .done

                case .failure(let error):
                    FoilErrorReportWriter.write(context: "file-upload-\(entry.kind.rawValue)", error: error)
                    self.refresh()
                    self.uploadStates[entry.id] = .failed(error.localizedDescription)
                }
            }
        }
    }

    func delete(_ entry: LocalDocumentFileEntry) {
        guard entry.isLocallyDeletable else {
            inventoryErrorMessage = "This file cannot be deleted."
            return
        }

        guard !isUploading(entry) else {
            inventoryErrorMessage = "Wait for the current upload to finish before deleting."
            return
        }

        do {
            try FileManager.default.removeItem(at: entry.url)
            metadataStore.removeUploadMetadata(for: entry.fileName)
            uploadStates.removeValue(forKey: entry.id)
            refresh()
        } catch {
            FoilErrorReportWriter.write(context: "file-delete-\(entry.kind.rawValue)", error: error)
            inventoryErrorMessage = "Delete failed: \(error.localizedDescription)"
        }
    }

    func uploadState(for entry: LocalDocumentFileEntry) -> UploadState {
        uploadStates[entry.id] ?? .idle
    }

    func canDelete(_ entry: LocalDocumentFileEntry) -> Bool {
        entry.isLocallyDeletable && !isUploading(entry)
    }

    func isUploading(_ entry: LocalDocumentFileEntry) -> Bool {
        if case .uploading = uploadState(for: entry) {
            return true
        }
        return false
    }
}

struct LocalDocumentFileEntry: Identifiable, Equatable {
    let url: URL
    let kind: LocalDocumentFileKind
    let modifiedDate: Date
    let uploadCount: Int
    let lastUploadedAt: Date?

    var id: String { fileName }
    var fileName: String { url.lastPathComponent }

    var uploadActionTitle: String {
        uploadCount == 0 ? "Upload" : "Re-upload"
    }

    var uploadCountText: String {
        "\(uploadCount) upload" + (uploadCount == 1 ? "" : "s")
    }

    var isLocallyDeletable: Bool {
        switch kind {
        case .recording, .errorReport:
            return true
        }
    }
}

enum LocalDocumentFileKind: String {
    case recording
    case errorReport

    var label: String {
        switch self {
        case .recording:
            return "GPX"
        case .errorReport:
            return "Error"
        }
    }
}

private struct StoredUploadMetadata: Codable {
    var successfulUploadCount: Int
    var lastUploadedAt: Date?
}

private struct LocalDocumentFileInventory {
    func loadEntries(uploadMetadata: [String: StoredUploadMetadata]) throws -> [LocalDocumentFileEntry] {
        let documentsDirectory = try FileManager.default.url(
            for: .documentDirectory,
            in: .userDomainMask,
            appropriateFor: nil,
            create: true
        )
        let urls = try FileManager.default.contentsOfDirectory(
            at: documentsDirectory,
            includingPropertiesForKeys: [.contentModificationDateKey, .isRegularFileKey],
            options: [.skipsHiddenFiles]
        )

        return urls
            .compactMap { url in
                guard let kind = classify(url.lastPathComponent) else { return nil }

                let resourceValues = try? url.resourceValues(forKeys: [.contentModificationDateKey, .isRegularFileKey])
                guard resourceValues?.isRegularFile ?? true else { return nil }

                let metadata = uploadMetadata[url.lastPathComponent]
                return LocalDocumentFileEntry(
                    url: url,
                    kind: kind,
                    modifiedDate: resourceValues?.contentModificationDate ?? .distantPast,
                    uploadCount: metadata?.successfulUploadCount ?? 0,
                    lastUploadedAt: metadata?.lastUploadedAt
                )
            }
            .sorted { lhs, rhs in
                if lhs.modifiedDate == rhs.modifiedDate {
                    return lhs.fileName > rhs.fileName
                }
                return lhs.modifiedDate > rhs.modifiedDate
            }
    }

    private func classify(_ fileName: String) -> LocalDocumentFileKind? {
        FoilLocalDocumentFiles.classify(fileName)
    }
}

private enum FoilLocalDocumentFiles {
    private static let recordingSuffix = ".gpx.gz"
    private static let legacyErrorReportPrefix = "Foil-error-"
    private static let legacyErrorReportSuffix = ".txt"
    private static let currentErrorReportSuffix = "-error.txt"

    static let maxStoredErrorReports = 5

    static func classify(_ fileName: String) -> LocalDocumentFileKind? {
        if fileName.hasSuffix(recordingSuffix) {
            return .recording
        }
        if errorReportTimestamp(for: fileName) != nil {
            return .errorReport
        }
        return nil
    }

    static func currentErrorReportFileName(for date: Date) -> String {
        "\(date.isoFileTimestamp)\(currentErrorReportSuffix)"
    }

    static func errorReportTimestamp(for fileName: String) -> Date? {
        currentErrorReportTimestamp(for: fileName) ?? legacyErrorReportTimestamp(for: fileName)
    }

    private static func currentErrorReportTimestamp(for fileName: String) -> Date? {
        guard fileName.hasSuffix(currentErrorReportSuffix) else { return nil }
        let timestamp = String(fileName.dropLast(currentErrorReportSuffix.count))
        return Date.fromIsoFileTimestamp(timestamp)
    }

    private static func legacyErrorReportTimestamp(for fileName: String) -> Date? {
        guard fileName.hasPrefix(legacyErrorReportPrefix), fileName.hasSuffix(legacyErrorReportSuffix) else {
            return nil
        }

        let timestamp = String(
            fileName
                .dropFirst(legacyErrorReportPrefix.count)
                .dropLast(legacyErrorReportSuffix.count)
        )
        return Date.fromIsoFileTimestamp(timestamp)
    }
}

private final class UploadMetadataStore {
    private let defaults: UserDefaults
    private let defaultsKey = "Foil.UploadMetadata"

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    func load() -> [String: StoredUploadMetadata] {
        guard let data = defaults.data(forKey: defaultsKey) else { return [:] }

        do {
            return try JSONDecoder().decode([String: StoredUploadMetadata].self, from: data)
        } catch {
            FoilErrorReportWriter.write(context: "upload-metadata-load", error: error)
            defaults.removeObject(forKey: defaultsKey)
            return [:]
        }
    }

    func recordSuccessfulUpload(for fileName: String) {
        var metadata = load()
        var stored = metadata[fileName] ?? StoredUploadMetadata(
            successfulUploadCount: 0,
            lastUploadedAt: nil
        )
        stored.successfulUploadCount += 1
        stored.lastUploadedAt = Date()
        metadata[fileName] = stored
        save(metadata)
    }

    func removeUploadMetadata(for fileName: String) {
        var metadata = load()
        guard metadata.removeValue(forKey: fileName) != nil else { return }
        save(metadata)
    }

    private func save(_ metadata: [String: StoredUploadMetadata]) {
        if metadata.isEmpty {
            defaults.removeObject(forKey: defaultsKey)
            return
        }

        do {
            let data = try JSONEncoder().encode(metadata)
            defaults.set(data, forKey: defaultsKey)
        } catch {
            FoilErrorReportWriter.write(context: "upload-metadata-save", error: error)
        }
    }
}

private final class FoilFileUploader {
    func upload(
        fileAt fileURL: URL,
        kind: LocalDocumentFileKind,
        serverHost: String,
        completion: @escaping (Result<Void, Error>) -> Void
    ) {
        do {
            let endpoint = try uploadEndpoint(for: kind, serverHost: serverHost)

            var request = URLRequest(url: endpoint)
            request.httpMethod = "POST"
            request.setValue(mimeType(for: kind), forHTTPHeaderField: "Content-Type")
            // Provide filename for raw POST uploads so server can validate and store file
            request.setValue(fileURL.lastPathComponent, forHTTPHeaderField: "X-Filename")

            DispatchQueue.global(qos: .userInitiated).async {
                // Stream file from disk to avoid loading into memory and ensure Content-Length is set.
                let task = URLSession.shared.uploadTask(with: request, fromFile: fileURL) { _, response, error in
                    if let error {
                        completion(.failure(error))
                        return
                    }

                    let statusCode = (response as? HTTPURLResponse)?.statusCode ?? 0
                    if (200...399).contains(statusCode) {
                        completion(.success(()))
                    } else {
                        completion(.failure(UploadError.serverResponse(statusCode)))
                    }
                }
                task.resume()
            }
        } catch {
            completion(.failure(error))
        }
    }

    private func uploadEndpoint(for kind: LocalDocumentFileKind, serverHost: String) throws -> URL {
        // Use the published address directly. No Bonjour host resolution needed.
        let urlHost = serverHost.contains(":") ? "[\(serverHost)]" : serverHost
        guard let baseURL = URL(string: "http://\(urlHost):8080") else {
            throw UploadError.invalidServerHost(serverHost)
        }

        var endpoint = baseURL.appendingPathComponent("upload")
        if kind == .errorReport {
            endpoint.appendPathComponent("error-report")
        }
        return endpoint
    }

    private func mimeType(for kind: LocalDocumentFileKind) -> String {
        switch kind {
        case .recording:
            return "application/gzip"
        case .errorReport:
            return "text/plain; charset=utf-8"
        }
    }

    private enum UploadError: LocalizedError {
        case invalidServerHost(String)
        case serverResponse(Int)

        var errorDescription: String? {
            switch self {
            case .invalidServerHost(let host):
                return "Invalid server host: \(host)"
            case .serverResponse(let statusCode):
                return "Server returned HTTP \(statusCode)."
            }
        }
    }
}

enum FoilErrorReportWriter {
    static func write(
        context: String,
        error: Error,
        file: String = #fileID,
        function: String = #function,
        line: Int = #line
    ) {
        write(
            CapturedFoilError.capture(
                error,
                context: context,
                file: file,
                function: function,
                line: line
            ),
            file: file,
            function: function,
            line: line
        )
    }

    static func write(
        _ capturedError: CapturedFoilError,
        file: String = #fileID,
        function: String = #function,
        line: Int = #line
    ) {
        let reportDate = Date()
        let callStack = capturedError.callStackSymbols.joined(separator: "\n")
        let reportingCallStack = Thread.callStackSymbols.joined(separator: "\n")
        let nsError = capturedError.underlyingNSError
        let reportTime = reportDate.isoFileTimestamp
        let userInfo = renderUserInfo(nsError.userInfo)
        let report = """
            === Foil Error Report ===
            Date:    \(reportTime)

            --- Capture Site ---
            Context:     \(capturedError.context)
            Observed At: \(capturedError.capturedAt.isoFileTimestamp)
            Source:      \(capturedError.sourceLocation)
            Thread:      \(capturedError.threadDescription)

            --- Error ---
            Type:        \(type(of: capturedError.underlyingError))
            Domain:      \(nsError.domain)
            Code:        \(nsError.code)
            Description: \(capturedError.localizedDescription)
            Debug:       \(String(reflecting: capturedError.underlyingError))
            User Info:
            \(userInfo)

            --- Report Site ---
            Written At: \(reportTime)
            Source:     \(file):\(line) in \(function)
            Thread:     \(CapturedFoilError.currentThreadDescription())

            --- Captured Call Stack ---
            \(callStack)

            --- Reporting Call Stack ---
            \(reportingCallStack)
            """

        do {
            let documentsDirectory = try documentsDirectory()
            let fileName = FoilLocalDocumentFiles.currentErrorReportFileName(for: reportDate)
            let fileURL = documentsDirectory.appendingPathComponent(fileName)
            try report.write(to: fileURL, atomically: true, encoding: .utf8)
            pruneStoredReports()
        } catch {
            // Best-effort; nothing more we can do if writing fails.
        }
    }

    static func pruneStoredReports(limit: Int = FoilLocalDocumentFiles.maxStoredErrorReports) {
        do {
            for errorReport in try storedErrorReports().dropFirst(limit) {
                try FileManager.default.removeItem(at: errorReport.url)
            }
        } catch {
            // Best-effort; nothing more we can do if pruning fails.
        }
    }

    private static func renderUserInfo(_ userInfo: [String: Any]) -> String {
        guard !userInfo.isEmpty else { return "  (none)" }

        return userInfo
            .map { key, value in
                (key, String(reflecting: value))
            }
            .sorted { lhs, rhs in lhs.0 < rhs.0 }
            .map { key, value in "  \(key): \(value)" }
            .joined(separator: "\n")
    }

    private static func storedErrorReports() throws -> [StoredErrorReport] {
        let urls = try FileManager.default.contentsOfDirectory(
            at: documentsDirectory(),
            includingPropertiesForKeys: [.isRegularFileKey],
            options: [.skipsHiddenFiles]
        )

        var errorReports: [StoredErrorReport] = []
        for url in urls {
            let resourceValues = try url.resourceValues(forKeys: [.isRegularFileKey])
            guard resourceValues.isRegularFile ?? true else { continue }
            guard let timestamp = FoilLocalDocumentFiles.errorReportTimestamp(for: url.lastPathComponent) else {
                continue
            }

            errorReports.append(StoredErrorReport(url: url, timestamp: timestamp))
        }

        return errorReports.sorted { lhs, rhs in
            if lhs.timestamp == rhs.timestamp {
                return lhs.url.lastPathComponent > rhs.url.lastPathComponent
            }
            return lhs.timestamp > rhs.timestamp
        }
    }

    private static func documentsDirectory() throws -> URL {
        try FileManager.default.url(
            for: .documentDirectory,
            in: .userDomainMask,
            appropriateFor: nil,
            create: true
        )
    }

    private struct StoredErrorReport {
        let url: URL
        let timestamp: Date
    }
}
