import AppKit
import Foundation
import Observation
import Security

/// Locates the bundled Python engine + ffmpeg and runs engine commands, streaming JSON-line events.
@Observable
final class EngineRun {
    var running = false
    var stageLabel = ""
    var progress: Double = 0
    var warning: String?
    var error: String?
    var errorDetail: String?
    var paused = false
    var projectName = ""
    private var activity: NSObjectProtocol?
    private var process: Process?
    private var buffer = Data()
    private var stderrTail = Data()
    private var lastDone: [String: Any]?
    private var pauseFile: String?

    static var resources: URL { Bundle.main.resourceURL ?? URL(fileURLWithPath: ".") }

    static var python: String {
        let bundled = resources.appendingPathComponent("engine/python/bin/python3").path
        if FileManager.default.isExecutableFile(atPath: bundled) { return bundled }
        return ProcessInfo.processInfo.environment["PODCUT_PYTHON"] ?? "/usr/bin/python3"
    }

    static var engineDir: String {
        let bundled = resources.appendingPathComponent("engine/app").path
        if FileManager.default.fileExists(atPath: bundled) { return bundled }
        return ProcessInfo.processInfo.environment["PODCUT_ENGINE_DIR"] ?? FileManager.default.currentDirectoryPath
    }

    static func environment() -> [String: String] {
        var env = ProcessInfo.processInfo.environment
        env["PYTHONPATH"] = engineDir
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        let bin = resources.appendingPathComponent("bin")
        for tool in ["ffmpeg", "ffprobe"] {
            let p = bin.appendingPathComponent(tool).path
            if FileManager.default.isExecutableFile(atPath: p) { env["PODCUT_" + tool.uppercased()] = p }
        }
        env["PATH"] = (env["PATH"] ?? "") + ":/opt/homebrew/bin:/usr/local/bin"
        if let key = Keychain.geminiKey, !key.isEmpty { env["PODCUT_GEMINI_KEY"] = key }
        env["PODCUT_GEMINI_MODEL"] = AppSettings.shared.geminiModel
        return env
    }

    /// Runs `podcut_engine <args>`; completion gets the final "done" event, or nil on failure (see `error`).
    func run(_ args: [String], label: String, project: String = "", cacheDir: String? = nil, completion: @escaping ([String: Any]?) -> Void) {
        guard !running else { return }
        error = nil; errorDetail = nil; warning = nil
        stageLabel = label; progress = 0; paused = false; projectName = project
        buffer = Data(); stderrTail = Data(); lastDone = nil
        pauseFile = cacheDir.map { ($0 as NSString).appendingPathComponent("PAUSE") }
        if let pf = pauseFile { try? FileManager.default.removeItem(atPath: pf) }

        let p = Process()
        p.executableURL = URL(fileURLWithPath: EngineRun.python)
        p.arguments = ["-m", "podcut_engine"] + args
        p.environment = EngineRun.environment()
        let out = Pipe(), err = Pipe()
        p.standardOutput = out
        p.standardError = err
        out.fileHandleForReading.readabilityHandler = { [weak self] h in
            let d = h.availableData
            guard !d.isEmpty else { return }
            DispatchQueue.main.async { self?.consume(d) }
        }
        err.fileHandleForReading.readabilityHandler = { [weak self] h in
            let d = h.availableData
            guard !d.isEmpty else { return }
            DispatchQueue.main.async {
                guard let self else { return }
                self.stderrTail.append(d)
                if self.stderrTail.count > 8000 { self.stderrTail = self.stderrTail.suffix(8000) }
            }
        }
        p.terminationHandler = { [weak self] proc in
            out.fileHandleForReading.readabilityHandler = nil
            err.fileHandleForReading.readabilityHandler = nil
            let rest = out.fileHandleForReading.readDataToEndOfFile()
            DispatchQueue.main.async {
                guard let self else { return }
                if !rest.isEmpty { self.consume(rest) }
                self.running = false
                self.process = nil
                self.endActivity()
                if proc.terminationStatus == 0, let done = self.lastDone {
                    self.progress = 1
                    completion(done)
                } else {
                    if self.error == nil {
                        self.error = proc.terminationReason == .uncaughtSignal ? "Stopped." :
                            "The engine stopped unexpectedly (code \(proc.terminationStatus))."
                        self.errorDetail = String(decoding: self.stderrTail, as: UTF8.self)
                    }
                    completion(nil)
                }
            }
        }
        do {
            try p.run()
            process = p
            running = true
            if cacheDir != nil {  // long jobs keep the Mac (and the SSD) awake; quick checks don't
                activity = ProcessInfo.processInfo.beginActivity(options: .userInitiated, reason: "PodCut: \(label)")
            }
        } catch {
            self.error = "Couldn't start the PodCut engine: \(error.localizedDescription)"
            completion(nil)
        }
    }

