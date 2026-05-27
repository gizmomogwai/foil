// ContentView.swift
// Watch face UI. Displays the recording controls and a large live flight readout
// while recording. Completion and error messages appear below the controls once a
// recording finishes.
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
                    switch recorder.state {
                    case .idle, .completed, .failed:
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

                        Button(action: recorder.start) {
                            Label("Start", systemImage: "play.fill")
                        }
                        .buttonStyle(.borderedProminent)

                        NavigationLink {
                            UploadBrowserView(model: uploadBrowser)
                        } label: {
                            Label("Recordings", systemImage: "tray.full")
                        }
                        .buttonStyle(.bordered)
                        .font(.caption)

                    case .requestingAuthorization:
                        ProgressView("Starting")
                            .font(.caption)

                    case .recording:
                        RecordingMetricsView(recorder: recorder)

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
            .onChange(of: recorder.lastExportURL?.path) {
                uploadBrowser.refresh()
            }
            .onChange(of: recorder.errorMessage) {
                uploadBrowser.refresh()
            }
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    NavigationLink {
                        AboutView()
                    } label: {
                        Image(systemName: "info.circle")
                    }
                    .accessibilityLabel("About")
                }
            }
        }
    }
}

private struct RecordingMetricsView: View {
    @ObservedObject var recorder: WorkoutRecorder

    var body: some View {
        VStack(spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                MetricReadout(label: "hr", value: recorder.heartRateText ?? "--", size: 20)
                MetricReadout(label: "time", value: recorder.displayedFlightDurationText, size: 20)
                MetricReadout(label: "dist", value: recorder.displayedFlightDistanceText, size: 20)
            }

            HStack(alignment: .firstTextBaseline, spacing: 6) {
                MetricReadout(label: "total", value: recorder.sessionElapsedText, size: 20)
                MetricReadout(label: "flight", value: recorder.flightSummaryText, size: 20)
            }
        }
        .frame(maxWidth: .infinity)
    }
}

private struct MetricReadout: View {
    let label: String
    let value: String
    let size: CGFloat

    var body: some View {
        VStack(spacing: 1) {
            Text(value)
                .font(.system(size: size, weight: .semibold, design: .rounded))
                .monospacedDigit()
                .lineLimit(1)
                .minimumScaleFactor(0.65)
            Text(label)
                .font(.caption2)
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .minimumScaleFactor(0.7)
        }
        .frame(maxWidth: .infinity)
    }
}

#Preview {
    ContentView()
}
