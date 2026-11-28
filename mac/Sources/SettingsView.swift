// SettingsView.swift: the Settings window (⌘,).

import SwiftUI

struct SettingsView: View {
    var body: some View {
        TabView {
            WeeklySettings()
                .tabItem { Label("Weekly Scan", systemImage: "calendar") }
            FolderSettings()
                .tabItem { Label("Folders", systemImage: "folder") }
        }
        .frame(width: 500)
    }
}

private struct WeeklySettings: View {
    @EnvironmentObject var model: AppModel
    @State private var enabled = true
    @State private var weekday = 1
    @State private var hour = 2
    @State private var loaded = false

    var body: some View {
        Form {
            Section {
                Toggle("Scan automatically every week", isOn: $enabled)
                Picker("Day", selection: $weekday) {
                    ForEach(0..<7, id: \.self) { Text(Format.weekdays[$0]).tag($0) }
                }
                .disabled(!enabled)
                Picker("Time", selection: $hour) {
                    ForEach(0..<24, id: \.self) { Text(Format.hour($0)).tag($0) }
                }
                .disabled(!enabled)
            } footer: {
                Text("If your Mac has been idle for \(model.schedule?.idleMinutes ?? 10) minutes, Diskkeeper scans quietly and notifies you with the total. If you're using it, it asks first: Scan Now or In an Hour. The weekly scan never moves anything.")
                    .font(.caption).foregroundStyle(.secondary)
            }

            Section("Last Weekly Scan") {
                if let lr = model.schedule?.lastRun {
                    LabeledContent("When", value: Format.dayTime(lr.date))
                    LabeledContent("Found", value: lr.flaggedCount == 0
                                   ? "Nothing to clean up"
                                   : "\(lr.flaggedSize) in \(lr.flaggedCount) item\(lr.flaggedCount == 1 ? "" : "s")")
                    if let problems = lr.problems, !problems.isEmpty {
                        Label("Couldn't read \(problems.joined(separator: ", ")). Give Python Full Disk Access in System Settings › Privacy & Security.",
                              systemImage: "exclamationmark.triangle")
                            .foregroundStyle(.orange)
                            .font(.callout)
                    }
                } else {
                    Text(enabled ? "Hasn't run yet." : "Off.").foregroundStyle(.secondary)
                }
            }
        }
        .formStyle(.grouped)
        .onAppear(perform: load)
        .onChange(of: model.schedule) { _, _ in load() }
        .onChange(of: enabled) { _, _ in save() }
        .onChange(of: weekday) { _, _ in save() }
        .onChange(of: hour) { _, _ in save() }
    }

    private func load() {
        guard let s = model.schedule else { return }
        loaded = false
        enabled = s.enabled
        weekday = s.weekday
        hour = s.hour
        DispatchQueue.main.async { loaded = true }
    }

    private func save() {
        guard loaded, let s = model.schedule,
              (enabled, weekday, hour) != (s.enabled, s.weekday, s.hour) else { return }
        Task { await model.setSchedule(enabled: enabled, weekday: weekday, hour: hour) }
    }
}

private struct FolderSettings: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        Form {
            if let info = model.info {
                Section("Rules") {
                    LabeledContent("At least", value: "\(Int(info.minSizeMb)) MB")
                    LabeledContent("Unused for more than", value: "\(Int(info.inactiveDays)) days")
                    LabeledContent("Never touches anything changed in the last", value: "\(Int(info.recentHours)) hours")
                }
                Section {
                    ForEach(info.roots, id: \.self) { Label($0, systemImage: "folder") }
                } header: {
                    Text("Scanned Folders")
                } footer: {
                    Text("Only these folders are scanned. To change them or the rules, edit config.py in the project and rebuild.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Section("Never Touched") {
                    ForEach(info.protected, id: \.self) {
                        Label($0, systemImage: "lock").foregroundStyle(.secondary)
                    }
                }
                Section("Files") {
                    LabeledContent("Move log") {
                        Button("Show in Finder") { model.reveal([info.dataDir + "/manifest.json"]) }
                    }
                    LabeledContent("Weekly scan log") {
                        Button("Show in Finder") { model.reveal([info.log]) }
                    }
                }
            } else {
                ProgressView()
            }
        }
        .formStyle(.grouped)
        .frame(height: 460)
    }
}
