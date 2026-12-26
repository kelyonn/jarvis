import AppKit
import JarvisShellCore
import SwiftUI

/// Asks the daemon about memory over the existing WebSocket and hands each answer back to whoever asked (matched by message id).
final class MemoryBridge {
    var send: (Control) -> Void = { _ in }
    private var pending: [String: ([String: Any]) -> Void] = [:]

    func request(_ op: String, _ args: [String: Any] = [:], completion: @escaping ([String: Any]) -> Void) {
        var data = args
        data["op"] = op
        let c = Control(MessageType.memoryRequest, data)
        pending[c.id] = completion
        send(c)
        DispatchQueue.main.asyncAfter(deadline: .now() + 8) { [weak self] in
            // No answer (daemon restarting or not running): say so rather than leave the window waiting.
            if let done = self?.pending.removeValue(forKey: c.id) {
                done(["ok": false, "error": "Jarvis didn't answer. Is it running?"])
            }
        }
    }

    func handle(_ c: Control) {
        pending.removeValue(forKey: c.id)?(c.data)
    }
}

final class MemoryModel: ObservableObject {
    @Published var groups: [MemoryGroup] = []
    @Published var query = ""
    @Published var error: String?
    @Published var loading = false
    @Published var editingID: String?
    @Published var draft = ""

    private let bridge: MemoryBridge
    init(bridge: MemoryBridge) { self.bridge = bridge }

    var total: Int { groups.reduce(0) { $0 + $1.items.count } }

    func refresh() {
        loading = true
        bridge.request("memory.list", ["query": query]) { [weak self] data in
            guard let self else { return }
            self.loading = false
            self.error = MemoryReply.error(from: data)
            if self.error == nil { self.groups = MemoryReply.groups(from: data) }
        }
    }

    func startEditing(_ item: MemoryItem) { editingID = item.id; draft = item.text }
    func cancelEditing() { editingID = nil; draft = "" }

    func saveEdit() {
        guard let id = editingID else { return }
        let text = draft
        bridge.request("memory.edit", ["id": id, "text": text]) { [weak self] data in
            guard let self else { return }
            self.error = MemoryReply.error(from: data)
            if self.error == nil { self.cancelEditing() }
            self.refresh()
        }
    }

    func forget(_ item: MemoryItem) {
        bridge.request("memory.forget", ["id": item.id]) { [weak self] data in
            self?.error = MemoryReply.error(from: data)
            self?.refresh()
        }
    }

    func forgetEverything() {
        bridge.request("memory.clear") { [weak self] data in
            self?.error = MemoryReply.error(from: data)
            self?.refresh()
        }
    }
}

