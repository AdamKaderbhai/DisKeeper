// ReviewView.swift: flagged items in a sortable table, with a summary header
// and an inspector for the selected item.

import SwiftUI

struct ReviewView: View {
    @EnvironmentObject var model: AppModel
    @Environment(\.undoManager) private var undoManager
    let scope: SidebarItem

    @State private var sortOrder = [KeyPathComparator(\Item.sizeBytes, order: .reverse)]

    private var rows: [Item] { model.visibleItems(for: scope).sorted(using: sortOrder) }

    private var title: String {
        if case .folder(let root) = scope {
            return model.summary?.roots.first { $0.displayPath == root }?.shortName ?? "Folder"
        }
        return "Review"
    }

    var body: some View {
        VStack(spacing: 0) {
            if let banner = model.banner {
                BannerView(banner: banner)
            }
            SummaryHeader(scope: scope)
            Divider()
            table
        }
        .safeAreaInset(edge: .bottom, spacing: 0) { StatusBar() }
        .navigationTitle(title)
        .navigationSubtitle(subtitle)
        .searchable(text: $model.search, placement: .toolbar, prompt: "Filter")
        .toolbar { toolbar }
        .inspector(isPresented: $model.showInspector) {
            Inspector()
                .inspectorColumnWidth(min: 240, ideal: 270, max: 360)
        }
    }

    private var subtitle: String {
        guard model.summary != nil else { return model.isScanning ? "Scanning…" : "" }
        let n = rows.count
        let size = Format.size(rows.reduce(0) { $0 + $1.sizeBytes })
        return n == 0 ? "Nothing to clean up" : "\(n) item\(n == 1 ? "" : "s"), \(size)"
    }

    // MARK: Table

    @ViewBuilder private var table: some View {
        if model.summary == nil && model.isScanning {
            ContentUnavailableView {
                Label("Scanning…", systemImage: "magnifyingglass")
            } description: {
                Text("Diskkeeper only reads names, sizes, and dates. It never opens your files.")
            }
        } else if rows.isEmpty {
            ContentUnavailableView {
                Label(model.search.isEmpty ? "Nothing to Clean Up" : "No Matches",
                      systemImage: model.search.isEmpty ? "checkmark.circle" : "magnifyingglass")
            } description: {
                if model.search.isEmpty, let r = model.summary?.rules {
                    Text("Nothing here is over \(Int(r.minSizeMb)) MB and unused for \(Int(r.inactiveDays)) days.")
                }
            } actions: {
                if model.search.isEmpty {
                    Button("Scan Again") { Task { await model.scan() } }
                        .disabled(model.isScanning)
                }
            }
        } else {
            Table(rows, selection: $model.selection, sortOrder: $sortOrder) {
                TableColumn("Name", value: \.name) { item in
                    HStack(spacing: 8) {
                        Image(nsImage: model.icon(for: item.path))
                            .resizable()
                            .frame(width: 18, height: 18)
                        Text(item.name).lineLimit(1).truncationMode(.middle)
                    }
                    .help(item.displayPath)
                }
                .width(min: 180, ideal: 260)

                TableColumn("Size", value: \.sizeBytes) { item in
                    Text(item.size).monospacedDigit()
                        .frame(maxWidth: .infinity, alignment: .trailing)
                }
                .width(min: 70, ideal: 90, max: 120)

                TableColumn("Last Used", value: \.ageDays) { item in
                    Text(Format.relative(item.lastUsedDate))
                        .help(Format.day(item.lastUsedDate))
                }
                .width(min: 100, ideal: 130)

                TableColumn("Kind", value: \.kindLabel) { item in
                    Text(item.kindLabel).foregroundStyle(.secondary)
                }
                .width(min: 70, ideal: 100)

                TableColumn("Where", value: \.folder) { item in
                    Text(item.folder).foregroundStyle(.secondary)
                        .lineLimit(1).truncationMode(.middle)
                }
            }
            .contextMenu(forSelectionType: Item.ID.self) { ids in
                if !ids.isEmpty {
                    Button("Move to Trash…") { Task { await model.reviewMove(ids) } }
                    Divider()
                    Button("Show in Finder") { model.reveal(Array(ids)) }
                    Button("Copy Path") { model.copyPaths(Array(ids)) }
                }
            } primaryAction: { ids in
                model.reveal(Array(ids))
            }
        }
    }

