// FoilApp.swift
// App entry point. Declares the @main struct and roots the SwiftUI scene on ContentView.
import SwiftUI

@main
struct FoilApp: App {
    init() {
        FoilErrorReportWriter.pruneStoredReports()
    }

    var body: some Scene {
        WindowGroup {
            ContentView()
        }
    }
}
