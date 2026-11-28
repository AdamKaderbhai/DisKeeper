// ContentView.swift: the main window, a sidebar and the selected page.

import SwiftUI

struct ContentView: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        NavigationSplitView {
            Sidebar()
                .navigationSplitViewColumnWidth(min: 190, ideal: 220, max: 300)
        } detail: {
            switch model.sidebar {
            case .history:
                HistoryView()
            default:
                ReviewView(scope: model.sidebar ?? .review)
            }
        }
        .sheet(item: $model.pending) { action in
            ConfirmSheet(action: action)
        }
        .alert("Diskkeeper", isPresented: Binding(
            get: { model.error != nil },
            set: { if !$0 { model.error = nil } }
        )) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(model.error ?? "")
        }
    }
}

struct Sidebar: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        List(selection: $model.sidebar) {
            Section {
                Label("Review", systemImage: "tray.full")
                    .badge(model.items.count)
                    .tag(SidebarItem.review)
                Label("History", systemImage: "clock.arrow.circlepath")
                    .tag(SidebarItem.history)
            }

            if let roots = model.summary?.roots, !roots.isEmpty {
                Section("Scanned Folders") {
                    ForEach(roots) { root in
                        let flagged = model.items.filter { $0.root == root.displayPath }.count
                        Label {
                            HStack {
                                Text(root.shortName).lineLimit(1)
                                Spacer(minLength: 4)
                                Text(root.size)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                    .monospacedDigit()
                            }
                        } icon: {
                            Image(systemName: flagged > 0 ? "folder.fill.badge.minus" : "folder")
                        }
                        .help(root.displayPath)
                        .tag(SidebarItem.folder(root.displayPath))
                    }
                }
            }

            if let s = model.summary {
                Section("Left Alone") {
                    LeftAloneRow(label: "Sensitive names", value: s.skipped.sensitive, icon: "lock")
                    LeftAloneRow(label: "Protected & code", value: s.skipped.protected + s.skipped.code,
                                 icon: "shield")
                    if s.heldBackCount > 0 {
                        LeftAloneRow(label: "Held back", value: s.heldBackCount, icon: "hand.raised")
                    }
                    if s.skipped.unreadable > 0 {
                        LeftAloneRow(label: "Unreadable", value: s.skipped.unreadable, icon: "eye.slash")
                    }
                }
            }
        }
        .listStyle(.sidebar)
    }
}

private struct LeftAloneRow: View {
    let label: String
    let value: Int
    let icon: String
    var body: some View {
        Label {
            HStack {
                Text(label)
                Spacer()
                Text("\(value)").foregroundStyle(.secondary).monospacedDigit()
            }
        } icon: {
            Image(systemName: icon)
        }
        .foregroundStyle(.secondary)
        .selectionDisabled()
    }
}
