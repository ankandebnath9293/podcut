import SwiftUI

/// Step 4: Gemini suggests Shorts as scripts; the editor approves/rejects, asks for more, then renders.
struct ShortsView: View {
    @Binding var project: Project
    var result: BuildResult?
    @Environment(ProjectStore.self) private var store
    @Environment(EngineRun.self) private var engine
    @State private var kind = "both"
    @State private var count = 5
    @State private var items: [ShortItem] = []
    @State private var hasKey = Keychain.geminiKey?.isEmpty == false
    @State private var expanded: Set<Int> = []

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                if !hasKey {
                    HStack {
                        Image(systemName: "key.fill").foregroundStyle(.orange)
                        Text("Add your free Gemini API key in Settings (PodCut › Settings) to find Shorts.")
                        Spacer()
                        SettingsLink { Text("Open Settings") }
                        Button("I added it") { hasKey = Keychain.geminiKey?.isEmpty == false }
                    }
                    .padding(14).background(Color.orange.opacity(0.12), in: RoundedRectangle(cornerRadius: 14))
                }
                Card(title: "Find Shorts", subtitle: "Gemini reads the transcript of the final cut and suggests clips. Nothing is rendered until you approve.") {
                    HStack(spacing: 18) {
                        Picker("Type", selection: $kind) {
                            Text("Most valuable").tag("valuable")
                            Text("Most viral").tag("viral")
                            Text("Both").tag("both")
                        }
                        .pickerStyle(.segmented).frame(width: 340)
                        Stepper("How many: \(count)", value: $count, in: 1...20).frame(width: 160)
                        Spacer()
                        Button {
                            suggest()
                        } label: {
                            Label(items.isEmpty ? "Suggest Shorts" : "Generate more", systemImage: "sparkles")
                        }
                        .buttonStyle(.borderedProminent).tint(Theme.button).controlSize(.large)
                        .disabled(engine.running || !hasKey || result == nil)
                    }
                    Text("The first run also makes the transcript (and an SRT next to the XML). Later runs reuse it and never repeat earlier suggestions.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                if !items.isEmpty {
                    let approved = items.filter { $0.status == "approved" }
                    HStack {
                        Text("\(items.count) suggested · \(approved.count) approved · \(items.filter { $0.status == "rendered" }.count) rendered")
                            .font(.headline)
                        Spacer()
                        Button {
                            render(approved.map(\.n))
                        } label: {
                            Label("Render \(approved.count) approved", systemImage: "rectangle.portrait.badge.plus")
                        }
                        .buttonStyle(.borderedProminent).tint(Theme.button).controlSize(.large)
                        .disabled(approved.isEmpty || engine.running)
                        Button("Open Shorts folder") { reveal((project.exportDir ?? store.defaultExportDir(project)) + "/Shorts") }
                    }
                    ForEach(items) { it in card(it) }
                }
            }
            .padding(24).frame(maxWidth: 1100).frame(maxWidth: .infinity)
        }
        .onAppear(perform: reload)
        .onChange(of: engine.running) { _, running in if !running { reload() } }
    }

    private func card(_ it: ShortItem) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline) {
                Text("#\(it.n)").font(.caption.weight(.bold)).foregroundStyle(.secondary)
                Text(it.title).font(.headline)
                Text(it.category == "viral" ? "VIRAL" : "VALUABLE").font(.caption2.weight(.bold))
                    .padding(.horizontal, 7).padding(.vertical, 2)
                    .background((it.category == "viral" ? Color.pink : Color.teal).opacity(0.25), in: Capsule())
                Text(String(format: "%.0f/10", it.score)).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                Spacer()
                Text("\(formatTime(it.start)) – \(formatTime(it.end)) · \(Int(it.duration)) s").font(.callout.monospacedDigit()).foregroundStyle(.secondary)
            }
            if let h = it.hook, !h.isEmpty { Text("“\(h)”").font(.body.italic()) }
            Text(it.why).font(.callout).foregroundStyle(.secondary)
            DisclosureGroup("Script", isExpanded: Binding(get: { expanded.contains(it.n) },
                                                          set: { if $0 { expanded.insert(it.n) } else { expanded.remove(it.n) } })) {
                Text(it.script).font(.callout).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
            }
            HStack {
                switch it.status {
                case "rendered":
                    Label("Rendered", systemImage: "checkmark.circle.fill").foregroundStyle(.green)
                    if let f = it.file { Button("Show file") { reveal(f) } }
                default:
                    Button { decide(it, "approved") } label: { Label("Approve", systemImage: "hand.thumbsup") }
                        .buttonStyle(.bordered).tint(it.status == "approved" ? .green : nil)
                    Button { decide(it, "rejected") } label: { Label("Reject", systemImage: "hand.thumbsdown") }
                        .buttonStyle(.bordered).tint(it.status == "rejected" ? .red : nil)
                    if it.status != "pending" {
                        Text(it.status.capitalized).font(.caption.weight(.semibold))
                            .foregroundStyle(it.status == "approved" ? Color.green : Color.red)
                    }
                }
                Spacer()
            }
        }
        .padding(16)
        .background(Color.secondary.opacity(it.status == "rejected" ? 0.04 : 0.09), in: RoundedRectangle(cornerRadius: 18, style: .continuous))
        .opacity(it.status == "rejected" ? 0.6 : 1)
    }

    private func reload() { items = store.shorts(project)?.items ?? [] }

    private func suggest() {
        store.save(project)
        engine.run(["shorts-suggest", store.path(for: project), "--type", kind, "--count", "\(count)"],
                   label: "Finding Shorts with Gemini", project: project.name, cacheDir: store.cacheDir(for: project)) { _ in reload() }
    }

    /// Approve/reject is saved straight into shorts.json (keeps every other field the engine wrote).
    private func decide(_ it: ShortItem, _ status: String) {
        let new = it.status == status ? "pending" : status
        if let i = items.firstIndex(where: { $0.n == it.n }) { items[i].status = new }
        let path = store.cacheDir(for: project) + "/shorts.json"
        guard let data = FileManager.default.contents(atPath: path),
              var obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              var list = obj["items"] as? [[String: Any]] else { return }
        for i in list.indices where (list[i]["n"] as? Int) == it.n { list[i]["status"] = new }
        obj["items"] = list
        if let out = try? JSONSerialization.data(withJSONObject: obj) {
            try? out.write(to: URL(fileURLWithPath: path), options: .atomic)
        }
    }

    private func render(_ ids: [Int]) {
        engine.run(["shorts-render", store.path(for: project), "--ids", ids.map(String.init).joined(separator: ",")],
                   label: "Rendering Shorts", project: project.name, cacheDir: store.cacheDir(for: project)) { _ in reload() }
    }
}