    // MARK: Toolbar

    @ToolbarContentBuilder private var toolbar: some ToolbarContent {
        ToolbarItemGroup(placement: .primaryAction) {
            Button {
                Task { await model.scan() }
            } label: {
                if model.isScanning {
                    ProgressView().controlSize(.small)
                } else {
                    Label("Scan", systemImage: "arrow.clockwise")
                }
            }
            .help("Scan again (⌘R)")
            .disabled(model.isScanning)

            Button {
                Task { await model.reviewMove() }
            } label: {
                Label("Move to Trash", systemImage: "trash")
            }
            .help("Review and move the selected items to the Trash (⌘⌫)")
            .disabled(model.selection.isEmpty || model.isWorking)

            Button {
                model.showInspector.toggle()
            } label: {
                Label("Inspector", systemImage: "sidebar.right")
            }
            .help("Show or hide the inspector (⌥⌘I)")
        }
    }
}

// MARK: - Summary header

private struct SummaryHeader: View {
    @EnvironmentObject var model: AppModel
    let scope: SidebarItem

    var body: some View {
        HStack(alignment: .center, spacing: 24) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Reclaimable")
                    .font(.subheadline).foregroundStyle(.secondary)
                Text(model.summary.map { Format.size($0.flaggedSizeBytes) } ?? "—")
                    .font(.system(size: 28, weight: .semibold, design: .rounded))
                    .monospacedDigit()
                    .contentTransition(.numericText())
            }
            .frame(minWidth: 150, alignment: .leading)

            Divider().frame(height: 40)

            if let s = model.summary {
                AgeBar(buckets: s.ageBuckets)
                    .frame(maxWidth: 340)
                Spacer(minLength: 0)
                VStack(alignment: .trailing, spacing: 2) {
                    Text("Rules").font(.subheadline).foregroundStyle(.secondary)
                    Text("Over \(Int(s.rules.minSizeMb)) MB, unused \(Int(s.rules.inactiveDays))+ days")
                        .font(.callout)
                }
            } else {
                Spacer()
            }
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 14)
        .animation(.default, value: model.summary?.flaggedSizeBytes)
    }
}

/// One stacked bar: how the reclaimable space splits by age.
private struct AgeBar: View {
    let buckets: [ScanSummary.AgeBucket]
    private let colors: [Color] = [.yellow, .orange, .red]

    var body: some View {
        let total = max(1, buckets.reduce(0) { $0 + $1.sizeBytes })
        VStack(alignment: .leading, spacing: 6) {
            Text("By last use").font(.subheadline).foregroundStyle(.secondary)
            GeometryReader { geo in
                HStack(spacing: 1) {
                    if buckets.allSatisfy({ $0.sizeBytes == 0 }) {
                        Capsule().fill(.quaternary)
                    } else {
                        ForEach(Array(buckets.enumerated()), id: \.offset) { i, b in
                            if b.sizeBytes > 0 {
                                Rectangle()
                                    .fill(colors[i % colors.count].gradient)
                                    .frame(width: max(3, geo.size.width * CGFloat(b.sizeBytes) / CGFloat(total)))
                            }
                        }
                    }
                }
                .clipShape(Capsule())
            }
            .frame(height: 8)
            HStack(spacing: 12) {
                ForEach(Array(buckets.enumerated()), id: \.offset) { i, b in
                    HStack(spacing: 4) {
                        Circle().fill(colors[i % colors.count]).frame(width: 7, height: 7)
                        Text("\(b.label) · \(b.size)")
                    }
                    .font(.caption).foregroundStyle(.secondary)
                }
            }
        }
    }
}

// MARK: - Banner

