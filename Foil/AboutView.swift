import SwiftUI

struct AboutView: View {
    private let gitDescribe = AppVersionInfo.gitDescribe
    private let releaseVersion = AppVersionInfo.releaseVersion
    private let buildVersion = AppVersionInfo.buildVersion

    var body: some View {
        List {
            Section("App") {
                LabeledContent("Name", value: "Foil")
                LabeledContent("Version", value: releaseVersion)
                LabeledContent("Build", value: buildVersion)
            }

            Section("Git") {
                Text(gitDescribe)
                    .font(.caption2.monospaced())
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .navigationTitle("About")
    }
}

#Preview {
    AboutView()
}