struct MemoryView: View {
    @ObservedObject var model: MemoryModel
    @State private var toDelete: MemoryItem?
    @State private var confirmClear = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .bottom, spacing: 14) {
                DotText(text: "\(model.total)", dot: 5)
                VStack(alignment: .leading, spacing: 3) {
                    Text("Remembered").sigLabel()
                    Text("Things Jarvis knows about you. Edit or forget any of them.")
                        .font(.system(size: 12.5)).foregroundColor(Sig.mute)
                }
            }
            .padding(.horizontal, 20).padding(.top, 18).padding(.bottom, 14)
            HStack(spacing: 8) {
                Image(systemName: "magnifyingglass").font(.system(size: 11)).foregroundColor(Sig.label)
                TextField("", text: $model.query, prompt: Text("Search what Jarvis remembers").foregroundColor(Sig.faint))
                    .textFieldStyle(.plain).font(.system(size: 13)).foregroundColor(Sig.text)
                    .onSubmit { model.refresh() }
                    .onChange(of: model.query) { _, _ in model.refresh() }
            }
            .padding(.horizontal, 11).padding(.vertical, 8)
            .background(RoundedRectangle(cornerRadius: 9, style: .continuous).fill(Sig.panel))
            .overlay(RoundedRectangle(cornerRadius: 9, style: .continuous).strokeBorder(Sig.line, lineWidth: 1))
            .padding(.horizontal, 20)
            if let e = model.error {
                Text(e).font(.system(size: 12.5)).foregroundColor(Sig.red).padding(.horizontal, 20).padding(.top, 8)
            }
            if model.groups.isEmpty && !model.loading {
                Spacer()
                Text(model.query.isEmpty ? "Jarvis doesn't remember anything about you yet." : "Nothing matches that.")
                    .font(.system(size: 13)).foregroundColor(Sig.label).frame(maxWidth: .infinity)
                Spacer()
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(model.groups) { group in
                            Text("\(group.title) · \(group.items.count)").sigLabel()
                                .padding(.top, 18).padding(.bottom, 6)
                            ForEach(group.items) { item in
                                row(item)
                                    .padding(.vertical, 9)
                                    .overlay(alignment: .top) { Rectangle().fill(Sig.line).frame(height: 1) }
                            }
                        }
                    }
                    .padding(.horizontal, 20).padding(.bottom, 12)
                }
            }
            HStack {
                Text("Stored on this Mac").sigLabel(Sig.faint, size: 9.5)
                Spacer()
                Button("Forget everything…") { confirmClear = true }
                    .buttonStyle(SigButtonStyle())
                    .disabled(model.total == 0 && model.query.isEmpty)
            }
            .padding(.horizontal, 20).padding(.vertical, 12)
            .overlay(alignment: .top) { Rectangle().fill(Sig.line).frame(height: 1) }
        }
        .frame(minWidth: 480, minHeight: 380)
        .background(Sig.ground)
        .environment(\.colorScheme, .dark)
        .onAppear { model.refresh() }
        .alert("Forget this?", isPresented: Binding(get: { toDelete != nil }, set: { if !$0 { toDelete = nil } })) {
            Button("Forget", role: .destructive) { if let i = toDelete { model.forget(i) }; toDelete = nil }
            Button("Cancel", role: .cancel) { toDelete = nil }
        } message: { Text(toDelete?.text ?? "") }
        .alert("Forget everything?", isPresented: $confirmClear) {
            Button("Forget everything", role: .destructive) { model.forgetEverything() }
            Button("Cancel", role: .cancel) {}
        } message: { Text("Jarvis will lose everything it remembers about you, including past conversations. This can't be undone.") }
    }

    @ViewBuilder private func row(_ item: MemoryItem) -> some View {
        if model.editingID == item.id {
            HStack(spacing: 8) {
                TextField("", text: $model.draft).textFieldStyle(.plain).font(.system(size: 13.5)).foregroundColor(Sig.text)
                    .padding(.horizontal, 9).padding(.vertical, 6)
                    .overlay(RoundedRectangle(cornerRadius: 7).strokeBorder(Sig.rim, lineWidth: 1))
                    .onSubmit { model.saveEdit() }
                Button("Save") { model.saveEdit() }.buttonStyle(SigButtonStyle(primary: true)).keyboardShortcut(.defaultAction)
                Button("Cancel") { model.cancelEditing() }.buttonStyle(SigButtonStyle()).keyboardShortcut(.cancelAction)
            }
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(item.text).font(.system(size: 13.5)).foregroundColor(Sig.text).textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if !item.date.isEmpty { Text(item.date).font(Sig.mono(10.5)).foregroundColor(Sig.label) }
                Button { model.startEditing(item) } label: { Image(systemName: "pencil") }
                    .buttonStyle(.borderless).foregroundColor(Sig.label).help("Edit")
                Button { toDelete = item } label: { Image(systemName: "trash") }
                    .buttonStyle(.borderless).foregroundColor(Sig.label).help("Forget")
            }
        }
    }
}

final class MemoryWindowController {
    let bridge = MemoryBridge()
    private lazy var model = MemoryModel(bridge: bridge)
    private var window: NSWindow?

    func show() {
        if window == nil {
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 520, height: 520),
                             styleMask: [.titled, .closable, .resizable, .miniaturizable], backing: .buffered, defer: false)
            w.title = "What Jarvis remembers"
            w.isReleasedWhenClosed = false
            w.sharingType = .none  // left out of screenshots, recordings and screen sharing
            w.contentView = NSHostingView(rootView: MemoryView(model: model))
            w.appearance = NSAppearance(named: .darkAqua)
            w.titlebarAppearsTransparent = true
            w.backgroundColor = NSColor(srgbRed: 0.043, green: 0.043, blue: 0.047, alpha: 1)
            w.center()
            window = w
        } else {
            model.refresh()
        }
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }
}
