import AppKit
import SwiftUI

/// Step 3: what the edit did, the angle strip, flagged moments, and the Premiere export.
struct ReviewView: View {
    @Binding var project: Project
    var result: BuildResult?
    var onRebuild: () -> Void
    @Environment(EngineRun.self) private var engine

    var body: some View {
        if let r = result {
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    exportCard(r)
                    HStack(spacing: 14) {
                        stat("Before", formatTime(r.originalDuration))
                        stat("After", formatTime(r.finalDuration))
                        stat("Silences cut", "\(r.silencesRemoved)")
                        stat("Camera switches", "\(r.switches)")
                    }
                    Card(title: "Angles", subtitle: "Which camera is on screen across the episode.") {
                        ShotStrip(result: r)
                        VStack(alignment: .leading, spacing: 6) {
                            ForEach(Array(r.angles.enumerated()), id: \.element.id) { i, a in
                                HStack {
                                    RoundedRectangle(cornerRadius: 3).fill(Theme.color(for: i)).frame(width: 14, height: 14)
                                    Text(a.name)
                                    Spacer()
                                    Text("\(Int(((r.angleShare[a.id] ?? 0) * 100).rounded()))%").monospacedDigit().foregroundStyle(.secondary)
                                }
                                .font(.callout)
                            }
                        }
                    }
                    if !r.markers.isEmpty {
                        Card(title: "Check these moments", subtitle: "Also added as markers on the Premiere timeline.") {
                            ForEach(r.markers, id: \.self) { m in
                                HStack(alignment: .top) {
                                    Text(formatTime(m.t)).monospacedDigit().frame(width: 64, alignment: .leading)
                                    VStack(alignment: .leading) {
                                        Text(m.name).font(.callout.weight(.medium))
                                        if let c = m.comment, !c.isEmpty { Text(c).font(.caption).foregroundStyle(.secondary) }
                                    }
                                }
                            }
                        }
                    }
                    RulesForm(settings: $project.settings, mode: project.mode)
                    HStack {
                        Spacer()
                        Button(action: onRebuild) { Label("Rebuild with these rules", systemImage: "arrow.clockwise") }
                            .controlSize(.large).disabled(engine.running)
                    }
                }
                .padding(24).frame(maxWidth: 1240).frame(maxWidth: .infinity)
            }
        } else {
            ContentUnavailableView("No edit yet", systemImage: "scissors",
                                   description: Text("Confirm the show start and end in Sync & Trim, then build the edit."))
        }
    }

    private func stat(_ title: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.caption).foregroundStyle(.secondary)
            Text(value).font(.title.weight(.bold)).monospacedDigit()
        }
        .padding(16).frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.secondary.opacity(0.08), in: RoundedRectangle(cornerRadius: 18, style: .continuous))
    }

    private func exportCard(_ r: BuildResult) -> some View {
        HStack(alignment: .center, spacing: 16) {
            Image(systemName: "checkmark.circle.fill").font(.system(size: 34)).foregroundStyle(.green)
            VStack(alignment: .leading, spacing: 4) {
                Text("Premiere timeline ready").font(.title3.weight(.bold))
                Text("In Premiere: File › Import… and pick this XML. It opens as a new sequence on your original footage, every cut editable.")
                    .font(.callout).foregroundStyle(.secondary)
                Text(r.xml).font(.caption.monospaced()).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle).textSelection(.enabled)
            }
            .onDrag { NSItemProvider(object: URL(fileURLWithPath: r.xml) as NSURL) }
            .help("Drag this into Premiere's Project panel to import it")
            Spacer()
            VStack(spacing: 8) {
                Button { reveal(r.xml) } label: { Label("Show in Finder", systemImage: "folder").frame(minWidth: 170) }
                    .buttonStyle(.borderedProminent).tint(Theme.button).controlSize(.large)
                if let app = premiereApp() {
                    Button { openInPremiere(r.xml, app) } label: { Label("Open in Premiere", systemImage: "film").frame(minWidth: 170) }
                        .controlSize(.large)
                }
            }
        }
        .padding(18)
        .background(Theme.accent.opacity(0.14), in: RoundedRectangle(cornerRadius: 20, style: .continuous))
    }

    private func premiereApp() -> URL? {
        let fm = FileManager.default
        guard let items = try? fm.contentsOfDirectory(atPath: "/Applications") else { return nil }
        for dir in items.filter({ $0.hasPrefix("Adobe Premiere Pro") }).sorted().reversed() {
            let folder = "/Applications/" + dir
            if dir.hasSuffix(".app") { return URL(fileURLWithPath: folder) }
            if let inner = try? fm.contentsOfDirectory(atPath: folder), let app = inner.first(where: { $0.hasSuffix(".app") }) {
                return URL(fileURLWithPath: folder + "/" + app)
            }
        }
        return nil
    }

    private func openInPremiere(_ xml: String, _ app: URL) {
        NSWorkspace.shared.open([URL(fileURLWithPath: xml)], withApplicationAt: app, configuration: NSWorkspace.OpenConfiguration())
    }
}

/// Thin coloured strip: each shot coloured by angle.
struct ShotStrip: View {
    var result: BuildResult

    var body: some View {
        let total = max(result.finalDuration, 0.001)
        let index = Dictionary(uniqueKeysWithValues: result.angles.enumerated().map { pair in (pair.element.id, pair.offset) })
        Canvas { ctx, size in
            for s in result.shots {
                let x = CGFloat(s.start / total) * size.width
                let w = max(1, CGFloat((s.end - s.start) / total) * size.width)
                ctx.fill(Path(CGRect(x: x, y: 0, width: w, height: size.height)),
                         with: .color(Theme.color(for: index[s.angle] ?? 0)))
            }
            for m in result.markers {
                let x = CGFloat(m.t / total) * size.width
                ctx.fill(Path(CGRect(x: x - 1, y: 0, width: 2, height: size.height)), with: .color(.orange))
            }
        }
        .frame(height: 34)
        .clipShape(RoundedRectangle(cornerRadius: 8))
        HStack {
            Text("0:00"); Spacer(); Text(formatTime(total))
        }
        .font(.caption2.monospacedDigit()).foregroundStyle(.secondary)
    }
}
