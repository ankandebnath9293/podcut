import SwiftUI
import UniformTypeIdentifiers

/// Step 1: people-first input. Each person gets their mic(s) and own camera; shared angles come after.
struct PeopleView: View {
    @Binding var project: Project
    var onStart: () -> Void
    @Environment(EngineRun.self) private var engine
    @State private var probes: [String: ProbeInfo] = [:]

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                modeRow
                Card(title: project.mode == "talking_head" ? "Speaker" : "People",
                     subtitle: "Drop each person's mic and their own camera. Several files per slot are fine: split camera files are joined in order.") {
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 300), spacing: 14)], spacing: 14) {
                        ForEach(project.people) { person in
                            PersonCard(person: elementBinding($project.people, person),
                                       index: project.people.firstIndex(where: { $0.id == person.id }) ?? 0,
                                       probes: probes, canRemove: project.people.count > 1,
                                       onRemove: { remove(person) }, onFiles: probeAll)
                        }
                        if project.mode == "podcast" {
                            Button(action: addGuest) {
                                VStack(spacing: 8) {
                                    Image(systemName: "person.badge.plus").font(.title)
                                    Text("Add guest").font(.headline)
                                }
                                .frame(maxWidth: .infinity, minHeight: 150)
                                .foregroundStyle(Theme.accent)
                                .overlay(RoundedRectangle(cornerRadius: 18).strokeBorder(style: StrokeStyle(lineWidth: 2, dash: [6])).foregroundStyle(Color.secondary.opacity(0.5)))
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
                if project.mode == "podcast" {
                    Card(title: "Shared angles", subtitle: "Cameras that show more than one person (two-shots, wide). Set who is in it, left to right.") {
                        VStack(spacing: 12) {
                            ForEach(project.angles) { angle in
                                AngleRow(angle: elementBinding($project.angles, angle), people: project.people, probes: probes,
                                         onRemove: { project.angles.removeAll { $0.id == angle.id } }, onFiles: probeAll)
                            }
                            HStack {
                                Button { addAngle("two_shot") } label: { Label("Add two-shot", systemImage: "plus") }
                                Button { addAngle("wide") } label: { Label("Add wide", systemImage: "plus") }
                            }
                        }
                    }
                }
                FileCheck(project: project, probes: probes)
                startCard
            }
            .padding(24)
            .frame(maxWidth: 1240)
            .frame(maxWidth: .infinity)
        }
        .onAppear(perform: probeAll)
    }

    private var modeRow: some View {
        HStack(spacing: 16) {
            Picker("Mode", selection: $project.mode) {
                Text("Podcast").tag("podcast")
                Text("Talking head").tag("talking_head")
            }
            .pickerStyle(.segmented).frame(width: 260)
            Picker("Quality", selection: $project.quality) {
                Text("Precise").tag("precise")
                Text("Fast draft").tag("fast")
            }
            .pickerStyle(.segmented).frame(width: 220)
            .help("Precise looks at 2 frames per second for bad moments; Fast draft at 1.")
            Picker("Language", selection: $project.language) {
                Text("বাংলা Bangla").tag("Bangla")
                Text("English").tag("English")
                Text("Bangla + English").tag("Bangla and English")
            }
            .frame(width: 230)
            Spacer()
        }
    }

    private var startCard: some View {
        let problems = blockers
        return HStack(spacing: 16) {
            VStack(alignment: .leading, spacing: 4) {
                Text(problems.isEmpty ? readySummary : "Before you start").font(.headline)
                ForEach(problems, id: \.self) { Text("• \($0)").font(.callout).foregroundStyle(.secondary) }
                if project.isStale {
                    Text("Files changed since the last analysis. Re-analyze to use them in the edit.")
                        .font(.callout).foregroundStyle(.orange)
                }
                if problems.isEmpty {
                    Text("Footage stays where it is. Keep the drive plugged in; progress is saved after each step.")
                        .font(.callout).foregroundStyle(.secondary)
                }
            }
            Spacer()
            Button(action: onStart) {
                Label(project.step >= 1 ? "Re-analyze" : "Start processing", systemImage: "play.fill")
                    .padding(.horizontal, 12).padding(.vertical, 6)
            }
            .buttonStyle(.borderedProminent).tint(Theme.button).controlSize(.large)
            .disabled(!problems.isEmpty || engine.running)
        }
        .padding(18)
        .background(Theme.accent.opacity(0.14), in: RoundedRectangle(cornerRadius: 20, style: .continuous))
    }

    private var readySummary: String {
        let cams = project.people.filter { !$0.camera.isEmpty }.count + project.angles.filter { !$0.files.isEmpty }.count
        let mics = project.people.reduce(0) { $0 + $1.mics.count }
        return "Ready: \(project.people.count) \(project.people.count == 1 ? "person" : "people") · \(cams) camera angle\(cams == 1 ? "" : "s") · \(mics) mic file\(mics == 1 ? "" : "s")"
    }

    private var blockers: [String] {
        var out: [String] = []
        let cams = project.people.filter { !$0.camera.isEmpty }.count + project.angles.filter { !$0.files.isEmpty }.count
        if cams == 0 { out.append("Add at least one camera file.") }
        for p in project.people where p.mics.isEmpty && p.camera.isEmpty {
            out.append("\(p.name) has no mic or camera.")
        }
        let bad = project.allFiles.compactMap { probes[$0] }.filter { $0.error != nil }
        if !bad.isEmpty { out.append("\(bad.count) file\(bad.count == 1 ? "" : "s") can't be read (see File check).") }
        let missing = project.allFiles.filter { !FileManager.default.fileExists(atPath: $0) }
        if !missing.isEmpty { out.append("\(missing.count) file\(missing.count == 1 ? " is" : "s are") missing. Is the drive plugged in?") }
        return out
    }

    private func addGuest() {
        let n = project.people.filter { $0.role == "guest" }.count + 1
        var id = "guest\(n)"
        while project.people.contains(where: { $0.id == id }) { id += "x" }
        project.people.append(Person(id: id, name: "Guest \(n)", role: "guest"))
    }

    private func remove(_ person: Person) {
        project.people.removeAll { $0.id == person.id }
        for i in project.angles.indices { project.angles[i].shows.removeAll { $0 == person.id } }
    }

    private func addAngle(_ kind: String) {
        let n = project.angles.filter { $0.kind == kind }.count
        let base = kind == "wide" ? "Wide" : "Two-shot"
        let name = n == 0 ? (kind == "wide" ? base : "\(base) A") : "\(base) \(["A", "B", "C", "D", "E"][min(n, 4)])"
        project.angles.append(CameraAngle(id: "angle\(UUID().uuidString.prefix(6).lowercased())", name: name, kind: kind,
                                    shows: project.people.map(\.id)))
    }

    private func probeAll() {
        let need = project.allFiles.filter { probes[$0] == nil && FileManager.default.fileExists(atPath: $0) }
        guard !need.isEmpty else { return }
        EngineRun.probe(need) { infos in
            for i in infos { probes[i.path] = i }
        }
    }
}

