import SwiftUI

/// Step 2: every file on one timeline, the suggested show start/end (draggable), breaks, sync confidence.
struct SyncView: View {
    @Binding var project: Project
    var analysis: Analysis?
    var onBuild: () -> Void
    @Environment(EngineRun.self) private var engine

    var body: some View {
        if let an = analysis {
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    ForEach(an.warnings, id: \.self) { w in
                        Label(w.message, systemImage: "exclamationmark.triangle.fill")
                            .foregroundStyle(.orange).font(.callout)
                            .padding(12).frame(maxWidth: .infinity, alignment: .leading)
                            .background(Color.orange.opacity(0.12), in: RoundedRectangle(cornerRadius: 12))
                    }
                    Card(title: "Everything on one timeline",
                         subtitle: "Files started and stopped at different times. The shaded area is the show PodCut found. Drag its edges, or nudge them below.") {
                        TimelineChart(project: $project, analysis: an)
                    }
                    if !an.breaks.isEmpty {
                        Card(title: "Breaks", subtitle: "Long stretches where nobody talks. They're cut unless you keep them.") {
                            ForEach(Array(an.breaks.enumerated()), id: \.offset) { i, b in
                                Toggle(isOn: Binding(get: { project.keepBreaks.contains(i) },
                                                     set: { keep in
                                                         if keep { project.keepBreaks.append(i) } else { project.keepBreaks.removeAll { $0 == i } }
                                                     })) {
                                    Text("Keep break at \(formatTime(b.start - an.t0)) (\(formatTime(b.end - b.start)) long)")
                                }
                            }
                        }
                    }
                    Card(title: "Sync", subtitle: "Each file matched by sound against the reference.") {
                        Grid(alignment: .leading, horizontalSpacing: 18, verticalSpacing: 8) {
                            GridRow {
                                Text("File").bold(); Text("Starts at").bold(); Text("Drift").bold(); Text("Match").bold()
                            }
                            .font(.caption).foregroundStyle(.secondary)
                            ForEach(an.sources) { s in
                                GridRow {
                                    VStack(alignment: .leading) {
                                        Text(s.label)
                                        Text((s.path as NSString).lastPathComponent).font(.caption).foregroundStyle(.secondary)
                                    }
                                    Text(s.start.map { formatTime($0 - an.t0) } ?? "—").monospacedDigit()
                                    Text(s.sync.map { abs($0.drift) > 1e-7 ? String(format: "%.1f ms/hr", $0.drift * 3_600_000) : "none" } ?? "—")
                                    syncBadge(s.sync)
                                }
                            }
                        }
                    }
                    RulesForm(settings: $project.settings, mode: project.mode)
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            let t = project.trim ?? Trim(start: an.show.start, end: an.show.end)
                            Text("Show: \(formatTime(t.start - an.t0)) → \(formatTime(t.end - an.t0))  ·  \(formatTime(t.end - t.start)) before cuts").font(.headline)
                            Text("Next: silence cuts, camera angles and the Premiere timeline.").font(.callout).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Button(action: onBuild) {
                            Label(project.step >= 2 ? "Rebuild the edit" : "Looks right, build the edit", systemImage: "scissors")
                                .padding(.horizontal, 12).padding(.vertical, 6)
                        }
                        .buttonStyle(.borderedProminent).tint(Theme.button).controlSize(.large).disabled(engine.running)
                    }
                    .padding(18)
                    .background(Theme.accent.opacity(0.14), in: RoundedRectangle(cornerRadius: 20, style: .continuous))
                }
                .padding(24).frame(maxWidth: 1240).frame(maxWidth: .infinity)
            }
        } else {
            ContentUnavailableView("Not analyzed yet", systemImage: "waveform.path.ecg",
                                   description: Text("Add files in People & Files and press Start processing."))
        }
    }

    @ViewBuilder private func syncBadge(_ s: SyncInfo?) -> some View {
        if let s {
            if s.method == "reference" {
                Text("Reference").font(.caption.weight(.semibold)).padding(.horizontal, 8).padding(.vertical, 3)
                    .background(Theme.accent.opacity(0.2), in: Capsule())
            } else {
                let good = s.confidence >= 8 && (s.residualMs ?? 0) <= 25
                Label(good ? String(format: "Locked (±%.1f ms)", s.residualMs ?? 0) : "Uncertain — check",
                      systemImage: good ? "checkmark.seal.fill" : "questionmark.diamond.fill")
                    .foregroundStyle(good ? Color.green : Color.orange).font(.callout)
            }
        } else {
            Label("Not synced (no sound)", systemImage: "xmark.octagon.fill").foregroundStyle(.red).font(.callout)
        }
    }
}

struct TimelineChart: View {
    @Binding var project: Project
    var analysis: Analysis
    @State private var dragStart: Double?

