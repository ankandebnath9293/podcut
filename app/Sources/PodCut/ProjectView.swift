import SwiftUI

struct ProjectView: View {
    @Binding var project: Project
    @Environment(ProjectStore.self) private var store
    @Environment(EngineRun.self) private var engine
    @State private var tab = 0
    @State private var analysis: Analysis?
    @State private var result: BuildResult?

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            if engine.running || engine.error != nil {
                JobBanner()
                Divider()
            }
            Group {
                switch tab {
                case 0: PeopleView(project: $project, onStart: startAnalysis)
                case 1: SyncView(project: $project, analysis: analysis, onBuild: startBuild)
                case 2: ReviewView(project: $project, result: result, onRebuild: startBuild)
                default: ShortsView(project: $project, result: result)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .onAppear(perform: refresh)
        .onChange(of: project) { _, new in store.save(new) }
    }

    private var header: some View {
        HStack(spacing: 16) {
            TextField("Project name", text: $project.name)
                .textFieldStyle(.plain)
                .font(.title2.weight(.bold))
                .frame(maxWidth: 320)
            Spacer()
            StepBar(tab: $tab, step: project.step)
        }
        .padding(.horizontal, 20).padding(.vertical, 12)
    }

    private func refresh() {
        analysis = store.analysis(project)
        result = store.result(project)
        if project.step >= 2 && result == nil { project.step = analysis == nil ? 0 : 1 }
        if project.step >= 1 && analysis == nil { project.step = 0 }
        tab = min(project.step, 2)
    }

    private func startAnalysis() {
        if project.exportDir == nil { project.exportDir = store.defaultExportDir(project) }
        project.trim = nil
        project.keepBreaks = []
        store.save(project)
        engine.run(["analyze", store.path(for: project)], label: "Starting", cacheDir: store.cacheDir(for: project)) { done in
            guard done != nil else { return }
            analysis = store.analysis(project)
            if analysis != nil {
                project.step = 1
                tab = 1
            }
        }
    }

    private func startBuild() {
        store.save(project)
        engine.run(["build", store.path(for: project)], label: "Building the edit", cacheDir: store.cacheDir(for: project)) { done in
            guard done != nil else { return }
            result = store.result(project)
            if result != nil {
                project.step = 2
                tab = 2
            }
        }
    }
}

struct StepBar: View {
    @Binding var tab: Int
    var step: Int
    private let titles = ["People & Files", "Sync & Trim", "Review & Export", "Shorts"]

    var body: some View {
        HStack(spacing: 4) {
            ForEach(0..<4, id: \.self) { i in
                let enabled = i == 0 || (i == 1 && step >= 1) || (i >= 2 && step >= 2)
                Button { tab = i } label: {
                    HStack(spacing: 6) {
                        ZStack {
                            Circle().fill(tab == i ? Theme.accent : Color.secondary.opacity(0.18)).frame(width: 22, height: 22)
                            Text("\(i + 1)").font(.caption.weight(.bold)).foregroundStyle(tab == i ? Color.black.opacity(0.8) : Color.primary)
                        }
                        Text(titles[i]).font(.callout.weight(tab == i ? .semibold : .regular))
                    }
                    .padding(.horizontal, 10).padding(.vertical, 6)
                    .background(tab == i ? Theme.accent.opacity(0.15) : .clear, in: Capsule())
                    .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .disabled(!enabled)
                .opacity(enabled ? 1 : 0.4)
                .help(enabled ? titles[i] : "Finish the previous step first")
            }
        }
    }
}

/// Shows the running job, its progress, memory warnings, and errors.
struct JobBanner: View {
    @Environment(EngineRun.self) private var engine
    @State private var showDetail = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if engine.running {
                HStack(spacing: 12) {
                    ProgressView().controlSize(.small)
                    Text(engine.paused ? "Paused" : engine.stageLabel).font(.callout.weight(.medium))
                    Spacer()
                    Text("\(Int(engine.progress * 100))%").monospacedDigit().foregroundStyle(.secondary)
                    Button(engine.paused ? "Resume" : "Pause") { engine.togglePause() }
                    Button("Stop", role: .destructive) { engine.stop() }
                }
                ProgressView(value: engine.progress).progressViewStyle(.linear)
                if let w = engine.warning {
                    Label(w, systemImage: "memorychip").font(.callout).foregroundStyle(.orange)
                }
                Text("Progress is saved after every step. If anything interrupts it, just start again and it resumes.")
                    .font(.caption).foregroundStyle(.secondary)
            } else if let e = engine.error {
                HStack(alignment: .top, spacing: 10) {
                    Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.red)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(e).font(.callout.weight(.medium)).textSelection(.enabled)
                        if let d = engine.errorDetail, !d.isEmpty {
                            Button(showDetail ? "Hide details" : "Show details") { showDetail.toggle() }
                                .buttonStyle(.link).font(.caption)
                            if showDetail {
                                ScrollView { Text(d).font(.caption.monospaced()).textSelection(.enabled) }
                                    .frame(maxHeight: 140)
                            }
                        }
                    }
                    Spacer()
                    Button("Dismiss") { engine.error = nil }
                }
            }
        }
        .padding(.horizontal, 20).padding(.vertical, 10)
        .background(.bar)
    }
}

/// Rounded card used across screens.
struct Card<Content: View>: View {
    var title: String?
    var subtitle: String?
    @ViewBuilder var content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let title {
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).font(.title3.weight(.bold))
                    if let subtitle { Text(subtitle).font(.callout).foregroundStyle(.secondary) }
                }
            }
            content
        }
        .padding(18)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.secondary.opacity(0.08), in: RoundedRectangle(cornerRadius: 20, style: .continuous))
    }
}
