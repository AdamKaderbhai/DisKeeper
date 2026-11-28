// Models.swift: the JSON shapes the Python engine (diskkeeper/engine.py) returns.
// Keys are snake_case in JSON and decoded with .convertFromSnakeCase.

import Foundation

struct ScanSummary: Decodable {
    let generatedAt: String
    let rules: Rules
    let roots: [RootInfo]
    let missingRoots: [String]
    let refusedRoots: [Refused]
    let flaggedCount: Int
    let flaggedSizeBytes: Int64
    let flaggedSize: String
    let items: [Item]
    let ageBuckets: [AgeBucket]
    let heldBackCount: Int
    let heldBackSize: String
    let skipped: Skipped
    let claudeSandbox: Sandbox
    let scanSeconds: Double

    struct Rules: Decodable { let minSizeMb: Double; let inactiveDays: Double; let recentHours: Double }
    struct Refused: Decodable, Hashable { let path: String; let reason: String }
    struct AgeBucket: Decodable, Identifiable {
        let label: String; let count: Int; let sizeBytes: Int64; let size: String
        var id: String { label }
    }
    struct Skipped: Decodable {
        let sensitive: Int; let `protected`: Int; let code: Int
        let unreadable: Int; let vanished: Int; let otherDisk: Int
    }
    struct Sandbox: Decodable { let inScope: Bool; let exists: Bool? }
}

struct RootInfo: Decodable, Identifiable, Hashable {
    let path: String
    let displayPath: String
    let sizeBytes: Int64
    let size: String
    let fileCount: Int
    var id: String { displayPath }

    /// "~/Library/Caches" -> "Caches", "~/.m2/repository" -> ".m2/repository"
    var shortName: String {
        var parts = displayPath.split(separator: "/").map(String.init)
        let last = parts.popLast() ?? displayPath
        if let parent = parts.last, parent != "~", parent != "Library" { return "\(parent)/\(last)" }
        return last
    }
}

struct Item: Decodable, Identifiable, Hashable {
    let path: String
    let displayPath: String
    let name: String
    let kind: String
    let sizeBytes: Int64
    let size: String
    let fileCount: Int
    let lastUsed: String
    let lastUsedSource: String
    let ageDays: Int
    let root: String?
    var id: String { path }

    var kindLabel: String {
        switch kind {
        case "dir": return "Folder"
        case "app": return "Application"
        case "link": return "Alias"
        default:
            let ext = (name as NSString).pathExtension
            return ext.isEmpty ? "File" : ext.uppercased() + " file"
        }
    }
    var folder: String { (displayPath as NSString).deletingLastPathComponent }
    var lastUsedDate: Date? { EngineDate.parse(lastUsed) }
}

struct ResultRow: Decodable, Identifiable, Hashable {
    let path: String
    let displayPath: String
    let name: String
    let status: String
    let reason: String
    let sizeBytes: Int64
    let size: String
    var id: String { path }

    var isGo: Bool { ["would_move", "moved", "would_restore", "restored"].contains(status) }
    var statusLabel: String {
        switch status {
        case "would_move": return "Will move"
        case "moved": return "Moved"
        case "would_restore": return "Will put back"
        case "restored": return "Put back"
        case "failed": return "Failed"
        default: return "Skipped"
        }
    }
}

struct MovePreview: Decodable { let results: [ResultRow]; let count: Int; let sizeBytes: Int64; let size: String }
struct MoveResult: Decodable { let runId: String; let results: [ResultRow]; let count: Int; let sizeBytes: Int64; let size: String }
struct RestoreResult: Decodable { let results: [ResultRow]; let count: Int }

struct History: Decodable { let runs: [Run] }
struct Run: Decodable, Identifiable, Hashable {
    let runId: String
    let timestamp: String
    let count: Int
    let sizeBytes: Int64
    let size: String
    let restored: Int
    let items: [RunItem]
    var id: String { runId }
    var date: Date? { EngineDate.parse(timestamp) }
    var allRestored: Bool { count > 0 && restored >= count }
}
struct RunItem: Decodable, Identifiable, Hashable {
    let originalPath: String
    let displayPath: String
    let trashPath: String
    let name: String
    let sizeBytes: Int64
    let size: String
    let kind: String
    let restored: Bool
    var id: String { originalPath + trashPath }
}

struct Schedule: Decodable, Equatable {
    let enabled: Bool
    let installed: Bool
    let turnedOff: Bool
    let weekday: Int
    let hour: Int
    let minute: Int
    let idleMinutes: Int
    let python: String?
    let lastRun: LastRun?

    struct LastRun: Decodable, Equatable {
        let at: String
        let flaggedCount: Int
        let flaggedSize: String
        let problems: [String]?
        var date: Date? { EngineDate.parse(at) }
    }
}

struct EngineInfo: Decodable {
    let roots: [String]
    let `protected`: [String]
    let minSizeMb: Double
    let inactiveDays: Double
    let recentHours: Double
    let dataDir: String
    let engineDir: String
    let log: String
}

/// The engine writes local times like "2026-11-27T10:15:05".
enum EngineDate {
    private static let formatter: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        return f
    }()
    static func parse(_ s: String) -> Date? { formatter.date(from: s) }
}

enum Format {
    static let bytes: ByteCountFormatter = {
        let f = ByteCountFormatter()
        f.countStyle = .file
        return f
    }()
    static func size(_ n: Int64) -> String { bytes.string(fromByteCount: n) }

    static func relative(_ date: Date?) -> String {
        guard let date else { return "Unknown" }
        let f = RelativeDateTimeFormatter()
        f.unitsStyle = .full
        return f.localizedString(for: date, relativeTo: Date())
    }
    static func day(_ date: Date?) -> String {
        guard let date else { return "" }
        return date.formatted(date: .abbreviated, time: .omitted)
    }
    static func dayTime(_ date: Date?) -> String {
        guard let date else { return "" }
        return date.formatted(date: .abbreviated, time: .shortened)
    }
    static func hour(_ h: Int) -> String {
        let h12 = h % 12 == 0 ? 12 : h % 12
        return "\(h12):00 \(h < 12 ? "AM" : "PM")"
    }
    static let weekdays = Calendar.current.weekdaySymbols  // Sunday first, matches launchd
}