struct PersonCard: View {
    @Binding var person: Person
    var index: Int
    var probes: [String: ProbeInfo]
    var canRemove: Bool
    var onRemove: () -> Void
    var onFiles: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Circle().fill(Theme.color(for: index)).frame(width: 12, height: 12)
                TextField("Name", text: $person.name).textFieldStyle(.plain).font(.headline)
                Picker("", selection: $person.role) {
                    Text("Host").tag("host")
                    Text("Guest").tag("guest")
                }
                .labelsHidden().frame(width: 90)
                if canRemove {
                    Button(action: onRemove) { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain).foregroundStyle(.secondary).help("Remove \(person.name)")
                }
            }
            Text("MIC").font(.caption2.weight(.bold)).foregroundStyle(.secondary)
            ForEach(person.mics) { mic in
                HStack {
                    FileChip(path: mic.path, probe: probes[mic.path], icon: "waveform")
                    if (probes[mic.path]?.channels ?? 1) >= 2 {
                        Picker("", selection: elementBinding($person.mics, mic).channel) {
                            Text("Both").tag("mix")
                            Text("Left").tag("left")
                            Text("Right").tag("right")
                        }
                        .labelsHidden().frame(width: 80)
                        .help("Stereo recorder with one person per side? Pick their side.")
                    }
                    Button { person.mics.removeAll { $0.id == mic.id } } label: { Image(systemName: "minus.circle") }
                        .buttonStyle(.plain).foregroundStyle(.secondary)
                }
            }
            DropZone(label: person.mics.isEmpty ? "Drop mic file" : "Add another mic file") { paths in
                person.mics += paths.map { MicFile(path: $0) }
                onFiles()
            }
            Text("SOLO CAMERA").font(.caption2.weight(.bold)).foregroundStyle(.secondary)
            ForEach(Array(person.camera.enumerated()), id: \.offset) { i, path in
                HStack {
                    FileChip(path: path, probe: probes[path], icon: "video")
                    if person.camera.count > 1 { Text("part \(i + 1)").font(.caption).foregroundStyle(.secondary) }
                    Button { person.camera.remove(at: i) } label: { Image(systemName: "minus.circle") }
                        .buttonStyle(.plain).foregroundStyle(.secondary)
                }
            }
            DropZone(label: person.camera.isEmpty ? "Drop camera file(s), or leave empty" : "Add more parts") { paths in
                person.camera += paths.sorted { $0.localizedStandardCompare($1) == .orderedAscending }
                onFiles()
            }
        }
        .padding(16)
        .background(Color.secondary.opacity(0.1), in: RoundedRectangle(cornerRadius: 18, style: .continuous))
    }
}

