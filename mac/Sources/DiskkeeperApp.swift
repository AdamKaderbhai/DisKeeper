// Diskkeeper: finds large files you haven't used in a long time and moves them
// to the Trash after you confirm. Native SwiftUI front end; the scanning and
// moving is done by the bundled Python engine (see Engine.swift).
//
// Files:
//   DiskkeeperApp.swift  scenes: main window, Settings, menu bar; menu commands
//   AppModel.swift       shared state and actions
//   Engine.swift         runs the Python engine
//   Models.swift         engine JSON shapes and formatting helpers
//   ContentView.swift    sidebar + detail
//   ReviewView.swift     the table of flagged items, summary header, inspector
//   HistoryView.swift    past moves and Put Back
//   ConfirmSheet.swift   the "exactly these items" confirmation sheet
//   SettingsView.swift   Settings window (⌘,)
//   MenuBarView.swift    menu bar icon menu
//
// Build: `make build` from the repository root.

import SwiftUI

@main
struct DiskkeeperApp: App {
    @StateObject private var model = AppModel()

    var body: some Scene {
        Window("Diskkeeper", id: "main") {
            ContentView()
                .environmentObject(model)
                .frame(minWidth: 820, minHeight: 520)
                .onAppear { model.start() }
        }
        .defaultSize(width: 1040, height: 680)
        .commands { DiskkeeperCommands(model: model) }

        Settings {
            SettingsView()
                .environmentObject(model)
        }

        MenuBarExtra {
            MenuBarView()
                .environmentObject(model)
        } label: {
            Image(systemName: "internaldrive")
        }
    }
}

struct DiskkeeperCommands: Commands {
    @ObservedObject var model: AppModel

    var body: some Commands {
        CommandGroup(replacing: .newItem) {}
        CommandMenu("Scan") {
            Button("Scan Now") { Task { await model.scan() } }
                .keyboardShortcut("r", modifiers: .command)
                .disabled(model.isScanning)
            Divider()
            Button("Move to Trash…") { Task { await model.reviewMove() } }
                .keyboardShortcut(.delete, modifiers: .command)
                .disabled(model.selection.isEmpty || model.isWorking)
            Button("Show in Finder") { model.reveal(model.selectedItems.map(\.path)) }
                .keyboardShortcut("r", modifiers: [.command, .shift])
                .disabled(model.selection.isEmpty)
            Divider()
            Button("Open Trash") { model.openTrash() }
        }
        CommandGroup(after: .sidebar) {
            Button(model.showInspector ? "Hide Inspector" : "Show Inspector") {
                model.showInspector.toggle()
            }
            .keyboardShortcut("i", modifiers: [.command, .option])
        }
    }
}
