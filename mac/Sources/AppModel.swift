// AppModel.swift: app state shared by the window, Settings, and the menu bar.

import AppKit
import SwiftUI

enum SidebarItem: Hashable {
    case review
    case history
    case folder(String)   // a scan root's display path
}

/// What the confirmation sheet is showing.
struct PendingAction: Identifiable {
    enum Kind { case move(paths: [String]), restore(runId: String) }
    let id = UUID()
    let kind: Kind
    let rows: [ResultRow]
    let count: Int
    let size: String?

    var isMove: Bool { if case .move = kind { return true } else { return false } }
}

/// Shown above the table after something happened.
struct Banner: Identifiable, Equatable {
    let id = UUID()
    let text: String
    let runId: String?    // set after a move, enables Undo
}

@MainActor
final class AppModel: ObservableObject {
    @Published var summary: ScanSummary?
    @Published var isScanning = false
    @Published var lastScan: Date?
    @Published var error: String?

    @Published var sidebar: SidebarItem? = .review
    @Published var selection = Set<Item.ID>()
    @Published var search = ""
    @Published var showInspector = true

    @Published var pending: PendingAction?
    @Published var isWorking = false
    @Published var banner: Banner?

    @Published var history: [Run] = []
    @Published var schedule: Schedule?
    @Published var info: EngineInfo?

    private var started = false

    // MARK: - Derived

    var items: [Item] { summary?.items ?? [] }

    func visibleItems(for sidebar: SidebarItem?) -> [Item] {
        var list = items
        if case .folder(let root) = sidebar { list = list.filter { $0.root == root } }
        let q = search.trimmingCharacters(in: .whitespaces)
        if !q.isEmpty {
            list = list.filter { $0.name.localizedCaseInsensitiveContains(q)
                || $0.displayPath.localizedCaseInsensitiveContains(q) }
        }
        return list
    }

    var selectedItems: [Item] { items.filter { selection.contains($0.id) } }
    var selectedSize: Int64 { selectedItems.reduce(0) { $0 + $1.sizeBytes } }

    // MARK: - Startup

    func start() {
        guard !started else { return }
        started = true
        Task {
            // Weekly scans are on by default unless turned off.
            schedule = try? await Engine.call("schedule_ensure", as: Schedule.self)
            info = try? await Engine.call("info", as: EngineInfo.self)
            await loadHistory()
            await scan()
        }
    }

    // MARK: - Scan

    func scan() async {
        guard !isScanning else { return }
        isScanning = true
        error = nil
        defer { isScanning = false }
        do {
            let s = try await Engine.call("scan", as: ScanSummary.self)
            summary = s
            lastScan = Date()
            let ids = Set(s.items.map(\.id))
            selection = selection.intersection(ids)
        } catch {
            self.error = error.localizedDescription
        }
    }

    // MARK: - Move (always previewed, then confirmed in a sheet)

    func reviewMove(_ ids: Set<Item.ID>? = nil) async {
        let paths = items.filter { (ids ?? selection).contains($0.id) }.map(\.path)
        guard !paths.isEmpty, !isWorking else { return }
        isWorking = true
        defer { isWorking = false }
        do {
            let p = try await Engine.call("preview_move", ["paths": paths], as: MovePreview.self)
            pending = PendingAction(kind: .move(paths: p.results.filter(\.isGo).map(\.path)),
                                    rows: p.results, count: p.count, size: p.size)
        } catch {
            self.error = error.localizedDescription
        }
    }

    func reviewRestore(_ run: Run) async {
        guard !isWorking else { return }
        isWorking = true
        defer { isWorking = false }
        do {
            let p = try await Engine.call("preview_restore", ["run_id": run.runId], as: RestoreResult.self)
            pending = PendingAction(kind: .restore(runId: run.runId), rows: p.results,
                                    count: p.count, size: nil)
        } catch {
            self.error = error.localizedDescription
        }
    }

    /// Called from the sheet's confirm button.
    func confirm(_ action: PendingAction, undoManager: UndoManager?) async {
        pending = nil
        isWorking = true
        defer { isWorking = false }
        do {
            switch action.kind {
            case .move(let paths):
                let r = try await Engine.call("move", ["paths": paths], as: MoveResult.self)
                selection.subtract(r.results.filter { $0.status == "moved" }.map(\.path))
                let skipped = r.results.count - r.count
                banner = Banner(text: "Moved \(r.count) item\(r.count == 1 ? "" : "s") (\(r.size)) to the Trash."
                                + (skipped > 0 ? " \(skipped) skipped." : ""),
                                runId: r.count > 0 ? r.runId : nil)
                if r.count > 0 { registerUndo(runId: r.runId, undoManager: undoManager) }
            case .restore(let runId):
                let r = try await Engine.call("restore", ["run_id": runId], as: RestoreResult.self)
                banner = Banner(text: "Put back \(r.count) item\(r.count == 1 ? "" : "s").", runId: nil)
            }
        } catch {
            self.error = error.localizedDescription
        }
        await loadHistory()
        await scan()
    }

    /// ⌘Z after a move puts that run back (the same safe restore: never overwrites).
    private func registerUndo(runId: String, undoManager: UndoManager?) {
        guard let undoManager else { return }
        undoManager.registerUndo(withTarget: self) { model in
            Task { @MainActor in await model.undoMove(runId: runId) }
        }
        undoManager.setActionName("Move to Trash")
    }

    func undoMove(runId: String) async {
        isWorking = true
        defer { isWorking = false }
        do {
            let r = try await Engine.call("restore", ["run_id": runId], as: RestoreResult.self)
            banner = Banner(text: "Put back \(r.count) item\(r.count == 1 ? "" : "s").", runId: nil)
        } catch {
            self.error = error.localizedDescription
        }
        await loadHistory()
        await scan()
    }

    // MARK: - History

    func loadHistory() async {
        do {
            history = try await Engine.call("history", as: History.self).runs
        } catch {
            self.error = error.localizedDescription
        }
    }

    // MARK: - Weekly schedule

    func setSchedule(enabled: Bool, weekday: Int, hour: Int) async {
        do {
            schedule = try await Engine.call("schedule_set",
                                             ["enabled": enabled, "weekday": weekday, "hour": hour],
                                             as: Schedule.self)
        } catch {
            self.error = "Couldn't change the weekly scan: \(error.localizedDescription)"
            schedule = try? await Engine.call("schedule_get", as: Schedule.self)
        }
    }

    // MARK: - Finder

    func reveal(_ paths: [String]) {
        let urls = paths.map { URL(fileURLWithPath: $0) }
            .filter { FileManager.default.fileExists(atPath: $0.path) }
        guard !urls.isEmpty else { return }
        NSWorkspace.shared.activateFileViewerSelecting(urls)
    }

    func copyPaths(_ paths: [String]) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(paths.joined(separator: "\n"), forType: .string)
    }

    func openTrash() {
        NSWorkspace.shared.open(URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent(".Trash"))
    }

    private var iconCache: [String: NSImage] = [:]
    func icon(for path: String) -> NSImage {
        if let cached = iconCache[path] { return cached }
        let img = NSWorkspace.shared.icon(forFile: path)
        iconCache[path] = img
        return img
    }
}
