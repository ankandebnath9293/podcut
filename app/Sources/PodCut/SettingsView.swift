import AppKit
import SwiftUI

struct SettingsView: View {
    var body: some View {
        TabView {
            AISettings().tabItem { Label("AI", systemImage: "sparkles") }
            PerformanceSettings().tabItem { Label("Performance", systemImage: "gauge.with.dots.needle.67percent") }
            DefaultsSettings().tabItem { Label("Editing", systemImage: "scissors") }
            StorageSettings().tabItem { Label("Storage", systemImage: "internaldrive") }
        }
        .frame(width: 620, height: 520)
    }
}

struct AISettings: View {
    @State private var settings = AppSettings.shared
    @State private var key = Keychain.geminiKey ?? ""
    @State private var tester = EngineRun()
    @State private var status: String?
    @State private var ok = false

    var body: some View {
        Form {
            Section {
                SecureField("Gemini API key", text: $key)
                HStack {
                    Button("Save key") {
                        ok = Keychain.setGeminiKey(key)
                        status = ok ? "Saved in your Mac's Keychain." : "Couldn't save to the Keychain."
                    }
                    Button("Test") { test() }.disabled(key.isEmpty || tester.running)
                    if tester.running { ProgressView().controlSize(.small) }
                    Spacer()
                    Link("Get a free key ↗", destination: URL(string: "https://aistudio.google.com/apikey")!)
                }
                if let status {
                    Label(status, systemImage: ok ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                        .foregroundStyle(ok ? Color.green : Color.orange)
                }
                Text("Each person can use their own free key from Google AI Studio. It's stored in this Mac's Keychain only.")
                    .font(.caption).foregroundStyle(.secondary)
            } header: { Text("Gemini (Google AI Studio)") }
            Section {
                TextField("Model", text: $settings.geminiModel)
                Text("Default \(AppSettings.defaultGeminiModel) works on the free tier. Change it only if Google retires that model.")
                    .font(.caption).foregroundStyle(.secondary)
            } header: { Text("Model") }
            Section {
                Picker("Transcript engine", selection: $settings.transcriptEngine) {
                    Text("Gemini (free tier)").tag("gemini")
                    Text("Local on this Mac (private) — next update").tag("local")
                }
                .disabled(true)
                Text("Free-tier note: Google may use audio sent through the free tier to improve its products. For confidential clients, wait for the local engine or skip Shorts.")
                    .font(.caption).foregroundStyle(.secondary)
            } header: { Text("Transcript") }
        }
        .formStyle(.grouped)
    }

    private func test() {
        _ = Keychain.setGeminiKey(key)
        status = nil
        tester.run(["gemini-test"], label: "Testing") { done in
            ok = done != nil
            status = ok ? "Key works." : (tester.error ?? "Key didn't work.")
        }
    }
}

struct PerformanceSettings: View {
    @State private var settings = AppSettings.shared

    var body: some View {
        Form {
            Section {
                Picker("Mode", selection: $settings.performance) {
                    Text("Maximum speed").tag("max")
                    Text("Balanced").tag("balanced")
                    Text("Gentle (background)").tag("gentle")
                }
                .pickerStyle(.radioGroup)
                VStack(alignment: .leading, spacing: 6) {
                    Text("Maximum: uses what the job needs (more parallel work, up to ~10 GB when local AI models run).")
                    Text("Balanced: leaves room for Premiere, Chrome and other apps.")
                    Text("Gentle: lowest priority; good while you edit something else on this Mac.")
                }
                .font(.callout).foregroundStyle(.secondary)
            } header: { Text("How hard PodCut may push this Mac") }
            Section {
                Text("In every mode PodCut watches free memory and other apps' CPU. If you start working or memory gets tight, it slows down or pauses briefly instead of crashing anything, and tells you if closing an app would help.")
                    .font(.callout).foregroundStyle(.secondary)
            } header: { Text("Automatic protection") }
        }
        .formStyle(.grouped)
    }
}

struct DefaultsSettings: View {
    @State private var settings = AppSettings.shared

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Form {
                    Picker("New projects use", selection: $settings.defaultQuality) {
                        Text("Precise").tag("precise")
                        Text("Fast draft").tag("fast")
                    }
                    Picker("Default language", selection: $settings.defaultLanguage) {
                        Text("বাংলা Bangla").tag("Bangla")
                        Text("English").tag("English")
                        Text("Bangla + English").tag("Bangla and English")
                    }
                }
                .formStyle(.grouped)
                RulesForm(settings: $settings.defaultSettings, mode: "podcast")
                Text("These are the starting rules for new projects. Each project can still change them.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            .padding(16)
        }
    }
}

struct StorageSettings: View {
    @Environment(EngineRun.self) private var engine
    @State private var settings = AppSettings.shared
    @State private var cacheSize: Int64 = 0
    @State private var tester = EngineRun()
    @State private var engineStatus = "Checking…"

    var body: some View {
        Form {
            Section {
                Toggle("Save exports next to the footage (usually your external SSD)", isOn: $settings.exportNextToFootage)
                Text("Off: exports go to Movies › PodCut.").font(.caption).foregroundStyle(.secondary)
            } header: { Text("Exports") }
            Section {
                HStack {
                    Text("Work cache: " + ByteCountFormatter.string(fromByteCount: cacheSize, countStyle: .file))
                    Spacer()
                    Button("Show") { reveal(AppSettings.cacheRoot.path) }
                    Button("Clear…") { clearCache() }.disabled(engine.running)
                }
                Text("Extracted audio and analysis per project, so jobs resume fast. Safe to clear; projects re-analyze when needed.")
                    .font(.caption).foregroundStyle(.secondary)
            } header: { Text("Cache") }
            Section {
                Text(engineStatus).font(.callout)
            } header: { Text("Engine") }
        }
        .formStyle(.grouped)
        .onAppear {
            measure()
            tester.run(["selftest"], label: "Checking") { done in
                if let done {
                    let vision = done["vision"] as? Bool ?? false
                    engineStatus = "Engine OK · ffmpeg OK · Apple Vision " + (vision ? "OK" : "not available (audio-only angle choice)")
                } else {
                    engineStatus = "Engine problem: " + (tester.error ?? "unknown")
                }
            }
        }
    }

    private func measure() {
        DispatchQueue.global(qos: .utility).async {
            var total: Int64 = 0
            if let e = FileManager.default.enumerator(at: AppSettings.cacheRoot, includingPropertiesForKeys: [.fileSizeKey]) {
                for case let u as URL in e {
                    total += Int64((try? u.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0)
                }
            }
            DispatchQueue.main.async { cacheSize = total }
        }
    }

    private func clearCache() {
        let a = NSAlert()
        a.messageText = "Clear the work cache?"
        a.informativeText = "Projects keep their settings, transcripts and Shorts; analysis will run again next time. Footage and exports are not touched."
        a.addButton(withTitle: "Clear")
        a.addButton(withTitle: "Cancel")
        if a.runModal() == .alertFirstButtonReturn {
            let fm = FileManager.default
            let keep = ["shorts.json", "transcript.json", "result.json"]  // Gemini work and approvals can't be recomputed
            for dir in (try? fm.contentsOfDirectory(at: AppSettings.cacheRoot, includingPropertiesForKeys: nil)) ?? [] {
                for item in (try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? []
                where !keep.contains(item.lastPathComponent) {
                    try? fm.removeItem(at: item)
                }
            }
            measure()
        }
    }
}
