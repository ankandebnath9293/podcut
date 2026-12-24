import AppKit
import SwiftUI

@main
struct PodCutApp: App {
    @State private var store = ProjectStore()
    @State private var engine = EngineRun()
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate

    var body: some Scene {
        WindowGroup("PodCut") {
            ContentView()
                .environment(store)
                .environment(engine)
                .frame(minWidth: 1100, minHeight: 720)
                .tint(Theme.accent)
                .onAppear { delegate.engine = engine }
        }
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("New Project") { _ = store.create() }.keyboardShortcut("n")
            }
        }
        Settings {
            SettingsView()
                .environment(engine)
                .tint(Theme.accent)
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    var engine: EngineRun?

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let engine, engine.running else { return .terminateNow }
        let a = NSAlert()
        a.messageText = "PodCut is still working"
        a.informativeText = "Quit anyway? Finished steps are saved, so it will resume from there next time."
        a.addButton(withTitle: "Keep Working")
        a.addButton(withTitle: "Quit")
        if a.runModal() == .alertSecondButtonReturn {
            engine.stop()
            return .terminateNow
        }
        return .terminateCancel
    }
}

struct ContentView: View {
    @Environment(ProjectStore.self) private var store
    @Environment(EngineRun.self) private var engine

    var body: some View {
        @Bindable var store = store
        NavigationSplitView {
            List(selection: $store.selection) {
                Section("Projects") {
                    ForEach(store.projects) { p in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(p.name).font(.body.weight(.medium)).lineLimit(1)
                            Text(statusText(p)).font(.caption).foregroundStyle(.secondary)
                        }
                        .padding(.vertical, 3)
                        .tag(p.id)
                        .contextMenu {
                            Button("Duplicate") { store.duplicate(p) }
                            Button("Show Export Folder") { reveal(p.exportDir ?? store.defaultExportDir(p)) }
                            Divider()
                            Button("Delete…", role: .destructive) { confirmDelete(p) }.disabled(engine.running)
                        }
                    }
                }
            }
            .navigationSplitViewColumnWidth(min: 200, ideal: 240)
            .safeAreaInset(edge: .bottom) {
                Button { _ = store.create() } label: {
                    Label("New Project", systemImage: "plus").frame(maxWidth: .infinity)
                }
                .controlSize(.large)
                .buttonStyle(.borderedProminent).tint(Theme.button)
                .padding(12)
                .disabled(engine.running)
            }
        } detail: {
            if let id = store.selection, let current = store.projects.first(where: { $0.id == id }) {
                ProjectView(project: elementBinding($store.projects, current))
                    .id(id)
            } else {
                EmptyState()
            }
        }
    }

    private func statusText(_ p: Project) -> String {
        if p.isStale { return "Files changed · re-analyze" }
        switch p.step {
        case 2: return "Edit ready"
        case 1: return "Synced · check trim"
        default: return "Setup"
        }
    }

    private func confirmDelete(_ p: Project) {
        let a = NSAlert()
        a.messageText = "Delete “\(p.name)”?"
        a.informativeText = "Removes the project and its cache. Your footage and exported files are not touched."
        a.addButton(withTitle: "Delete")
        a.addButton(withTitle: "Cancel")
        if a.runModal() == .alertFirstButtonReturn { store.delete(p) }
    }
}

struct EmptyState: View {
    @Environment(ProjectStore.self) private var store
    var body: some View {
        VStack(spacing: 16) {
            Image(systemName: "film.stack").font(.system(size: 56)).foregroundStyle(Theme.accent)
            Text("Cut a podcast").font(.largeTitle.weight(.bold))
            Text("Add each person's mic and camera, and PodCut syncs, cuts and frames it for Premiere.")
                .foregroundStyle(.secondary)
            Button("New Project") { _ = store.create() }
                .buttonStyle(.borderedProminent).tint(Theme.button).controlSize(.large)
        }
        .padding(40)
    }
}
