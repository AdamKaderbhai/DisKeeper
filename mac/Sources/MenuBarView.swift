// MenuBarView.swift: the menu under the menu bar icon.

import SwiftUI

struct MenuBarView: View {
    @EnvironmentObject var model: AppModel
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        if model.isScanning {
            Text("Scanning…")
        } else if let s = model.summary {
            Text(s.flaggedCount == 0
                 ? "Nothing to clean up"
                 : "\(Format.size(s.flaggedSizeBytes)) reclaimable (\(s.flaggedCount) item\(s.flaggedCount == 1 ? "" : "s"))")
        } else {
            Text("Not scanned yet")
        }
        Divider()
        Button("Scan Now") {
            model.start()
            Task { await model.scan() }
        }
        .disabled(model.isScanning)
        Button("Open Diskkeeper…") {
            openWindow(id: "main")
            NSApp.activate(ignoringOtherApps: true)
        }
        Button("Open Trash") { model.openTrash() }
        Divider()
        SettingsLink { Text("Settings…") }
            .keyboardShortcut(",", modifiers: .command)
        Button("Quit Diskkeeper") { NSApp.terminate(nil) }
            .keyboardShortcut("q", modifiers: .command)
    }
}