struct AngleRow: View {
    @Binding var angle: CameraAngle
    var people: [Person]
    var probes: [String: ProbeInfo]
    var onRemove: () -> Void
    var onFiles: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                TextField("Angle name", text: $angle.name).textFieldStyle(.plain).font(.headline).frame(maxWidth: 200)
                Picker("", selection: $angle.kind) {
                    Text("Two-shot").tag("two_shot")
                    Text("Wide").tag("wide")
                }
                .labelsHidden().frame(width: 110)
                Spacer()
                Button(action: onRemove) { Image(systemName: "xmark.circle.fill") }
                    .buttonStyle(.plain).foregroundStyle(.secondary)
            }
            HStack(spacing: 6) {
                Text("Shows, left → right:").font(.callout).foregroundStyle(.secondary)
                ForEach(Array(angle.shows.enumerated()), id: \.element) { i, pid in
                    HStack(spacing: 4) {
                        Text(people.first { $0.id == pid }?.name ?? pid)
                        if i > 0 {
                            Button { angle.shows.swapAt(i, i - 1) } label: { Image(systemName: "arrow.left") }.buttonStyle(.plain)
                        }
                        Button { angle.shows.remove(at: i) } label: { Image(systemName: "xmark") }.buttonStyle(.plain)
                    }
                    .font(.callout)
                    .padding(.horizontal, 10).padding(.vertical, 4)
                    .background(Theme.accent.opacity(0.18), in: Capsule())
                }
                Menu("Add") {
                    ForEach(people.filter { !angle.shows.contains($0.id) }) { p in
                        Button(p.name) { angle.shows.append(p.id) }
                    }
                }
                .fixedSize()
                .disabled(people.allSatisfy { angle.shows.contains($0.id) })
            }
            ForEach(Array(angle.files.enumerated()), id: \.offset) { i, path in
                HStack {
                    FileChip(path: path, probe: probes[path], icon: "video")
                    if angle.files.count > 1 { Text("part \(i + 1)").font(.caption).foregroundStyle(.secondary) }
                    Button { angle.files.remove(at: i) } label: { Image(systemName: "minus.circle") }
                        .buttonStyle(.plain).foregroundStyle(.secondary)
                }
            }
            DropZone(label: angle.files.isEmpty ? "Drop camera file(s)" : "Add more parts") { paths in
                angle.files += paths.sorted { $0.localizedStandardCompare($1) == .orderedAscending }
                onFiles()
            }
        }
        .padding(16)
        .background(Color.secondary.opacity(0.1), in: RoundedRectangle(cornerRadius: 18, style: .continuous))
    }
}

struct FileChip: View {
    var path: String
    var probe: ProbeInfo?
    var icon: String

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: probe?.error != nil ? "exclamationmark.triangle.fill" : icon)
                .foregroundStyle(probe?.error != nil ? Color.red : Theme.accent)
            Text((path as NSString).lastPathComponent).lineLimit(1).truncationMode(.middle)
            Spacer(minLength: 4)
            if let d = probe?.duration { Text(formatTime(d)).font(.caption.monospacedDigit()).foregroundStyle(.secondary) }
        }
        .font(.callout)
        .padding(.horizontal, 10).padding(.vertical, 6)
        .background(Color.secondary.opacity(0.1), in: RoundedRectangle(cornerRadius: 10))
        .help(probe?.error ?? path)
    }
}