private struct BannerView: View {
    @EnvironmentObject var model: AppModel
    @Environment(\.undoManager) private var undoManager
    let banner: Banner

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
            Text(banner.text)
            Spacer()
            if let runId = banner.runId {
                Button("Undo") {
                    model.banner = nil
                    Task { await model.undoMove(runId: runId) }
                }
            }
            Button("Open Trash") { model.openTrash() }
            Button {
                model.banner = nil
            } label: {
                Image(systemName: "xmark")
            }
            .buttonStyle(.borderless)
            .help("Dismiss")
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
        .background(.green.opacity(0.08))
        .overlay(alignment: .bottom) { Divider() }
    }
}

// MARK: - Status bar

private struct StatusBar: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        HStack(spacing: 6) {
            if model.isScanning || model.isWorking {
                ProgressView().controlSize(.mini)
                Text(model.isScanning ? "Scanning…" : "Working…")
            } else if let s = model.summary {
                let total = s.roots.reduce(Int64(0)) { $0 + $1.sizeBytes }
                Text("\(s.roots.count) folders, \(Format.size(total)) scanned")
                Text("·")
                Text("\(s.skipped.sensitive) sensitive-named items skipped")
                if let last = model.lastScan {
                    Text("·")
                    Text("Scanned \(last.formatted(date: .omitted, time: .shortened)) in \(String(format: "%.1f", s.scanSeconds))s")
                }
            }
            Spacer()
            if !model.selection.isEmpty {
                Text("\(model.selection.count) selected, \(Format.size(model.selectedSize))")
                    .monospacedDigit()
            }
        }
        .font(.caption)
        .foregroundStyle(.secondary)
        .padding(.horizontal, 12)
        .padding(.vertical, 5)
        .background(.bar)
        .overlay(alignment: .top) { Divider() }
    }
}

// MARK: - Inspector

private struct Inspector: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        let selected = model.selectedItems
        Group {
            if selected.count == 1, let item = selected.first {
                ItemDetail(item: item)
            } else if selected.count > 1 {
                VStack(spacing: 10) {
                    Image(systemName: "square.stack.3d.up")
                        .font(.system(size: 40)).foregroundStyle(.secondary)
                    Text("\(selected.count) Items").font(.title3.weight(.semibold))
                    Text(Format.size(model.selectedSize)).foregroundStyle(.secondary)
                    Button("Move to Trash…") { Task { await model.reviewMove() } }
                        .buttonStyle(.borderedProminent)
                        .padding(.top, 6)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ContentUnavailableView("No Selection", systemImage: "cursorarrow.click",
                                       description: Text("Select an item to see its details."))
            }
        }
    }
}

private struct ItemDetail: View {
    @EnvironmentObject var model: AppModel
    let item: Item

    var body: some View {
        ScrollView {
            VStack(spacing: 14) {
                Image(nsImage: model.icon(for: item.path))
                    .resizable().frame(width: 64, height: 64)
                    .padding(.top, 20)
                Text(item.name)
                    .font(.headline)
                    .multilineTextAlignment(.center)
                    .textSelection(.enabled)
                Text(item.size)
                    .font(.system(.title2, design: .rounded).weight(.semibold))

                Form {
                    LabeledContent("Kind", value: item.kindLabel)
                    if item.kind == "dir" || item.kind == "app" {
                        LabeledContent("Contains", value: "\(item.fileCount.formatted()) files")
                    }
                    LabeledContent("Last used", value: Format.relative(item.lastUsedDate))
                    LabeledContent("Date", value: Format.day(item.lastUsedDate))
                    LabeledContent("Based on", value: sourceLabel)
                    LabeledContent("Where") {
                        Text(item.folder).textSelection(.enabled).multilineTextAlignment(.trailing)
                    }
                }
                .formStyle(.grouped)

                HStack {
                    Button("Show in Finder") { model.reveal([item.path]) }
                    Button("Move to Trash…") { Task { await model.reviewMove([item.id]) } }
                        .buttonStyle(.borderedProminent)
                }
                .padding(.bottom, 16)
            }
            .padding(.horizontal, 8)
        }
    }

    private var sourceLabel: String {
        switch item.lastUsedSource {
        case "spotlight": return "Last opened (Spotlight)"
        case "atime": return "Last accessed"
        default: return "Last modified"
        }
    }
}
