// ContentView.swift
// Watch face UI. Displays the live distance counter and latest heart rate, then a
// Start / Stop button whose label and style track RecordingState. Completion and
// error messages appear below the button once a recording finishes.
// After a successful recording an Upload button is shown to send the .gpx.gz to
// the configured Foil server on the local network.
import SwiftUI

struct ContentView: View {
    @StateObject private var recorder = WorkoutRecorder()
    @StateObject private var uploadBrowser = UploadBrowserModel()

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 8) {
                    Text("Foil")
                        .font(.headline)

                    VStack(spacing: 2) {
                        Text(recorder.distanceText)
                            .font(.system(size: 28, weight: .semibold, design: .rounded))
                            .monospacedDigit()
                        Text("distance")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }

                    if let heartRateText = recorder.heartRateText {
                        Text(heartRateText)
                            .font(.caption)
                            .monospacedDigit()
                    }

                    switch recorder.state {
                    case .idle, .completed, .failed:
                        Button(action: recorder.start) {
                            Label("Start", systemImage: "play.fill")
                        }
                        .buttonStyle(.borderedProminent)

                    case .requestingAuthorization:
                        ProgressView("Starting")
                            .font(.caption)

                    case .recording:
                        Button(role: .destructive, action: recorder.stop) {
                            Label("Stop", systemImage: "stop.fill")
                        }
                        .buttonStyle(.borderedProminent)

                    case .stopping:
                        ProgressView("Saving…", value: recorder.exportProgress)
                            .font(.caption)
                    }

                    if let lastExportURL = recorder.lastExportURL {
                        Text("Saved \(lastExportURL.lastPathComponent)")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                            .lineLimit(2)
                            .multilineTextAlignment(.center)
                    }

                    NavigationLink {
                        UploadBrowserView(model: uploadBrowser)
                    } label: {
                        Label("Uploads", systemImage: "tray.full")
                    }
                    .buttonStyle(.bordered)
                    .font(.caption)

                    if let accelerometerWarning = recorder.accelerometerWarning {
                        Text(accelerometerWarning)
                            .font(.caption2)
                            .foregroundStyle(.orange)
                            .lineLimit(3)
                            .multilineTextAlignment(.center)
                    }

                    if let errorMessage = recorder.errorMessage {
                        Text(errorMessage)
                            .font(.caption2)
                            .foregroundStyle(recorder.state == .failed ? .red : .orange)
                            .lineLimit(3)
                            .multilineTextAlignment(.center)
                    }
                }
                .padding()
            }
            .onAppear {
                uploadBrowser.refresh()
            }
            .onChange(of: recorder.lastExportURL?.path) { _ in
                uploadBrowser.refresh()
            }
            .onChange(of: recorder.errorMessage) { _ in
                uploadBrowser.refresh()
            }
        }
    }
}

#Preview {
    ContentView()
}