    private func consume(_ d: Data) {
        buffer.append(d)
        while let nl = buffer.firstIndex(of: 0x0A) {
            let line = buffer.subdata(in: buffer.startIndex..<nl)
            buffer.removeSubrange(buffer.startIndex...nl)
            guard let obj = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
                  let ev = obj["event"] as? String else { continue }
            switch ev {
            case "stage": stageLabel = obj["label"] as? String ?? stageLabel; progress = 0
            case "progress":
                progress = obj["value"] as? Double ?? progress
                if activity != nil { NSApp.dockTile.badgeLabel = "\(Int(progress * 100))%" }
            case "warning": warning = obj["message"] as? String
            case "error":
                error = obj["message"] as? String ?? "Something went wrong."
                errorDetail = obj["detail"] as? String
            case "done": lastDone = obj
            default: break
            }
        }
    }

    /// Lets the Mac sleep again, clears the Dock percentage and bounces the icon if the editor is in another app.
    private func endActivity() {
        guard let a = activity else { return }
        ProcessInfo.processInfo.endActivity(a)
        activity = nil
        NSApp.dockTile.badgeLabel = nil
        if !NSApp.isActive { NSApp.requestUserAttention(.informationalRequest) }
    }

    func stop() { process?.terminate() }

    func togglePause() {
        guard let pf = pauseFile else { return }
        if paused {
            try? FileManager.default.removeItem(atPath: pf)
        } else {
            FileManager.default.createFile(atPath: pf, contents: Data())
        }
        paused.toggle()
    }

    /// Quick synchronous probe used by the file list (runs off the main thread).
    static func probe(_ paths: [String], completion: @escaping ([ProbeInfo]) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: python)
            p.arguments = ["-m", "podcut_engine", "probe"] + paths
            p.environment = environment()
            let out = Pipe()
            p.standardOutput = out
            p.standardError = Pipe()
            var infos: [ProbeInfo] = []
            if (try? p.run()) != nil {
                let data = out.fileHandleForReading.readDataToEndOfFile()
                p.waitUntilExit()
                for line in data.split(separator: 0x0A) {
                    guard let obj = try? JSONSerialization.jsonObject(with: Data(line)) as? [String: Any],
                          let files = obj["files"] as? [[String: Any]] else { continue }
                    for f in files {
                        if let d = try? JSONSerialization.data(withJSONObject: f),
                           let info = try? JSON.decoder.decode(ProbeInfo.self, from: d) { infos.append(info) }
                    }
                }
            }
            DispatchQueue.main.async { completion(infos) }
        }
    }
}

enum Keychain {
    private static let service = "media.motionblur.podcut"
    private static let account = "gemini-api-key"

    static var geminiKey: String? {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                kSecAttrAccount as String: account, kSecReturnData as String: true,
                                kSecMatchLimit as String: kSecMatchLimitOne]
        var item: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &item) == errSecSuccess, let d = item as? Data else { return nil }
        return String(data: d, encoding: .utf8)
    }

    @discardableResult
    static func setGeminiKey(_ key: String) -> Bool {
        let base: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                   kSecAttrAccount as String: account]
        SecItemDelete(base as CFDictionary)
        let trimmed = key.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty { return true }
        var add = base
        add[kSecValueData as String] = Data(trimmed.utf8)
        return SecItemAdd(add as CFDictionary, nil) == errSecSuccess
    }
}
