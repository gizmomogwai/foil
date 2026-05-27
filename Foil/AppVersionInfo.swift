import Foundation

enum AppVersionInfo {
    private static let fallbackValue = "unknown"

    static let releaseVersion = bundleValue(for: "CFBundleShortVersionString")
    static let buildVersion = bundleValue(for: "CFBundleVersion")
    static let gitDescribe = bundledGitDescribe()

    private static func bundleValue(for key: String) -> String {
        guard let value = Bundle.main.object(forInfoDictionaryKey: key) as? String,
            !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        else {
            return fallbackValue
        }
        return value
    }

    private static func bundledGitDescribe() -> String {
        guard let url = Bundle.main.url(forResource: "foil-git-describe", withExtension: "txt"),
            let contents = try? String(contentsOf: url, encoding: .utf8)
        else {
            return fallbackValue
        }

        let value = contents.trimmingCharacters(in: .whitespacesAndNewlines)
        return value.isEmpty ? fallbackValue : value
    }
}