/// Accepts dropped files or opens a picker on click.
struct DropZone: View {
    var label: String
    var onFiles: ([String]) -> Void
    @State private var targeted = false

    var body: some View {
        Button {
            let p = expandFolders(pickFiles())
            if !p.isEmpty { onFiles(p) }
        } label: {
            HStack {
                Image(systemName: "arrow.down.doc")
                Text(label)
            }
            .font(.callout)
            .foregroundStyle(targeted ? Theme.accent : Color.secondary)
            .frame(maxWidth: .infinity, minHeight: 34)
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(style: StrokeStyle(lineWidth: 1.5, dash: [5]))
                .foregroundStyle(targeted ? Theme.accent : Color.secondary.opacity(0.4)))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .dropDestination(for: URL.self) { urls, _ in
            let paths = expandFolders(urls.filter { $0.isFileURL }.map(\.path))
            if !paths.isEmpty { onFiles(paths) }
            return !paths.isEmpty
        } isTargeted: { targeted = $0 }
    }
}

struct FileCheck: View {
    var project: Project
    var probes: [String: ProbeInfo]

    var body: some View {
        let files = project.allFiles
        if !files.isEmpty {
            Card(title: "File check", subtitle: "Footage stays on the drive; nothing is copied.") {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(lines(files), id: \.self) { l in
                        Label(l.text, systemImage: l.ok ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                            .foregroundStyle(l.ok ? Color.green : Color.orange)
                            .font(.callout)
                    }
                }
            }
        }
    }

    private struct Line: Hashable { var text: String; var ok: Bool }

    private func lines(_ files: [String]) -> [Line] {
        var out: [Line] = []
        let infos = files.compactMap { probes[$0] }
        let missing = files.filter { !FileManager.default.fileExists(atPath: $0) }
        let errors = infos.filter { $0.error != nil }
        let pending = files.filter { probes[$0] == nil && !missing.contains($0) }
        if !pending.isEmpty { out.append(Line(text: "Still checking \(pending.count) file\(pending.count == 1 ? "" : "s")…", ok: false)) }
        else { out.append(missing.isEmpty && errors.isEmpty ? Line(text: "All \(files.count) files open", ok: true)
                   : Line(text: "\(missing.count + errors.count) file(s) missing or unreadable: " + (missing + errors.map(\.path)).map { ($0 as NSString).lastPathComponent }.joined(separator: ", "), ok: false)) }
        let noAudio = infos.filter { $0.error == nil && $0.hasAudio == false }
        if !noAudio.isEmpty {
            out.append(Line(text: "No sound in: " + noAudio.map { ($0.path as NSString).lastPathComponent }.joined(separator: ", ") + " (can't be synced by sound)", ok: false))
        } else if !infos.isEmpty {
            out.append(Line(text: "Every file has sound, so sync by sound works", ok: true))
        }
        let fpsSet = Set(infos.compactMap { $0.fps }.map { String(format: "%.2f", $0) })
        if fpsSet.count > 1 { out.append(Line(text: "Mixed frame rates: \(fpsSet.sorted().joined(separator: ", ")) fps (fine, just so you know)", ok: true)) }
        else if let f = fpsSet.first { out.append(Line(text: "Video at \(f) fps", ok: true)) }
        if infos.contains(where: { $0.vfr == true }) { out.append(Line(text: "Variable frame rate file found (phone/screen recording). Convert to constant frame rate if cuts look off by a frame.", ok: false)) }
        let unsafe = infos.filter { $0.premiereUnsafe == true }
        if !unsafe.isEmpty { out.append(Line(text: "\(unsafe.count) file(s) Premiere can't open directly (MKV/FLAC/OGG). PodCut makes lossless copies on export.", ok: true)) }
        let total = infos.compactMap(\.size).reduce(0, +)
        if total > 0 { out.append(Line(text: "Total footage: " + ByteCountFormatter.string(fromByteCount: total, countStyle: .file), ok: true)) }
        return out
    }
}
