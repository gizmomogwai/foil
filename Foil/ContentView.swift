// ContentView.swift
// Watch face UI. Shows the recording controls and a large live heart-rate + time
// readout while recording. Completion and error messages appear below controls
// once a recording finishes.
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
                        RecordingSwipeView(recorder: recorder)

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

private struct RecordingLiveView: View {
    @ObservedObject var recorder: WorkoutRecorder

    var body: some View {
        VStack(spacing: 10) {
            VStack(spacing: 0) {
                Text("♥ \(recorder.heartRateText ?? "--")")
                    .font(.system(size: 42, weight: .bold, design: .rounded))
                    .monospacedDigit()
                    .lineLimit(1)
                    .minimumScaleFactor(0.55)
                Text("heart rate")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }

            VStack(spacing: 0) {
                Text(recorder.sessionElapsedText)
                    .font(.system(size: 30, weight: .semibold, design: .rounded))
                    .monospacedDigit()
                    .lineLimit(1)
                    .minimumScaleFactor(0.7)
                Text("total time")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
        }
        .frame(maxWidth: .infinity)
    }
}

private struct RecordingStopView: View {
    let stopAction: () -> Void

    var body: some View {
        VStack {
            Spacer()

            Button(role: .destructive, action: stopAction) {
                Label("Stop", systemImage: "stop.fill")
                    .font(.headline)
            }
            .buttonStyle(.borderedProminent)

            Spacer()
        }
        .frame(maxWidth: .infinity)
    }
}

private struct RecordingSwipeView: View {
    @ObservedObject var recorder: WorkoutRecorder

    var body: some View {
        GeometryReader { proxy in
            ScrollView(.horizontal) {
                HStack(spacing: 0) {
                    RecordingLiveView(recorder: recorder)
                        .frame(width: proxy.size.width)

                    RecordingStopView(stopAction: recorder.stop)
                        .frame(width: proxy.size.width)
                }
                .frame(height: proxy.size.height)
            }
            .scrollIndicators(.hidden)
        }
        .frame(height: 140)
    }
}

#Preview {
    ContentView()
}
