import AppKit
import JarvisShellCore
import SwiftUI

/// Signal palette: matte black glass, one white light. Amber only for "needs your OK", red only for problems.
enum Sig {
    static func hex(_ v: UInt32, _ a: Double = 1) -> Color {
        Color(red: Double((v >> 16) & 0xFF) / 255, green: Double((v >> 8) & 0xFF) / 255, blue: Double(v & 0xFF) / 255, opacity: a)
    }
    static let ground = hex(0x0B0B0C)
    static let panel = hex(0x0F0F11)
    static let line = hex(0x232327)
    static let edge = hex(0x26262B)
    static let control = hex(0x34343A)
    static let rim = hex(0x4A4A52)
    static let text = hex(0xEDEDED)
    static let soft = hex(0xC9C9CE)
    static let mute = hex(0xA9A9AF)
    static let label = hex(0x8A8A90)
    static let faint = hex(0x76767D)
    static let light = hex(0xF4F1EA)
    static let amber = hex(0xFFB020)
    static let red = hex(0xFF4D3D)
    static let green = hex(0x4ADE80)
    static let grey = hex(0x8A8A90)

    static func ink(_ i: StripPattern.Ink) -> Color {
        switch i {
        case .light: return light
        case .amber: return amber
        case .red: return red
        case .grey: return grey
        }
    }

    /// Small uppercase mono label (status, kickers, column heads).
    static func mono(_ size: CGFloat = 10.5, weight: Font.Weight = .medium) -> Font { .system(size: size, weight: weight, design: .monospaced) }
}

extension Text {
    /// The uppercase, tracked mono label used for status and section heads.
    func sigLabel(_ color: Color = Sig.label, size: CGFloat = 10.5) -> some View {
        self.font(Sig.mono(size)).tracking(size * 0.12).textCase(.uppercase).foregroundColor(color)
    }
}

/// The strip: 75 lights behind smoked glass. Moves unless Reduce Motion is on.
struct StripView: View {
    let state: OrbStateName
    var muted = false
    var width: CGFloat = 120

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    private var scale: CGFloat { width / CGFloat(StripPattern.size.width) }
    private var height: CGFloat { CGFloat(StripPattern.size.height) * scale }

    var body: some View {
        let ink = Sig.ink(StripPattern.ink(state, muted: muted))
        let still = reduceMotion || muted || state == .paused
        // Slow breathing states redraw at 12 fps: the strip sits on screen all day, so idle must stay cheap.
        let calm = state == .idle || state == .followUp || state == .confirming
        TimelineView(.animation(minimumInterval: calm ? 1.0 / 12 : 1.0 / 30, paused: still)) { ctx in
            let t = still ? nil : ctx.date.timeIntervalSinceReferenceDate
            let levels = StripPattern.levels(state, muted: muted, at: t)
            Canvas { g, _ in
                let s = scale
                let capsule = Path(roundedRect: CGRect(x: 0.6 * s, y: 0.6 * s, width: 148.8 * s, height: 42.8 * s), cornerRadius: 21.4 * s)
                g.fill(capsule, with: .color(Sig.hex(0x0D0D0F)))
                g.fill(Path(roundedRect: CGRect(x: 3 * s, y: 2 * s, width: 144 * s, height: 18 * s), cornerRadius: 9 * s),
                       with: .color(.white.opacity(0.035)))
                g.stroke(capsule, with: .color(Sig.rim), lineWidth: 1.2 * s)
                g.drawLayer { layer in
                    layer.addFilter(.shadow(color: ink.opacity(0.35), radius: 2.4 * s))
                    for c in 0..<StripPattern.cols {
                        for r in 0..<StripPattern.rows {
                            let p = StripPattern.centre(col: c, row: r)
                            let rr = 1.75 * s
                            layer.fill(Path(ellipseIn: CGRect(x: CGFloat(p.x) * s - rr, y: CGFloat(p.y) * s - rr, width: 2 * rr, height: 2 * rr)),
                                       with: .color(ink.opacity(levels[c * StripPattern.rows + r])))
                        }
                    }
                }
            }
        }
        .frame(width: width, height: height)
        .accessibilityElement()
        .accessibilityLabel(Text("Jarvis: \(state.rawValue.replacingOccurrences(of: "_", with: " "))"))
    }
}

/// Big numbers drawn as lights (times, temperatures, percentages). Falls back to mono type for anything else.
struct DotText: View {
    let text: String
    var dot: CGFloat = 4.2   // light pitch in points
    var color: Color = Sig.light

