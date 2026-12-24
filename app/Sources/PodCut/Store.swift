import AppKit
import Foundation
import Observation
import SwiftUI

/// App-wide settings stored in UserDefaults. The Gemini key lives in the Keychain, not here.
final class AppSettings: Observable {
    static let shared = AppSettings()
    static let defaultGeminiModel = "gemini-3.8-flash"
    private let d = UserDefaults.standard
    private let registrar = ObservationRegistrar()

    private func read<T>(_ kp: KeyPath<AppSettings, T>, _ key: String, _ fallback: T) -> T {
        registrar.access(self, keyPath: kp)
        return d.object(forKey: key) as? T ?? fallback
    }

    private func write<T>(_ kp: KeyPath<AppSettings, T>, _ key: String, _ value: T) {
        registrar.withMutation(of: self, keyPath: kp) { d.set(value, forKey: key) }
    }

    var performance: String {
        get { read(\.performance, "performance", "balanced") }
        set { write(\.performance, "performance", newValue) }
    }
    var geminiModel: String {
        get {
            // Google closed gemini-2.5-flash to new users, so a saved old default moves to the new one
            let m = read(\.geminiModel, "geminiModel", Self.defaultGeminiModel)
            return m == "gemini-2.5-flash" ? Self.defaultGeminiModel : m
        }
        set { write(\.geminiModel, "geminiModel", newValue) }
    }
    var transcriptEngine: String {
        get { read(\.transcriptEngine, "transcriptEngine", "gemini") }
        set { write(\.transcriptEngine, "transcriptEngine", newValue) }
    }
    var defaultQuality: String {
        get { read(\.defaultQuality, "defaultQuality", "precise") }
        set { write(\.defaultQuality, "defaultQuality", newValue) }
    }
    var defaultLanguage: String {
        get { read(\.defaultLanguage, "defaultLanguage", "Bangla") }
        set { write(\.defaultLanguage, "defaultLanguage", newValue) }
    }
    var exportNextToFootage: Bool {
        get { read(\.exportNextToFootage, "exportNextToFootage", true) }
        set { write(\.exportNextToFootage, "exportNextToFootage", newValue) }
    }
    var defaultSettings: EditSettings {
        get {
            registrar.access(self, keyPath: \.defaultSettings)
            guard let data = d.data(forKey: "defaultSettings"),
                  let s = try? JSON.decoder.decode(EditSettings.self, from: data) else { return EditSettings() }
            return s
        }
        set {
            registrar.withMutation(of: self, keyPath: \.defaultSettings) {
                if let data = try? JSON.encoder.encode(newValue) { d.set(data, forKey: "defaultSettings") }
            }
        }
    }

    static var cacheRoot: URL {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("PodCut")
    }
}

/// Binding to an array element looked up by id on every access, so deleting items never crashes a view.
func elementBinding<E: Identifiable>(_ array: Binding<[E]>, _ item: E) -> Binding<E> {
    let id = item.id
    return Binding(
        get: { array.wrappedValue.first { $0.id == id } ?? item },
        set: { v in
            if let i = array.wrappedValue.firstIndex(where: { $0.id == id }) { array.wrappedValue[i] = v }
        })
}

/// Projects saved as JSON in Application Support; the same file is what the engine reads.
@Observable
final class ProjectStore {
    var projects: [Project] = []
    var selection: String?

    static var folder: URL {
        let u = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("PodCut/Projects")
        try? FileManager.default.createDirectory(at: u, withIntermediateDirectories: true)
        return u
    }

    init() { reload() }

    func reload() {
        let files = (try? FileManager.default.contentsOfDirectory(at: Self.folder, includingPropertiesForKeys: nil)) ?? []
        projects = files.filter { $0.pathExtension == "json" }.compactMap(Self.load).sorted { $0.createdAt > $1.createdAt }
    }

    /// Tolerant load: missing keys (older project files) fall back to defaults instead of failing.
    static func load(_ url: URL) -> Project? {
        guard let data = try? Data(contentsOf: url),
              let saved = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let id = saved["id"] as? String,
              let defData = try? JSON.encoder.encode(Project.new(name: "")),
              var merged = try? JSONSerialization.jsonObject(with: defData) as? [String: Any] else { return nil }
        for (k, v) in saved {
            if k == "settings", let s = v as? [String: Any], var base = merged["settings"] as? [String: Any] {
                for (sk, sv) in s { base[sk] = sv }
                merged["settings"] = base
            } else {
                merged[k] = v
            }
        }
        merged["id"] = id
        guard let out = try? JSONSerialization.data(withJSONObject: merged) else { return nil }
        return try? JSON.decoder.decode(Project.self, from: out)
    }

    func path(for p: Project) -> String { Self.folder.appendingPathComponent("\(p.id).json").path }

    func cacheDir(for p: Project) -> String { AppSettings.cacheRoot.appendingPathComponent(p.id).path }

    func save(_ p: Project) {
        var p = p
        p.cacheDir = cacheDir(for: p)
        p.performance = AppSettings.shared.performance
        if let data = try? JSON.encoder.encode(p) {
            let url = URL(fileURLWithPath: path(for: p))
            try? data.write(to: url, options: .atomic)
        }
        if let i = projects.firstIndex(where: { $0.id == p.id }) { projects[i] = p } else { projects.insert(p, at: 0) }
    }

