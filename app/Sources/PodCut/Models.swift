import Foundation

// MARK: - Project (the JSON file the engine reads)

struct MicFile: Codable, Hashable, Identifiable {
    var id = UUID()
    var path: String
    var channel: String = "mix"   // mix | left | right
}

struct Person: Codable, Hashable, Identifiable {
    var id: String
    var name: String
    var role: String              // host | guest
    var mics: [MicFile] = []
    var camera: [String] = []
}

struct CameraAngle: Codable, Hashable, Identifiable {
    var id: String
    var name: String
    var kind: String              // two_shot | wide
    var shows: [String]           // person ids, left to right
    var files: [String] = []
}

struct EditSettings: Codable, Hashable {
    var minShot: Double = 2.0
    var wideEvery: Double = 45
    var reactionCutaways = false
    var openWide = true
    var cutSilences = true
    var minSilence: Double = 0.8
    var pad: Double = 0.25
    var exportStyle = "stacked"   // stacked | cut
    var punchIn: Double = 115
    var premiereSafeCopies = true
    var shortsMin: Double = 20
    var shortsMax: Double = 75
}

struct Trim: Codable, Hashable {
    var start: Double
    var end: Double
}

struct Project: Codable, Identifiable, Hashable {
    var id: String
    var name: String
    var mode = "podcast"          // podcast | talking_head
    var quality = "precise"       // precise | fast
    var performance = "balanced"
    var language = "Bangla"
    var people: [Person] = []
    var angles: [CameraAngle] = []
    var settings = EditSettings()
    var trim: Trim?
    var keepBreaks: [Int] = []
    var exportDir: String?
    var cacheDir: String?
    var createdAt = Date()
    var step = 0                  // furthest finished step: 0 setup, 1 analyzed, 2 built
    var analyzedInputs: String?   // inputKey at the last analysis (optional: older files don't have it)

    static func new(name: String) -> Project {
        let id = String(UUID().uuidString.prefix(8)).lowercased()
        return Project(id: id, name: name,
                       people: [Person(id: "host", name: "Host", role: "host"),
                                Person(id: "guest1", name: "Guest 1", role: "guest")])
    }

    var allFiles: [String] {
        people.flatMap { $0.mics.map(\.path) + $0.camera } + angles.flatMap(\.files)
    }

    /// Everything the analysis depends on. When it changes, the old analysis and edit no longer match the files.
    var inputKey: String {
        var parts: [String] = []
        for p in people {
            parts.append("person " + p.id)
            parts += p.mics.map { "mic \($0.path) \($0.channel)" }
            parts += p.camera.map { "cam " + $0 }
        }
        for a in angles {
            parts.append("angle " + a.id)
            parts += a.files.map { "file " + $0 }
        }
        return parts.joined(separator: "\n")
    }

    var isStale: Bool { step >= 1 && analyzedInputs != nil && analyzedInputs != inputKey }
}

// MARK: - Engine outputs

struct SyncInfo: Codable, Hashable {
    var offset: Double
    var drift: Double
    var confidence: Double
    var method: String
    var residualMs: Double?
}

struct SourceInfo: Codable, Hashable, Identifiable {
    var id: String
    var path: String
    var label: String
    var kind: String
    var owner: String?
    var angle: String?
    var duration: Double
    var start: Double?
    var end: Double?
    var sync: SyncInfo?
}

struct Span: Codable, Hashable {
    var start: Double
    var end: Double
}

struct EngineWarning: Codable, Hashable {
    var code: String
    var message: String
}

struct Analysis: Codable {
    var t0: Double
    var t1: Double
    var sources: [SourceInfo]
    var show: Span
    var breaks: [Span]
    var coverage: [Double]
    var warnings: [EngineWarning]
}

struct Shot: Codable, Hashable {
    var start: Double
    var end: Double
    var angle: String
    var kind: String
}

struct Marker: Codable, Hashable {
    var t: Double
    var name: String
    var comment: String?
}

struct ResultAngle: Codable, Hashable {
    var id: String
    var name: String
    var kind: String
}

struct BuildResult: Codable {
    var xml: String
    var shots: [Shot]
    var markers: [Marker]
    var seqFps: Double
    var width: Int
    var height: Int
    var finalDuration: Double
    var originalDuration: Double
    var silencesRemoved: Int
    var switches: Int
    var angleShare: [String: Double]
    var angles: [ResultAngle]
}

struct ShortItem: Codable, Hashable, Identifiable {
    var n: Int
    var status: String            // pending | approved | rejected | rendered
    var title: String
    var hook: String?
    var category: String
    var score: Double
    var why: String
    var start: Double
    var end: Double
    var duration: Double
    var script: String
    var file: String?
    var id: Int { n }
}

struct ShortsStore: Codable {
    var items: [ShortItem]
}

struct ProbeInfo: Codable, Hashable {
    var path: String
    var duration: Double?
    var hasVideo: Bool?
    var hasAudio: Bool?
    var width: Int?
    var height: Int?
    var fps: Double?
    var videoCodec: String?
    var audioCodec: String?
    var channels: Int?
    var vfr: Bool?
    var premiereUnsafe: Bool?
    var size: Int64?
    var error: String?
}

// MARK: - JSON helpers

enum JSON {
    static let encoder: JSONEncoder = {
        let e = JSONEncoder()
        e.keyEncodingStrategy = .convertToSnakeCase
        e.outputFormatting = [.prettyPrinted, .sortedKeys]
        e.dateEncodingStrategy = .iso8601
        return e
    }()
    static let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        d.dateDecodingStrategy = .iso8601
        return d
    }()

    static func load<T: Decodable>(_ type: T.Type, from path: String) -> T? {
        guard let data = FileManager.default.contents(atPath: path) else { return nil }
        return try? decoder.decode(type, from: data)
    }
}

func formatTime(_ s: Double) -> String {
    guard s.isFinite else { return "--:--" }
    let t = Int(max(0, s).rounded(.down))
    let h = t / 3600, m = (t % 3600) / 60, sec = t % 60
    return h > 0 ? String(format: "%d:%02d:%02d", h, m, sec) : String(format: "%d:%02d", m, sec)
}