    var body: some View {
        if DotFont.supports(text) {
            let cells = DotFont.cells(text)
            Canvas { g, _ in
                g.drawLayer { layer in
                    layer.addFilter(.shadow(color: color.opacity(0.35), radius: dot * 0.6))
                    for (x, y) in cells.lit {
                        let r = dot * 0.4
                        layer.fill(Path(ellipseIn: CGRect(x: CGFloat(x) * dot + dot / 2 - r, y: CGFloat(y) * dot + dot / 2 - r, width: 2 * r, height: 2 * r)),
                                   with: .color(color))
                    }
                }
            }
            .frame(width: CGFloat(cells.width) * dot, height: CGFloat(DotFont.height) * dot)
            .accessibilityElement()
            .accessibilityLabel(Text(text))
        } else {
            Text(text).font(.system(size: dot * 6, weight: .semibold, design: .monospaced)).foregroundColor(color)
        }
    }
}

/// A keyboard hint like  esc  or ⌥⇧SPACE.
struct KeyCap: View {
    let text: String
    var color: Color = Sig.label
    var body: some View {
        Text(text).font(Sig.mono(9.5)).foregroundColor(color)
            .padding(.horizontal, 4).padding(.vertical, 2)
            .overlay(RoundedRectangle(cornerRadius: 4).strokeBorder(color.opacity(0.7), lineWidth: 0.8))
    }
}

/// Primary (lit) and secondary (outlined) buttons.
struct SigButtonStyle: ButtonStyle {
    var primary = false
    var tint: Color? = nil
    func makeBody(configuration: Configuration) -> some View {
        let fill = tint ?? Sig.light
        return configuration.label
            .font(.system(size: 12, weight: .medium))
            .foregroundColor(primary ? Sig.ground : Sig.text)
            .padding(.horizontal, 11).padding(.vertical, 6)
            .background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(primary ? fill : Color.clear))
            .overlay(RoundedRectangle(cornerRadius: 7, style: .continuous).strokeBorder(primary ? fill : Sig.control, lineWidth: 1))
            .opacity(configuration.isPressed ? 0.75 : 1)
            .contentShape(Rectangle())
    }
}

/// The menu bar icon: the strip shrunk to a 20 × 12 pt capsule with three bars. Template ink except amber and red.
enum MenuGlyph {
    static func image(_ s: OrbStateName, muted: Bool) -> NSImage {
        let ink = StripPattern.ink(s, muted: muted)
        let bars = StripPattern.glyphBars(s, muted: muted)
        let img = NSImage(size: NSSize(width: 20, height: 12), flipped: false) { _ in
            let color: NSColor = switch ink {
            case .amber: NSColor(srgbRed: 1, green: 0.69, blue: 0.125, alpha: 1)
            case .red: NSColor(srgbRed: 1, green: 0.3, blue: 0.24, alpha: 1)
            default: .black
            }
            color.set()
            let cap = NSBezierPath(roundedRect: NSRect(x: 0.6, y: 0.6, width: 18.8, height: 10.8), xRadius: 5.4, yRadius: 5.4)
            cap.lineWidth = 1.2
            cap.stroke()
            for (i, h) in bars.enumerated() {
                NSBezierPath(roundedRect: NSRect(x: 5.2 + Double(i) * 4, y: 6 - h / 2, width: 1.6, height: h), xRadius: 0.8, yRadius: 0.8).fill()
            }
            return true
        }
        img.isTemplate = ink == .light || ink == .grey
        img.accessibilityDescription = "Jarvis"
        return img
    }
}

/// Size of the strip on screen and its gap to the talking panel. The panel geometry reads these too.
enum SignalStrip {
    static let box = CGSize(width: 108, height: 32)
    static let gap: CGFloat = 8
}

/// What the menu header shows; the app delegate keeps it current.
final class MenuStatus: ObservableObject {
    @Published var text = "Starting…"
    @Published var state: OrbStateName = .booting
    @Published var muted = false
}

/// Top of the menu bar menu: the live strip and one status line.
struct MenuHeader: View {
    @ObservedObject var status: MenuStatus
    var body: some View {
        HStack(spacing: 12) {
            StripView(state: status.state, muted: status.muted, width: 84)
            VStack(alignment: .leading, spacing: 3) {
                Text(status.text).font(.system(size: 13, weight: .medium)).foregroundColor(Sig.text).lineLimit(1)
                Text(status.muted ? "mic off" : "mic on").sigLabel(Sig.label, size: 9.5)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 14).padding(.vertical, 8)
        .frame(width: 300, height: 64)
        .background(Sig.ground)
        .environment(\.colorScheme, .dark)
        .accessibilityElement(children: .combine)
    }
}