    /// Changes a project by id, so a finished job always lands on the project that started it.
    func update(_ id: String, _ change: (inout Project) -> Void) {
        guard var p = projects.first(where: { $0.id == id }) else { return }
        change(&p)
        save(p)
    }

    func create() -> Project {
        var p = Project.new(name: "New podcast \(projects.count + 1)")
        p.quality = AppSettings.shared.defaultQuality
        p.language = AppSettings.shared.defaultLanguage
        p.settings = AppSettings.shared.defaultSettings
        save(p)
        selection = p.id
        return p
    }

    func delete(_ p: Project) {
        try? FileManager.default.removeItem(atPath: path(for: p))
        try? FileManager.default.removeItem(atPath: cacheDir(for: p))
        projects.removeAll { $0.id == p.id }
        if selection == p.id { selection = projects.first?.id }
    }

    func duplicate(_ p: Project) {
        var c = p
        c.id = String(UUID().uuidString.prefix(8)).lowercased()
        c.name = p.name + " copy"
        c.createdAt = Date()
        c.step = 0
        c.trim = nil
        c.keepBreaks = []
        c.exportDir = nil
        c.analyzedInputs = nil
        save(c)
        selection = c.id
    }

    // engine output files
    func analysis(_ p: Project) -> Analysis? { JSON.load(Analysis.self, from: cacheDir(for: p) + "/analysis.json") }
    func result(_ p: Project) -> BuildResult? { JSON.load(BuildResult.self, from: cacheDir(for: p) + "/result.json") }
    func shorts(_ p: Project) -> ShortsStore? { JSON.load(ShortsStore.self, from: cacheDir(for: p) + "/shorts.json") }

    /// Default export folder: next to the first camera file (usually the external SSD), else ~/Movies/PodCut.
    func defaultExportDir(_ p: Project) -> String {
        let safe = p.name.components(separatedBy: CharacterSet(charactersIn: "/:\\")).joined(separator: "-")
        if AppSettings.shared.exportNextToFootage, let first = p.people.flatMap(\.camera).first ?? p.angles.flatMap(\.files).first {
            let dir = (first as NSString).deletingLastPathComponent
            if FileManager.default.isWritableFile(atPath: dir) {
                return (dir as NSString).appendingPathComponent("PodCut/\(safe)")
            }
        }
        let movies = FileManager.default.urls(for: .moviesDirectory, in: .userDomainMask)[0]
        return movies.appendingPathComponent("PodCut/\(safe)").path
    }
}

enum Theme {
    static let accent = Color(nsColor: NSColor(name: nil) { ap in
        ap.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            ? NSColor(red: 0.82, green: 0.74, blue: 1.0, alpha: 1)
            : NSColor(red: 0.40, green: 0.31, blue: 0.64, alpha: 1)
    })
    /// Filled buttons carry white text, so they need the deep purple in dark mode too.
    static let button = Color(red: 0.42, green: 0.32, blue: 0.70)
    static let personColors: [Color] = [
        Color(red: 0.82, green: 0.74, blue: 1.0), Color(red: 0.50, green: 0.85, blue: 0.78),
        Color(red: 1.0, green: 0.72, blue: 0.49), Color(red: 0.94, green: 0.72, blue: 0.78),
        Color(red: 0.62, green: 0.79, blue: 1.0), Color(red: 0.85, green: 0.86, blue: 0.55),
    ]
    static func color(for index: Int) -> Color { personColors[index % personColors.count] }
}

func reveal(_ path: String) {
    NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
}

func pickFiles(multiple: Bool = true, directory: Bool = false) -> [String] {
    let panel = NSOpenPanel()
    panel.allowsMultipleSelection = multiple
    panel.canChooseFiles = !directory
    panel.canChooseDirectories = directory
    panel.canCreateDirectories = directory
    return panel.runModal() == .OK ? panel.urls.map(\.path) : []
}

private let mediaExtensions: Set<String> = [
    "mp4", "mov", "m4v", "mkv", "mxf", "avi", "mts", "m2ts", "webm", "mpg", "mpeg", "braw", "r3d",
    "wav", "bwf", "mp3", "m4a", "aac", "flac", "aif", "aiff", "ogg", "opus", "caf",
]

/// Folders (a whole camera card, say) become the media files inside them, in order. Files pass through.
func expandFolders(_ paths: [String]) -> [String] {
    let fm = FileManager.default
    return paths.flatMap { path -> [String] in
        var isDir: ObjCBool = false
        guard fm.fileExists(atPath: path, isDirectory: &isDir), isDir.boolValue else { return [path] }
        guard let items = fm.enumerator(at: URL(fileURLWithPath: path), includingPropertiesForKeys: nil,
                                        options: [.skipsHiddenFiles, .skipsPackageDescendants]) else { return [] }
        return items.compactMap { $0 as? URL }
            .filter { mediaExtensions.contains($0.pathExtension.lowercased()) }
            .map(\.path)
            .sorted { $0.localizedStandardCompare($1) == .orderedAscending }
    }
}
