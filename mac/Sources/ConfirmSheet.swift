// ConfirmSheet.swift: shows exactly what will move (or be put back) and
// requires an explicit click. Items that failed the re-check are listed too.

import SwiftUI

struct ConfirmSheet: View {
    @EnvironmentObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.undoManager) private var undoManager
    let action: PendingAction

    private var goRows: [ResultRow] { action.rows.filter(\.isGo) }
    private var skipRows: [ResultRow] { action.rows.filter { !$0.isGo } }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .top, spacing: 14) {
                Image(systemName: action.isMove ? "trash" : "arrow.uturn.backward")
                    .font(.system(size: 30))
                    .foregroundStyle(action.isMove ? Color.accentColor : .green)
                    .frame(width: 40)
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).font(.headline)
                    Text(subtitle).font(.callout).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .padding(20)

            List {
                if !goRows.isEmpty {
                    Section(action.isMove ? "Will move to the Trash" : "Will be put back") {
                        ForEach(goRows) { row in RowView(row: row) }
                    }
                }
                if !skipRows.isEmpty {
                    Section("Skipped") {
                        ForEach(skipRows) { row in RowView(row: row) }
                    }
                }
            }
            .listStyle(.inset(alternatesRowBackgrounds: true))
            .frame(minHeight: 160, maxHeight: 340)

            HStack {
                if action.isMove {
                    Text("Nothing is deleted. You can put it back from History or with ⌘Z.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }
                    .keyboardShortcut(.cancelAction)
                Button(action.isMove ? "Move to Trash" : "Put Back") {
                    let a = action
                    let um = undoManager
                    dismiss()
                    Task { await model.confirm(a, undoManager: um) }
                }
                .keyboardShortcut(.defaultAction)
                .buttonStyle(.borderedProminent)
                .disabled(action.count == 0)
            }
            .padding(16)
        }
        .frame(width: 560)
    }

    private var title: String {
        if action.count == 0 {
            return action.isMove ? "Nothing can be moved" : "Nothing to put back"
        }
        let items = "\(action.count) item\(action.count == 1 ? "" : "s")"
        if action.isMove {
            return "Move \(items)\(action.size.map { " (\($0))" } ?? "") to the Trash?"
        }
        return "Put back \(items)?"
    }

    private var subtitle: String {
        if action.isMove {
            return action.count == 0
                ? "Every selected item failed the safety re-check. The reasons are below."
                : "Each item was just checked again. They stay in the Trash until you empty it yourself, and every move is logged."
        }
        return "They go back to where they came from. Nothing that's already there is overwritten."
    }
}

private struct RowView: View {
    @EnvironmentObject var model: AppModel
    let row: ResultRow

    var body: some View {
        HStack(spacing: 10) {
            Image(nsImage: model.icon(for: row.path))
                .resizable().frame(width: 20, height: 20)
                .opacity(row.isGo ? 1 : 0.5)
            VStack(alignment: .leading, spacing: 1) {
                Text(row.name).lineLimit(1).truncationMode(.middle)
                Text(row.reason.isEmpty ? (row.displayPath as NSString).deletingLastPathComponent : row.reason)
                    .font(.caption).foregroundStyle(.secondary)
                    .lineLimit(1).truncationMode(.middle)
            }
            Spacer()
            if !row.size.isEmpty {
                Text(row.size).monospacedDigit().foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 2)
        .help(row.displayPath)
    }
}