    private var span: Double { max(1, analysis.t1 - analysis.t0) }
    private var trim: Trim { project.trim ?? Trim(start: analysis.show.start, end: analysis.show.end) }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 10) {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(analysis.sources) { s in
                        Text(s.label).font(.caption).lineLimit(1).frame(height: 18)
                    }
                }
                .frame(width: 150, alignment: .leading)
                .padding(.top, 22)
                GeometryReader { geo in
                    let w = geo.size.width
                    ZStack(alignment: .topLeading) {
                        VStack(alignment: .leading, spacing: 8) {
                            HStack {
                                Text(formatTime(0)); Spacer(); Text(formatTime(span / 2)); Spacer(); Text(formatTime(span))
                            }
                            .font(.caption2.monospacedDigit()).foregroundStyle(.secondary).frame(height: 14)
                            ForEach(analysis.sources) { s in
                                ZStack(alignment: .leading) {
                                    RoundedRectangle(cornerRadius: 4).fill(Color.secondary.opacity(0.12))
                                    if let a = s.start, let b = s.end {
                                        RoundedRectangle(cornerRadius: 4)
                                            .fill(s.kind == "mic" ? Color(red: 0.5, green: 0.85, blue: 0.78) : Theme.accent)
                                            .frame(width: max(2, CGFloat((b - a) / span) * w))
                                            .offset(x: CGFloat((a - analysis.t0) / span) * w)
                                    }
                                }
                                .frame(height: 18)
                            }
                        }
                        // show range overlay
                        let x0 = CGFloat((trim.start - analysis.t0) / span) * w
                        let x1 = CGFloat((trim.end - analysis.t0) / span) * w
                        Rectangle().fill(Theme.accent.opacity(0.12))
                            .frame(width: max(2, x1 - x0))
                            .overlay(alignment: .leading) { handle }
                            .overlay(alignment: .trailing) { handle }
                            .offset(x: x0)
                            .padding(.top, 22)  // below the time labels, so the handles never cover them
                            .allowsHitTesting(false)
                        ForEach(Array(analysis.breaks.enumerated()), id: \.offset) { i, b in
                            Rectangle().fill(Color.yellow.opacity(project.keepBreaks.contains(i) ? 0.08 : 0.25))
                                .frame(width: max(2, CGFloat((b.end - b.start) / span) * w))
                                .offset(x: CGFloat((b.start - analysis.t0) / span) * w)
                                .padding(.top, 22)
                                .allowsHitTesting(false)
                        }
                    }
                    .contentShape(Rectangle())
                    .gesture(DragGesture(minimumDistance: 2).onChanged { g in
                        let t = analysis.t0 + Double(g.location.x / max(w, 1)) * span
                        if dragStart == nil {
                            let sx = CGFloat((trim.start - analysis.t0) / span) * w
                            let ex = CGFloat((trim.end - analysis.t0) / span) * w
                            dragStart = abs(g.startLocation.x - sx) < abs(g.startLocation.x - ex) ? 0 : 1
                        }
                        setEdge(dragStart == 0, t)
                    }.onEnded { _ in dragStart = nil })
                }
                .frame(height: CGFloat(analysis.sources.count) * 26 + 22)
            }
            HStack(spacing: 18) {
                nudger("Start", isStart: true, value: trim.start)
                nudger("End", isStart: false, value: trim.end)
                Spacer()
                Button("Reset to suggestion") { project.trim = nil }.disabled(project.trim == nil)
            }
        }
    }

    private var handle: some View {
        Rectangle().fill(Theme.accent).frame(width: 3)
    }

    private func nudger(_ title: String, isStart: Bool, value: Double) -> some View {
        HStack(spacing: 6) {
            Text("\(title) \(formatTime(value - analysis.t0))").monospacedDigit().frame(minWidth: 96, alignment: .leading)
            ForEach([-10.0, -1.0, 1.0, 10.0], id: \.self) { d in
                Button(d > 0 ? "+\(Int(d))s" : "\(Int(d))s") { setEdge(isStart, value + d) }
                    .controlSize(.small)
            }
        }
    }

    private func setEdge(_ isStart: Bool, _ t: Double) {
        var tr = trim
        let lo = analysis.t0, hi = analysis.t1
        if isStart { tr.start = min(max(lo, t), tr.end - 5) } else { tr.end = max(min(hi, t), tr.start + 5) }
        project.trim = tr
    }
}

/// Editing rules shared by Sync (before building) and Review (rebuild).
struct RulesForm: View {
    @Binding var settings: EditSettings
    var mode: String

    var body: some View {
        Card(title: "Editing rules", subtitle: "Defaults follow common podcast editing. Change them per client.") {
            Grid(alignment: .leading, horizontalSpacing: 24, verticalSpacing: 10) {
                GridRow {
                    Toggle("Remove silences longer than", isOn: $settings.cutSilences)
                    Stepper(String(format: "%.1f s", settings.minSilence), value: $settings.minSilence, in: 0.3...5, step: 0.1)
                        .disabled(!settings.cutSilences)
                }
                GridRow {
                    Text("Keep a natural pause of")
                    Stepper(String(format: "%.2f s each side", settings.pad), value: $settings.pad, in: 0.05...1, step: 0.05)
                        .disabled(!settings.cutSilences)
                }
                if mode == "podcast" {
                    GridRow {
                        Text("Shortest shot")
                        Stepper(String(format: "%.1f s", settings.minShot), value: $settings.minShot, in: 1...6, step: 0.5)
                    }
                    GridRow {
                        Text("Wider 'reset' shot about every")
                        Stepper(settings.wideEvery > 0 ? String(format: "%.0f s", settings.wideEvery) : "off",
                                value: $settings.wideEvery, in: 0...180, step: 5)
                    }
                    GridRow {
                        Toggle("Reaction cutaways to the listener", isOn: $settings.reactionCutaways)
                        Toggle("Open on the wide shot", isOn: $settings.openWide)
                    }
                    GridRow {
                        Text("Premiere timeline")
                        Picker("", selection: $settings.exportStyle) {
                            Text("Stacked: every angle on its own track").tag("stacked")
                            Text("Single track").tag("cut")
                        }
                        .labelsHidden().frame(maxWidth: 320)
                    }
                } else {
                    GridRow {
                        Text("Punch-in zoom on every other cut")
                        Stepper(String(format: "%.0f%%", settings.punchIn), value: $settings.punchIn, in: 100...140, step: 5)
                    }
                }
            }
        }
    }
}
