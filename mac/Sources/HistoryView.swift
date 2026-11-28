// HistoryView.swift: every past move, from the manifest, with Put Back.

import SwiftUI

struct HistoryView: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        Group {
            if model.history.isEmpty {
                ContentUnavailableView("No Moves Yet", systemImage: "clock.arrow.circlepath",
                                       description: Text("Items you move to the Trash show up here, so you can put them back."))
            } else {
                List {
                    ForEach(model.history) { run in
                        Section {
                            ForEach(run.items) { item in
                                HistoryRow(item: item)
                            }
                        } header: {
                            RunHeader(run: run)
                        }
                    }
                }
                .listStyle(.inset)
            }
        }
        .navigationTitle("History")
        .navigationSubtitle(subtitle)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Button {
                    model.openTrash()
                } label: {
                    Label("Open Trash", systemImage: "trash")
                }
                .help("Open the Trash in Finder")
            }
        }
        .task { await model.loadHistory() }
    }

    private var subtitle: String {
        let moved = model.history.reduce(Int64(0)) { $0 + $1.sizeBytes }
        return model.history.isEmpty ? "" : "\(Format.size(moved)) moved in \(model.history.count) run\(model.history.count == 1 ? "" : "s")"
    }
}

private struct RunHeader: View {
    @EnvironmentObject var model: AppModel
    let run: Run

    var body: some View {
        HStack {
            Text(Format.dayTime(run.date))
                .font(.headline).foregroundStyle(.primary)
            Text("\(run.count) item\(run.count == 1 ? "" : "s"), \(run.size)")
                .foregroundStyle(.secondary)
            Spacer()
            if run.allRestored {
                Label("Put back", systemImage: "checkmark")
                    .foregroundStyle(.secondary)
            } else {
                Button("Put Back…") { Task { await model.reviewRestore(run) } }
                    .controlSize(.small)
                    .disabled(model.isWorking)
            }
        }
        .padding(.vertical, 4)
    }
}

private struct HistoryRow: View {
    @EnvironmentObject var model: AppModel
    let item: RunItem

    var body: some View {
        HStack(spacing: 10) {
            Image(nsImage: model.icon(for: item.restored ? item.originalPath : item.trashPath))
                .resizable().frame(width: 20, height: 20)
            VStack(alignment: .leading, spacing: 1) {
                Text(item.name)
                Text(item.restored ? "Back in \(dir(item.displayPath))" : "From \(dir(item.displayPath))")
                    .font(.caption).foregroundStyle(.secondary)
                    .lineLimit(1).truncationMode(.middle)
            }
            Spacer()
            Text(item.size).monospacedDigit().foregroundStyle(.secondary)
        }
        .padding(.vertical, 2)
        .contextMenu {
            Button(item.restored ? "Show in Finder" : "Show in Trash") {
                model.reveal([item.restored ? item.originalPath : item.trashPath])
            }
            Button("Copy Original Path") { model.copyPaths([item.originalPath]) }
        }
    }

    private func dir(_ p: String) -> String { (p as NSString).deletingLastPathComponent }
}
